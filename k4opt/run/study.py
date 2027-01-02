"""Runs a study: every candidate of a scan, those of a search, or the one of a study that varies
nothing.

The directory of a study holds ``study.json`` (what was asked for, what it runs with, and whether
it ended), ``results.jsonl`` and ``results.csv`` (:mod:`k4opt.run.results`), ``candidates/``, what
was made for each of them, and with a search inside each candidate ``inner/``, the same for each of
these. A study that was stopped goes on where it was: what is finished is not repeated.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, cast

from k4opt.execution import (
    EvaluationSession,
    RunError,
    Workers,
    launched_with,
)
from k4opt.execution.batch import LAUNCH_NAME, SCHEDULERS_NAME
from k4opt.execution.spec import untimed
from k4opt.hashing import sha256_of
from k4opt.jsonio import replace, staged_for
from k4opt.plan import Candidate, Checked, Plan
from k4opt.plan.check import example_of
from k4opt.plan.explain import explained_search
from k4opt.plan.search import Search
from k4opt.program import Observation
from k4opt.revision import origin_of
from k4opt.run.candidates import Row, rows_of
from k4opt.run.export import AGAIN, write_export
from k4opt.run.files import contents
from k4opt.run.keys import digest
from k4opt.run.lock import LOCK_NAME, Lock, now, terminate_as_interrupt
from k4opt.run.results import Line
from k4opt.run.running import Running, Told, again, elsewhere, shown_path
from k4opt.run.spec import NO_DETECTOR, Problem, problem_of
from k4opt.run.studymap import study_map
from k4opt.study import Document
from k4opt.study.reading import Map
from k4opt.study.samples import MAX_POINTS
from k4opt.usercode import source_of
from k4opt.workspace import as_given

STUDY = "study.json"
SCHEMA = "k4opt.study/1"
"""The first entry of ``study.json``, by which a copy of the workspace leaves the study out."""
KEYS = (
    *("schema", "id", "study", "started", "command", "document", "sources", "origin", "files"),
    *("code", "strategies", "detector", "contents", "candidates", "search", "definition"),
)
"""The keys that every ``study.json`` has: those that :func:`_new` writes."""


def is_study(directory: Path) -> bool:
    """Whether a study was started in ``directory``."""
    return (directory / STUDY).is_file()


def recorded(directory: Path) -> dict[str, Any]:
    """What ``study.json`` says of the study in ``directory``. Raises :class:`RunError` for a file
    that cannot be read, is damaged, or was written by another k4opt."""
    path = directory / STUDY
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise RunError(f"{path} cannot be read: {exc.strerror or exc}") from None
    except ValueError as exc:  # no JSON, or no UTF-8: a write cut off
        raise RunError(f"{path} is damaged: {exc}") from None
    if not isinstance(found, dict):
        raise RunError(f"{path} is damaged")
    if found.get("schema") != SCHEMA or set(KEYS) - found.keys():
        raise RunError(
            f"{directory} was not run by this k4opt: start it again with another --output"
        )
    return found


def run(
    checked: Checked,
    output: Path,
    *,
    workers: Workers = "inline",
    most: int = MAX_POINTS,
    delete_events: bool = False,
    reuse: Sequence[Path] = (),
    repeat_failed: bool = False,
    observe: Observation = "files",
    command: Sequence[str] = (),
    told: Told | None = None,
) -> list[Line]:
    """Measure every candidate of ``checked`` into the directory ``output``, and return what is
    known of each. A study that is there already goes on: only what is missing is measured, and with
    ``repeat_failed`` also what failed. ``delete_events`` deletes events that were made here as soon
    as everything that reads them has finished. What the studies in the directories ``reuse`` made
    is taken over where everything it depends on is the same."""
    told = told or Told()
    rows = [] if checked.plan.search else rows_of(checked, most)
    problem = problem_of(checked, _example(checked, rows))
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
        edited: list[str] = []
        if going_on:
            study = recorded(output)
            edited = _same_study(study, checked, problem, rows, output, repeat_failed, command)
            if edited:  # its results are measured again: the study is of the edited classes
                plan = checked.plan
                study |= {"code": _code(plan), "contents": contents(plan.document), AGAIN: True}
            # what may change (see _differences) is taken as the file says it now
            study["document"] = _plain(checked.plan.document.data)
            study["sources"] = _sources(checked.plan)
            study["origin"] = _origin(checked.plan)  # the commit of the files as they are now
            if study["search"] is not None:  # it may go on to more trials
                study["search"]["trials"] = checked.plan.search and checked.plan.search.trials
                _titled(study["search"], checked.plan.search)
        else:
            refuse_used(output, held=True)
            study = _new(checked, problem, rows, command)
        try:
            study["map"] = study_map(checked, problem, len(rows) or None)
        except Exception as exc:  # Studio shows the results without it
            study["map"] = None
            told.warn(f"the map of the study could not be made: {exc!r}")
        spec = problem.spec
        if checked.detector is None:
            nothing = output / NO_DETECTOR  # beside no output, which is never inside a detector
            nothing.parent.mkdir(exist_ok=True)
            nothing.write_text("<lccdd/>\n", encoding="utf-8")
            spec = dataclasses.replace(
                spec, geometry=str(nothing), geometry_root=str(nothing.parent)
            )
        if told.status is not None:
            told.status("opening the study: its detector, its files, the software it runs on")
        session = held.enter_context(
            EvaluationSession.open(
                spec,
                root=checked.plan.document.root,
                event_files=problem.files,
                workers=workers,
                observe=observe,
                judgings=[problem.judging(each) for each in checked.plan.searches],
            )
        )
        session.check_limits()
        for message in session.warnings:
            told.warn(message)
        running = Running(
            output,
            study["id"],
            checked,
            problem,
            rows,
            session,
            told,
            delete_events=delete_events,
            reuse=reuse,
            repeat_failed=repeat_failed,
            command=command,
        )
        running.check()
        root = checked.plan.document.root
        held.enter_context(
            session.owned(lock, study["id"], read=[root], write=output, status=told.status)
        )
        if not going_on or edited:  # a resume runs from the copy of the edited classes
            _keep_launch(output)
        study["ended"] = False
        replace(output / STUDY, json.dumps(study, indent=2, ensure_ascii=False) + "\n")
        try:
            ended = running.finish()
        except BaseException:
            _export(output, told, full=False)  # at once: what stopped it is told
            raise
        study.pop(AGAIN, None)  # every result is of the fixed classes now
        study["ended"] = True  # every candidate measured, and confirmed where it is asked
        replace(output / STUDY, json.dumps(study, indent=2, ensure_ascii=False) + "\n")
        _export(output, told, full=False)
        try:
            _export(output, told, full=True)
        except KeyboardInterrupt:  # every candidate was measured: the run ends as it would have
            told.warn(
                "parameter effects and commands skipped; the same k4opt run command makes them"
            )
        return ended


def _export(output: Path, told: Told, full: bool) -> None:
    """Write ``results.json``; the results are kept whatever goes wrong with it. Not ``full``, it
    is written at once: without computing the parameter effects, and without the commands to run a
    candidate again, which take long, the commands on EOS above all."""
    try:
        write_export(output, told.warn, full, told.status or (lambda message: None), commands=full)
    except Exception as exc:
        told.warn(f"{output}/results.json could not be written: {exc!r}")


def _example(checked: Checked, rows: Sequence[Row]) -> Candidate:
    """A candidate that can be built."""
    if checked.plan.search is None:
        found = next((row.candidate for row in rows if row.candidate is not None), None)
        if found is None:
            raise RunError(f"no candidate can be measured; the first: {rows[0].why}")
        return found
    return example_of(checked.plan, checked.catalog)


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
    left = {LOCK_NAME, LAUNCH_NAME, SCHEDULERS_NAME, Path(NO_DETECTOR).parent.name}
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
        "sources": _sources(plan),
        "origin": _origin(plan),
        "files": {
            sample: [
                {"path": str(each.path), "events": each.events, "stat": each.stat} for each in files
            ]
            for sample, files in checked.files.items()
        },
        "code": _code(plan),
        "strategies": _strategies(plan),
        "detector": _detector(checked),
        "contents": contents(plan.document),
        "candidates": len(rows) or None,  # of a search it is not known
        "search": explained_search(plan.search),
        "definition": _definition(problem, rows),
    }


def _detector(checked: Checked) -> dict[str, str]:
    """The SHA-256 of each local file of the unmodified detector, by its path from the geometry's
    root; none without a detector."""
    catalog = checked.catalog
    if catalog is None:
        return {}
    return dict(sorted({**catalog.file_hashes, **catalog.resource_hashes}.items()))


def _definition(problem: Problem, rows: Sequence[Row]) -> str:
    """The digest of what the files and the detector of a study make of it: its problem and its
    candidates, without the random numbers of its measurements, which follow from their classes
    and change with them (those are compared with ``code``)."""
    definition = _plain(untimed(problem.spec.to_dict()))  # a time limit changes no result
    for measurement in definition["measurements"].values():
        measurement["settings"].pop("random", None)
    for parameter in definition["parameters"].values():
        if "random" in (parameter["targets"].get("measurements") or {}).values():
            parameter.pop("choices", None)
    return digest([definition, _plain([dict(row.values) for row in rows])])


def _sources(plan: Plan) -> dict[str, str]:
    """The text of each file of the study."""
    return {
        each: (plan.document.root / each).read_text(encoding="utf-8")
        for each in plan.document.files
    }


def _origin(plan: Plan) -> dict[str, Any] | None:
    """The commit that the files of the study are of, ``None`` if they are of none."""
    root = str(plan.document.root)
    files = [*plan.document.files]
    own = [each.own.cls for each in plan.searches if each.own is not None]
    for cls in [*(each.cls for each in plan.measurements.values()), *own]:
        source = str(source_of(cls).get("path"))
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
    study: Mapping[str, Any],
    checked: Checked,
    problem: Problem,
    rows: Sequence[Row],
    output: Path,
    repeat_failed: bool,
    command: Sequence[str],
) -> list[str]:
    """Raise if what is asked for now is not what ``study`` was started with; the files of classes
    that were edited, which ``repeat_failed`` measures again with."""
    document = checked.plan.document
    edited = refuse_changed(study, document, output, repeat_failed=repeat_failed, command=command)
    then, now = study["detector"], _detector(checked)
    if detector := [
        f"{name}, a file of the detector, was edited"
        if name in now
        else f"{name}, a file of the detector, is no longer read"
        for name in then
        if then[name] != now.get(name)
    ] + [f"the detector now reads {name}" for name in now if name not in then]:
        raise study_changed(detector, document, output, command)
    if study["definition"] != _definition(problem, rows):
        raise study_changed(
            ["what its files or its detector make of it"], document, output, command
        )
    return edited


def refuse_changed(
    study: Mapping[str, Any],
    document: Document,
    output: Path,
    *,
    repeat_failed: bool = False,
    command: Sequence[str] = (),
) -> list[str]:
    """Raise if ``document`` is not what ``study`` in ``output`` was started with: its text, the
    files that it names, or those that its classes import. The classes are read and not run: the
    software they need may not be here. A file of a class of measurements that was edited is
    accepted with ``repeat_failed``, which measures its results again: those files are
    returned. The commands a refusal gives keep the profile of ``command``, the one given now."""
    if study["study"] != document.name:
        raise RunError(
            f"these results are of {study['study']}, not of {document.name}: "
            f"give {document.name} another --output"
        )
    changes = list(_differences(_unlimited(study["document"]), _unlimited(document.data), ()))
    edited = _edited(study["code"].values(), document)
    changes += _edited(filter(None, study["strategies"]), document)
    then, there = study["contents"], contents(document)
    changes += [
        f"{name} was edited" if name in there else f"{name} is no longer there"
        for name in then
        if then[name] != there.get(name) and f"{name} was edited" not in edited
    ]
    if not changes and _varied(study["document"]) != _varied(document.data):
        changes = ["the order of what is varied"]  # which that of its candidates follows
    if changes:
        raise study_changed(list(dict.fromkeys(changes + edited)), document, output, command)
    if study.get(AGAIN) and not repeat_failed:
        raise RunError(
            f"{shown_path(output)} is being measured again with a fixed class: finish it with "
            f"{again(document, output, command)}"
        )
    if edited and not repeat_failed:
        files = " and ".join(each.removesuffix(" was edited") for each in edited)
        raise RunError(
            f"{files} changed since the study was started. Measure the results of its classes "
            f"again: {again(document, output, command)}; or start a new study that takes over "
            f"what is still the same: {elsewhere(document, output, command)}"
        )
    return [each.removesuffix(" was edited") for each in edited]


def _edited(codes: Iterable[Mapping[str, Any]], document: Document) -> list[str]:
    """What changed of the files of the classes ``codes`` and of those that they import."""
    found = []
    for code in codes:
        where = code["class"].rpartition(":")[0]
        if where.endswith(".py"):  # else it is installed: software, which the study keeps
            file = document.root / where
            files = {file: code["sha256"]}
            files |= {file.parent / name: helper for name, helper in code["helpers"].items()}
            found += [
                f"{os.path.relpath(path, document.root)} was edited"
                for path, digested in files.items()
                if not path.is_file() or sha256_of(path) != digested
            ]
    return list(dict.fromkeys(found))


def _varied(document: Mapping[str, Any]) -> list[list[str]]:
    search = document.get("optimize") or {}
    blocks = (document.get("scan"), search.get("parameters"))
    return [list(each or ()) for each in (*blocks, (search.get("inner") or {}).get("parameters"))]


def study_changed(
    changes: Sequence[str], document: Document, output: Path, command: Sequence[str]
) -> RunError:
    """The error that the study of ``document`` in ``output`` does not go on: ``changes``, with
    the commands that follow from ``command``, the one given."""
    more = f", and {len(changes) - 3} more" if len(changes) > 3 else ""
    return RunError(
        f"the study changed since it was started: {'; '.join(changes[:3])}{more}. A study is "
        "one set of results: start the changed one as a new study, which takes over what is "
        f"still the same: {elsewhere(document, output, command)}"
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


def _strategies(plan: Plan) -> list[dict[str, Any] | None]:
    """The same of the strategy of each search, ``None`` for those of k4Opt."""
    found: list[dict[str, Any] | None] = []
    for search in plan.searches:
        source = {} if search.own is None else source_of(search.own.cls)
        files = {key: source.get(key) for key in ("sha256", "helpers")}
        found.append({"class": search.strategy, **files} if source else None)
    return found


_FOR_PEOPLE = ("title", "description", "topics", "authors")


def _differences(then: object, current: object, keys: tuple[str, ...]) -> Iterator[str]:
    if isinstance(then, dict) and isinstance(current, dict):
        for key in dict.fromkeys((*then, *current)):
            told = not keys or (keys[0] == "parameters" and len(keys) == 2)
            told |= keys[-2:-1] == ("objectives",)
            more = keys == ("optimize",) and key == "trials"  # a search may go on
            more |= keys == ("optimize", "confirm") and key == "candidates"  # in a new round
            if not (more or (told and key in _FOR_PEOPLE)):
                old, new = then.get(key), current.get(key)
                if keys == ("optimize",) and key == "confirm":  # as when it is not given
                    default = {"candidates": 1, "events_factor": 1}
                    old, new = ({**default, **(each or {})} for each in (old, new))
                yield from _differences(old, new, (*keys, key))
    elif keys[-1:] == ("objectives",) and _lists(then, current):
        for i, (old, new) in enumerate(
            zip(cast(list[Any], then), cast(list[Any], current), strict=True)
        ):
            yield from _differences(old, new, (*keys, str(i)))
    elif then != current:
        yield f"{'.'.join(keys)} was {_short(then)}, and is {_short(current)}"


def _unlimited(document: object) -> Any:
    """``document`` without the time limits of its stages and measurements, which change how long
    they may take and not what they make, and without the sections that only held a limit."""
    found = _plain(document)
    samples = found.get("samples")
    samples = samples.values() if isinstance(samples, dict) else ()
    for parent in (found, *(each for each in samples if isinstance(each, dict))):
        for stage in ("simulation", "reconstruction"):
            section = parent.get(stage)
            if isinstance(section, dict):
                section.pop("timeout", None)
                if not section:
                    del parent[stage]
    measurements = found.get("measurements")
    for measured in measurements.values() if isinstance(measurements, dict) else ():
        if isinstance(measured, dict):
            measured.pop("timeout", None)
    return found


def _titled(recorded: dict[str, Any] | None, search: Search | None) -> None:
    """Give the objectives ``recorded`` of a search, and of the one inside, the titles of
    ``search``."""
    while recorded is not None and search is not None:
        for each, objective in zip(recorded["objectives"], search.objectives, strict=True):
            each["title"] = objective.title
        recorded, search = recorded.get("inner"), search.inner


def _lists(then: object, current: object) -> bool:
    """Whether both are lists of as many entries."""
    return isinstance(then, list) and isinstance(current, list) and len(then) == len(current)


def _short(data: object) -> str:
    text = "not given" if data is None else data if isinstance(data, str) else json.dumps(data)
    return text if len(text) <= 60 else f"{text[:57]}..."


__all__: Sequence[str] = (
    "is_study",
    "recorded",
    "refuse_changed",
    "refuse_used",
    "run",
    "study_changed",
)
