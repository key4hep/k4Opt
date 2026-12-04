"""Internal: the readers of the values of a problem document, each failing with where it is
(:class:`k4opt.fields.Fields`, raising :class:`~k4opt.problem.errors.ProblemConfigError`)."""

from __future__ import annotations

from k4opt.fields import Fields, is_number, join, show
from k4opt.problem.errors import ProblemConfigError

_FIELDS = Fields(ProblemConfigError)

_fail = _FIELDS.fail
_mapping = _FIELDS.mapping
_sequence = _FIELDS.sequence
_text = _FIELDS.text
_optional_text = _FIELDS.optional_text
_title = _FIELDS.title
_number = _FIELDS.number
_seconds = _FIELDS.seconds
_integer = _FIELDS.integer
_choice = _FIELDS.choice
_join = join
_show = show
_is_number = is_number
