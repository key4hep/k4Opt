"""XML files read securely and changed in place, shared by the components that read or edit them.

Parsing goes through :func:`make_parser`: entities are never expanded, DTDs never loaded and no
network access is attempted. :func:`parse`, which reads the files a job is configured by, reads
past ``--`` in a comment (:data:`TOLERATED`), as the parsers of those files (TinyXML) do, and
refuses any other error, and a file in another encoding than UTF-8, UTF-16 or one that writes
ASCII as ASCII (UTF-32), whose declaration it would not keep. :func:`serialize_tree` writes a
tree back with the document's own encoding and declaration.

An *edit* (:class:`Edit`) sets one value of an XML file a program reads, the text of an element or
an attribute, chosen by an XPath expression: what a parameter's ``{file, xpath}`` target writes into
the private copy of a job's directory. It changes only what exists: the
expression must select exactly one element without child nodes, or one attribute
(:func:`locate`); a value that is not there is not created. :func:`apply_edits` changes a copy:
each edited file must be the one that was identified (its size and SHA-256), every edit is located
in the unchanged files before any is made, so that no edit steers where another lands, and each
file is written whole, atomically. lxml writes the document again: comments, element and attribute
order and namespaces stay; whitespace inside start tags, quote styles and empty elements are
normalized (``<a type = "X"></a>`` becomes ``<a type="X"/>``), and whitespace between the nodes
around the root element goes. The record names each value changed, so the rest need not be
compared.

The text written for a value is :func:`xml_text`: an integer as its digits, a float as the
shortest text that reads back as the same double (``250.0``, ``1e-05``), a boolean as ``true`` or
``false``, a string as it is, escaped by lxml. Whatever reads the file decides how it reads that
text (as a float, in which unit); k4opt converts nothing.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from lxml import etree

from k4opt.errors import XmlError, is_io_failure, realpath
from k4opt.frozen import Json
from k4opt.jsonio import replace

UTF8_BOM = b"\xef\xbb\xbf"

XML_INVALID = re.compile("[^\t\n\r -퟿-�\U00010000-\U0010ffff]")
"""Characters that cannot appear in an XML 1.0 document (control characters, lone surrogates)."""


def make_parser(recover: bool = False) -> etree.XMLParser:
    """Return a hardened parser that preserves comments, whitespace and CDATA; one that reads past
    errors with ``recover``, which its caller must then check (:func:`parse`)."""
    return etree.XMLParser(
        recover=recover,
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        dtd_validation=False,
        huge_tree=False,
        remove_blank_text=False,
        remove_comments=False,
        remove_pis=False,
        strip_cdata=False,
        collect_ids=False,
    )


TOLERATED = ("ERR_HYPHEN_IN_COMMENT",)
"""The only errors of well-formedness :func:`parse` reads past: ``--`` inside a comment, which XML
forbids and the license header of many files of the stack holds (every XML file of CLDConfig).
The comment is read, and written back, as it is; nothing else of the document depends on it."""


def parse(data: bytes, label: str) -> etree._ElementTree:
    """``data`` parsed into a tree, by the hardened parser (:func:`make_parser`), reading past the
    errors of :data:`TOLERATED` alone; :class:`XmlError` naming ``label`` for any other error,
    which would leave a tree other than the one the file's own reader sees (a file of several
    top-level elements, as Pandora's likelihood data are, would be cut to its first)."""
    parser = make_parser(recover=True)
    try:
        root = etree.fromstring(data, parser=parser)
    except etree.XMLSyntaxError as exc:
        raise XmlError(f"{label}: not well-formed XML: {exc}") from exc
    errors = [error for error in parser.error_log if error.type_name not in TOLERATED]
    if root is None or errors:
        said = f"{errors[0].message.strip()} (line {errors[0].line})" if errors else "no element"
        raise XmlError(f"{label}: not well-formed XML: {said}")
    tree = root.getroottree()
    encoding = tree.docinfo.encoding or "UTF-8"
    if not _supported(encoding):
        raise XmlError(
            f"{label}: in {encoding}; k4opt reads and writes XML files in UTF-8, UTF-16 or an "
            "encoding that writes ASCII as ASCII (Latin-1)"
        )
    return tree


def _supported(encoding: str) -> bool:
    """Whether k4opt writes a document in ``encoding`` back as it was, its declaration told
    (:func:`xml_declaration`): UTF-16, or one that writes ASCII as ASCII."""
    if encoding.upper().replace("_", "-").startswith("UTF-16"):
        return True
    try:
        return "<?xml".encode(encoding) == b"<?xml"
    except LookupError:
        return False


_DECLARATION_RE = re.compile(rb"\A\s*<\?xml\s(?P<body>.*?)\?>", re.DOTALL)
_STANDALONE_RE = re.compile(rb"standalone\s*=\s*['\"](yes|no)['\"]")


_MARKS = (
    (UTF8_BOM, "utf-8"),
    (b"\xff\xfe", "utf-16-le"),
    (b"\xfe\xff", "utf-16-be"),
    (b"", "utf-16-be", b"\x00<"),
    (b"", "utf-16-le", b"<\x00"),
)


def _prolog(data: bytes) -> bytes:
    """The start of ``data`` as ASCII, whatever its encoding: UTF-8 or another that writes ASCII
    as ASCII, or UTF-16, told by its byte order mark or by how it writes ``<``."""
    for mark, codec, *start in _MARKS:
        if (start and data.startswith(start[0])) or (mark and data.startswith(mark)):
            text = data[len(mark) : len(mark) + 1024].decode(codec, errors="ignore")
            return text.encode("ascii", errors="ignore")
    return data[:1024]


def xml_declaration(data: bytes) -> tuple[bool, bool | None]:
    """Sniff the prolog: (has an XML declaration, explicit ``standalone`` value or None), in
    UTF-8, UTF-16 or an encoding that writes ASCII as ASCII."""
    match = _DECLARATION_RE.match(_prolog(data))
    if match is None:
        return False, None
    standalone = _STANDALONE_RE.search(match.group("body"))
    return True, None if standalone is None else standalone.group(1) == b"yes"


def serialize_tree(
    tree: etree._ElementTree,
    *,
    declaration: bool,
    standalone: bool | None = None,
    encoding: str | None = None,
) -> bytes:
    """Serialize ``tree`` keeping its original encoding (``encoding``, if given: lxml's guess
    otherwise) and declaration.

    lxml re-serializes the whole document: comments, text, element order,
    attribute order and namespaces are preserved, but whitespace *inside* start
    tags and quote styles are normalized. This is syntactically equivalent XML,
    not a byte-identical copy.
    """
    encoding = encoding or tree.docinfo.encoding or "UTF-8"
    if declaration and standalone is not None:
        data = etree.tostring(tree, encoding=encoding, xml_declaration=True, standalone=standalone)
    else:
        data = etree.tostring(tree, encoding=encoding, xml_declaration=declaration)
    if not isinstance(data, bytes):  # pragma: no cover - a named encoding always yields bytes
        raise TypeError(f"expected bytes from lxml, got {type(data).__name__}")
    return data


def identity(data: bytes) -> dict[str, Json]:
    """The size and SHA-256 of ``data``, as k4opt identifies a file."""
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


# --- edits ---------------------------------------------------------------------------------


def check_file(text: str) -> str:
    """``text`` as the path of a file inside a directory, relative to it: a normalized POSIX path
    without ``..``, ``.``, ``~`` or ``$``; :class:`XmlError` says why not."""
    path = PurePosixPath(text)
    if not text.strip() or text != text.strip():
        raise XmlError(f"{text!r} is no file name")
    if path.is_absolute() or text.startswith(("~", "$")) or "$" in text or "\\" in text:
        raise XmlError(
            f"{text!r}: name the file by its path relative to the directory, as in "
            "PandoraSettingsCLD/PandoraSettingsDefault.xml"
        )
    if path.as_posix() != text or any(part in (".", "..") for part in text.split("/")):
        raise XmlError(f"{text!r}: write the path plainly, without '.', '..' or '//'")
    return text


def check_xpath(text: str) -> str:
    """``text`` as an XPath expression lxml compiles; :class:`XmlError` says why not."""
    if not text.strip():
        raise XmlError("an XPath expression must not be blank")
    try:
        etree.XPath(text)
    except etree.XPathSyntaxError as exc:
        raise XmlError(f"{text!r} is no XPath expression: {exc}") from None
    return text


def check_text(text: str) -> str:
    """``text`` as a value an XML document can hold; :class:`XmlError` if it holds a character
    that XML cannot (a control character)."""
    if XML_INVALID.search(text):
        raise XmlError(f"{text!r} holds characters that are not valid in XML")
    return text


def xml_text(value: bool | int | float | str) -> str:
    """``value`` as the text written into an XML file: ``true``/``false`` for a boolean, the digits
    of an integer, the shortest text that reads back as the same double for a float (``repr``),
    a string as it is."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise XmlError(f"{value!r} cannot be written: a value must be finite")
        return repr(value)
    return check_text(value)


@dataclass(frozen=True, slots=True)
class Edit:
    """What one candidate writes into a file of a job's directory: ``text`` into the element or
    attribute that ``xpath`` selects in ``file`` (relative to the directory)."""

    file: str
    xpath: str
    text: str

    def to_dict(self) -> dict[str, str]:
        return {"file": self.file, "xpath": self.xpath, "text": self.text}


@dataclass(frozen=True, slots=True)
class Location:
    """Where an XPath expression lands in a file: the element by its structural path
    (``/pandora/algorithm[5]/ConeApproachMaxSeparation``, :meth:`lxml.etree._ElementTree.getpath`),
    the ``attribute`` of it, ``None`` for its text, its source ``line`` and its ``value`` there."""

    file: str
    xpath: str
    location: str
    attribute: str | None
    line: int | None
    value: str

    @property
    def key(self) -> tuple[str, str, str | None]:
        """What it is, however an expression names it: two expressions with the same key select
        the same value."""
        return self.file, self.location, self.attribute

    def to_dict(self) -> dict[str, Json]:
        return {
            "file": self.file,
            "xpath": self.xpath,
            "location": self.location,
            "attribute": self.attribute,
            "line": self.line,
            "value": self.value,
        }


def _shown(tree: etree._ElementTree, items: Sequence[object], at_most: int = 5) -> str:
    """The first ``at_most`` of ``items``, each as an expression that selects it alone
    (:func:`shortest`), one by line."""
    places = []
    for item in items[:at_most]:
        if isinstance(item, etree._Element) and isinstance(item.tag, str):
            places.append(shortest(tree, item))
        elif isinstance(item, etree._ElementUnicodeResult) and item.is_attribute:
            parent = item.getparent()
            assert parent is not None
            places.append(shortest(tree, parent, str(item.attrname)))
        else:
            places.append(repr(item))
    more = [f"… ({len(items)} in all)"] if len(items) > at_most else []
    return "".join(f"\n  {place}" for place in [*places, *more])


def _name(tag: str) -> str:
    """An XPath step that selects an element or attribute named ``tag`` (Clark notation,
    ``{uri}local`` in a namespace) and no other, without any namespace prefix: ``algorithm``, or
    ``*[local-name()='threshold' and namespace-uri()='urn:a']``."""
    if not tag.startswith("{"):
        return tag
    uri, _, local = tag[1:].partition("}")
    return f"*[local-name()={_quoted(local)} and namespace-uri()={_quoted(uri)}]"


def _quoted(text: str) -> str:
    """``text`` as an XPath string literal: in the quotes it holds none of, or ``concat()`` of
    pieces for one that holds both."""
    if "'" not in text:
        return f"'{text}'"
    if '"' not in text:
        return f'"{text}"'
    return "concat(" + ', "\'", '.join(f"'{piece}'" for piece in text.split("'")) + ")"


def _attribute(name: str) -> str:
    """The XPath step of the attribute ``name`` (Clark notation)."""
    return f"@{_name(name)}"


def structural(element: etree._Element) -> str:
    """The structural path of ``element``: each step from the root its name and, among siblings
    of that name, its position, where it has any (``/pandora/algorithm[4]/Cut``); an expression
    that selects it alone and needs no namespace prefix (``/settings/*[local-name()='cut']``)."""
    steps = []
    for node in [element, *element.iterancestors()]:
        tag = str(node.tag)
        parent = node.getparent()
        alike = [] if parent is None else [each for each in parent if each.tag == tag]
        index = f"[{alike.index(node) + 1}]" if len(alike) > 1 else ""
        steps.append(_name(tag) + index)
    return "/" + "/".join(reversed(steps))


def shortest(
    tree: etree._ElementTree, element: etree._Element, attribute: str | None = None
) -> str:
    """A short XPath expression that selects ``element`` of ``tree`` alone (its ``attribute``, if
    one is named): the element's name below the nearest ancestor (itself first) that one of its
    attributes, or its name alone, tells apart, as a person would write it
    (``//algorithm[@description='PhotonClusterFormation']/ConeApproachMaxSeparation``); its
    :func:`structural` path where nothing shorter does. It needs no namespace prefix."""
    tail = "" if attribute is None else f"/{_attribute(attribute)}"
    below = ""  # the steps from the ancestor tried to the element
    for ancestor in [element, *element.iterancestors()]:
        step = _name(str(ancestor.tag))
        tried = [f"//{step}{below}"]
        tried += [
            f"//{step}[{_attribute(key)}={_quoted(value)}]{below}"
            for key, value in ancestor.attrib.items()
            if isinstance(key, str) and isinstance(value, str)
        ]
        for expression in tried:
            try:
                found = tree.xpath(expression)
            except etree.XPathError:  # a name XPath cannot hold: try the next
                continue
            if isinstance(found, list) and found == [element]:
                return expression + tail
        below = f"/{step}{below}"
    return structural(element) + tail


def locate(tree: etree._ElementTree, file: str, xpath: str) -> Location:
    """Where ``xpath`` lands in ``tree`` (the file ``file``): exactly one element without child
    nodes (no element, comment, processing instruction or entity in it), whose text is the value,
    or one attribute; :class:`XmlError` says why not. Where it is, ``location``, is the element's
    :func:`structural` path, which needs no namespace prefix."""
    return _locate(tree, file, xpath)[0]


def _locate(tree: etree._ElementTree, file: str, xpath: str) -> tuple[Location, etree._Element]:
    """:func:`locate`, with the element itself."""
    try:
        found = etree.XPath(xpath)(tree)
    except etree.XPathError as exc:
        raise XmlError(f"{file}: {xpath!r} cannot be evaluated: {exc}") from None
    if not isinstance(found, list):
        raise XmlError(
            f"{file}: {xpath!r} computes the value {found!r}; it must select one element or one "
            "attribute"
        )
    if len(found) != 1:
        if not found:
            raise XmlError(
                f"{file}: {xpath!r} selects nothing; it must select one element or one "
                "attribute that exists"
            )
        raise XmlError(
            f"{file}: {xpath!r} selects {len(found)} values; it must select exactly one, so say "
            f"which (or name each as a target of its own):{_shown(tree, found)}"
        )
    item = found[0]
    if isinstance(item, etree._ElementUnicodeResult) and item.is_attribute:
        element = item.getparent()
        assert element is not None
        assert item.attrname is not None
        path = structural(element)
        name = str(item.attrname)
        return Location(file, xpath, path, name, _line(element), str(item)), element
    if isinstance(item, etree._Element) and isinstance(item.tag, str):
        path = structural(item)
        if len(item):
            raise XmlError(
                f"{file}: {xpath!r} selects {path}, which holds more than text (an element, a "
                "comment or an entity); it must select an element that holds a value alone, or an "
                "attribute"
            )
        return Location(file, xpath, path, None, _line(item), item.text or ""), item
    what = "text" if isinstance(item, etree._ElementUnicodeResult) else type(item).__name__
    raise XmlError(
        f"{file}: {xpath!r} selects {what}, not an element or an attribute; select the element "
        "whose text it is (drop /text())"
    )


def _line(element: etree._Element) -> int | None:
    line = element.sourceline
    return line if isinstance(line, int) else None


def resolve(data: bytes, file: str, xpaths: Sequence[str]) -> list[Location]:
    """Where each of ``xpaths`` lands in ``data``, the content of ``file``; :class:`XmlError` for
    one that does not land on one value, or two that land on the same."""
    tree = parse(data, file)
    found = [locate(tree, file, xpath) for xpath in xpaths]
    _distinct(found)
    return found


def _distinct(locations: Sequence[Location]) -> None:
    seen: dict[tuple[str, str, str | None], Location] = {}
    for location in locations:
        if location.key in seen:
            first = seen[location.key]
            what = location.location + (f"/@{location.attribute}" if location.attribute else "")
            raise XmlError(
                f"{location.file}: {first.xpath!r} and {location.xpath!r} both select {what}"
            )
        seen[location.key] = location


@dataclass(frozen=True, slots=True)
class Applied:
    """An edit as it was made: where it landed (``location``, with the value it replaced) and the
    text it wrote."""

    location: Location
    text: str

    def to_dict(self) -> dict[str, Json]:
        """``{file, xpath, location, attribute, line, old_value, new_value}``."""
        found = self.location
        return {
            "file": found.file,
            "xpath": found.xpath,
            "location": found.location,
            "attribute": found.attribute,
            "line": found.line,
            "old_value": found.value,
            "new_value": self.text,
        }


def _inside(root: Path, file: str) -> Path:
    """The regular file ``file`` of ``root``, reached through no link, inside ``root`` where links
    lead; :class:`XmlError` otherwise."""
    check_file(file)
    path = root / file
    try:
        status = os.lstat(path)
    except OSError as exc:
        if is_io_failure(exc):  # there or not, the filesystem cannot say: no file that is missing
            raise
        raise XmlError(f"{file}: not in {root}: {exc.strerror}") from None
    if not stat.S_ISREG(status.st_mode):
        raise XmlError(f"{file}: {path} is no regular file (a link is not edited)")
    real, top = realpath(path), realpath(root)
    if os.path.commonpath([real, top]) != top:
        raise XmlError(f"{file}: {path} leads out of {root}")
    return path


def apply_edits(
    root: Path, edits: Sequence[Edit], sources: Mapping[str, Mapping[str, Json]] | None = None
) -> tuple[tuple[Applied, ...], dict[str, dict[str, Json]]]:
    """Make ``edits`` in the files of ``root`` (a private copy of a directory): each file a regular
    file inside it, with the size and SHA-256 ``sources`` gives it, if it gives one; every edit
    located (:func:`locate`) in the unchanged files before any is made; each file then written
    whole, once, atomically, its mode kept.

    Returns each edit as made, in the order of ``edits``, and by file its identity before
    (``source``) and after (``prepared``). Raises :class:`XmlError` before anything is written if a
    file is missing, no regular file, not the one identified, or an edit does not land on one
    value of its own, and :class:`OSError` if one cannot be read or written for the filesystem's
    reasons (:func:`~k4opt.errors.is_io_failure`), which say nothing of the files or the edits."""
    files = list(dict.fromkeys(edit.file for edit in edits))
    trees: dict[str, tuple[Path, bytes, etree._ElementTree]] = {}
    for file in files:
        path = _inside(root, file)
        try:
            data = path.read_bytes()
        except OSError as exc:
            if is_io_failure(exc):  # there, and the filesystem cannot give it: no edit refused
                raise
            raise XmlError(f"{file}: cannot be read: {exc.strerror}") from None
        expected = (sources or {}).get(file)
        held = identity(data)
        if expected is not None and held != {key: expected.get(key) for key in held}:
            raise XmlError(
                f"{file}: the copy is not the file that was identified (size {held['bytes']}, "
                f"SHA-256 {str(held['sha256'])[:12]}…; expected {expected.get('bytes')}, "
                f"{str(expected.get('sha256'))[:12]}…)"
            )
        trees[file] = (path, data, parse(data, file))
    found = [_locate(trees[edit.file][2], edit.file, edit.xpath) for edit in edits]
    located = [where for where, _ in found]
    _distinct(located)
    steps = [_steps(element) for _, element in found]  # where each is, in the file as written
    for edit, (where, element) in zip(edits, found, strict=True):
        check_text(edit.text)
        if where.attribute is None:
            element.text = edit.text
        else:
            element.set(where.attribute, edit.text)
    identities: dict[str, dict[str, Json]] = {}
    for file in files:
        path, data, tree = trees[file]
        declared, standalone = xml_declaration(data)
        mark, encoding = _encoding(data, tree, declared)
        written = mark + serialize_tree(
            tree, declaration=declared, standalone=standalone, encoding=encoding
        )
        if data.endswith(b"\n") and _ascii_newline(encoding) and not written.endswith(b"\n"):
            written += b"\n"
        check = parse(written, file)  # what is written reads back, each value as it was set
        for edit, where, at in zip(edits, located, steps, strict=True):
            if edit.file == file and _value(check, at, where.attribute) != edit.text:
                raise XmlError(f"{file}: {edit.xpath!r} does not read back as {edit.text!r}")
        mode = stat.S_IMODE(os.stat(path).st_mode)
        replace(path, written)
        os.chmod(path, mode)
        identities[file] = {"source": identity(data), "prepared": identity(written)}
    applied = tuple(Applied(where, edit.text) for edit, where in zip(edits, located, strict=True))
    return applied, identities


_UTF16_MARKS = ((b"\xff\xfe", "UTF-16LE"), (b"\xfe\xff", "UTF-16BE"))


def _encoding(data: bytes, tree: etree._ElementTree, declared: bool) -> tuple[bytes, str]:
    """``(mark, encoding)``: how the document ``data``, parsed as ``tree``, is written back. One in
    UTF-16 that declares nothing says so by its byte order mark alone, which lxml takes for UTF-8:
    it is written in the UTF-16 of its mark, the mark first. Otherwise lxml's encoding, which
    writes any mark itself."""
    if not declared:
        for mark, encoding in _UTF16_MARKS:
            if data.startswith(mark):
                return mark, encoding
    return b"", tree.docinfo.encoding or "UTF-8"


def _ascii_newline(encoding: str) -> bool:
    """Whether ``encoding`` writes a newline as the one byte ``\\n`` (UTF-8, Latin-1; not
    UTF-16), so that one appended to a document in it is a newline."""
    try:
        return "\n".encode(encoding) == b"\n"
    except LookupError:
        return False


def _steps(element: etree._Element) -> tuple[int, ...]:
    """Where ``element`` is below the root: its position, and each ancestor's, among the nodes of
    its parent."""
    found = []
    node = element
    while (parent := node.getparent()) is not None:
        found.append(parent.index(node))
        node = parent
    return tuple(reversed(found))


def _value(tree: etree._ElementTree, steps: tuple[int, ...], attribute: str | None) -> str:
    """The value at ``steps`` (:func:`_steps`) of ``tree``: its text, or its ``attribute``."""
    element = tree.getroot()
    for index in steps:
        element = element[index]
    if attribute is None:
        return element.text or ""
    return element.get(attribute) or ""
