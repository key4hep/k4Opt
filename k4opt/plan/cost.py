"""How much a study runs: counted from its plan, before anything does."""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterator
from dataclasses import dataclass

from k4opt.errors import ConfigError
from k4opt.plan.plan import Plan
from k4opt.study.errors import StudyError
from k4opt.study.samples import MAX_POINTS, Stage
from k4opt.study.values import Interval, Value


@dataclass(frozen=True, slots=True)
class Cost:
    """What all ``candidates`` of a study need together, if nothing is there yet: ``points`` that
    each of them is measured at, and the runs of ddsim and k4run. Candidates that differ only in
    their reconstruction share a simulation. ``impossible`` candidates are beyond the limit of a
    formula, and cost nothing. ``events`` are simulated ones, without those of the samples
    ``uncounted``, whose number stands in their files only."""

    candidates: int
    impossible: int
    points: int
    simulations: int
    events: int
    reconstructions: int
    uncounted: tuple[str, ...]


def cost_of(plan: Plan, most: int = MAX_POINTS) -> Cost:
    """The cost of ``plan``, a study of one candidate or a scan of at most ``most``."""
    if "optimize" in plan.document.data:
        raise ConfigError(f"{plan.document.name}: the cost of a search is not known yet")
    wanted = {(point.sample, stage) for point, stages in plan.jobs.items() for stage in stages}
    moving = {key: _moving(plan, *key) for key in wanted}
    different: dict[tuple[str, Stage], set[tuple[Value | None, ...]]]
    different = {key: set() for key in wanted}
    count = impossible = 0
    for chosen in candidates_of(plan, most):
        count += 1
        values, broken = plan.parameters.values(chosen)
        if broken:
            impossible += 1
            continue
        for key, names in moving.items():
            different[key].add(tuple(values.get(name) for name in names))
    simulations = events = reconstructions = 0
    uncounted: dict[str, None] = {}
    for point, stages in plan.jobs.items():
        if "simulation" in stages:
            times = len(different[point.sample, "simulation"])
            simulations += times
            each = plan.samples[point.sample].events
            events += times * (each or 0)
            if each is None:
                uncounted[point.sample] = None
        if "reconstruction" in stages:
            reconstructions += len(different[point.sample, "reconstruction"])
    return Cost(
        count, impossible, len(plan.jobs), simulations, events, reconstructions, tuple(uncounted)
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


def _moving(plan: Plan, sample: str, stage: Stage) -> tuple[str, ...]:
    """The parameters that change what ``stage`` makes of the events of ``sample``."""
    kinds = ("geometry", "simulation", "reconstruction")[: 2 + (stage == "reconstruction")]
    return tuple(
        name
        for name, parameter in plan.parameters.each.items()
        if parameter.moves
        and any(t.kind in kinds and t.of in (None, sample) for t in parameter.targets)
    )
