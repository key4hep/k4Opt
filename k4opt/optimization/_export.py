"""Internal: the results of a study as JSON or CSV, for plotting and analysis elsewhere.

``k4opt study export`` writes one of them (both are in the documentation's Outputs). JSON is the
typed form, :meth:`~k4opt.optimization.StudyResults.to_json`, with every value as recorded and no
location, as a publication holds it (:mod:`k4opt.publication`), and with what is given of
``commands``, those to run its trials again by hand (:mod:`k4opt.optimization.commands`), and
``effects``, the averages of its parameters (:mod:`k4opt.optimization.effects`). CSV
is one row per trial, by number, with columns that only the problem decides, so that the exports
of a study line up however many trials it has; a missing value is an empty cell, never 0 or NaN,
a float is written with all its digits, and text with its control characters escaped. Either is
made whole in memory before anything is written.
"""

from __future__ import annotations

import csv
import io
import os
import unicodedata
import urllib.parse
from collections.abc import Mapping
from pathlib import Path
from typing import TextIO

from k4opt.jsonio import compact, publish
from k4opt.optimization._results import StudyResults
from k4opt.optimization._scope import limit_names
from k4opt.optimization._study import trial_directory
from k4opt.optimization.errors import OptimizationError
from k4opt.record import SUMMARY_NAME

FORMATS = ("csv", "json")
LARGEST = 50 * 2**20
"""The largest file k4Opt Studio opens (``LARGEST`` in ``studio/src/results/read.ts``): commands
and averages never make an export larger."""


def _stages(results: StudyResults) -> list[str]:
    """The stages with a time column, by label (``gamma/simulation``): those of the problem's
    samples, in its order, then any other a record times, by label."""
    declared = [
        f"{name}/{stage}"
        for name, sample in results.problem.samples.items()
        for stage in sample.stages
    ]
    timed = {stage for trial in results.trials for stage in trial.stage_seconds}
    return declared + sorted(timed - set(declared))


def _escaped(name: str) -> str:
    """A name from the problem as a column name holds it: ``%``, ``/``, ``:`` and control
    characters percent-escaped (``urllib.parse.unquote`` reverses it), so that neither a ``/``
    between evaluator, stage and metric nor a ``:`` suffix can be part of it, and a terminal that
    shows the header runs nothing."""
    return "".join(
        urllib.parse.quote(c, safe="") if c in "%/:" or unicodedata.category(c) == "Cc" else c
        for c in name
    )


def _label(sample: str | None, *parts: str) -> str:
    """``[sample/]evaluator/stage/metric``, each part escaped."""
    return "/".join(map(_escaped, parts if sample is None else (sample, *parts)))


def columns(results: StudyResults) -> list[str]:
    """The CSV header: the same for every export of a study with the same stages."""
    return _columns(results, _stages(results))


def _columns(results: StudyResults, stages: list[str]) -> list[str]:
    spec, criteria = results.problem, results.scope.criteria
    header = [
        "study",
        "trial",
        "status",
        "feasible",
        "pareto",
        "recovered",
        *(f"parameter:{_escaped(p.name)}" for p in spec.parameters),
        *(
            f"objective:{_label(o.sample, o.evaluator, o.stage, o.metric)}{part}"
            for o in criteria.objectives
            for part in ("", ":unit", ":uncertainty")
        ),
        *(
            f"limit:{_label(c.sample, c.evaluator, c.stage, c.metric)}:{bound}:{part}"
            for c in criteria.constraints  # in the order of limit_names
            for bound in ("min", "max")
            if getattr(c, bound) is not None
            for part in ("value", "margin", "normalized", "satisfied")
        ),
        "elapsed_seconds",
        *(f"stage:{_label(*stage.split('/', 1))}:elapsed_seconds" for stage in stages),
        "record",
        "record_sha256",
        "record_path",
        "message",
        "diagnostics",
    ]
    assert len(set(header)) == len(header)  # each column names one thing
    return header


def _cell(value: object) -> str:
    """A value as a CSV cell: empty for none, ``true``/``false``, a float with all its digits,
    text with its control characters escaped (``\\x1b``) but for tab and newline, which a quoted
    cell holds: a terminal that shows the file runs none of them. JSON keeps text as it is."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        return "".join(
            c.encode("unicode_escape").decode()
            if unicodedata.category(c) == "Cc" and c not in "\t\n"
            else c
            for c in value
        )
    return str(value)


def to_csv(results: StudyResults) -> str:
    spec, criteria, front = results.problem, results.scope.criteria, set(results.pareto)
    stages, names = _stages(results), limit_names(criteria)  # once, for the header, every row
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(_columns(results, stages))
    for trial in results.trials:
        assessment = trial.assessment
        measured = assessment.objectives if assessment is not None else None
        limits = {limit.name: limit for limit in assessment.limits} if assessment else {}
        row: list[object] = [
            results.id,
            trial.number,
            trial.status,
            trial.feasible,
            trial.number in front,
            trial.recovered,
        ]
        row += [trial.candidate.get(p.name) for p in spec.parameters]
        for index in range(len(criteria.objectives)):
            m = None if measured is None else measured[index]
            row += [None, None, None] if m is None else [m.value, m.unit, m.uncertainty]
        for name in names:
            limit = limits.get(name)
            row += (
                [None] * 4
                if limit is None
                else [limit.value, limit.margin, limit.normalized, limit.satisfied]
            )
        row.append(trial.elapsed_seconds)
        row += [trial.stage_seconds.get(stage) for stage in stages]
        path = None if trial.record is None else f"{trial_directory(trial.number)}/{SUMMARY_NAME}"
        row += [trial.record, trial.sha256, path, trial.message]
        row.append(None if trial.record is None else len(trial.diagnostics))
        writer.writerow([_cell(value) for value in row])
    return buffer.getvalue()


def room_beside(results: StudyResults, added: Mapping[str, object] | None = None) -> int:
    """How many bytes the JSON export of ``results`` has room for, beside what is ``added`` to it
    already; below 1, none."""
    held = 0 if added is None else len(compact(added).encode())
    return LARGEST - len(results.to_json().encode()) - held - 2**10


def _with(text: str, name: str, added: Mapping[str, object]) -> str:
    """The JSON form ``text`` of a study with ``added`` as ``name``, on one line: no one reads
    thousands of averages or commands one by one."""
    ending = "\n}\n"
    assert text.endswith(ending)
    return f'{text[: -len(ending)]},\n  "{name}": {compact(added)}{ending}'


def check_output(results: StudyResults, output: str | os.PathLike[str]) -> Path:
    """The path of the new file ``output``; :class:`OptimizationError` for one that exists, is in no
    directory there is, or is in the study directory, which reading leaves as it is."""
    path = Path(os.path.abspath(Path(output).expanduser()))
    study = results.directory
    if study is not None and Path(os.path.realpath(path)).is_relative_to(os.path.realpath(study)):
        raise OptimizationError(
            f"{path} is in the study directory {study}; reading a study adds nothing "
            "to it, so export somewhere else"
        )
    if os.path.lexists(path):
        raise OptimizationError(f"{path} already exists; choose a new --output")
    if not path.parent.is_dir():
        raise OptimizationError(f"there is no directory {path.parent}; make it first")
    return path


def export(
    results: StudyResults,
    form: str,
    out: TextIO,
    output: str | os.PathLike[str] | None,
    effects: Mapping[str, object] | None = None,
    commands: Mapping[str, object] | None = None,
) -> None:
    """Write the ``form`` (``csv`` or ``json``) export of ``results`` to ``out``, or to the new
    file ``output``: published whole (:func:`k4opt.jsonio.publish`), never over an existing file
    and never into the study directory. The JSON holds the ``effects`` and the
    ``commands`` given."""
    text = results.to_json() if form == "json" else to_csv(results)
    if form == "json":
        for name, added in (("commands", commands), ("effects", effects)):
            if added is not None:
                text = _with(text, name, added)
    if output is None:
        out.write(text)
        return
    path = check_output(results, output)
    try:
        publish(path, text)
    except FileExistsError:
        raise OptimizationError(f"{path} already exists; choose a new --output") from None
    except OSError as exc:
        raise OptimizationError(f"cannot write {path}: {exc}") from exc
