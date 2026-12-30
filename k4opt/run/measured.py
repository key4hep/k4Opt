"""What the record of a candidate says of it: how it ended, and what was measured."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

from k4opt.evaluation.hosted import RESULT
from k4opt.execution import Rejected
from k4opt.frozen import thaw
from k4opt.plan import Checked
from k4opt.plan.search import SEARCH, Use
from k4opt.plan.search import named as named_point
from k4opt.record.write import SUMMARY_NAME
from k4opt.run.candidates import Row, line_of
from k4opt.run.keys import Key, Keys
from k4opt.run.problem import Problem, Task, places, written_at
from k4opt.run.results import Line
from k4opt.run.search import Search
from k4opt.study.samples import DEFAULTS, Point
from k4opt.workspace import as_given

_STAGE = re.compile(r"(?<![\w/])(\w+)/(generation|simulation|reconstruction)(?![\w/])")


class Reader:
    """Reads the records of the candidates of ``problem``, a study in ``output``, whose results have
    these ``keys``."""

    def __init__(self, output: Path, checked: Checked, problem: Problem, keys: Keys) -> None:
        self.output, self.checked, self.problem, self.keys = output, checked, problem, keys
        self._made = places({name: (at.sample, at) for at, name in problem.samples.items()})
        self._ran = places({task.binding: (task.name, task.run.at) for task in problem.tasks})

    def rejected(self, row: Row, outcome: Rejected) -> Line:
        """The line of ``row``, which was not evaluated."""
        wrong = outcome.by.endswith("/reconstruction")  # its job, not the detector
        by = self._ran.get(outcome.by) or self.told(outcome.by)
        return line_of(row, "failed" if wrong else "invalid", f"{by}: {self.told(outcome.message)}")

    def line(self, row: Row, directory: Path, search: Search | None, use: Use = SEARCH) -> Line:
        """The line of ``row``, a candidate of ``search`` or of a scan, which was evaluated in
        ``directory`` on the events of ``use``."""
        summary = json.loads((directory / SUMMARY_NAME).read_text(encoding="utf-8"))
        assert row.candidate is not None
        keys = self.keys.of(row.candidate, use)
        measured = {
            task.binding: self._run(task, evaluated, directory, keys)
            for task in self.problem.tasks
            if (evaluated := summary["evaluations"].get(task.binding)) is not None
        }
        outcome, reasons = self._outcome(measured, search)
        extra: dict[str, Any] = {}
        if search is not None and outcome == "complete":
            values = self.values(measured, search)
            objectives, distances, reasons = search.decided(values)
            outcome = "infeasible" if reasons else "complete"
            violations = [*distances, *search.beyond(row.chosen)]
            extra = {"objectives": objectives, "violations": violations}
            extra["limits"] = _limits(search, values)
        if outcome == "failed":
            reasons = [*self._broken(summary), *reasons]
        more = f" (and {len(reasons) - 1} more)" if len(reasons) > 1 else ""
        why = f"{reasons[0]}{more}" if reasons else ""
        if not why and outcome != "complete":
            why = self.told(summary["message"] or "")
        line = line_of(row, outcome, why) | extra
        line["measured"] = measured
        line["directory"] = directory.relative_to(self.output).as_posix()
        line["seconds"] = round(summary["elapsed_seconds"], 1)
        line["events"] = {
            f"{sample}/{stage}": os.path.relpath(directory / path, self.output)
            for sample, given in summary["samples"].items()
            for stage, part in given["stages"].items()
            if (path := _events_of(part)) is not None
        }
        return line

    def told(self, message: str) -> str:
        """``message`` of a session in the words of the study."""

        def named(found: re.Match[str]) -> str:
            place = self._made.get(found[1])
            return found[0] if place is None else f"the {found[2]} of {place}"

        message = message.replace(f"{self.output}/", "")
        return as_given(_STAGE.sub(named, message))

    def _outcome(
        self, measured: Mapping[str, Mapping[str, Any]], search: Search | None
    ) -> tuple[str, list[str]]:
        """How a candidate ended of which this was ``measured``, and why. In a ``search`` only what
        decides has to succeed; what is invalid is so wherever it is said."""

        def of(ends: Callable[[str], bool], bindings: Collection[str]) -> list[str]:
            return [
                f"{self._ran[binding]}: {run_['why']}"
                for binding, run_ in measured.items()
                if binding in bindings and ends(run_["outcome"])
            ]

        # a detector that is wrong is no failure, whatever else went wrong with it
        if reasons := of(lambda outcome: outcome == "invalid", measured):
            return "invalid", reasons
        deciding = {
            task.binding
            for task in self.problem.tasks
            if search is None or task.decides(search.told)
        }
        if any(measured[binding]["outcome"] != "valid" for binding in deciding):
            return "failed", of(lambda outcome: outcome == "failed", deciding)
        wanted = self._wanted(search)
        missing = [
            f"{self._ran[binding]}: {each['why']}"
            for binding, run_ in measured.items()
            if binding in wanted
            for each in _missing(run_, wanted[binding])
        ]
        return ("inconclusive" if missing else "complete"), missing

    def _wanted(self, search: Search | None) -> dict[str, set[tuple[str, int]] | None]:
        """The values that a candidate of ``search`` must have, by the run that measures them, each
        by its metric and number: ``None`` for all of a run."""
        if search is None:
            return dict.fromkeys(task.binding for task in self.problem.tasks)
        wanted: dict[str, set[tuple[str, int]]] = {}
        for point in search.points:
            binding, metric, entry = self.problem.values[point]
            wanted.setdefault(binding, set()).add((metric, entry))
        judges = [task.binding for task in self.problem.tasks if task.name in search.told.judging]
        return {**wanted, **dict.fromkeys(judges)}

    def values(
        self, measured: Mapping[str, Mapping[str, Any]], search: Search
    ) -> dict[Point, Mapping[str, Any]]:
        """What was measured at each point that decides."""
        found = {}
        for point in search.points:
            binding, metric, entry = self.problem.values[point]
            found[point] = measured[binding]["metrics"][metric]["values"][entry]
        return found

    def _broken(self, summary: Mapping[str, Any]) -> Iterator[str]:
        """What k4opt could not make for a candidate, and why."""
        if (made := summary.get("geometry")) and made["status"] == "failed":
            yield f"the detector cannot be made: {self.told(made['message'])}"
        for sample, given in summary["samples"].items():
            for stage, part in given["stages"].items():
                if part["status"] == "failed":
                    message = self.told(part["message"])
                    yield f"the {stage} of {self._made[sample]} failed: {message}"

    def _run(
        self, task: Task, said: Mapping[str, Any], directory: Path, keys: Mapping[str, Key]
    ) -> dict[str, Any]:
        plan = self.checked.plan
        run_: dict[str, Any] = {
            "measurement": task.name,
            "key": keys[task.binding],
            "outcome": said["status"],
            "why": self.told(said["message"] or ""),
            "metrics": {},
        }
        if RESULT not in (said.get("artifacts") or {}):
            return run_
        path = directory / said["artifacts"][RESULT]["path"]
        result = json.loads(path.read_text(encoding="utf-8"))
        for metric, points in task.points.items():
            values = result["metrics"][metric]
            if isinstance(values, str):  # why nothing was measured
                values = [{"value": None, "why": values}] * len(points)
            run_["metrics"][metric] = {
                "unit": plan.outputs[f"{task.name}.{metric}"].unit,
                "values": [
                    {"at": _at(point), **{k: v for k, v in value.items() if v is not None}}
                    for point, value in zip(points, values, strict=True)
                ],
            }
        run_["files"] = {
            name: (path.parent / file).relative_to(self.output).as_posix()
            for name, file in result["files"].items()
            if file is not None
        }
        return run_


def _at(point: Any) -> dict[str, Any]:
    """The coordinates of ``point`` that say something."""
    there = dict(point.coordinates)
    return {
        axis: thaw(value)
        for axis, value in written_at(point).items()
        if axis in there and there[axis] != DEFAULTS.get(axis)
    }


def _limits(search: Search, values: Mapping[Point, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """For each constraint of ``search``: the value, its uncertainty and the limit, and how far
    the value is beyond it in units of its uncertainty (``sigmas``; below 0 within it)."""
    found = []
    for limit in search.told.limits:
        value = values[limit.point]
        uncertainty = value.get("uncertainty")
        beyond = limit.distance(value["value"])
        found.append(
            {
                "name": named_point(limit.point),
                "unit": limit.unit,
                **{k: v for k, v in value.items() if k in ("value", "uncertainty")},
                "goal": limit.goal,
                "min": None if limit.min is None else float(limit.min),
                "max": None if limit.max is None else float(limit.max),
                "sigmas": round(beyond / uncertainty, 2) if uncertainty else None,
            }
        )
    return found


def _missing(
    run_: Mapping[str, Any], wanted: Collection[tuple[str, int]] | None
) -> Iterator[Mapping[str, Any]]:
    """The entries of ``run_`` that have no value, of those ``wanted`` (``None``: of all), each by
    its metric and number."""
    for name, metric in run_["metrics"].items():
        for i, each in enumerate(metric["values"]):
            if each.get("value") is None and (wanted is None or (name, i) in wanted):
                yield each


def _events_of(stage: Mapping[str, Any]) -> str | None:
    """The file with the events of ``stage``, its own or that of the candidate that made them,
    relative to the directory of the candidate."""
    if (shared := stage.get("reused")) is not None:
        return os.path.join(str(shared["run_dir"]), str(shared["path"]))
    own = (stage.get("outputs") or {}).get("events")
    return str(own["path"]) if own else None


__all__: Sequence[str] = ("Reader",)
