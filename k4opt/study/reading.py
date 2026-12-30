"""One study file as plain data that remembers where everything was written.

The file is YAML 1.2 without what makes a study hard to read: only ``true`` and ``false`` are
booleans (``yes``, ``on`` and ``no`` are texts), a date is a text, a key is a text and given once,
and there are no tags, no anchors and no merge keys. A number is an ``int`` or a ``float``.
"""

from __future__ import annotations

import math
import os
import re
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


class _Loader(yaml.SafeLoader):
    """Composes the nodes of a file; :func:`_value` makes the data of them."""

    yaml_implicit_resolvers = {}
    file = ""

    def compose_node(self, parent: yaml.Node | None, index: Any) -> yaml.Node:
        event = cast(Any, self).peek_event()
        kind = None
        if isinstance(event, yaml.AliasEvent) or getattr(event, "anchor", None) is not None:
            kind = "anchors (&name) and aliases (*name) are"
        elif getattr(event, "tag", None) is not None:
            kind = f"the tag {short(event.tag)} is"
        if kind is not None:
            raise StudyError(
                "yaml-unsupported",
                f"{kind} not used in a study file",
                _place(self.file, event.start_mark),
                "write the value itself; quote a text that begins with &, * or !",
            )
        node: yaml.Node = cast(Any, super()).compose_node(parent, index)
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
        value = None if node is None else _value(node, name)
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


def _value(node: yaml.Node, file: str) -> Raw:
    if isinstance(node, yaml.MappingNode):
        return _mapping(node, file)
    if isinstance(node, yaml.SequenceNode):
        items = List()
        for item in node.value:
            items.put(_value(item, file), _place(file, item.start_mark))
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


def _mapping(node: yaml.MappingNode, file: str) -> Map:
    result = Map()
    for key, item in node.value:
        place = _place(file, key.start_mark)
        if not isinstance(key, yaml.ScalarNode):
            raise StudyError("key-invalid", "a key must be a text", place)
        text = _text(key, file)
        if key.tag != _TAG + "str":
            hint = f'quote it: "{short(text)}"' if text else None
            message = f"the key {short(text) or 'before :'} is no text"
            raise StudyError("key-invalid", message, place, hint)
        if text == "<<" and key.style is None:
            message = "the merge key << is not used in a study file"
            raise StudyError("yaml-unsupported", message, place, "write the keys themselves")
        if text in result:
            first = result.places[text]
            raise StudyError(
                "key-duplicate", f"{shown(text)} is given twice, first at {first}", place
            )
        result.put(text, _value(item, file), place)
    return result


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
