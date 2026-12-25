"""XML helpers of the geometry, built on lxml: parsing that reports :class:`IncludeError`, through
the hardened parser of :mod:`k4opt.xmlio`, and the structural locators of elements."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from lxml import etree

from k4opt.geometry.errors import IncludeError, IncludeIOError, is_io_failure
from k4opt.xmlio import make_parser


def parse_xml_bytes(data: bytes, *, label: str) -> etree._ElementTree:
    """Parse ``data`` into an element tree, raising :class:`IncludeError` on syntax errors, and
    for a file that takes in another as an XML entity (:func:`_refuse_external_entities`)."""
    try:
        root = etree.fromstring(data, parser=make_parser())
    except etree.XMLSyntaxError as exc:
        raise IncludeError(f"{label}: not well-formed XML: {exc}") from exc
    tree = root.getroottree()
    _refuse_external_entities(tree, label)
    return tree


def _refuse_external_entities(tree: etree._ElementTree, label: str) -> None:
    """Refuse an entity that is another file (``<!ENTITY name SYSTEM "FILE">``), or that only
    another file can declare. DD4hep reads that file; a copy of the geometry would lack it, and
    DD4hep loads such a copy without what the file holds. Entities declared as text are fine."""
    info: Any = tree.docinfo  # lxml-stubs knows only a part of it
    if (elsewhere := info.system_url or info.public_id) is not None:
        raise IncludeError(
            f"{label}: its DOCTYPE names another file ({elsewhere}), which k4opt does not follow; "
            "declare in the file itself what it needs of it"
        )
    dtd = info.internalDTD
    used: Iterator[Any] = tree.iter(etree.Entity)
    declared = {} if dtd is None else {entity.name: entity for entity in dtd.iterentities()}
    others = [name for name, entity in declared.items() if entity.content is None]
    others += [node.name for node in used if node.name not in declared]
    if others:
        raise IncludeError(
            f"{label}: the XML entity {others[0]!r} is, or is declared in, another file, which "
            'k4opt does not follow; include that file with <include ref="FILE"/> instead'
        )


def read_xml_file(path: Path, *, label: str | None = None) -> bytes:
    """The bytes of the XML file at ``path``, raising :class:`IncludeError` if it is unreadable:
    an :class:`~k4opt.geometry.errors.IncludeIOError` where the filesystem fails a file that is
    there."""
    try:
        return path.read_bytes()
    except OSError as exc:
        raise unreadable(f"{label or path}: cannot read file: {exc}", exc) from exc


def unreadable(message: str, error: OSError) -> IncludeError:
    """The :class:`IncludeError` with ``message`` for a file that ``error`` kept from being read:
    an :class:`~k4opt.geometry.errors.IncludeIOError` if the filesystem failed it."""
    return (IncludeIOError if is_io_failure(error) else IncludeError)(message)


def parse_xml_file(path: Path, *, label: str | None = None) -> etree._ElementTree:
    """Parse the XML file at ``path``."""
    label = label or str(path)
    return parse_xml_bytes(read_xml_file(path, label=label), label=label)


def element_locator(tree: etree._ElementTree, element: etree._Element) -> str:
    """Return the structural XPath identifying ``element`` within ``tree``."""
    return tree.getpath(element)


def find_by_locator(tree: etree._ElementTree, locator: str) -> etree._Element:
    """Return the single element addressed by a locator from :func:`element_locator`."""
    root = tree.getroot()
    namespaces = {k: v for k, v in root.nsmap.items() if k}
    try:
        matches = tree.xpath(locator, namespaces=namespaces)
    except etree.XPathError as exc:  # pragma: no cover - locators are generated internally
        raise IncludeError(f"invalid internal locator {locator!r}: {exc}") from exc
    if (
        not isinstance(matches, list)
        or len(matches) != 1
        or not isinstance(matches[0], etree._Element)
    ):
        raise IncludeError(f"internal locator {locator!r} did not identify exactly one element")
    return matches[0]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def line_of(element: etree._Element) -> int | None:
    """Source line of ``element`` or ``None`` when lxml has no line information."""
    line = element.sourceline
    return line if isinstance(line, int) else None


def iter_elements(tree: etree._ElementTree) -> Iterator[etree._Element]:
    """Yield every real element (no comments or processing instructions) in document order."""
    for node in tree.iter():
        if isinstance(node.tag, str):
            yield node
