"""One study file as plain data that remembers where everything was written.

The file is YAML 1.2 without what makes a study hard to read: only ``true`` and ``false`` are
booleans (``yes``, ``on`` and ``no`` are texts), a date is a text, a key is a text and given once,
and there are no tags. A number is an ``int`` or a ``float``. What is written once and used in
several places is an anchor (``&halo``) and its aliases (``*halo``), never inside the anchor itself;
``<<: *halo`` takes over the keys of a mapping, which the mapping itself may give again. Each value
keeps the place where it is written, also where an alias uses it, and also the place of that alias
or of the ``<<`` that took it over.
"""

from __future__ import annotations

import math
import os
import re
from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, cast

import yaml

from k4opt.study.errors import Place, StudyError, short, shown

type Raw = bool | int | float | str | Map | List | None
"""What a study file holds."""


class Map(dict[str, Raw]):
    """A mapping of a study file. ``places`` holds where each key was written."""

    def __init__(self) -> None:
        super().__init__()
        self.places: dict[str, Place] = {}

    def put(self, key: str, value: Raw, place: Place) -> None:
        self[key] = value
        self.places[key] = place


class List(list[Raw]):
    """A list of a study file. ``places`` holds where each item was written."""

    def __init__(self) -> None:
        super().__init__()
        self.places: list[Place] = []

    def put(self, value: Raw, place: Place) -> None:
        self.append(value)
        self.places.append(place)


_TAG = "tag:yaml.org,2002:"
_SCALARS = {
    "null": (r"(?:null|~|)$", ["n", "~", ""]),
    "bool": (r"(?:true|false)$", ["t", "f"]),
    "int": (r"[-+]?[0-9]+$", list("-+0123456789")),
    "float": (
        r"[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?$",
        list("-+.0123456789"),
    ),
}


class _Alias(yaml.Node):
    """Where the alias ``*name`` uses the node of its anchor."""

    def __init__(self, name: str, node: yaml.Node, mark: yaml.Mark) -> None:
        super().__init__(node.tag, node.value, mark, mark)
        self.name, self.node = name, node


def _node(node: yaml.Node) -> yaml.Node:
    """The node itself, where an alias uses it."""
    return node.node if isinstance(node, _Alias) else node


class _Loader(yaml.SafeLoader):
    """Composes the nodes of a file; :func:`_value` makes the data of them."""

    yaml_implicit_resolvers = {}
    file = ""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.made: set[int] = set()  # the anchored nodes composed to their end

    def compose_node(self, parent: yaml.Node | None, index: Any) -> yaml.Node:
        event = cast(Any, self).peek_event()
        if getattr(event, "tag", None) is not None:
            raise StudyError(
                "yaml-unsupported",
                f"the tag {short(event.tag)} is not used in a study file",
                _place(self.file, event.start_mark),
                "write the value itself; quote a text that begins with !",
            )
        if isinstance(event, yaml.AliasEvent):
            anchored = cast(Any, self).anchors.get(event.anchor)
            if anchored is not None and id(anchored) not in self.made:
                message = f"*{event.anchor} is used inside &{event.anchor} itself"
                raise StudyError("yaml-invalid", message, _place(self.file, event.start_mark))
        anchor = getattr(event, "anchor", None)
        if not isinstance(event, yaml.AliasEvent) and anchor in cast(Any, self).anchors:
            first = _place(self.file, cast(Any, self).anchors[anchor].start_mark)
            message = f"&{anchor} is given twice, first at {first}"
            raise StudyError("yaml-invalid", message, _place(self.file, event.start_mark))
        node: yaml.Node = cast(Any, super()).compose_node(parent, index)
        if isinstance(event, yaml.AliasEvent):
            return _Alias(event.anchor, node, event.start_mark)
        if anchor is not None:
            self.made.add(id(node))
        return node


for _name, (_pattern, _first) in _SCALARS.items():
    cast(Any, _Loader).add_implicit_resolver(_TAG + _name, re.compile(_pattern), _first)


def _place(file: str, mark: yaml.Mark) -> Place:
    return Place(file, mark.line + 1, mark.column + 1)


def read(path: str | os.PathLike[str], name: str | None = None) -> Map:
    """The mapping the file ``path`` holds. Errors call the file ``name``: ``path`` unless given."""
    name = os.fspath(path) if name is None else name
    try:
        text = Path(path).read_bytes().decode("utf-8")
    except UnicodeDecodeError as exc:
        raise StudyError("file-unreadable", f"{name} is not a text file in UTF-8: {exc}") from exc
    except FileNotFoundError:
        raise StudyError("file-unreadable", f"{name} does not exist") from None
    except (OSError, ValueError) as exc:  # ValueError: a path with a NUL byte
        reason = getattr(exc, "strerror", None) or str(exc)
        raise StudyError("file-unreadable", f"{name} cannot be read: {reason}") from exc
    return parse(text, name)


def parse(text: str, name: str) -> Map:
    """The mapping the YAML ``text`` of the file ``name`` holds."""
    try:
        loader: Any = _Loader(text)  # some of its methods have no types
        loader.file = name
        try:
            node = loader.get_single_node()
        finally:
            loader.dispose()
        value = None if node is None else _value(node, name, [MOST], False)
    except yaml.MarkedYAMLError as exc:
        # what the parser was reading, and where that began, is where most mistakes are
        mark, began = exc.problem_mark or exc.context_mark, exc.context_mark
        hint = None
        if exc.context and began and mark and began.line != mark.line:
            hint = f"{exc.context}, which began at {_place(name, began)}"
        if exc.context == "expected a single document in the stream":
            exc.problem, hint = "a second document begins", "a study file is one document"
        place = _place(name, mark) if mark else None
        raise StudyError("yaml-invalid", f"not YAML: {exc.problem}", place, hint) from exc
    except yaml.reader.ReaderError as exc:
        before = text[: exc.position]
        place = Place(name, before.count("\n") + 1, exc.position - before.rfind("\n"))
        character = f"the character U+{ord(text[exc.position]):04X} is not allowed"
        raise StudyError("yaml-invalid", f"not YAML: {character}", place) from exc
    except (ValueError, OverflowError) as exc:  # PyYAML on a character or version that is none
        message = "not YAML: a character or number that does not exist"
        raise StudyError("yaml-invalid", message, _place(name, loader.get_mark())) from exc
    except RecursionError:
        raise StudyError("yaml-invalid", f"{name} is nested too deeply") from None
    if not isinstance(value, Map):
        raise StudyError("value-invalid", "a study file holds keys and values", Place(name, 1, 1))
    return value


MOST = 100_000
"""The most values a file may hold, its aliases written out."""


def _value(node: yaml.Node, file: str, left: list[int], inside: bool) -> Raw:
    """The data of ``node``; ``left`` counts down the values that may still be made. Only an alias
    not ``inside`` another marks the places it uses: of aliases inside each other the outermost
    counts."""
    if isinstance(node, _Alias):
        value = _value(node.node, file, left, True)
        used = (f"*{node.name}", _place(file, node.start_mark))
        return value if inside else _by(value, _used_by(used))
    left[0] -= 1
    if left[0] < 0:
        message = f"{file} holds more than {MOST} values, its aliases written out"
        raise StudyError("yaml-invalid", message, _place(file, node.start_mark))
    if isinstance(node, yaml.MappingNode):
        return _mapping(node, file, left, inside)
    if isinstance(node, yaml.SequenceNode):
        items = List()
        for item in node.value:
            place = _place(file, _node(item).start_mark)
            if isinstance(item, _Alias) and not inside:
                place = _used_by((f"*{item.name}", _place(file, item.start_mark)))(place)
            items.put(_value(item, file, left, inside), place)
        return items
    text = _text(node, file)
    match node.tag.removeprefix(_TAG):
        case "null":
            return None
        case "bool":
            return text == "true"
        case "int" | "float" as kind:
            return _number(text, kind == "int", _place(file, node.start_mark))
    return text


def _mapping(node: yaml.MappingNode, file: str, left: list[int], inside: bool) -> Map:
    own: dict[str, Place] = {}  # the keys written in the mapping itself
    entries: list[tuple[str, Raw, Place, bool]] = []  # and whether each was merged
    for key, item in node.value:
        place = _place(file, key.start_mark)
        key = _node(key)
        if not isinstance(key, yaml.ScalarNode):
            raise StudyError("key-invalid", "a key must be a text", place)
        text = _text(key, file)
        if key.tag != _TAG + "str":
            hint = f'quote it: "{short(text)}"' if text else None
            message = f"the key {short(text) or 'before :'} is no text"
            raise StudyError("key-invalid", message, place, hint)
        merge = text == "<<" and key.style is None
        if text in own:
            first = own[text]
            what = "the merge key <<" if merge else shown(text)
            raise StudyError("key-duplicate", f"{what} is given twice, first at {first}", place)
        own[text] = place
        if merge:
            entries += [(*each, True) for each in _merged(item, file, place, left, inside)]
        else:
            entries.append((text, _value(item, file, left, inside), place, False))
    result = Map()
    for text, value, place, merged in entries:
        if not merged or (text not in own and text not in result):  # the first one counts
            result.put(text, value, place)
    return result


def _merged(
    node: yaml.Node, file: str, place: Place, left: list[int], inside: bool
) -> list[tuple[str, Raw, Place]]:
    """The keys that ``<<: node``, written at ``place``, takes over."""
    found = []
    node = _node(node)
    for each in map(_node, node.value if isinstance(node, yaml.SequenceNode) else [node]):
        if not isinstance(each, yaml.MappingNode):
            message = "the merge key << takes the keys of a mapping, or of a list of them"
            raise StudyError(
                "value-invalid", message, place, "<<: *name, with &name before a {...}"
            )
        taken = _mapping(each, file, left, inside)
        merged = _merged_at(place)
        found += [
            (key, _by(value, merged), merged(taken.places[key])) for key, value in taken.items()
        ]
    return found


def _by(value: Raw, mark: Callable[[Place], Place]) -> Raw:
    """``value`` with each of its places marked by ``mark``."""
    if isinstance(value, Map):
        result = Map()
        for key, each in value.items():
            result.put(key, _by(each, mark), mark(value.places[key]))
        return result
    if isinstance(value, List):
        items = List()
        for each, place in zip(value, value.places, strict=True):
            items.put(_by(each, mark), mark(place))
        return items
    return value


def _used_by(used: tuple[str, Place]) -> Callable[[Place], Place]:
    """What marks a place as used by the alias ``used`` (``*name`` and its place); of aliases inside
    each other the outermost counts, the one written where the value is used."""
    return lambda place: replace(place, used=used)


def _merged_at(merge: Place) -> Callable[[Place], Place]:
    """What marks a place as taken over by the ``<<`` at ``merge``; the first ``<<`` counts."""
    return lambda place: place if place.merged else replace(place, merged=merge)


def _number(text: str, whole: bool, place: Place) -> int | float:
    try:
        number = int(text) if whole else float(text)
        # neither infinite nor 0 for a number that is not
        if whole or (math.isfinite(number) and (number != 0 or Decimal(text) == 0)):
            return number
    except (ValueError, InvalidOperation):  # more digits than Python reads
        pass
    raise StudyError("number-invalid", f"{short(text)} is beyond the range of numbers", place)


def _text(node: yaml.Node, file: str) -> str:
    text: str = node.value
    if any("\ud800" <= character <= "\udfff" for character in text):
        message = "not YAML: half of a pair of characters, which no file can hold"
        raise StudyError("yaml-invalid", message, _place(file, node.start_mark))
    return text
