"""How much a study runs: counted from its plan, before anything does."""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from decimal import Decimal

from k4opt.errors import ConfigError
from k4opt.measurement.values import NOWHERE
from k4opt.plan.parameters import Parameter, Target
from k4opt.plan.plan import Plan
from k4opt.plan.settings import check_computed
from k4opt.study.errors import StudyError
from k4opt.study.reading import Raw
from k4opt.study.samples import MAX_POINTS, Sample, Stage, identity
from k4opt.study.values import NUMBER, Interval, Quantity, Value, value_of


@dataclass(frozen=True, slots=True)
class Cost:
    """What all ``candidates`` of a study need together, if nothing is there yet: ``points`` that
    each of them is measured at, and the runs of ddsim and k4run. The same events in the same
    detector are simulated once, for candidates and for samples that differ only in their
    reconstruction. ``impossible`` candidates are beyond the limit of a formula, and cost nothing.
    ``events`` are simulated ones, without those of the samples ``uncounted``, whose number stands
    in their files only. ``notes`` are what is found out by looking at each candidate."""

    candidates: int
    impossible: int
    points: int
    simulations: int
    events: int
    reconstructions: int
    uncounted: tuple[str, ...]
    notes: tuple[str, ...]


type _Options = frozenset[tuple[str, Value]]
"""What changes a simulation, each option with its value."""


def cost_of(plan: Plan, most: int = MAX_POINTS) -> Cost:
    """The cost of ``plan``, a study of one candidate or a scan of at most ``most``. Raises
    :class:`StudyError` if none of the candidates can be measured."""
    if "optimize" in plan.document.data:
        raise ConfigError(f"{plan.document.name}: the cost of a search is not known yet")
    wanted = {(point.sample, stage) for point, stages in plan.jobs.items() for stage in stages}
    changing = {key: _changing(plan, *key) for key in wanted}
    different: dict[tuple[str, Stage], dict[tuple[Value | None, ...], None]]
    different = {key: {} for key in wanted}
    each = plan.parameters.each.values()
    computed: dict[str, dict[Value, None]]
    computed = {p.name: {} for p in each if p.formula is not None and p.moves}
    count = impossible = 0
    why = ""
    for chosen in candidates_of(plan, most):
        count += 1
        values, broken = plan.parameters.values(chosen)
        if broken:
            impossible += 1
            why = why or next(iter(broken.values()))
            continue
        for name, found in computed.items():
            found[values[name]] = None
        for key, names in changing.items():
            different[key][tuple(values.get(name) for name in names)] = None
    if impossible == count:
        message = f"no candidate can be built: {why}"
        raise StudyError("value-outside", message, plan.document.data.places["scan"])
    notes = [
        note
        for name, measured in plan.measurements.items()
        for note in check_computed(name, measured.cls.k4opt, computed, plan.parameters)
    ]
    made = {
        name: _made(plan, plan.samples[name], changing[name, stage], different[name, stage])
        for name, stage in wanted
        if stage == "simulation"
    }
    asked: dict[tuple[object, ...], dict[str, int]] = {}
    uncounted: dict[str, None] = {}
    for point, stages in plan.jobs.items():
        if "simulation" in stages:
            sample = plan.samples[point.sample]
            same = (identity(sample, point), sample.events)
            asked.setdefault(same, {})[sample.name] = sample.events or 0
            if sample.events is None:
                uncounted[sample.name] = None
    groups = dict.fromkeys(map(tuple, asked.values()))  # one set of options for many points
    together = {names: len(set().union(*(made[name] for name in names))) for names in groups}
    simulated = [(together[tuple(names)], *names.values()) for names in asked.values()]
    return Cost(
        candidates=count,
        impossible=impossible,
        points=len(plan.jobs),
        simulations=sum(count for count, *_ in simulated),
        events=sum(count * events for count, events, *_ in simulated),
        reconstructions=sum(
            len(different[point.sample, "reconstruction"])
            for point, stages in plan.jobs.items()
            if "reconstruction" in stages
        ),
        uncounted=tuple(uncounted),
        notes=tuple(notes),
    )


def candidates_of(plan: Plan, most: int = MAX_POINTS) -> Iterator[dict[str, Value]]:
    """What each candidate of a scan is given: every combination, the last parameter first. One
    without values for a study that varies nothing."""
    level = plan.parameters.levels[0] if plan.parameters.levels else {}
    domains = [() if isinstance(each, Interval) else each for each in level.values()]
    if (count := math.prod(map(len, domains))) > most:
        place = plan.document.data.places["scan"]
        message = f"the scan has {count:,} candidates, at most {most:,}"
        raise StudyError("points-many", message, place, f"if that is meant: --max-points {count}")
    for values in itertools.product(*domains):
        yield dict(zip(level, values, strict=True))


def _changing(plan: Plan, sample: str, stage: Stage) -> tuple[str, ...]:
    """The parameters that change what ``stage`` makes of the events of ``sample``."""
    return tuple(
        name
        for name, parameter in plan.parameters.each.items()
        if parameter.known and any(_places(parameter, sample, stage))
    )


def _places(parameter: Parameter, sample: str, stage: Stage) -> Iterator[Target]:
    """The options of ``stage`` or of what comes before it that ``parameter`` sets for
    ``sample``."""
    kinds = ("geometry", "simulation", "reconstruction")[: 2 + (stage == "reconstruction")]
    for target in parameter.targets:
        if target.kind in kinds and target.of in (None, sample):
            yield target


def _made(
    plan: Plan, sample: Sample, names: tuple[str, ...], found: Iterable[tuple[Value | None, ...]]
) -> set[_Options]:
    """What ``sample`` is simulated with in each candidate, whether the study writes it or a
    parameter sets it."""
    written: dict[str, Value] = {f"simulation.{k}": _meant(v) for k, v in sample.simulation.items()}
    places = [
        tuple(_places(plan.parameters.each[name], sample.name, "simulation")) for name in names
    ]
    made = set()
    for values in found:
        options = dict(written)
        for targets, value in zip(places, values, strict=True):
            if value is not None:
                given = {f"{t.kind}.{t.option}": _received(value, t) for t in targets}
                options.update(given)
        made.add(frozenset(options.items()))
    return made


def _meant(raw: Raw) -> Value:
    """``raw``, so that all ways to write the same are equal."""
    try:
        return value_of(raw, NOWHERE)
    except StudyError:
        return repr(raw)


def _received(value: Value, target: Target) -> Value:
    """What ``target`` receives for ``value``: the bare number, if it takes one."""
    if target.unit is None or not isinstance(value, Quantity):
        return value
    return Quantity(Decimal(repr(value.to(target.unit))), NUMBER, NUMBER)
