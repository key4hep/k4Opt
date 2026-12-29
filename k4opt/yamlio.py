"""Strict YAML loading, shared by the components that read YAML files.

``yaml.load(text, Loader=UniqueKeyLoader)`` is ``yaml.safe_load`` that rejects duplicate mapping
keys (PyYAML silently keeps the last one, so a repeated key would drop part of what was written)
and reads numbers as people write them: PyYAML follows YAML 1.1, where ``1e-3`` is a text, ``010``
is 8 and ``1:30`` is 90. :func:`dump` writes a document that reads back the same.

:func:`compose` reads a configuration file that may be made of several (a problem, a study), in
a workspace (:mod:`k4opt.workspace`): ``!include PATH`` stands for the content of the file PATH
(relative to the workspace root), and ``!join [A, B, ...]`` for its items joined: lists one after
another, or mappings side by side, a key in two of them being an error. Nothing is overridden or
merged deeper, nothing is executed, and what it gives is plain data that knows nothing of where
it came from; :attr:`Composed.sources` and :meth:`Composed.origin` say that, for provenance and
for error messages.
"""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Callable, Hashable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import yaml

from k4opt.errors import ConfigError
from k4opt.workspace import check_belongs, check_reference

_INT, _FLOAT = "tag:yaml.org,2002:int", "tag:yaml.org,2002:float"
# the numbers of YAML 1.2, in its order: what matches neither is a text
_NUMBERS = (
    (_INT, re.compile(r"(?:[-+]?[0-9]+|0x[0-9a-fA-F]+|0o[0-7]+)$")),
    (
        _FLOAT,
        re.compile(
            r"(?:[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?"
            r"|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN))$"
        ),
    ),
)


class UniqueKeyLoader(yaml.SafeLoader):
    """``yaml.SafeLoader`` that reads the numbers of YAML 1.2 (``1e-3``, ``010`` as 10) and raises
    :class:`yaml.YAMLError` for a duplicate mapping key, and for a value PyYAML recognizes but
    cannot construct (``2026-02-30``, ``!!int abc``), where the base class lets the constructor's
    own exception escape."""

    yaml_implicit_resolvers = {
        first: [(tag, pattern) for tag, pattern in resolvers if tag not in (_INT, _FLOAT)]
        for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
    }

    def construct_int(self, node: yaml.ScalarNode) -> int:
        text = str(self.construct_scalar(node))
        return int(text, 0) if text.startswith(("0x", "0o")) else int(text)

    def construct_object(self, node: yaml.Node, deep: bool = False) -> Any:
        try:
            return super().construct_object(node, deep)
        except yaml.YAMLError:
            raise
        except (ValueError, TypeError, AttributeError, OverflowError) as exc:
            kind = node.tag.rpartition(":")[2]
            value = f" {node.value!r}" if isinstance(node, yaml.ScalarNode) else ""
            raise yaml.constructor.ConstructorError(
                None, None, f"invalid {kind}{value}: {exc}", node.start_mark
            ) from exc

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        seen: set[Any] = set()
        for key_node, _ in node.value:
            if key_node.tag == "tag:yaml.org,2002:merge":
                continue  # `<<: *anchor` is expanded by the base class; explicit keys win
            # some PyYAML stubs leave `node` unannotated, which strict mypy calls untyped
            construct = cast(Callable[..., Any], self.construct_object)
            key = construct(key_node, deep=True)
            if isinstance(key, Hashable):
                if key in seen:
                    raise yaml.YAMLError(
                        f"duplicate key {key!r} (line {key_node.start_mark.line + 1})"
                    )
                seen.add(key)
        return super().construct_mapping(node, deep)  # rejects unhashable keys itself


class _Dumper(yaml.SafeDumper):
    """``yaml.SafeDumper`` that also quotes a text :class:`UniqueKeyLoader` would read as a number
    (``'1e-3'``); it quotes those of YAML 1.1 already, for any other reader."""


UniqueKeyLoader.add_constructor(_INT, UniqueKeyLoader.construct_int)
for _tag, _pattern in _NUMBERS:
    for _class in (UniqueKeyLoader, _Dumper):
        _class.add_implicit_resolver(_tag, _pattern, list("-+.0123456789"))


def dump(document: object) -> str:
    """``document``, plain data, as YAML that reads back as what it is."""
    return yaml.dump(document, Dumper=_Dumper, sort_keys=False, allow_unicode=True)


def flow(value: object) -> str:
    """``value``, plain data, on one line of YAML that reads back as what it is."""
    text = yaml.dump(
        value,
        Dumper=_Dumper,
        default_flow_style=True,
        sort_keys=False,
        width=10**6,
        allow_unicode=True,
    )
    return text.removesuffix("...\n").strip()


# --- composition ---------------------------------------------------------------------------

INCLUDE = "!include"
JOIN = "!join"
MAX_NODES = 1_000_000
"""How many values a composed document may hold, aliases expanded: a bound against alias bombs."""
MAX_DEPTH = 32
"""How deep includes may be nested: one file that includes one that includes ..., a bound well
within what Python follows."""


class CompositionError(ConfigError):
    """A configuration file, or a file it includes, cannot be read or composed."""


@dataclass(frozen=True, slots=True)
class Source:
    """A file a composed document was read from: ``name``, as it is referenced (relative to the
    workspace root), where it is (``path``, absolute: a location), its size and SHA-256."""

    name: str
    path: str
    bytes: int
    sha256: str


@dataclass(frozen=True, slots=True)
class Composed:
    """A composed document: its plain ``data``, the files it was read from (``sources``, each
    once by each name it was read as, in the order they were read, the entry first) and where
    each of its mappings and lists was written (``origins``, by the place a reader names it:
    ``samples.pi0``, ``evaluators[2]``). ``includes`` holds which file includes which, each pair
    once, by the names of the sources."""

    data: object
    sources: tuple[Source, ...]
    origins: Mapping[str, tuple[str, int]] = field(default_factory=dict)
    includes: tuple[tuple[str, str], ...] = ()

    def origin(self, where: str | None) -> tuple[str, int] | None:
        """The file and line the value at ``where`` was written in: of the innermost mapping or
        list that holds it; ``None`` if nothing is known."""
        while where:
            if where in self.origins:
                return self.origins[where]
            cut = max(where.rfind("."), where.rfind("["))
            where = where[:cut] if cut > 0 else ""
        return self.origins.get("")

    def located(self, where: str | None) -> str:
        """`` (in FILE, line N)`` for the value at ``where``, when it comes from a file other than
        the entry; empty otherwise."""
        found = self.origin(where)
        if found is None or not self.sources or found[0] == self.sources[0].name:
            return ""
        return f" (in {found[0]}, line {found[1]})"


@dataclass(frozen=True, slots=True)
class _Include:
    path: object
    line: int


@dataclass(frozen=True, slots=True)
class _Join:
    items: list[Any]
    line: int


class _ComposingLoader(UniqueKeyLoader):
    """:class:`UniqueKeyLoader` that reads ``!include`` and ``!join`` into placeholders and
    remembers the line of each mapping and list."""

    def __init__(self, stream: str) -> None:
        super().__init__(stream)
        self.lines: dict[int, int] = {}
        self.kept: list[object] = []  # what the ids of ``lines`` are of, held while they are used

    def construct_object(self, node: yaml.Node, deep: bool = False) -> Any:
        value = super().construct_object(node, deep)
        if isinstance(value, (dict, list)):
            self.lines[id(value)] = node.start_mark.line + 1
            self.kept.append(value)
        return value

    def flatten_mapping(self, node: yaml.MappingNode) -> None:
        # PyYAML expands a merge key here, before anything can count what it makes: nested merges
        # of aliases grow without bound from a few lines, and override keys silently
        for key, _ in node.value:
            if key.tag == "tag:yaml.org,2002:merge":
                raise yaml.constructor.ConstructorError(
                    None,
                    None,
                    "'<<' (a YAML merge key) is not read in a configuration file: it overrides "
                    "keys silently; use !join, which refuses a key given twice",
                    key.start_mark,
                )
        super().flatten_mapping(node)


def _construct_include(loader: _ComposingLoader, node: yaml.Node) -> _Include:
    if not isinstance(node, yaml.ScalarNode):
        raise yaml.constructor.ConstructorError(
            None, None, "!include takes one path", node.start_mark
        )
    return _Include(loader.construct_scalar(node), node.start_mark.line + 1)


def _construct_join(loader: _ComposingLoader, node: yaml.Node) -> _Join:
    if not isinstance(node, yaml.SequenceNode):
        raise yaml.constructor.ConstructorError(
            None, None, "!join takes a list of what it joins", node.start_mark
        )
    return _Join(loader.construct_sequence(node, deep=True), node.start_mark.line + 1)


_ComposingLoader.add_constructor(INCLUDE, _construct_include)
_ComposingLoader.add_constructor(JOIN, _construct_join)


def _where(path: str, key: object) -> str:
    return f"{path}[{key}]" if isinstance(key, int) else (f"{path}.{key}" if path else str(key))


class _Composer:
    """One composition: the files read, by real path, and the places written."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.read: dict[str, tuple[object, _ComposingLoader, Source]] = {}
        # each file by every name it was read as: one file included under two names is both
        self.sources: dict[tuple[str, str], Source] = {}
        self.origins: dict[str, tuple[str, int]] = {}
        self.includes: dict[tuple[str, str], None] = {}  # which file includes which, in order
        self.nodes = 0

    def load(
        self, path: Path, name: str, chain: tuple[str, ...]
    ) -> tuple[object, _ComposingLoader]:
        real = os.path.realpath(path)
        if real in chain:
            cycle = " -> ".join([*(self.read[r][2].name for r in chain), name])
            raise CompositionError(f"{name}: included again by what it includes: {cycle}")
        if real not in self.read:
            try:
                raw = path.read_bytes()
                text = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise CompositionError(f"{name}: not valid UTF-8: {exc}") from exc
            except OSError as exc:
                raise CompositionError(f"{name}: cannot read: {exc}") from exc
            try:
                loader = _ComposingLoader(text)  # refuses a control character
            except yaml.YAMLError as exc:
                raise CompositionError(f"{name}: invalid YAML: {exc}") from exc
            try:
                data = loader.get_single_data()
            except yaml.YAMLError as exc:
                raise CompositionError(f"{name}: invalid YAML: {exc}") from exc
            except RecursionError as exc:
                raise CompositionError(f"{name}: YAML is nested too deeply") from exc
            finally:
                loader.dispose()
            source = Source(name, str(path.absolute()), len(raw), hashlib.sha256(raw).hexdigest())
            self.read[real] = (data, loader, source)
        data, loader, source = self.read[real]
        if (real, name) not in self.sources:
            self.sources[real, name] = Source(
                name, str(path.absolute()), source.bytes, source.sha256
            )
        return data, loader

    def walk(
        self,
        value: object,
        where: str,
        name: str,
        loader: _ComposingLoader,
        chain: tuple[str, ...],
        active: frozenset[int],
    ) -> object:
        self.nodes += 1
        if self.nodes > MAX_NODES:
            raise CompositionError(
                f"{name}: the document holds more than {MAX_NODES} values once its aliases and "
                "includes are expanded"
            )
        if isinstance(value, _Include):
            return self.include(value, where, name, chain, active)
        if isinstance(value, _Join):
            return self.join(value, where, name, loader, chain, active)
        if not isinstance(value, (dict, list)):
            return value
        if id(value) in active:
            raise CompositionError(
                f"{name}, line {loader.lines.get(id(value), '?')}: {where or 'top level'}: a YAML "
                "alias refers to a value that contains itself (a recursive alias)"
            )
        inner = active | {id(value)}
        self.origins.setdefault(where, (name, loader.lines.get(id(value), 0)))
        if isinstance(value, list):
            return [
                self.walk(item, _where(where, index), name, loader, chain, inner)
                for index, item in enumerate(value)
            ]
        return {
            key: self.walk(item, _where(where, key), name, loader, chain, inner)
            for key, item in value.items()
        }

    def include(
        self,
        value: _Include,
        where: str,
        name: str,
        chain: tuple[str, ...],
        active: frozenset[int],
    ) -> object:
        at = f"{name}, line {value.line}"
        reference = value.path
        if not isinstance(reference, str):
            raise CompositionError(f"{at}: !include takes a path, not {reference!r}")
        problem = check_reference(reference, external=False)
        if problem is not None:
            raise CompositionError(f"{at}: !include {reference}: {problem}")
        if len(chain) > MAX_DEPTH:  # the entry is the first of the chain
            raise CompositionError(
                f"{at}: !include {reference}: includes are nested more than {MAX_DEPTH} deep"
            )
        path = self.root / reference
        if not path.is_file():
            raise CompositionError(
                f"{at}: !include {reference}: no such file in the workspace {self.root}"
            )
        try:
            check_belongs(self.root, path, f"{at}: !include {reference}")
        except ConfigError as exc:
            raise CompositionError(str(exc)) from None
        real = os.path.realpath(path)
        try:  # what fails in the file included, its reading too, says where it was included
            data, loader = self.load(path, reference, chain)
            self.includes.setdefault((name, reference))
            return self.walk(data, where, reference, loader, (*chain, real), active)
        except CompositionError as exc:
            raise CompositionError(f"{exc}\n  included at {at}") from None

    def join(
        self,
        value: _Join,
        where: str,
        name: str,
        loader: _ComposingLoader,
        chain: tuple[str, ...],
        active: frozenset[int],
    ) -> object:
        at = f"{name}, line {value.line}"
        items = []
        placed = []  # where each item's values were written, by their place in the item
        held = self.origins
        try:
            for index, item in enumerate(value.items):
                origin = (
                    item.path if isinstance(item, _Include) else f"item {index} of !join at {at}"
                )
                self.origins = {}
                items.append((self.walk(item, where, name, loader, chain, active), str(origin)))
                placed.append(self.origins)
        finally:
            self.origins = held
        if not items:
            raise CompositionError(f"{at}: !join needs at least one item")
        lists = all(isinstance(item, list) for item, _ in items)
        offset = 0
        for (item, _), origins in zip(items, placed, strict=True):
            for place, found in origins.items():  # a list's items, at their place in the join
                self.origins.setdefault(_shifted(place, where, offset) if lists else place, found)
            offset += len(item) if isinstance(item, list) else 0
        if lists:
            return [entry for item, _ in items for entry in cast(list[object], item)]
        if all(isinstance(item, dict) for item, _ in items):
            joined: dict[object, object] = {}
            first: dict[object, str] = {}
            for item, origin in items:
                for key, entry in cast(dict[object, object], item).items():
                    if key in joined:
                        raise CompositionError(
                            f"{at}: !join: {key!r} is given by {first[key]} and by {origin}; a "
                            "key is given in one place only"
                        )
                    joined[key], first[key] = entry, origin
            return joined
        kinds = sorted({type(item).__name__ for item, _ in items})
        raise CompositionError(
            f"{at}: !join joins lists or mappings, all of one kind, not {', '.join(kinds)}"
        )


def _shifted(place: str, where: str, offset: int) -> str:
    """``place``, a place inside the item of a ``!join`` of lists at ``where``, as it is in the
    joined list, whose items of that one start at ``offset``: ``where[i]...`` is
    ``where[i + offset]...``."""
    head = f"{where}["
    if not offset or not place.startswith(head):
        return place
    index, bracket, rest = place[len(head) :].partition("]")
    if not bracket or not index.isdigit():
        return place
    return f"{head}{int(index) + offset}]{rest}"


def compose(entry: str | os.PathLike[str], root: str | os.PathLike[str]) -> Composed:
    """The document of the configuration file ``entry``, with every ``!include`` (a path relative
    to the workspace ``root``) replaced by the content of its file and every ``!join`` by its
    items joined. Includes are followed to any depth, but not in a cycle; a YAML alias may not
    refer to a value that holds it. Raises :class:`CompositionError`, naming the file and line,
    and the includes that lead there."""
    path, base = Path(entry).expanduser(), Path(root)
    name = os.path.relpath(os.path.realpath(path), os.path.realpath(base))
    if not path.is_file():
        raise CompositionError(f"{path}: file not found")
    try:  # the entry too: its references are read against this root alone
        check_belongs(base, path, "entry")
    except ConfigError as exc:
        raise CompositionError(str(exc)) from None
    composer = _Composer(base)
    try:
        data, loader = composer.load(path, name, ())
        value = composer.walk(data, "", name, loader, (os.path.realpath(path),), frozenset())
    except RecursionError:  # includes, or values, nested deeper than Python follows
        raise CompositionError(
            f"{name}: nested too deeply (its includes, or the values they hold)"
        ) from None
    return Composed(
        value,
        tuple(composer.sources.values()),
        dict(composer.origins),
        tuple(composer.includes),
    )
