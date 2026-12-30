"""What is wrong in a study file, and where."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from k4opt.errors import ConfigError

Code = Literal[
    "file-unreadable",  # no such file, no permission, not UTF-8
    "yaml-invalid",  # not YAML
    "yaml-unsupported",  # YAML, but of a kind a study file does not use: tags, anchors, <<
    "key-duplicate",
    "key-invalid",  # not a text
    "number-invalid",  # starts like a number and is none, or is beyond what can be computed with
    "unit-unknown",
    "unit-missing",
    "unit-wrong",
    "interval-invalid",
    "value-invalid",  # of a kind that does not belong here
]
"""The kinds of mistake, by names that stay the same when a message is worded better."""


@dataclass(frozen=True, slots=True, order=True)
class Place:
    """Where something was written: the file as it is referenced, line and column from 1."""

    file: str
    line: int
    column: int

    def __str__(self) -> str:
        return f"{self.file}:{self.line}:{self.column}"


class StudyError(ConfigError):
    """A study file, or one it is made of, cannot be used: which kind of mistake it is
    (``code``), what is wrong (``message``), where (``place``; ``None`` for a file that cannot be
    read at all) and, if it is known, what to write instead (``hint``)."""

    def __init__(
        self, code: Code, message: str, place: Place | None = None, hint: str | None = None
    ) -> None:
        self.code: Code = code
        self.message = message
        self.place = place
        self.hint = hint
        at = f"{place}: " if place else ""
        super().__init__(f"{at}{message}" + (f"\n    {hint}" if hint else ""))
