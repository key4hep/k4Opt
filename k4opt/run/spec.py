"""What a session evaluates for a plan: the engine's problem (:class:`ProblemSpec`), built of the
checked plan.

A session knows samples of one point, evaluators that read some of them, and parameters. So each
point of a sample becomes a sample, each run of a measurement an evaluator, and each place that is
not the same for all candidates a parameter whose values are what the candidates write there.
"""

from __future__ import annotations

import itertools
import json
import math
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, cast

from k4opt.event_files import EventFile
from k4opt.execution.spec import (
    Criteria,
    Destination,
    EvaluatorSpec,
    FileDestination,
    GeometryDestination,
    Parameter,
    ProblemSpec,
    Reference,
    SettingDestination,
    StageDestination,
)
from k4opt.execution.spec import Sample as SpecSample
from k4opt.execution.spec import Stage as SpecStage
from k4opt.execution.statistics import Statistics
from k4opt.execution.tasks import RESERVED_NAMES, Judging
from k4opt.frozen import Json
from k4opt.measurement.declarations import Events
from k4opt.plan.candidate import Candidate, reference_of, settings_with
from k4opt.plan.check import Checked
from k4opt.plan.inputs import Run, places_of
from k4opt.plan.plan import Plan, makes_of
from k4opt.plan.search import SEARCH, Search, Use
from k4opt.plan.settings import written
from k4opt.run.keys import (
    digest,
    events_part,
    first_event,
    measurement_part,
    number_of_events,
    order_of,
)
from k4opt.study.reading import Map, Raw
from k4opt.study.samples import (
    MASSES,
    Coordinate,
    Point,
    Sample,
    Stage,
    identity,
    random_seed,
)
from k4opt.study.schema import seconds
from k4opt.study.values import Interval, Quantity

NO_DETECTOR = "no-detector/none.xml"
"""The compact file of a study that has no detector, in its directory."""

type Scalar = str | bool | int | float
type Source = tuple[str, str, int]
"""Who measures a value: which evaluator, as which entry of which metric."""


@dataclass(frozen=True, slots=True)
class Task:
    """One run of the measurement ``name``, the one with this ``number``: the evaluator
    ``binding``, and for each metric the points of its values, in their order."""

    name: str
    number: int
    binding: str
    run: Run
    points: Mapping[str, tuple[Point, ...]]

    def decides(self, search: Search) -> bool:
        """Whether a candidate of ``search`` needs it."""
        return (self.name, self.number) in search.deciding


@dataclass(slots=True)
class Problem:
    """What a session needs: the problem (``spec``), the ``samples`` of the points and the
    ``tasks`` of the measurements, who measures each of the ``values`` (which evaluator, as which
    entry of which metric), and the files of the samples that read some."""

    spec: ProblemSpec
    samples: dict[Point, str]
    tasks: tuple[Task, ...]
    values: dict[Point, Source]
    files: dict[str, tuple[EventFile, ...]]
    checked: Checked = field(repr=False)
    _made: _Making = field(repr=False)

    def chosen(self, candidate: Candidate, use: Use = SEARCH) -> dict[str, Scalar]:
        """What ``candidate`` gives the parameters of the definition, to be measured on the events
        of ``use``."""
        return self._made.chosen(candidate, use)

    def statistics(self, use: Use = SEARCH) -> Statistics:
        """How many events each sample has for ``use``, which ones, and their random numbers."""
        plan = self.checked.plan
        seed = plan.document.data.get("seed")
        events: dict[str, int] = {}
        first: dict[str, int] = {}
        seeds: dict[str, int] = {}
        for point, name in self.samples.items():
            sample = plan.samples[point.sample]
            events[name] = number_of_events(self.checked, sample) * use.factor
            if skipped := first_event(sample, use):
                first[name] = skipped
            for stage in plan.jobs[point]:
                assert isinstance(seed, int)  # a study that makes events has one
                seeds[f"{name}/{stage}"] = random_seed(
                    seed, identity(sample, point), stage, use.name
                )
        return Statistics(seed if isinstance(seed, int) and seeds else None, events, seeds, first)

    def judging(self, search: Search) -> Judging:
        """What has to succeed for a candidate of ``search``. One of the search inside another is
        measured no further than that needs."""
        plan = self.checked.plan
        inside = search is not plan.search
        needed = _needed(plan, self.tasks, self.values, search)
        deciding = {task.binding for task in self.tasks if task.decides(search)}
        required = [t.binding for t in self.tasks if t.binding in (deciding if inside else needed)]
        return Judging(Criteria(tuple(required)), diagnostics=not inside)


def problem_of(checked: Checked, example: Candidate) -> Problem:
    """The problem that has the candidates of ``checked``, of which ``example`` is one. What the
    parameters of the study change is a parameter of the problem, with any value."""
    plan = checked.plan
    names: dict[str, None] = {}
    samples: dict[Point, str] = {}
    of: dict[str, dict[str, list[str]]] = {}
    for point, jobs in plan.jobs.items():
        several = len(plan.samples[point.sample].points) > 1
        name = _free(_plain(point.sample)[:50], names, several)
        samples[point] = name
        makes = of.setdefault(point.sample, {"simulation": [], "reconstruction": []})
        for stage, points in makes.items():
            if stage in jobs:
                points.append(name)
    tasks, values = _tasks(plan)
    made = _Making(checked, tasks, values, example)
    geometry, fixed = NO_DETECTOR, dict[str, str]()
    if checked.detector is not None:
        geometry = str(_section(plan.document.data, "geometry")["use"])
        fixed = {key: str(text) for key, text in made.fixed("geometry", "", None).items()}
    stages = {
        name: {kind: made.fixed(kind, name, points) for kind, points in makes.items()}
        for name, makes in of.items()
    }
    for name, makes in of.items():
        made.in_files(name, makes["reconstruction"])
    files = {}
    entries = {}
    for point, name in samples.items():
        sample = plan.samples[point.sample]
        made_of = _stages(checked, sample, point, plan.jobs[point], stages[point.sample])
        entries[name] = SpecSample(name, made_of)
        if sample.source in ("simulated", "reconstructed"):
            files[name] = checked.opened[point.sample]
    given: dict[str, dict[str, Json]] = {}
    for name in plan.measurements:
        bindings = [task.binding for task in tasks if task.name == name]
        given |= dict.fromkeys(bindings, made.fixed("given", name, bindings))
    evaluators = tuple(
        _evaluator(
            checked,
            task,
            samples,
            values,
            {**given[task.binding], **made.fixed("random", task.binding, [task.binding])},
        )
        for task in tasks
    )
    spec = ProblemSpec(
        name=_plain(plan.document.name.removesuffix(".yaml").replace("/", "_")),
        geometry=geometry,
        geometry_set=fixed,
        parameters=tuple(made.parameters.values()),
        samples=entries,
        evaluators=evaluators,
    )
    return Problem(spec, samples, tasks, values, files, checked, made)


def _section(data: Raw, *keys: str) -> Map:
    """The mapping that ``keys`` lead to, empty if there is none."""
    for key in keys:
        data = data.get(key) if isinstance(data, Map) else None
    return data if isinstance(data, Map) else Map()


class _Making:
    """What candidates write into places, of which there are four kinds: ``geometry``, by attribute;
    ``simulation`` and ``reconstruction`` of a sample, by option; and what the evaluators of a
    measurement are ``given``, and their ``random`` numbers. A place that some parameter of the
    study changes is a parameter of the problem; the others hold what the example has."""

    def __init__(
        self,
        checked: Checked,
        tasks: Sequence[Task],
        values: Mapping[Point, Source],
        example: Candidate,
    ) -> None:
        self.parameters: dict[str, Parameter] = {}
        self._reads: dict[str, tuple[str, str, str]] = {}  # which place each parameter is
        self._files: dict[str, tuple[str, tuple[str, str]]] = {}  # which value in which file
        self._example_files = example.files
        self._checked, self._tasks, self._values = checked, tasks, values
        plan = checked.plan
        self._events: dict[
            tuple[str, Use], object
        ] = {}  # what each reads, by the use of the events
        several = plan.search is not None and (plan.search.inner or plan.search.confirm)
        self._example = self._of(example, SEARCH)
        moving = [
            target
            for each in plan.parameters.each.values()
            if each.moves
            for target in each.targets
        ]
        self._moving: set[tuple[str, str | None, str]] = {
            (target.kind, target.of, reference_of(target.option))
            if target.kind == "geometry"
            else (target.kind, target.of, target.option)
            for target in moving
        }
        changed = {
            name
            for name, measured in plan.measurements.items()
            if any(
                target.of == name if target.kind == "measurements" else measured.settings.open
                for target in moving
                if target.kind in ("measurements", "geometry")
            )
        }
        self._moving |= {("given", name, "given") for name in changed}
        drawn = set[str]()
        for task in tasks:  # each after those it reads
            read = {values[p][0] for of in task.run.inputs.values() for p in of if p in values}
            if several or task.name in changed or read & drawn:
                drawn.add(task.binding)
        self._moving |= {("random", binding, "random") for binding in drawn}

    def _of(self, candidate: Candidate, use: Use) -> dict[tuple[str, str], Mapping[str, Json]]:
        """What ``candidate`` writes for ``use``, by the kind of place and whose it is."""
        plan = self._checked.plan
        settings = {
            name: settings_with(measured, candidate, self._checked.catalog)
            for name, measured in plan.measurements.items()
        }
        found: dict[tuple[str, str], Mapping[str, Json]] = {("geometry", ""): candidate.geometry}
        found |= {("simulation", name): each for name, each in candidate.simulation.items()}
        found |= {("reconstruction", name): each for name, each in candidate.reconstruction.items()}
        found |= {
            ("given", name): {"given": json.dumps(each, sort_keys=True)}
            for name, each in settings.items()
        }
        seeds: dict[str, int] = {}
        for task in self._tasks:
            measured = plan.measurements[task.name]
            read = [
                [seeds[of], metric, entry]
                for key, points in task.run.inputs.items()
                if not isinstance(measured.cls.k4opt.inputs[key], Events)
                for of, metric, entry in sorted(self._values[point] for point in points)
            ]
            what = measurement_part(self._checked, measured, task.run, settings[task.name])
            if (task.binding, use) not in self._events:
                self._events[task.binding, use] = events_part(
                    self._checked, measured, task.run, use
                )
            events = self._events[task.binding, use]
            seeds[task.binding] = int(digest([events, what, read])[:15], 16)
        return found | {("random", of): {"random": seed} for of, seed in seeds.items()}

    def fixed(self, kind: str, of: str, targets: Sequence[str] | None) -> dict[str, Json]:
        """What is the same for all candidates at the places of ``kind`` that are ``of`` something,
        by option. Each other place becomes a parameter that sets the ``targets``."""
        same: dict[str, Json] = {}
        for option, value in self._example[kind, of].items():
            whose = {of or None, None} if kind in ("simulation", "reconstruction") else {of or None}
            if not any((kind, each, option) in self._moving for each in whose):
                same[option] = value
                continue
            if targets is not None and not targets:  # no events of the sample are made this way
                continue
            destinations: tuple[Destination, ...]
            if kind == "geometry":
                destinations = (GeometryDestination(option),)
            elif kind in ("given", "random"):
                destinations = tuple(SettingDestination(each, option) for each in targets or ())
            else:
                destinations = (StageDestination(kind, option, tuple(targets or ())),)
            name = _plain(f"{kind}_{of}_{option}")[:50]
            name = _free(name, dict.fromkeys(self.parameters), False)
            assert isinstance(value, str | bool | int | float)  # what a parameter sets
            self._reads[name] = kind, of, option
            self.parameters[name] = _any(name, destinations, value)
        return same

    def in_files(self, of: str, targets: Sequence[str]) -> None:
        """Each value in a file of the reconstruction of the sample ``of`` becomes a parameter
        that sets it for the ``targets``: the session writes it into each candidate's copy of the
        job's directory."""
        for (file, xpath), value in self._example_files[of].items() if targets else ():
            name = _plain(f"reconstruction_{of}_{file}")[:50]
            name = _free(name, dict.fromkeys(self.parameters), True)
            self._files[name] = of, (file, xpath)
            target = FileDestination("reconstruction", file, xpath, tuple(targets))
            self.parameters[name] = _any(name, (target,), value)

    def chosen(self, candidate: Candidate, use: Use) -> dict[str, Scalar]:
        written = self._of(candidate, use)
        found = {
            name: cast(Scalar, written[kind, of][option])
            for name, (kind, of, option) in self._reads.items()
        }
        return found | {
            name: candidate.files[of][place] for name, (of, place) in self._files.items()
        }


def _any(name: str, targets: tuple[Destination, ...], example: Scalar) -> Parameter:
    """The parameter ``name`` that writes any value of the type of ``example`` to ``targets``."""
    return Parameter(name, "categorical", targets, choices=(example,), open=True)


def _plain(name: str) -> str:
    """``name`` in the letters that a sample or a parameter of a problem may have."""
    text = re.sub(r"[^a-z0-9_]+", "_", name.lower()).strip("_") or "x"
    return text if text[0].isalpha() else f"x{text}"


def _free(name: str, taken: dict[str, None], numbered: bool, sign: str = "_") -> str:
    """``name``, with a number if it is ``taken`` or one of several, which takes it."""
    counted = (f"{name}{sign}{i}" for i in itertools.count(1))
    found = next(
        each
        for each in itertools.chain(() if numbered else (name,), counted)
        if each.casefold() not in taken
    )
    taken[found.casefold()] = None
    return found


# --- samples --------------------------------------------------------------------------------------


def _stages(
    checked: Checked,
    sample: Sample,
    point: Point,
    jobs: Sequence[str],
    options: Mapping[str, Mapping[str, Json]],
) -> dict[str, SpecStage]:
    """How the events of ``point`` are made, stage by stage."""
    stages: dict[str, SpecStage] = {}
    if sample.source == "particle":
        stages["generation"] = SpecStage("generation", executor="gun", options=_gun(point))
    elif sample.source == "generated":
        files = checked.files[sample.name]
        stages["generation"] = SpecStage("generation", file=str(files[0].path))
    else:
        name = "simulation" if sample.source == "simulated" else "reconstruction"
        paths = tuple(str(each.path) for each in checked.files[sample.name])
        stages[name] = SpecStage(name, executor="files", options={"files": paths})
    made: tuple[tuple[Stage, str], ...] = (("simulation", "ddsim"), ("reconstruction", "k4run"))
    for stage, executor in made:
        if stage in jobs:
            limit = sample.timeouts.get(stage)
            stages[stage] = SpecStage(
                stage, executor=executor, options=options[stage], timeout=limit
            )
    return stages


def _gun(point: Point) -> dict[str, Any]:
    """The options of the gun that fires the particles of ``point``."""
    at = dict(point.coordinates)
    gun: dict[str, Any] = {"particle": str(at["particle"])}
    if "energy" in at:  # ddsim takes what it calls energy as the momentum
        mass = MASSES[str(at["particle"])]
        momenta = [math.sqrt(each**2 - mass**2) for each in _ends(at["energy"], "GeV")]
    else:
        momenta = _ends(at["momentum"], "GeV")
    low, high = momenta
    filled = {"value": low} if low == high else {"min": low, "max": high}
    gun["momentum"] = {**filled, "unit": "GeV"}
    if "vertex" in at:
        vertex = at["vertex"]
        assert isinstance(vertex, tuple)
        gun["vertex"] = {"value": [each.to("mm") for each in vertex], "unit": "mm"}
    theta, phi = (_ends(at[axis], "deg") for axis in ("theta", "phi"))
    direction = {"theta": theta, "phi": phi, "unit": "deg"}
    gun["direction"] = {"distribution": str(at.get("distribution", "uniform")), **direction}
    return gun


def _ends(value: Coordinate, unit: str) -> list[float]:
    ends = (value.min, value.max) if isinstance(value, Interval) else (value, value)
    return [end.to(unit) for end in ends if isinstance(end, Quantity)]


# --- measurements ---------------------------------------------------------------------------------


def _tasks(plan: Plan) -> tuple[tuple[Task, ...], dict[Point, Source]]:
    """The runs of the measurements, and who measures each value."""
    taken = dict.fromkeys(RESERVED_NAMES)  # a measurement called geometry is geometry.1
    tasks: list[Task] = []
    values: dict[Point, Source] = {}
    for name, measured in plan.measurements.items():
        bindings = [
            _free(name.strip("_") or "x", taken, len(measured.runs) > 1, ".") for _ in measured.runs
        ]
        points: list[dict[str, tuple[Point, ...]]] = [{} for _ in bindings]
        for key, there, i in makes_of(measured, plan.outputs):
            points[i][key] = there
            values.update({point: (bindings[i], key, n) for n, point in enumerate(there)})
        numbered = range(len(bindings))
        tasks += map(Task, itertools.repeat(name), numbered, bindings, measured.runs, points)
    return tuple(tasks), values


def _needed(
    plan: Plan, tasks: Sequence[Task], values: Mapping[Point, Source], search: Search
) -> set[str]:
    """The bindings of the tasks that may reject a candidate of ``search`` before it is simulated:
    not those that need events which nothing that decides reads."""
    needs: dict[str, set[tuple[Point, Stage]]] = {}
    for task in tasks:  # each after those whose values it reads
        needs[task.binding] = found = set()
        for key, points in task.run.inputs.items():
            part = plan.measurements[task.name].cls.k4opt.inputs[key]
            for point in points:
                if isinstance(part, Events):
                    found |= {(point, stage) for stage in (*plan.jobs[point][:1], part.stage)}
                else:
                    found |= needs[values[point][0]]
    deciding = {task.binding for task in tasks if task.decides(search)}
    made = set[tuple[Point, Stage]]().union(*(needs[binding] for binding in deciding))
    return {binding for binding, found in needs.items() if binding in deciding or found <= made}


def _evaluator(
    checked: Checked,
    task: Task,
    samples: Mapping[Point, str],
    values: Mapping[Point, Source],
    settings: Mapping[str, Json],
) -> EvaluatorSpec:
    """The evaluator that makes the ``task``: what it reads, and which points these are
    (:mod:`k4opt.execution._measure`)."""
    measured, run = checked.plan.measurements[task.name], task.run
    inputs: dict[str, tuple[Reference, ...]] = {}
    points: dict[str, object] = {}
    for key, given in run.inputs.items():
        part = measured.cls.k4opt.inputs[key]
        reads: dict[str, Reference] = {}
        there: list[dict[str, object]] = []
        places = places_of(measured.cls.k4opt, run, key)
        for i in order_of(checked, measured, run, key):
            point = given[i]
            if isinstance(part, Events):
                name = samples[point]
                reads[name] = Reference(name, stage=part.stage)
                at = written_at(point)
                there.append({"place": places[i], "of": name, "sample": point.sample, "at": at})
                continue
            binding, metric, entry = values[point]
            reads[binding] = Reference(evaluator=binding)
            unit = checked.plan.outputs[point.sample].unit
            there.append(
                {
                    "place": places[i],
                    "of": binding,
                    "sample": point.sample,
                    "metric": metric,
                    "entry": entry,
                    "unit": unit,
                    "at": written_at(point),
                }
            )
        inputs[key] = tuple(reads.values())
        points[key] = there
    own = _section(checked.plan.document.data, "measurements", measured.name)
    return EvaluatorSpec(
        task.binding,
        settings={"points": json.dumps(points), **settings},
        roles=inputs,
        timeout=seconds(own.get("timeout")),
        implementation=os.path.expandvars(str(own["use"])),
    )


def places(named: Mapping[str, tuple[str, Point]]) -> dict[str, str]:
    """How a person is told of each of ``named``, a name of a study's own with its point: the name,
    and what tells the point from the others of that name (``photons at energy 5 GeV``)."""
    seen: dict[tuple[str, str], set[str]] = {}
    for name, point in named.values():
        for axis, value in written_at(point).items():
            seen.setdefault((name, axis), set()).add(str(value))
    told = {}
    for key, (name, point) in named.items():
        at = [f"{a} {v}" for a, v in written_at(point).items() if len(seen[name, a]) > 1]
        told[key] = f"{name} at {', '.join(at)}" if at else name
    return told


def written_at(point: Point) -> dict[str, Json]:
    """All that is known of ``point``, as a study writes it."""
    return {axis: _written(value) for axis, value in (*point.coordinates, *point.properties)}


def _written(value: Coordinate) -> Json:
    if isinstance(value, tuple):
        return tuple(map(str, value))
    return cast(Json, written(value))
