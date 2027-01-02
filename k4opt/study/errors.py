"""What is wrong in a study file, and where."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from k4opt.errors import ConfigError

Code = Literal[
    "file-unreadable",  # no such file, no permission, not UTF-8
    "yaml-invalid",  # not YAML
    "yaml-unsupported",  # YAML, but of a kind a study file does not use: tags
    "key-duplicate",
    "key-invalid",  # not a text
    "number-invalid",  # starts like a number and is none, or is beyond what can be computed with
    "unit-unknown",
    "unit-missing",
    "unit-wrong",
    "interval-invalid",
    "value-invalid",  # of a kind that does not belong here
    "name-invalid",
    "key-unknown",
    "key-missing",
    "keys-exclusive",  # keys of which only one may be given
    "version-unknown",
    "include-invalid",  # a file that cannot be included, or that includes itself
    "include-conflict",  # two included files that say different things
    "removal-empty",  # null, and nothing to remove
    "problem-fixed",  # a study changes the problem it names
    "sample-invalid",  # a sample that says too little, too much, or what no gun can do
    "points-many",
    "option-refused",  # an option of ddsim or k4run that k4Opt sets, or cannot allow
    "events-shared",  # two samples that ask for the same events, and do not say so
    "events-few",  # fewer events than the class needs
    "input-invalid",  # something else than the class takes
    "reference-unknown",  # a sample, a metric or a point that does not exist
    "points-ambiguous",  # several points where one is needed
    "points-mixed",  # points that cannot be combined
    "points-unmatched",  # an input without the points that go with the leading one
    "parameter-invalid",  # a parameter that says too little, too much, or changes nothing
    "place-invalid",  # what no parameter can change
    "place-shared",  # a place that is given twice
    "formula-invalid",
    "value-outside",  # beyond the limits of the parameter
    "class-invalid",  # a class that cannot be loaded, or is no measurement
    "check-failed",  # what the check of a class refuses
    "file-missing",  # a file, or a variable of its path, that is not there
    "file-changed",  # a file of events that changed since the study was started
    "detector-invalid",  # a detector that cannot be read
    "collection-missing",  # what the events do not hold, or hold as another type
]
"""The kinds of mistake, by names that stay the same when a message is worded better."""


@dataclass(frozen=True, slots=True)
class Place:
    """Where something was written: the file as it is referenced, line and column from 1, where
    ``<<`` took it over into another mapping, if it did, and the alias that used it elsewhere
    (``*name`` and its place), if one did."""

    file: str
    line: int
    column: int
    merged: Place | None = field(default=None, compare=False)
    used: tuple[str, Place] | None = field(default=None, compare=False)

    def __str__(self) -> str:
        return f"{self.file}:{self.line}:{self.column}"


class StudyError(ConfigError):
    """A study file, or one it is made of, cannot be used: which kind of mistake it is
    (``code``), what is wrong (``message``), where (``place``; ``None`` for a file that cannot be
    read at all) and, if it is known, what to write instead (``hint``)."""

    def __init__(
        self, code: Code, message: str, place: Place | None = None, hint: str | None = None
    ) -> None:
        if place is not None:
            for said in _shared(place):
                hint = f"{hint}; {said}" if hint else said
        self.code: Code = code
        self.message = message
        self.place = place
        self.hint = hint
        at = f"{place}: " if place else ""
        super().__init__(f"{at}{message}" + (f"\n    {hint}" if hint else ""))

    def without_place(self) -> str:
        """The message on one line, for a value that Python code gave."""
        return self.message + (f"; {self.hint}" if self.hint else "")


def _shared(place: Place) -> list[str]:
    """Where what is written at ``place`` was used elsewhere: by ``<<``, by an alias."""
    said = [] if place.merged is None else [f"merged by << at {place.merged}"]
    if place.used is not None:
        alias, at = place.used
        said.append(f"used by {alias} at {at}")
    return said


def short(text: str) -> str:
    """``text`` as far as a message shows it."""
    return text if len(text) <= 60 else f"{text[:40]}... ({len(text):,} characters)"


def shown(text: str) -> str:
    """``text`` in quotes, with what cannot be seen in it (a tab, a no-break space) written out."""
    text = short(text)
    seen = "".join(
        c if c == " " or c.isprintable() else c.encode("unicode_escape").decode() for c in text
    )
    return f"'{seen}'"
