"""What each result depends on, in named parts: the key of the result.

Two results with the same key are the same measurement of the same events in the same detector. A
part that differs says why two results do. A part is there only if the result depends on it.
Nothing that merely names things is in a key: samples, titles, candidates. Only a class that is
given the names of samples, to tell its samples or its values apart, has them in its key.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from k4opt import event_files
from k4opt.geometry.numbers import ExpressionError
from k4opt.hashing import sha256_of
from k4opt.measurement.declarations import NEEDED, Events, SettingPart
from k4opt.measurement.values import NOWHERE, raw_of
from k4opt.plan.candidate import Candidate, settings_with
from k4opt.plan.check import Checked, InputFile
from k4opt.plan.inputs import Run, meant
from k4opt.plan.plan import Measured
from k4opt.plan.search import SEARCH, Use
from k4opt.software import Software, SoftwareError
from k4opt.study.reading import List, Map, Raw
from k4opt.study.samples import DEFAULTS, Coordinate, Point, Sample, identity
from k4opt.study.values import Interval, Quantity
from k4opt.usercode import source_of

if TYPE_CHECKING:
    from k4opt.run.problem import Problem

PARTS = ("detector", "processing", "events", "measurement", "results", "software")
TOLD: Mapping[str, str] = {
    "detector": "the detector",
    "processing": "the simulation or reconstruction",
    "events": "the events",
    "measurement": "the class or its settings",
    "results": "a result that is read",
    "software": "the software",
}
"""Each part in words."""

type Key = dict[str, str]
"""The parts of a key, each as the digest of what it holds."""


def digest(data: object) -> str:
    text = json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode()).hexdigest()


class Keys:
    """The keys of all that a session with ``identity``
    (:meth:`~k4opt.execution.EvaluationSession.identity`) measures for ``problem``."""

    def __init__(self, problem: Problem, identity: Mapping[str, Any]) -> None:
        self._problem, self._identity = problem, identity
        self._inputs: Mapping[str, Mapping[str, Any]] = identity["inputs"]
        geometry = identity["geometry"]
        self._detector = {
            "geometry": geometry["fingerprint"],
            "externals": _contents(geometry["externals"]),
        }
        self._software = digest(
            {
                "software": identity["software"]["id"],
                "programs": _contents(identity["programs"]),
                "k4opt": identity["k4opt"]["sha256"],
            }
        )

    def software_changes(self, summary: Path, kept: Path) -> list[str]:
        """How what the run whose record is ``summary`` ran on differs from what this session
        runs on, for a person: the variables, the build, the programs, k4opt. ``kept`` is the
        ``software/`` directory of the study (:mod:`k4opt.software.keep`), which names the
        variables of the software that the study ran on."""
        try:
            observed = json.loads(summary.read_text(encoding="utf-8"))["environment"]["observed"]
            then, programs = observed["software"]["id"], observed["programs"]
            code = observed["k4opt_source"]["sha256"]
            now = Software.from_dict(self._identity["software"])
        except (OSError, ValueError, LookupError, TypeError, SoftwareError):
            return []
        found = []
        if then != now.id:
            before = _kept_software(kept, then)
            said = before.differences(now) if before is not None else []
            found += said or ["the build, the system or the variables differ"]
        others = _contents(self._identity["programs"])
        found += [
            f"{name} is another program"
            for name in sorted({*programs, *others})
            if _contents(programs).get(name) != others.get(name)
        ]
        if code != self._identity["k4opt"]["sha256"]:
            found.append("k4opt is another version")
        return found

    def of(self, candidate: Candidate, use: Use = SEARCH) -> dict[str, Key]:
        """The key of each run of a measurement for ``candidate`` on the events of ``use``, by its
        binding."""
        found: dict[str, Key] = {}
        checked = self._problem.checked
        detector = digest({**self._detector, "changes": changes_of(checked, candidate)})
        for task in self._problem.tasks:
            measured = checked.plan.measurements[task.name]
            declared = measured.cls.k4opt
            settings = settings_with(measured, candidate, checked.catalog)
            key: Key = {}
            processing, results = {}, {}
            for name, points in task.run.inputs.items():
                part = declared.inputs[name]
                inputs = [points[i] for i in order_of(checked, measured, task.run, name)]
                if isinstance(part, Events):
                    made = [self._processing(candidate, each, part.stage) for each in inputs]
                    if any(made):
                        processing[name] = made
                else:
                    sources = [self._problem.values[each] for each in inputs]
                    results[name] = [
                        [digest(found[of]), metric, entry] for of, metric, entry in sources
                    ]
            if processing or declared.geometry:
                key["detector"] = detector
            if processing:
                key["processing"] = digest(processing)
            if events := events_part(checked, measured, task.run, use):
                key["events"] = digest(events)
            key["measurement"] = digest(measurement_part(checked, measured, task.run, settings))
            if results:
                key["results"] = digest(results)
            key["software"] = self._software
            found[task.binding] = key
        return found

    def _processing(self, candidate: Candidate, point: Point, stage: str) -> dict[str, object]:
        """How the events of ``point`` are made here, as far as ``stage``."""
        plan = self._problem.checked.plan
        sample = plan.samples[point.sample]
        found: dict[str, object] = {}
        for job in _jobs(self._problem.checked, point, stage):
            if job == "simulation":
                written, given = sample.simulation, candidate.simulation[sample.name]
            else:
                how = (sample.reconstruction or Map()).get("with")
                written = how if isinstance(how, Map) else Map()
                given = candidate.reconstruction[sample.name]
            data = given.get("data")
            options = {
                key: _content(written[key], plan.document.root)
                if _has_file(written.get(key))
                else _same(value)
                for key, value in (
                    *given.items(),
                    *(data if isinstance(data, Mapping) else {}).items(),
                )
                if key not in ("options", "directory", "data")
            }
            prefix = f"samples.{self._problem.samples[point]}.{job}."
            files = {
                label.removeprefix(prefix): entry.get("sha256")
                for label, entry in self._inputs.items()
                if label.startswith(prefix)
                and event_files.INPUT.fullmatch(label) is None
                and not label.startswith(f"{prefix}data.")
            }
            made: dict[str, object] = {"options": options, "files": files}
            if job == "reconstruction" and (edits := candidate.files[sample.name]):
                made["edits"] = sorted([*key, _same(value)] for key, value in edits.items())
            found[job] = made
        return found


# --- the parts that are known before anything is opened -------------------------------------------


def changes_of(checked: Checked, candidate: Candidate) -> dict[str, str]:
    """What ``candidate`` changes in the detector, without values that it has anyway."""
    if (catalog := checked.catalog) is None:
        return {}
    changes = {}
    for reference, text in candidate.geometry.items():
        there = catalog.lookup(reference).value  # which may follow from what else is changed
        others = {k: v for k, v in candidate.geometry.items() if k != reference}
        try:
            same = catalog.number(text, candidate.geometry) == catalog.number(there, others)
        except ExpressionError:
            same = text == there
        if not same:
            changes[reference] = text
    return changes


def events_part(checked: Checked, measured: Measured, run: Run, use: Use) -> dict[str, object]:
    """The events that each input of ``run`` receives for ``use``."""
    found: dict[str, object] = {}
    for name, points in run.inputs.items():
        part = measured.cls.k4opt.inputs[name]
        if isinstance(part, Events):
            order = order_of(checked, measured, run, name)
            found[name] = [_events(checked, points[i], part.stage, use) for i in order]
    return found


def measurement_part(
    checked: Checked, measured: Measured, run: Run, settings: Mapping[str, Raw]
) -> dict[str, object]:
    """The class, all that it is given, and the points that it is given it for."""
    declared, source = measured.cls.k4opt, source_of(measured.cls)
    given: dict[str, object] = {}
    for name, part in declared.settings.items():
        raw = settings.get(name)
        if _has_file(written := measured.given.get(name)):
            given[name] = _content(written, checked.plan.document.root)
        else:
            assert raw is not None or part.default is not NEEDED
            given[name] = _setting(part, raw_of(part.default) if raw is None else raw)
    for name, collection in declared.collections.items():
        names = settings.get(name, collection.default)
        given[name] = list(names) if isinstance(names, list) else [names]
    return {
        "class": measured.cls.__qualname__,
        "code": [source.get("sha256"), source.get("helpers")],
        "given": given,
        "points": {
            name: [
                {**_facts(points[i]), **_named(points[i], declared.inputs[name].along)}
                for i in order_of(checked, measured, run, name)
            ]
            for name, points in run.inputs.items()
        },
    }


def order_of(checked: Checked, measured: Measured, run: Run, name: str) -> list[int]:
    """The order in which the input ``name`` receives its points: that of the plan, but for
    different samples, whose order in the study means nothing, one that follows from what they
    are."""
    points = run.inputs[name]
    part = measured.cls.k4opt.inputs[name]
    order = list(range(len(points)))
    if part.along != "sample":
        return order

    def what(i: int) -> tuple[str, str]:  # another seed keeps the order of points that differ
        events = _events(checked, points[i], part.stage, SEARCH) if isinstance(part, Events) else {}
        return digest(_facts(points[i])), digest(events)

    return sorted(order, key=what)


def number_of_events(checked: Checked, sample: Sample) -> int:
    """How many events ``sample`` has at each point: of files that is what they hold, unless the
    study says it."""
    if sample.events is not None:
        return sample.events
    return sum(each.events or 0 for each in checked.files[sample.name]) - sample.skip


def first_event(sample: Sample, use: Use) -> int:
    """How many events of its files ``sample`` leaves out for ``use``."""
    before = 0 if sample.source == "particle" else use.after * (sample.events or 0)
    return sample.skip + before


def _jobs(checked: Checked, point: Point, stage: str) -> list[str]:
    """What is run here for the events of ``point``, as far as ``stage``."""
    return [each for each in checked.plan.jobs[point] if stage in (each, "reconstruction")]


def _events(checked: Checked, point: Point, stage: str, use: Use) -> dict[str, object]:
    sample = checked.plan.samples[point.sample]
    found: dict[str, object] = {"count": number_of_events(checked, sample) * use.factor}
    found["first"] = first_event(sample, use)
    if _jobs(checked, point, stage):
        found |= {"which": identity(sample, point), "use": use.name}
        found["seed"] = checked.plan.document.data.get("seed")
    if sample.source != "particle":
        root = checked.plan.document.root
        found["files"] = [[each.events, *_which(each, root)] for each in checked.files[sample.name]]
    return found


def _which(file: InputFile, root: Path) -> list[object]:
    """``file`` by its content in the workspace, which is copied to where it is used, and elsewhere
    by what is known of it without reading all of it."""
    if isinstance(file.path, Path) and file.path.is_relative_to(root):
        return [sha256_of(file.path)]
    return [str(file.path), None if file.stat is None else list(file.stat[:2])]


def _named(point: Point, along: str | None) -> dict[str, object]:
    return {"sample": _plain(point.get("sample") or point.sample)} if along == "sample" else {}


def _facts(point: Point) -> dict[str, object]:
    """All that is known of ``point``, but not which sample it is of."""
    return {
        axis: _plain(value)
        for axis, value in (*point.coordinates, *point.properties)
        if value != DEFAULTS.get(axis)
    }


def _plain(value: Coordinate) -> object:
    """``value``, so that all ways to write it are equal."""
    if isinstance(value, tuple):
        return list(map(_plain, value))
    if isinstance(value, Interval):
        return [_plain(value.min), _plain(value.max)]
    return value.canonical() if isinstance(value, Quantity) else value


def _same(value: object) -> object:
    """An option of a job, so that all ways to write it are equal."""
    if isinstance(value, Mapping):
        return {key: _same(each) for key, each in value.items()}
    if isinstance(value, list | tuple):
        return list(map(_same, value))
    known = meant(cast(Raw, value))
    return _plain(known) if isinstance(known, Quantity | Interval) else known


def _setting(part: SettingPart, raw: Raw) -> object:
    value = part.convert(raw, NOWHERE)

    def plain(each: Any) -> object:
        if isinstance(each, list | tuple):
            return list(map(plain, each))
        return [each.min, each.max] if hasattr(each, "min") else each

    return plain(value)


def _has_file(raw: Raw) -> bool:
    return any(map(_has_file, raw)) if isinstance(raw, List) else _is_file(raw)


def _is_file(raw: Raw) -> bool:
    return isinstance(raw, Map) and "file" in raw


def _content(raw: Raw, root: Path) -> object:
    """``raw`` with files by what is in them, not by their names."""
    if isinstance(raw, List):
        return [_content(each, root) for each in raw]
    if not isinstance(raw, Map) or not _is_file(raw):
        return raw
    path = root / os.path.expandvars(str(raw["file"]))
    if path.is_dir():
        there = sorted(each for each in path.rglob("*") if each.is_file())
        return {str(each.relative_to(path)): sha256_of(each) for each in there}
    return sha256_of(path)


def _kept_software(kept: Path, identifier: str) -> Software | None:
    """The software with ``identifier`` as the study whose ``software/`` directory is ``kept``
    keeps it, with its variables; ``None`` if it keeps none."""
    for path in sorted(kept.glob("software-*.json")):
        try:
            said = json.loads(path.read_text(encoding="utf-8"))["software"]
            if said["id"] == identifier:
                return Software.from_dict(said)
        except (OSError, ValueError, LookupError, TypeError, SoftwareError):
            continue
    return None


def _contents(files: Mapping[str, Any]) -> dict[str, object]:
    """What a session says of ``files``, without where they are."""
    return {
        name: {key: value for key, value in entry.items() if key != "path"} if entry else None
        for name, entry in files.items()
    }


def changed(then: Mapping[str, str], now: Mapping[str, str]) -> Iterable[str]:
    """The parts in which two keys differ."""
    return [part for part in PARTS if then.get(part) != now.get(part)]


__all__: Sequence[str] = ("PARTS", "TOLD", "Key", "Keys", "changed", "digest")
