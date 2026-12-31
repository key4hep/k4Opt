"""The study file of version 1: its text, the values written in it, and where each was written."""

from k4opt.study.document import Document, Replaced, file_name, load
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
    "file_name",
    "json_schema",
    "limit",
    "load",
    "parse",
    "read",
    "require_unit",
    "value_of",
]
