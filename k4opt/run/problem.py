"""What a session evaluates for a plan: a problem in the terms of :mod:`k4opt.problem`.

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
from typing import cast

from k4opt.event_files import EventFile
from k4opt.frozen import Json
from k4opt.measurement.declarations import Events
from k4opt.plan.candidate import Candidate, settings_with
from k4opt.plan.check import Checked
from k4opt.plan.inputs import Run, outputs_of, places_of
from k4opt.plan.plan import Measured
from k4opt.plan.settings import written
from k4opt.problem import Statistics
from k4opt.problem.models import SCHEMA_VERSION
from k4opt.problem.plan import RESERVED_NAMES
from k4opt.run.keys import digest, events_part, measurement_part, number_of_events, order_of
from k4opt.study.reading import Map, Raw
from k4opt.study.samples import MASSES, Coordinate, Point, Sample, identity, random_seed
from k4opt.study.values import Interval, Quantity

NO_DETECTOR = "no-detector/none.xml"
"""The compact file of a study that has no detector, beside the problem."""

type Scalar = str | bool | int | float


@dataclass(frozen=True, slots=True)
class Task:
    """One run of the measurement ``name``: the evaluator ``binding``, and for each metric the
    points of its values, in their order."""

    name: str
    binding: str
    run: Run
    points: Mapping[str, tuple[Point, ...]]


@dataclass(slots=True)
class Problem:
    """What a session needs: the ``definition``, as its file holds it, the ``samples`` of the
    points and the ``tasks`` of the measurements, who measures each of the ``values`` (which
    evaluator, as which entry of which metric), what each of the ``candidates`` sets, and the
    files of the samples that read some."""

    definition: dict[str, object]
    samples: dict[Point, str]
    tasks: tuple[Task, ...]
    values: dict[Point, tuple[str, str, int]]
    candidates: tuple[dict[str, Scalar], ...]
    files: dict[str, tuple[EventFile, ...]]
    checked: Checked = field(repr=False)

    def statistics(self, use: str = "search") -> Statistics:
        """How many events each sample has for ``use``, which ones, and their random numbers."""
        plan = self.checked.plan
        seed = plan.document.data.get("seed")
        events: dict[str, int] = {}
        first: dict[str, int] = {}
        seeds: dict[str, int] = {}
        for point, name in self.samples.items():
            sample = plan.samples[point.sample]
            events[name] = number_of_events(self.checked, sample)
            if sample.skip:
                first[name] = sample.skip
            for stage in plan.jobs[point]:
                assert isinstance(seed, int)  # a study that makes events has one
                seeds[f"{name}/{stage}"] = random_seed(seed, identity(sample, point), stage, use)
        return Statistics(seed if isinstance(seed, int) and seeds else None, events, seeds, first)


def problem_of(checked: Checked, candidates: Sequence[Candidate], use: str = "search") -> Problem:
    """The problem whose candidates are ``candidates``, those of ``checked`` that can be built,
    measured on the events of ``use``."""
    plan = checked.plan
    made = _Places(candidates)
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
    geometry: dict[str, object] = {"file": NO_DETECTOR}
    if checked.detector is not None:
        geometry = {"file": str(_section(plan.document.data, "geometry")["use"])}
        if fixed := made.fixed([each.geometry for each in candidates], ("geometry", None)):
            geometry["set"] = fixed
    stages = {
        name: {
            "simulation": made.fixed(
                [each.simulation[name] for each in candidates],
                ("simulation", tuple(makes["simulation"])),
            ),
            "reconstruction": made.fixed(
                [each.reconstruction[name] for each in candidates],
                ("reconstruction", tuple(makes["reconstruction"])),
            ),
        }
        for name, makes in of.items()
    }
    files = {}
    entries = {}
    for point, name in samples.items():
        sample = plan.samples[point.sample]
        entries[name] = _stages(checked, sample, point, plan.jobs[point], stages[point.sample])
        if sample.source in ("simulated", "reconstructed"):
            files[name] = checked.opened[point.sample]
    values: dict[Point, tuple[str, str, int]] = {}
    tasks, evaluators = _tasks(checked, candidates, samples, values, made, use)
    definition: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "name": _plain(plan.document.name.removesuffix(".yaml").replace("/", "_")),
        "geometry": geometry,
        "parameters": made.parameters,
        **({"samples": entries} if entries else {}),
        "evaluators": evaluators,
    }
    return Problem(definition, samples, tasks, values, tuple(made.chosen), files, checked)


def _section(data: Raw, *keys: str) -> Map:
    """The mapping that ``keys`` lead to, empty if there is none."""
    for key in keys:
        data = data.get(key) if isinstance(data, Map) else None
    return data if isinstance(data, Map) else Map()


class _Places:
    """What the candidates write into places: the same for all, or a parameter of the problem."""

    def __init__(self, candidates: Sequence[Candidate]) -> None:
        self.parameters: dict[str, object] = {}
        self.chosen: list[dict[str, Scalar]] = [{} for _ in candidates]

    def fixed(
        self,
        given: Sequence[Mapping[str, Json]],
        where: tuple[str, tuple[str, ...] | None],
    ) -> dict[str, Json]:
        """Of what each candidate is ``given`` at ``where``, by option, that which is the same for
        all. Each other option becomes a parameter."""
        same: dict[str, Json] = {}
        kind, targets = where
        for option in given[0]:
            values = [each[option] for each in given]
            texts = dict.fromkeys(map(repr, values))
            if len(texts) == 1:
                same[option] = values[0]
                continue
            if targets == ():  # no events of the sample are made this way
                continue
            target: object = {"option": option, "samples": list(targets or ())}
            if kind == "geometry":
                target = option
            elif kind == "evaluators":
                target = dict.fromkeys(targets or (), option)
            self._parameter(f"{kind}_{(targets or ('',))[0]}_{option}", kind, target, values)
        return same

    def _parameter(self, name: str, kind: str, target: object, values: list[Json]) -> None:
        name = _free(_plain(name)[:50], dict.fromkeys(self.parameters), False)
        choices: dict[object, Scalar] = {}
        for value, chosen in zip(values, self.chosen, strict=True):
            assert isinstance(value, str | bool | int | float)  # what a parameter sets
            chosen[name] = choices.setdefault(value, value)
        self.parameters[name] = {
            "type": "categorical",
            "choices": list(choices.values()),
            "targets": {kind: target},
        }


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
) -> dict[str, object]:
    """How the events of ``point`` are made."""
    stages: dict[str, object] = {}
    if sample.source == "particle":
        stages["generation"] = {"executor": "gun", **_gun(point)}
    elif sample.source == "generated":
        files = checked.files[sample.name]
        stages["generation"] = {"file": str(files[0].path)}
    else:
        name = "simulation" if sample.source == "simulated" else "reconstruction"
        paths = [str(each.path) for each in checked.files[sample.name]]
        stages[name] = {"executor": "files", "files": paths}
    if "simulation" in jobs:
        stages["simulation"] = {"executor": "ddsim", **options["simulation"]}
    if "reconstruction" in jobs:
        stages["reconstruction"] = {"executor": "k4run", **options["reconstruction"]}
    return stages


def _gun(point: Point) -> dict[str, object]:
    """The options of the gun that fires the particles of ``point``."""
    at = dict(point.coordinates)
    gun: dict[str, object] = {"particle": str(at["particle"])}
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


def _tasks(
    checked: Checked,
    candidates: Sequence[Candidate],
    samples: Mapping[Point, str],
    values: dict[Point, tuple[str, str, int]],
    made: _Places,
    use: str,
) -> tuple[tuple[Task, ...], dict[str, object]]:
    plan = checked.plan
    taken = dict.fromkeys(RESERVED_NAMES)  # a measurement called geometry is geometry.1
    tasks: list[Task] = []
    evaluators: dict[str, object] = {}
    drawn: list[dict[str, int]] = [{} for _ in candidates]
    for name, measured in plan.measurements.items():
        declared = measured.cls.k4opt
        bindings = tuple(
            _free(name.strip("_") or "x", taken, len(measured.runs) > 1, ".") for _ in measured.runs
        )
        settings = [settings_with(measured, each, checked.catalog) for each in candidates]
        texts: list[Mapping[str, Json]]
        texts = [{"given": json.dumps(each, sort_keys=True)} for each in settings]
        fixed = made.fixed(texts, ("evaluators", bindings))
        for binding, run in zip(bindings, measured.runs, strict=True):
            events = events_part(checked, measured, run, use)
            for each, seeds in zip(settings, drawn, strict=True):
                read = [
                    [seeds[of], metric, entry]
                    for key, points_ in run.inputs.items()
                    if not isinstance(declared.inputs[key], Events)
                    for of, metric, entry in sorted(values[point] for point in points_)
                ]
                what = [events, measurement_part(checked, measured, run, each), read]
                seeds[binding] = int(digest(what)[:15], 16)
            random = made.fixed([{"random": s[binding]} for s in drawn], ("evaluators", (binding,)))
            entries = measured.settings.entries(declared, name, measured.place)
            found = outputs_of(name, declared, (run,), measured.given, plan.outputs, entries)
            points = {key: found[f"{name}.{key}"].points for key in declared.metrics}
            for key, there in points.items():
                values.update({point: (binding, key, i) for i, point in enumerate(there)})
            tasks.append(Task(name, binding, run, points))
            given = {**fixed, **random}
            evaluators[binding] = _evaluator(checked, measured, run, samples, values, given)
    return tuple(tasks), evaluators


def _evaluator(
    checked: Checked,
    measured: Measured,
    run: Run,
    samples: Mapping[Point, str],
    values: Mapping[Point, tuple[str, str, int]],
    settings: Mapping[str, Json],
) -> dict[str, object]:
    """The evaluator that makes one ``run`` of ``measured``: what it reads, and which points these
    are (:mod:`k4opt.evaluation.hosted`)."""
    inputs: dict[str, object] = {}
    points: dict[str, object] = {}
    for key, given in run.inputs.items():
        part = measured.cls.k4opt.inputs[key]
        reads: dict[str, dict[str, str]] = {}
        there: list[dict[str, object]] = []
        places = places_of(measured.cls.k4opt, run, key)
        for i in order_of(checked, measured, run, key):
            point = given[i]
            if isinstance(part, Events):
                name = samples[point]
                reads[name] = {"sample": name, "stage": part.stage}
                at = written_at(point)
                there.append({"place": places[i], "of": name, "sample": point.sample, "at": at})
                continue
            binding, metric, entry = values[point]
            reads[binding] = {"evaluator": binding}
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
        inputs[f"in_{key}"] = list(reads.values())
        points[key] = there
    use = _section(checked.plan.document.data, "measurements", measured.name)["use"]
    return {
        "implementation": os.path.expandvars(str(use)),
        **({"inputs": inputs} if inputs else {"stage": None}),
        "settings": {"points": json.dumps(points), **settings},
    }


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
