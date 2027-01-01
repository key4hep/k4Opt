"""How much a study runs: counted from its plan, before anything does."""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import cast

from k4opt.plan.inputs import meant, received, some
from k4opt.plan.parameters import Domain, Parameter, Target
from k4opt.plan.plan import Plan
from k4opt.plan.proposals import ranges_of
from k4opt.plan.search import Search, named
from k4opt.plan.settings import check_computed
from k4opt.strategy.grid import combinations
from k4opt.study.errors import StudyError
from k4opt.study.reading import Map
from k4opt.study.samples import MAX_POINTS, Point, Sample, Stage, identity
from k4opt.study.values import Interval, Quantity, Value


@dataclass(frozen=True, slots=True)
class Cost:
    """What all ``candidates`` of a study need together, if nothing is there yet: ``points`` that
    each of them is measured at, and the runs of ddsim and k4run. The same events in the same
    detector are simulated once, for candidates and for samples that differ only in their
    reconstruction. ``impossible`` candidates are beyond the limit of a formula, and cost nothing.
    A search inside each candidate measures up to ``inner`` more, on events of their own.
    ``events`` are simulated ones, without those of the samples ``uncounted``, whose number stands
    in their files only. ``notes`` are what is found out by looking at each candidate.

    For a search it is the most that it can cost."""

    candidates: int
    inner: int
    impossible: int
    points: int
    simulations: int
    events: int
    reconstructions: int
    uncounted: tuple[str, ...]
    notes: tuple[str, ...]


type _Options = frozenset[tuple[str, object]]
"""What changes a simulation, each option with its value."""


def cost_of(plan: Plan, most: int = MAX_POINTS) -> Cost:
    """The cost of ``plan``, a study of at most ``most`` candidates. Raises :class:`StudyError` if
    none of the candidates can be measured."""
    stages = {(point.sample, stage) for point, needed in plan.jobs.items() for stage in needed}
    changing = {key: _changing(plan, *key) for key in stages}
    inner = impossible = 0
    if (search := plan.search) is None:
        count, impossible, different, notes = _scanned(plan, changing, most)
        used = [_Used(plan.jobs, different)]
    else:
        count, inner, notes = _searched(plan, search, most)
        used = [_Used(plan.jobs, _differences(plan, changing, count, 1))]
        if search.inner is not None:  # its best is then measured like any other candidate
            jobs = plan.jobs_of(search.inner.deciding)
            used.append(_Used(jobs, _differences(plan, changing, count, inner)))
    simulated = [each for use in used for each in _simulated(plan, use, changing)]
    if search is not None and (note := _idle(plan, search)):
        notes.append(note)
    return Cost(
        candidates=count,
        inner=inner,
        impossible=impossible,
        points=len(plan.jobs),
        simulations=sum(count for count, _ in simulated),
        events=sum(count * events for count, events in simulated),
        reconstructions=sum(
            len(use.different[point.sample, "reconstruction"])
            for use in used
            for point, needed in use.jobs.items()
            if "reconstruction" in needed
        ),
        uncounted=tuple(
            dict.fromkeys(
                point.sample
                for point, needed in plan.jobs.items()
                if "simulation" in needed and plan.samples[point.sample].events is None
            )
        ),
        notes=tuple(notes),
    )


type _Changing = Mapping[tuple[str, Stage], tuple[str, ...]]
"""The parameters that change each stage of a sample."""

type _Different = Mapping[tuple[str, Stage], dict[tuple[Value | None, ...], None]]
"""The values that parameters have in some candidate, for each stage of a sample they change."""


@dataclass(frozen=True, slots=True)
class _Used:
    """The events of one use: the ``jobs`` that make them, and what differs between candidates."""

    jobs: Mapping[Point, tuple[Stage, ...]]
    different: _Different


def _simulated(plan: Plan, use: _Used, changing: _Changing) -> Iterator[tuple[int, int]]:
    """How often each point is simulated for ``use``, and how many events at a time."""
    made = {
        name: _made(plan, plan.samples[name], changing[name, "simulation"], found)
        for (name, stage), found in use.different.items()
        if stage == "simulation"
    }
    asked: dict[tuple[object, ...], dict[str, int]] = {}
    for point, stages in use.jobs.items():
        if "simulation" in stages:
            sample = plan.samples[point.sample]
            same = (identity(sample, point), sample.events)
            asked.setdefault(same, {})[sample.name] = sample.events or 0
    groups = dict.fromkeys(map(tuple, asked.values()))  # one set of options for many points
    together = {names: len(set().union(*(made[name] for name in names))) for names in groups}
    for names in asked.values():
        yield together[tuple(names)], next(iter(names.values()))


def _scanned(
    plan: Plan,
    changing: _Changing,
    most: int,
) -> tuple[int, int, _Different, list[str]]:
    """How many candidates there are, how many of them cannot be built, what differs between the
    others, and what is to be said."""
    different: dict[tuple[str, Stage], dict[tuple[Value | None, ...], None]]
    different = {key: {} for key in changing}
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
    return count, impossible, different, notes


def _searched(plan: Plan, search: Search, most: int) -> tuple[int, int, list[str]]:
    """How many candidates a search may propose, how many the one inside for each of them, and what
    is to be said."""
    _refuse_later(plan)
    counts, notes = [], list[str]()
    block = plan.document.data["optimize"]
    for each, level in zip(plan.searches, plan.parameters.levels, strict=True):
        assert isinstance(block, Map)
        sizes = _sizes(level)
        if each.strategy == "grid" and (name := next((n for n in sizes if not sizes[n]), None)):
            varied = block["parameters"]
            assert isinstance(varied, Map)
            message = f"a grid needs values of {name}, got {level[name]}"
            hint = "give a list, or add step:"
            raise StudyError("parameter-invalid", message, varied.places[name], hint)
        every = _product(sizes.values())
        counts.append(min(filter(None, (each.trials, every))))
        notes += _few(each.trials, every, level, each.strategy)
        block = block.get("inner")
    count, inner = (*counts, 0)[:2]
    if (total := count * (inner + 1)) > most:
        message = f"the search may measure {total:,} candidates, at most {most:,}"
        hint = f"if that is meant: --max-points {total}"
        raise StudyError("points-many", message, search.place, hint)
    return count, inner, notes


def _sizes(level: Mapping[str, Domain]) -> dict[str, int | None]:
    """How many values each parameter of ``level`` can have, ``None`` for any number."""
    return {name: combinations({name: each}) for name, each in ranges_of(level).items()}


def _differences(plan: Plan, changing: _Changing, count: int, inner: int) -> _Different:
    """What differs between ``count`` candidates of a search, each with ``inner`` values of what
    the search inside varies, if they differ as much as they can. A value is not known yet: a text
    that says which one it is stands for it."""
    sizes = [_sizes(level) for level in plan.parameters.levels]
    behind = {name: _behind(plan, name) for name in plan.parameters.each}
    different: dict[tuple[str, Stage], dict[tuple[Value | None, ...], None]] = {}
    for key, names in changing.items():
        found = different.setdefault(key, {})
        used = {root for name in names for root in behind[name]}
        outer, inside = (
            {n: s for n, s in (*level.items(),) if n in used} for level in (*sizes, {})[:2]
        )
        many = min(filter(None, (count, _product(outer.values()))))
        every = _product(inside.values())
        for i in range(min(filter(None, (count * inner, every and many * every)))):
            at = {**_digits(outer, i % many), **_digits(inside, i // many)}
            found[tuple(f"{n} {[at[root] for root in behind[n]]}" for n in names)] = None
    return different


def _digits(sizes: Mapping[str, int | None], number: int) -> dict[str, int]:
    """Which value each parameter has in the combination ``number``."""
    at, rest = {}, number
    for name, size in sizes.items():
        rest, at[name] = divmod(rest, size) if size else (rest, number)
    return at


def _few(
    trials: int | None, every: int | None, level: Mapping[str, Domain], strategy: str
) -> Iterator[str]:
    """What to say if a search has more trials than there are candidates."""
    if trials is None or every is None or trials <= every:
        return
    note = f"trials: {trials}, but there are only {every} candidates"
    for name, domain in level.items():
        if (
            not isinstance(domain, Interval)
            and len(domain) == 2
            and isinstance(domain[0], Quantity)
        ):
            low, high = domain
            note += f"; for all values in between, write {name}: {{min: {low}, max: {high}}}"
            note += " and search with optuna" if strategy == "grid" else ""
            break
    yield note


def _product(sizes: Iterable[int | None]) -> int | None:
    """How many combinations there are, ``None`` for any number."""
    sizes = list(sizes)
    return None if None in sizes else math.prod(filter(None, sizes))


def _behind(plan: Plan, name: str) -> tuple[str, ...]:
    """The varied parameters that ``name`` follows from, itself if it is one."""
    parameter = plan.parameters.each[name]
    if parameter.varied:
        return (name,)
    used = parameter.formula.names if parameter.formula else ()
    return tuple(dict.fromkeys(root for each in used for root in _behind(plan, each)))


def needed_again(plan: Plan) -> list[set[tuple[str, Stage]]]:
    """The events, by sample and stage, that a candidate which a search has not proposed yet may
    share with one that was measured; then those that one of the search inside may share with
    another of the same candidate. Not those that every parameter of the search changes, as none is
    measured twice, or one of any value, of which Optuna hardly ever proposes the same again."""
    once = set[str]()
    for search, level in zip(plan.searches, plan.parameters.levels, strict=False):
        once |= {name for name, size in _sizes(level).items() if size is None and not search.own}
    changing = {
        (sample, stage): {
            root for each in _changing(plan, sample, stage) for root in _behind(plan, each)
        }
        for sample, stage in {
            (p.sample, stage) for p, stages in plan.jobs.items() for stage in stages
        }
    }
    levels = [set(level) for level in plan.parameters.levels[: len(plan.searches)]]
    return [
        {
            key
            for key, names in changing.items()
            if names & level != level and not names & once & set().union(*levels[i:])
        }
        for i, level in enumerate(levels)
    ]


def _idle(plan: Plan, search: Search) -> str:
    """What to say if much of what is simulated for each candidate decides nothing."""
    needed = {
        point
        for name, i in search.deciding
        for points in plan.measurements[name].runs[i].inputs.values()
        for point in points
    }
    groups: dict[tuple[object, ...], list[Point]] = {}
    for point, stages in plan.jobs.items():
        if "simulation" in stages and (events := plan.samples[point.sample].events):
            groups.setdefault((identity(plan.samples[point.sample], point), events), []).append(
                point
            )
    total = sum(cast(int, events) for _, events in groups)
    idle = {key: points for key, points in groups.items() if not needed.intersection(points)}
    if not idle:
        return ""
    share = 100 * sum(cast(int, events) for _, events in idle) / total
    points_ = [point for points in idle.values() for point in points]
    whole = {point.sample for point in points_} - {
        point.sample for key, points in groups.items() if key not in idle for point in points
    }
    names = dict.fromkeys(p.sample if p.sample in whole else named(p) for p in points_)
    return (
        f"{share:.0f}% of the events of each candidate are read by no objective or constraint "
        f"({some(names)})"
    )


def _refuse_later(plan: Plan) -> None:
    """Raise for what a search may say, and this k4opt cannot do yet."""
    block = plan.document.data["optimize"]
    assert isinstance(block, Map)
    assert plan.search is not None
    confirm = block.get("confirm")
    if isinstance(confirm, Map) and confirm.get("candidates") == 0 and "events_factor" in confirm:
        message = "events_factor says nothing where no candidate is measured again"
        raise StudyError("keys-exclusive", message, confirm.places["events_factor"])
    if not isinstance(confirm, Map) or confirm.get("candidates") != 0:
        message = "the best candidates cannot be measured again on new events yet"
        place = block.places["confirm"] if "confirm" in block else plan.search.place
        raise StudyError("key-missing", message, place, "say so with confirm: {candidates: 0}")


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
    written = {f"simulation.{key}": meant(raw) for key, raw in sample.simulation.items()}
    places = [
        tuple(_places(plan.parameters.each[name], sample.name, "simulation")) for name in names
    ]
    made = set()
    for values in found:
        options = dict(written)
        for targets, value in zip(places, values, strict=True):
            if value is not None:
                given = {f"{t.kind}.{t.option}": received(value, t) for t in targets}
                options.update(given)
        made.add(frozenset(options.items()))
    return made
