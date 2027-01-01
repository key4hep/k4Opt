"""Runs a study: every candidate of a scan, or the one of a study that varies nothing.

The directory of a study holds ``study.json`` (what was asked for, and what it runs with),
``results.jsonl`` and ``results.csv`` (:mod:`k4opt.run.results`), and ``candidates/``, what was made
for each of them. A study that was stopped goes on where it was: what is finished is not repeated.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from k4opt.evaluation.hosted import RESULT
from k4opt.execution import (
    Activity,
    EvaluationSession,
    Rejected,
    RunError,
    RunRequest,
    Workers,
    launched_with,
)
from k4opt.execution.batch import LAUNCH_NAME, SCHEDULERS_NAME
from k4opt.frozen import thaw
from k4opt.hashing import sha256_of
from k4opt.jsonio import replace, staged_for
from k4opt.plan import Candidate, Checked, Plan, candidate_of, candidates_of
from k4opt.plan.candidate import refused
from k4opt.plan.settings import written
from k4opt.problem.plan import ATTEMPTS
from k4opt.program import Observation
from k4opt.record.write import SUMMARY_NAME, unused_local
from k4opt.revision import origin_of
from k4opt.run.files import contents
from k4opt.run.keep import Keeper
from k4opt.run.keys import Key, Keys, changed, digest, number_of_events
from k4opt.run.lock import LOCK_NAME, Lock, now, terminate_as_interrupt
from k4opt.run.problem import NO_DETECTOR, Problem, Task, places, problem_of, written_at
from k4opt.run.results import Line, ResultsFile, read_results, write_table
from k4opt.study import Document
from k4opt.study.reading import Map, Raw
from k4opt.study.samples import DEFAULTS, MAX_POINTS, identity
from k4opt.study.values import UNITS, Quantity, Value
from k4opt.terminal import homed
from k4opt.usercode import source_of
from k4opt.workspace import as_given

STUDY = "study.json"
PROBLEM = "problem.json"
CANDIDATES = "candidates"
SCHEMA = "k4opt.study/1"
"""The first entry of ``study.json``, by which a copy of the workspace leaves the study out."""
STOPS_AFTER = 5
"""So many candidates that fail in a row stop a study: what fails them is not the candidates."""


@dataclass(frozen=True, slots=True)
class Row:
    """One candidate: its ``number``, from 1, the ``values`` of its parameters, and what they make
    of it (``None`` for one that cannot be built or measured, and ``why``)."""

    number: int
    values: Mapping[str, Raw]
    candidate: Candidate | None
    why: str = ""


@dataclass(slots=True)
class Told:
    """Who is told what happens: ``warn`` of what a person should know, ``ended`` of each candidate
    as it ends, ``activity`` of what runs, and ``status`` of what is waited for."""

    warn: Callable[[str], None] = field(default=lambda message: None)
    ended: Callable[[Line], None] = field(default=lambda line: None)
    activity: Callable[[Activity], None] | None = None
    status: Callable[[str], None] | None = None


def rows_of(checked: Checked, most: int = MAX_POINTS) -> list[Row]:
    """The candidates of the study, in the order in which they are measured."""
    plan, rows = checked.plan, []
    varied = [name for level in plan.parameters.levels for name in level]
    for number, chosen in enumerate(candidates_of(plan, most), 1):
        values, broken = plan.parameters.values(chosen)
        shown = {name: _shown(values.get(name, chosen.get(name))) for name in varied}
        shown |= {
            name: _computed(values[name])
            for name, parameter in plan.parameters.each.items()
            if parameter.formula is not None and parameter.moves and name in values
        }
        why, candidate = next(iter(broken.values()), ""), None
        if not why:
            candidate = candidate_of(plan, values)
            why = refused(plan, candidate, checked.catalog)
        rows.append(Row(number, shown, None if why else candidate, why))
    return rows


def _shown(value: Value | None) -> Raw:
    return None if value is None else written(value)


def _computed(value: Value | None) -> Raw:
    """The value of a formula, with as many digits as a person may want to see."""
    if isinstance(value, Quantity):
        base, exponent = UNITS[value.written]
        number = Decimal(f"{value.to(value.written):.12g}")
        value = Quantity(number.scaleb(exponent), base, value.written)
    return _shown(value)


def is_study(directory: Path) -> bool:
    """Whether a study was started in ``directory``."""
    return (directory / STUDY).is_file()


def recorded(directory: Path) -> dict[str, Any]:
    """What ``study.json`` says of the study in ``directory``."""
    path = directory / STUDY
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
        if found["schema"] != SCHEMA:
            raise ValueError(f"it is a {found['schema']}, and this k4opt reads {SCHEMA}")
        if lost := {"id", "document", "files", "code", "contents", "definition"} - found.keys():
            raise ValueError(f"it is damaged, without {', '.join(sorted(lost))}")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RunError(f"{path} cannot be read: {exc}") from None
    assert isinstance(found, dict)
    return found


def run(
    checked: Checked,
    output: Path,
    *,
    workers: Workers = "inline",
    most: int = MAX_POINTS,
    delete_events: bool = False,
    repeat_failed: bool = False,
    observe: Observation = "files",
    command: Sequence[str] = (),
    told: Told | None = None,
) -> list[Line]:
    """Measure every candidate of ``checked`` into the directory ``output``, and return what is
    known of each. A study that is there already goes on: only what is missing is measured, and with
    ``repeat_failed`` also what failed. ``delete_events`` deletes events that were made here as soon
    as everything that reads them has finished."""
    told = told or Told()
    rows = rows_of(checked, most)
    built = [row.candidate for row in rows if row.candidate is not None]
    if not built:
        raise RunError(f"no candidate can be measured; the first: {rows[0].why}")
    problem = problem_of(checked, built)
    if not is_study(output):
        refuse_used(output)
        try:
            output.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise RunError(f"cannot make {output}: {exc.strerror or exc}") from None
    with contextlib.ExitStack() as held:
        held.enter_context(terminate_as_interrupt())
        lock = held.enter_context(Lock(output))
        going_on = is_study(output)  # now that no other process can start it
        if going_on:
            study = recorded(output)
            _same_study(study, checked, problem, rows)
        else:
            refuse_used(output, held=True)
            study = _new(checked, problem, rows, command)
        definition = dict(problem.definition)
        if checked.detector is None:
            nothing = output / NO_DETECTOR  # beside no output, which is never inside a detector
            nothing.parent.mkdir(exist_ok=True)
            nothing.write_text("<lccdd/>\n", encoding="utf-8")
            definition["geometry"] = {"file": str(nothing), "root": str(nothing.parent)}
        replace(output / PROBLEM, json.dumps(definition, indent=1) + "\n")
        if told.status is not None:
            told.status("opening the study: its detector, its files, the software it runs on")
        session = held.enter_context(
            EvaluationSession.open(
                output / PROBLEM,
                root=checked.plan.document.root,
                event_files=problem.files,
                workers=workers,
                observe=observe,
            )
        )
        session.check_limits()
        for message in filter(None, (*session.warnings, session.notice())):
            told.warn(message)
        running = _Running(
            output, study, checked, problem, rows, session, told, delete_events=delete_events
        )
        lines = read_results(output) if going_on else {}
        running.check(lines)
        root = checked.plan.document.root
        held.enter_context(
            session.owned(lock, study["id"], read=[root], write=output, status=told.status)
        )
        if not going_on:
            _keep_launch(output)
            replace(output / STUDY, json.dumps(study, indent=2, ensure_ascii=False) + "\n")
        return running.finish(lines, repeat_failed)


def _keep_launch(output: Path) -> None:
    """Keep what the study was started with, which it is resumed with."""
    launch = launched_with()
    if launch is not None:
        replace(output / LAUNCH_NAME, json.dumps(dict(launch), indent=2) + "\n")
    else:
        (output / LAUNCH_NAME).unlink(missing_ok=True)


def refuse_used(output: Path, *, held: bool = False) -> None:
    """Raise if there is something in ``output``, but for what a start that was stopped left. While
    another process holds its lock (not ``held`` here), it is that lock that refuses."""
    if not output.exists() and not output.is_symlink():
        return
    if not held and (output / LOCK_NAME).exists():
        return
    left = {LOCK_NAME, LAUNCH_NAME, SCHEDULERS_NAME, PROBLEM, Path(NO_DETECTOR).parent.name}
    if not output.is_dir() or {staged_for(p.name) or p.name for p in output.iterdir()} - left:
        raise RunError(f"{output} is there already, and holds no study; choose another --output")


# --- the record of a study ------------------------------------------------------------------------


def _new(
    checked: Checked, problem: Problem, rows: Sequence[Row], command: Sequence[str]
) -> dict[str, Any]:
    plan = checked.plan
    started = now()
    name = plan.document.name
    return {
        "schema": SCHEMA,
        "id": digest([name, started, os.getpid(), os.urandom(8).hex()])[:32],
        "study": name,
        "started": started,
        "command": list(command),
        "document": _plain(plan.document.data),
        "sources": {
            each: (plan.document.root / each).read_text(encoding="utf-8")
            for each in plan.document.files
        },
        "origin": _origin(plan),
        "files": {
            sample: [
                {"path": str(each.path), "events": each.events, "stat": each.stat} for each in files
            ]
            for sample, files in checked.files.items()
        },
        "code": _code(plan),
        "contents": contents(plan.document),
        "candidates": len(rows),
        "definition": digest(_plain([problem.definition, [dict(row.values) for row in rows]])),
    }


def _origin(plan: Plan) -> dict[str, Any] | None:
    """The commit that the files of the study are of, ``None`` if they are of none."""
    root = str(plan.document.root)
    files = [*plan.document.files]
    for measured in plan.measurements.values():
        source = str(source_of(measured.cls).get("path"))
        files += [  # named in the copy the study runs from, or where the person has it
            os.path.relpath(source, base)
            for base in {root, as_given(root)}
            if source.startswith(f"{base}/")
        ]
    origin = origin_of(plan.document.root, {each: each for each in dict.fromkeys(files)})
    return None if origin is None else origin.to_dict()


def _plain(data: object) -> Any:
    return json.loads(json.dumps(data))


def _same_study(
    study: Mapping[str, Any], checked: Checked, problem: Problem, rows: Sequence[Row]
) -> None:
    """Raise if what is asked for now is not what ``study`` was started with."""
    refuse_changed(study, checked.plan.document)
    if study["definition"] != _new(checked, problem, rows, ())["definition"]:
        raise _changed(["what its files or its detector make of it"])


def refuse_changed(study: Mapping[str, Any], document: Document) -> None:
    """Raise if ``document`` is not what ``study`` was started with: its text, the files that it
    names, or those that its classes import. The classes are read and not run: the software they
    need may not be here."""
    if study["study"] != document.name:
        raise RunError(
            f"these results are of {study['study']}, not of {document.name}: "
            f"give {document.name} another --output"
        )
    changes = list(_differences(study["document"], _plain(document.data), ()))
    for code in study["code"].values():
        where = code["class"].rpartition(":")[0]
        if where.endswith(".py"):  # else it is installed: software, which the study keeps
            file = document.root / where
            files = {file: code["sha256"]}
            files |= {file.parent / name: helper for name, helper in code["helpers"].items()}
            changes += [
                f"{os.path.relpath(path, document.root)} was edited"
                for path, digested in files.items()
                if not path.is_file() or sha256_of(path) != digested
            ]
    then, there = study["contents"], contents(document)
    changes += [
        f"{name} was edited" if name in there else f"{name} is no longer there"
        for name in then
        if then[name] != there.get(name)
    ]
    if not changes and _varied(study["document"]) != _varied(document.data):
        changes = ["the order of what it scans"]  # which that of its candidates follows
    if changes:
        raise _changed(list(dict.fromkeys(changes)))


def _varied(document: Mapping[str, Any]) -> list[str]:
    return list(document.get("scan") or ())


def _changed(changes: Sequence[str]) -> RunError:
    more = f", and {len(changes) - 3} more" if len(changes) > 3 else ""
    return RunError(
        f"the study changed since it was started: {'; '.join(changes[:3])}{more}. A study is "
        "one set of results: start the changed one with another --output"
    )


def _code(plan: Plan) -> dict[str, Any]:
    """The class of each measurement, with the content of its file and of those that it imports."""
    given = plan.document.data["measurements"]
    assert isinstance(given, Map)
    found = {}
    for name, measured in plan.measurements.items():
        source, how = source_of(measured.cls), given[name]
        assert isinstance(how, Map)
        files = {key: source.get(key) for key in ("sha256", "helpers")}
        found[name] = {"class": str(how["use"]), **files}
    return found


_FOR_PEOPLE = ("title", "description", "topics", "authors")


def _differences(then: object, current: object, keys: tuple[str, ...]) -> Iterator[str]:
    if isinstance(then, dict) and isinstance(current, dict):
        for key in dict.fromkeys((*then, *current)):
            told = not keys or (keys[0] == "parameters" and len(keys) == 2)
            if not (told and key in _FOR_PEOPLE):
                yield from _differences(then.get(key), current.get(key), (*keys, key))
    elif then != current:
        yield f"{'.'.join(keys)} was {_short(then)}, and is {_short(current)}"


def _short(data: object) -> str:
    text = "not given" if data is None else data if isinstance(data, str) else json.dumps(data)
    return text if len(text) <= 60 else f"{text[:57]}..."


# --- running --------------------------------------------------------------------------------------


_STAGE = re.compile(r"(?<![\w/])(\w+)/(generation|simulation|reconstruction)(?![\w/])")


class _Running:
    """A study while it runs."""

    def __init__(
        self,
        output: Path,
        study: Mapping[str, Any],
        checked: Checked,
        problem: Problem,
        rows: Sequence[Row],
        session: EvaluationSession,
        told: Told,
        *,
        delete_events: bool,
    ) -> None:
        self.output, self.study, self.checked, self.problem = output, study, checked, problem
        self.rows, self.session, self.told = rows, session, told
        self.statistics = problem.statistics()
        self._unused = set[str]()
        self.keys = Keys(problem, session.identity())
        chosen = iter(problem.candidates)
        self.chosen = {row.number: next(chosen) for row in rows if row.candidate is not None}
        self.events = _Events(output, checked, problem) if delete_events else None
        self.made = places({name: (at.sample, at) for at, name in problem.samples.items()})
        self.ran = places({task.binding: (task.name, task.run.at) for task in problem.tasks})

    def check(self, lines: Mapping[int, Line]) -> None:
        """Raise if what is finished was not measured with what is there now."""
        for row in self.rows:
            line = lines.get(row.number)
            if line is None or row.candidate is None:
                continue
            now_ = self.keys.of(row.candidate)
            for binding, run_ in line["measured"].items():
                if parts := list(changed(run_["key"], now_[binding])):
                    told = " and ".join(_PARTS[part] for part in parts)
                    raise RunError(
                        f"{told} changed since {run_['measurement']} was measured for candidate "
                        f"{row.number}: start again with another --output, or undo the change"
                    )

    def finish(self, lines: dict[int, Line], repeat_failed: bool) -> list[Line]:
        """Measure what ``lines`` lack."""
        keeper = Keeper(self.output, self.told.warn)
        keeper.open(self.session.identity())
        missing = [row for row in self.rows if row.number not in lines]
        if repeat_failed:
            failed = {number for number, line in lines.items() if line["outcome"] == "failed"}
            missing = [row for row in self.rows if row.number in failed or row in missing]
        self._go_on(lines)
        if self.events is not None:
            self.events.wanted(row for row in missing if row.candidate is not None)
            for line in lines.values():
                self.events.made(self.rows[line["candidate"] - 1], line, waited=False)
        results = ResultsFile(self.output)
        try:
            for row in missing:
                if row.candidate is None:
                    self._ended(results, lines, _line(row, "invalid", row.why))
            requests = [self._request(row) for row in missing if row.candidate is not None]
            failures = 0
            with self.session.evaluate_each(requests, activity=self.told.activity) as evaluations:
                for request, outcome in evaluations:
                    run_ = request.run
                    assert run_ is not None
                    row = self.rows[int(str(run_["candidate"])) - 1]
                    if isinstance(outcome, Exception):
                        raise outcome
                    if isinstance(outcome, Rejected):
                        wrong = outcome.by.endswith("/reconstruction")  # its job, not the detector
                        by = self.ran.get(outcome.by) or self._told(outcome.by)
                        why = f"{by}: {self._told(outcome.message)}"
                        line = _line(row, "failed" if wrong else "invalid", why)
                    else:
                        line = self._measured(row, outcome.run_dir)
                        self._say_unused(outcome.run_dir)
                        keeper.trial(outcome.run_dir)
                    self._ended(results, lines, line)
                    if self.events is not None:
                        self.events.made(row, line)
                    failures = failures + 1 if line["outcome"] == "failed" else 0
                    if failures == STOPS_AFTER:
                        raise RunError(
                            f"{failures} candidates in a row failed, so the study stops; the last: "
                            f"{line['why']}\nWhat failed is measured again with --repeat-failed"
                        )
            if self.events is not None:
                self.events.all_measured()
        except RunError as exc:  # what it names is the session's
            exc.args = tuple(self._told(x) if isinstance(x, str) else x for x in exc.args)
            raise
        finally:
            results.close()
            lines = dict(sorted(lines.items()))
            write_table(self.output, lines.values())
        return list(lines.values())

    def _say_unused(self, directory: Path) -> None:
        """Warn, once, of a local build that no simulation or reconstruction read: the study
        measures the one of the software in its place."""
        summary = json.loads((directory / SUMMARY_NAME).read_text(encoding="utf-8"))
        for path in unused_local(summary):
            if path not in self._unused:
                self._unused.add(path)
                self.told.warn(f"nothing that ran used your local build {homed(path)}")

    def _ended(self, results: ResultsFile, lines: dict[int, Line], line: Line) -> None:
        results.add(line)
        lines[line["candidate"]] = line
        self.told.ended(line)

    def _go_on(self, lines: Mapping[int, Line]) -> None:
        """Let what was made before serve again."""
        directory = self.output / CANDIDATES
        if not directory.is_dir():
            return
        there = [each for each in sorted(directory.iterdir()) if each.is_dir()]
        whole = [each for each in there if (each / SUMMARY_NAME).is_file()]
        self.session.reuse(whole, resumed=True)
        stopped = {each: self._made_for(each) for each in there if each not in whole}
        self.session.recover(stopped)
        if (unknown := self.session.unknown_inputs()) is not None and lines:
            self.told.warn(unknown)

    def _made_for(self, directory: Path) -> dict[str, Any]:
        return {"study": self.study["id"], "candidate": int(directory.name.partition("-")[0])}

    def _request(self, row: Row) -> RunRequest:
        first = self.output / CANDIDATES / f"{row.number:06}"
        directory, again = first, 1
        while (directory / SUMMARY_NAME).exists():  # it was measured, and is measured again
            again += 1
            directory = first.with_name(f"{first.name}-{again}")
        return RunRequest(
            self.chosen[row.number],
            directory,
            self.statistics,
            run=self._made_for(directory),
            again=directory.exists(),
        )

    def _measured(self, row: Row, directory: Path) -> Line:
        """What the record in ``directory`` says of the candidate ``row``."""
        summary = json.loads((directory / SUMMARY_NAME).read_text(encoding="utf-8"))
        assert row.candidate is not None
        keys = self.keys.of(row.candidate)
        measured = {
            task.binding: self._run(task, summary["evaluations"][task.binding], directory, keys)
            for task in self.problem.tasks
        }
        ended = {run_["outcome"] for run_ in measured.values()}
        # a detector that is wrong is no failure, whatever else went wrong with it
        outcome = "invalid" if "invalid" in ended else summary["status"]
        reasons = [
            f"{self.ran[binding]}: {run_['why']}"
            for binding, run_ in measured.items()
            if run_["outcome"] == outcome
        ]
        if outcome == "valid":
            reasons = [
                f"{self.ran[binding]}: {each['why']}"
                for binding, run_ in measured.items()
                for each in _missing(run_)
            ]
            outcome = "inconclusive" if reasons else "complete"
        if outcome == "failed":
            reasons = [*self._broken(summary), *reasons]
        more = f" (and {len(reasons) - 1} more)" if len(reasons) > 1 else ""
        why = f"{reasons[0]}{more}" if reasons else ""
        if not why and outcome != "complete":
            why = self._told(summary["message"] or "")
        line = _line(row, outcome, why)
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

    def _broken(self, summary: Mapping[str, Any]) -> Iterator[str]:
        """What k4opt could not make for a candidate, and why."""
        if (made := summary.get("geometry")) and made["status"] == "failed":
            yield f"the detector cannot be made: {self._told(made['message'])}"
        for sample, given in summary["samples"].items():
            for stage, part in given["stages"].items():
                if part["status"] == "failed":
                    message = self._told(part["message"])
                    yield f"the {stage} of {self.made[sample]} failed: {message}"

    def _told(self, message: str) -> str:
        """``message`` of a session in the words of the study."""

        def named(found: re.Match[str]) -> str:
            place = self.made.get(found[1])
            return found[0] if place is None else f"the {found[2]} of {place}"

        message = message.replace(f"{self.output}/", "")
        return as_given(_STAGE.sub(named, message))

    def _run(
        self, task: Task, said: Mapping[str, Any], directory: Path, keys: Mapping[str, Key]
    ) -> dict[str, Any]:
        plan = self.checked.plan
        run_: dict[str, Any] = {
            "measurement": task.name,
            "key": keys[task.binding],
            "outcome": said["status"],
            "why": self._told(said["message"] or ""),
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


_PARTS: Mapping[str, str] = {
    "detector": "the detector",
    "processing": "the simulation or reconstruction",
    "events": "the events",
    "measurement": "the class or its settings",
    "results": "a result that is read",
    "software": "the software",
}


def _at(point: Any) -> dict[str, Any]:
    """The coordinates of ``point`` that say something."""
    there = dict(point.coordinates)
    return {
        axis: thaw(value)
        for axis, value in written_at(point).items()
        if axis in there and there[axis] != DEFAULTS.get(axis)
    }


def _missing(run_: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    for metric in run_["metrics"].values():
        yield from (each for each in metric["values"] if each.get("value") is None)


def _line(row: Row, outcome: str, why: str) -> Line:
    return {
        "candidate": row.number,
        "values": dict(row.values),
        "outcome": outcome,
        "why": why,
        "measured": {},
        "ended": now(),
    }


def _events_of(stage: Mapping[str, Any]) -> str | None:
    """The file with the events of ``stage``, its own or that of the candidate that made them,
    relative to the directory of the candidate."""
    if (shared := stage.get("reused")) is not None:
        return os.path.join(str(shared["run_dir"]), str(shared["path"]))
    own = (stage.get("outputs") or {}).get("events")
    return str(own["path"]) if own else None


class _Events:
    """The files of events that a study made, deleted once nothing needs them any more."""

    def __init__(self, output: Path, checked: Checked, problem: Problem) -> None:
        self.output, self.checked, self.problem = output, checked, problem
        self._waiting: Counter[str] = Counter()
        self._files: dict[str, set[str]] = {}

    def wanted(self, rows: Iterator[Row]) -> None:
        """The candidates ``rows`` are still to be measured."""
        for row in rows:
            self._waiting.update(self._of(row).values())

    def made(self, row: Row, line: Line, waited: bool = True) -> None:
        """``row`` has ended, as ``line`` says; ``waited``: it was one of those wanted."""
        if row.candidate is None:
            return
        for name, what in self._of(row).items():
            if name in line.get("events", {}):
                self._files.setdefault(what, set()).add(line["events"][name])
            self._waiting[what] -= waited
            if self._waiting[what] <= 0:
                for path in self._files.pop(what, ()):
                    (self.output / path).unlink(missing_ok=True)

    def all_measured(self) -> None:
        """Delete what is left, such as the events of a simulation that was stopped."""
        for stage in ("simulation", "reconstruction"):
            there = f"*/samples/*/{stage}/{ATTEMPTS}/*/events.edm4hep.root"
            for path in (self.output / CANDIDATES).glob(there):
                path.unlink(missing_ok=True)

    def _of(self, row: Row) -> dict[str, str]:
        """What the events of each stage of ``row`` are: the same text for the same events."""
        candidate, found = row.candidate, {}
        assert candidate is not None
        plan = self.checked.plan
        for point, name in self.problem.samples.items():
            sample = plan.samples[point.sample]
            which = [identity(sample, point), number_of_events(self.checked, sample)]
            made: list[object] = [candidate.geometry, candidate.simulation[point.sample], which]
            for stage in plan.jobs[point]:
                if stage == "reconstruction":
                    made = [*made, candidate.reconstruction[point.sample]]
                found[f"{name}/{stage}"] = digest([stage, *map(_dicts, made)])
        return found


def _dicts(data: object) -> object:
    return dict(data) if isinstance(data, Mapping) else data


__all__: Sequence[str] = ("Row", "Told", "is_study", "recorded", "rows_of", "run")
