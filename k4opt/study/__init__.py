"""The study file of version 1: its text, the values written in it, and where each was written.

No command reads this format yet; ``k4opt optimize`` and ``k4opt run`` read those of
:mod:`k4opt.problem` and :mod:`k4opt.optimization`.
"""

from k4opt.study.document import Document, Replaced, load
from k4opt.study.errors import Code, Place, StudyError
from k4opt.study.reading import List, Map, Raw, parse, read
from k4opt.study.schema import json_schema
from k4opt.study.values import Interval, Quantity, Value, limit, require_unit, value_of

__all__ = [
    "Code",
    "Document",
    "Interval",
    "List",
    "Map",
    "Place",
    "Quantity",
    "Raw",
    "Replaced",
    "StudyError",
    "Value",
    "json_schema",
    "limit",
    "load",
    "parse",
    "read",
    "require_unit",
    "value_of",
]
