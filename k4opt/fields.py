"""The readers of the values of a configuration document, each failing with where it is.

Shared by the documents k4opt reads (a problem, a study): :class:`Fields` reads values and raises
its ``error``, a :class:`~k4opt.errors.ConfigError` whose message starts with where the value is
(``parameters.x.range``) and whose ``path`` holds that place, so that a loader can say which
file of a composed document it came from (:func:`k4opt.yamlio.compose`).
"""

from __future__ import annotations

import difflib
import math
from collections.abc import Iterable, Mapping
from typing import Any

from k4opt.errors import ConfigError

type Number = int | float


def join(path: str, key: str) -> str:
    """The place of ``key`` inside the value at ``path``."""
    return f"{path}.{key}" if path else key


def show(value: object) -> str:
    """``value`` as a message shows it: its repr, cut short."""
    text = repr(value)
    return text if len(text) <= 60 else text[:57] + "..."


SHOWN = 20
"""How many names a hint lists."""


def near(name: str, known: Iterable[str]) -> str:
    """A hint for ``name``, which is none of ``known``."""
    names = list(known)
    longer = [each for each in names if each.startswith(f"{name}_")]
    match = longer or difflib.get_close_matches(name, names, 1)
    if len(match) == 1:
        return f"did you mean {match[0]}?"
    more = f", ... ({len(names):,} in all)" if len(names) > SHOWN else ""
    return f"known: {', '.join(names[:SHOWN])}{more}" if names else "there is none"


def is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


class Fields:
    """The readers of one kind of document, raising ``error`` (a :class:`ConfigError` class)."""

    def __init__(self, error: type[ConfigError]) -> None:
        self.error = error

    def fail(self, path: str, message: str) -> ConfigError:
        """The error of the value at ``path``: to raise."""
        exc = self.error(f"{path or 'top level'}: {message}")
        exc.path = path
        return exc

    def mapping(
        self, value: object, path: str, allowed: tuple[str, ...], required: tuple[str, ...] = ()
    ) -> Mapping[str, Any]:
        if not isinstance(value, Mapping):
            raise self.fail(path, f"must be a mapping, got {type(value).__name__}")
        for key in value:
            if not isinstance(key, str):
                raise self.fail(path, f"keys must be strings, got {show(key)}")
        unknown = [key for key in value if key not in allowed]
        if unknown:
            raise self.fail(path, f"unknown key(s) {unknown}; allowed: {sorted(allowed)}")
        missing = [key for key in required if key not in value]
        if missing:
            raise self.fail(path, f"missing required key(s) {missing}")
        return value

    def sequence(self, value: object, path: str) -> list[Any]:
        if not isinstance(value, (list, tuple)):
            raise self.fail(path, f"must be a list, got {type(value).__name__}")
        return list(value)

    def text(self, value: object, path: str) -> str:
        if not isinstance(value, str) or not value.strip():
            got = "a blank string" if isinstance(value, str) else f"{type(value).__name__}"
            quote = ""
            if value is not None and not isinstance(value, (str, list, tuple, Mapping)):
                got += f" {show(value)}"
                quote = "; quote it if it is text"
            raise self.fail(path, f"must be a non-empty string, got {got}{quote}")
        return value

    def optional_text(self, m: Mapping[str, Any], key: str, path: str) -> str | None:
        return self.text(m[key], join(path, key)) if key in m else None

    def title(self, m: Mapping[str, Any], path: str) -> str | None:
        """The ``title`` of ``m``, if it has one: one line a reader is shown instead of a name."""
        title = self.optional_text(m, "title", path)
        if title is not None and title.splitlines() != [title]:  # a line break, also at its end
            raise self.fail(join(path, "title"), f"must be one line, got {show(title)}")
        return title

    def number(self, value: object, path: str) -> Number:
        if not is_number(value):
            raise self.fail(path, f"must be a number, got {type(value).__name__} {show(value)}")
        assert isinstance(value, (int, float))
        if isinstance(value, float) and not math.isfinite(value):  # an int is always finite
            raise self.fail(path, f"must be finite, got {value!r}")
        return value

    def seconds(self, value: object, path: str) -> Number:
        """A time limit: a positive number of seconds that a float holds."""
        number = self.number(value, path)
        try:
            held = 0 < float(number) < math.inf
        except OverflowError:
            held = False
        if not held:
            raise self.fail(path, f"must be a positive number of seconds, got {show(value)}")
        return number

    def integer(self, value: object, path: str, *, minimum: int | None = None) -> int:
        if not isinstance(value, int) or isinstance(value, bool):
            raise self.fail(path, f"must be an integer, got {type(value).__name__} {show(value)}")
        if minimum is not None and value < minimum:
            raise self.fail(path, f"must be >= {minimum}, got {value}")
        return value

    def choice(self, value: object, path: str, allowed: tuple[str, ...]) -> str:
        if not isinstance(value, str) or value not in allowed:
            raise self.fail(path, f"must be one of {list(allowed)}, got {show(value)}")
        return value
