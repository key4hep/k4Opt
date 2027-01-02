"""All that a study comes down to for one candidate: which events are made, and what is measured.

The plan is a graph. Each :class:`~k4opt.plan.inputs.Run` of a measurement names the points it
reads. A point of a sample needs the ``jobs`` of that point; a point of a metric needs the run of
its measurement. Making a plan imports the classes and opens no data.
"""

from __future__ import annotations

import os
import re
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

from k4opt.measurement import Measurement
from k4opt.measurement.declarations import Events, Results
from k4opt.measurement.errors import InconclusiveError, InvalidError
from k4opt.measurement.values import sample_at
from k4opt.plan.classes import measurement_class
from k4opt.plan.inputs import Output, Run, outputs_of, runs_of
from k4opt.plan.parameters import Parameters, Target, parameters_of
from k4opt.plan.search import Search, search_of
from k4opt.plan.settings import Settings, settings_of
from k4opt.study.document import Document
from k4opt.study.errors import Code, Place, StudyError
from k4opt.study.reading import List, Map, Raw
from k4opt.study.samples import MAX_POINTS, Point, Sample, Stage, check_events, samples_of

MADE_HERE = ("particle", "generated")
"""The sources of samples that k4Opt simulates."""


@dataclass(frozen=True, slots=True)
class Measured:
    """One measurement: its class, what the study gives it (``given``, its ``with:``), and each
    time it is made."""

    name: str
    place: Place
    cls: type[Measurement]
    given: Map
    settings: Settings
    runs: tuple[Run, ...]


@dataclass(frozen=True, slots=True)
class Plan:
    """What is done for each candidate of ``document``.

    ``measurements`` are in an order in which each comes after those it reads. ``jobs`` holds, for
    each point of a sample that something reads, the stages that k4Opt runs for it: none if its
    files hold all. ``unknown`` names the measurements that cannot be planned here, because their
    classes need what is not installed, and why. ``search`` says what decides, if the study is one.
    ``notes`` are what a reader may not expect.
    """

    document: Document
    samples: Mapping[str, Sample]
    parameters: Parameters
    measurements: Mapping[str, Measured]
    outputs: Mapping[str, Output]
    jobs: Mapping[Point, tuple[Stage, ...]]
    unknown: Mapping[str, str]
    search: Search | None
    notes: tuple[str, ...]

    @property
    def searches(self) -> tuple[Search, ...]:
        """The search, and the one inside, if there are any."""
        if self.search is None:
            return ()
        return (self.search,) if self.search.inner is None else (self.search, self.search.inner)

    @property
    def blocks(self) -> int:
        """How many times the events of a sample are needed, each time others."""
        return blocks_of(self.search)

    def jobs_of(self, runs: Collection[tuple[str, int]]) -> dict[Point, tuple[Stage, ...]]:
        """The ``jobs`` for the events that ``runs`` read, each the number of one of a
        measurement."""
        which = ((self.measurements[name].cls, self.measurements[name].runs[i]) for name, i in runs)
        found = _jobs(self.samples, which)
        return {point: found[point] for point in self.jobs if point in found}


def blocks_of(search: Search | None) -> int:
    return 1 if search is None else search.blocks


def plan_of(document: Document, most: int = MAX_POINTS) -> Plan:
    """The plan of ``document``, whose samples have at most ``most`` points each. Raises
    :class:`StudyError` for what cannot work for any candidate."""
    samples = samples_of(document, most)
    parameters = parameters_of(document)
    given = _section(document.data, "measurements")
    unknown: dict[str, str] = {}
    classes: dict[str, type[Measurement]] = {}
    for name in given:
        entry = _section(given, name)
        cls = measurement_class(str(entry["use"]), document.root, entry.places["use"])
        if isinstance(cls, str):
            unknown[name] = cls
        else:
            classes[name] = cls
    measurements: dict[str, Measured] = {}
    outputs: dict[str, Output] = {}
    notes: list[str] = []
    for name in _order(given, classes, unknown):
        cls, place, own = classes[name], given.places[name], _section(given, name, "with")
        settings = settings_of(name, cls.k4opt, own, place, parameters, document.root)
        runs, more = runs_of(name, cls.k4opt, own, place, samples, outputs, parameters)
        entries = settings.entries(cls.k4opt, name, place)
        outputs |= outputs_of(name, cls.k4opt, runs, own, outputs, entries)
        measurements[name] = Measured(name, place, cls, own, settings, runs)
        notes += [*more, *_check_class(measurements[name])]
    jobs = _jobs(samples, ((each.cls, run) for each in measurements.values() for run in each.runs))
    search = _search(document.data, outputs, measurements, unknown, parameters, document.root)
    _check_making(document.data, samples, jobs, measurements.values())
    _check_changes(document.data, samples, parameters, jobs)
    if not unknown:
        _check_effects(document.data, parameters, jobs, measurements.values())
        notes += _unused(samples, jobs)
    _check_blocks(samples, jobs, search)
    check_events(samples, jobs, blocks_of(search))
    notes += _notes(document.data, samples, parameters, jobs, measurements.values())
    return Plan(
        document,
        samples,
        parameters,
        measurements,
        outputs,
        jobs,
        unknown,
        search,
        tuple(dict.fromkeys(notes)),
    )


def _error(code: Code, message: str, place: Place, hint: str | None = None) -> StudyError:
    return StudyError(code, message, place, hint)


def _section(data: Raw, *keys: str) -> Map:
    """The mapping that ``keys`` lead to, empty if there is none."""
    for key in keys:
        data = data.get(key) if isinstance(data, Map) else None
    return data if isinstance(data, Map) else Map()


# --- the measurements -----------------------------------------------------------------------------


def _order(
    given: Map, classes: Mapping[str, type[Measurement]], unknown: dict[str, str]
) -> Iterator[str]:
    """The names of ``classes``, each after those whose results it reads. One that reads what is
    ``unknown`` becomes so itself."""
    reads = {name: _read_by(_section(given, name, "with"), cls) for name, cls in classes.items()}
    done = set[str]()

    def visit(name: str, chain: tuple[str, ...]) -> Iterator[str]:
        if name in chain:
            loop = " > ".join([*chain[chain.index(name) :], name])
            message = f"measurements read each other: {loop}"
            raise _error("input-invalid", message, given.places[name])
        if name in done or name in unknown:
            return
        for other in reads[name]:
            if other in classes:
                yield from visit(other, (*chain, name))
        done.add(name)
        if missing := next((other for other in reads[name] if other in unknown), None):
            unknown[name] = f"it reads {missing}"
        else:
            yield name

    for name in classes:
        yield from visit(name, ())


def _read_by(given: Map, cls: type[Measurement]) -> list[str]:
    """The measurements whose metrics ``cls`` is ``given``."""
    names: dict[str, None] = {}
    for key, part in cls.k4opt.inputs.items():
        if isinstance(part, Results) and key in given:
            raw = given[key]
            for item in raw if isinstance(raw, List) else [raw]:
                metric = item.get("metric") if isinstance(item, Map) else item
                names[str(metric).partition(".")[0]] = None
    return list(names)


def makes_of(
    measured: Measured, outputs: Mapping[str, Output]
) -> Iterator[tuple[str, tuple[Point, ...], int]]:
    """Each metric of ``measured``, with the points of the values that one run makes, and which
    run that is."""
    declared = measured.cls.k4opt
    entries = measured.settings.entries(declared, measured.name, measured.place)
    for i, run in enumerate(measured.runs):
        found = outputs_of(measured.name, declared, (run,), measured.given, outputs, entries)
        for key in declared.metrics:
            yield key, found[f"{measured.name}.{key}"].points, i


def _search(
    data: Map,
    outputs: Mapping[str, Output],
    measurements: Mapping[str, Measured],
    unknown: Mapping[str, str],
    parameters: Parameters,
    root: Path,
) -> Search | None:
    if "optimize" not in data:
        return None
    runs, makes = {}, {}
    without_events = set[str]()
    for name, measured in measurements.items():  # each after those it reads
        runs[name] = measured.runs
        for _, points, i in makes_of(measured, outputs):
            makes.update(dict.fromkeys(points, (name, i)))
        inputs = measured.cls.k4opt.inputs
        read = {
            makes[p][0]
            for run in measured.runs
            for of in run.inputs.values()
            for p in of
            if p in makes
        }
        if not any(isinstance(each, Events) for each in inputs.values()) and read <= without_events:
            without_events.add(name)
    return search_of(
        data, outputs, runs, makes, frozenset(without_events), unknown, parameters, root
    )


def _check_class(measured: Measured) -> Iterator[str]:
    """Ask the class itself whether what it is given fits together, with samples that have no
    events yet. A note if it reads what only a candidate or the detector can say."""
    if measured.cls.check is Measurement.check:
        return
    if measured.settings.open or not can_ask(measured) or any(unset(files_in(measured.given))):
        yield f"{measured.name}: whether its settings fit together is not checked here"
        return
    yield from ask(measured, measured.settings.known)


def can_ask(measured: Measured) -> bool:
    """Whether the class can be asked before anything is measured: not if it reads results, or the
    description of the detector."""
    declared = measured.cls.k4opt
    return not declared.geometry and not any(
        isinstance(each, Results) for each in declared.inputs.values()
    )


def ask(measured: Measured, settings: Mapping[str, Raw]) -> Iterator[str]:
    """Raise if the class refuses ``settings`` at a point where it is measured. A note if it needs
    what is not installed here."""
    cls, declared = measured.cls, measured.cls.k4opt
    for run in measured.runs:
        inputs = {}
        for name, points in run.inputs.items():
            samples = [sample_at(point) for point in points]
            inputs[name] = samples if declared.inputs[name].along else samples[0]
        try:
            cls(**settings, **inputs)
        except InconclusiveError:
            continue  # without events nothing can be told
        except ModuleNotFoundError as exc:
            why = f"it needs {exc.name}, which is not installed here" if exc.name else str(exc)
            yield f"{measured.name}: whether its settings fit together is not checked: {why}"
            return
        except (Exception, SystemExit) as exc:
            text = str(exc.args[0]) if isinstance(exc, KeyError) and exc.args else str(exc)
            if not isinstance(exc, TypeError | ValueError | InvalidError | KeyError):
                text = f"{type(exc).__name__}: {text}".removesuffix(": ")
            message = f"{measured.name}: {text.removeprefix(f'{cls.__name__}: ')}"
            raise _error("check-failed", message, measured.place) from exc


# --- the events -----------------------------------------------------------------------------------


def _jobs(
    samples: Mapping[str, Sample], runs: Iterable[tuple[type[Measurement], Run]]
) -> dict[Point, tuple[Stage, ...]]:
    needed: dict[Point, set[str]] = {}
    for cls, run in runs:
        for name, points in run.inputs.items():
            part = cls.k4opt.inputs[name]
            if isinstance(part, Events):
                for point in points:
                    needed.setdefault(point, set()).add(part.stage)
    jobs: dict[Point, tuple[Stage, ...]] = {}
    for point, stages in needed.items():
        source = samples[point.sample].source
        simulated: tuple[Stage, ...] = ("simulation",) if source in MADE_HERE else ()
        again = "reconstruction" in stages and source != "reconstructed"
        jobs[point] = (*simulated, "reconstruction") if again else simulated
    return jobs


def _check_blocks(
    samples: Mapping[str, Sample], jobs: Iterable[Point], search: Search | None
) -> None:
    """Raise if a search leaves no other events to measure what it selected."""
    for name in dict.fromkeys(point.sample for point in jobs) if blocks_of(search) > 1 else ():
        if samples[name].events is None:
            confirms = search is not None and search.confirm is not None
            why = "the best candidates are measured again" if confirms else "each search inside"
            why += " on new events" if confirms else " reads new events"
            message = f"{why}, and {name} "
            hint = "events_per_point:, at the top or in the sample; the new ones are those after"
            hint += "; or confirm: {candidates: 0}" if confirms else ""
            raise _error(
                "key-missing", f"{message}reads all of its files", samples[name].place, hint
            )


def _stages(jobs: Mapping[Point, tuple[Stage, ...]]) -> dict[str, tuple[Stage, ...]]:
    """What is run for any point of each sample."""
    stages: dict[str, dict[Stage, None]] = {}
    for point, needed in jobs.items():
        stages.setdefault(point.sample, {}).update(dict.fromkeys(needed))
    return {name: tuple(needed) for name, needed in stages.items()}


def _check_making(
    data: Map,
    samples: Mapping[str, Sample],
    jobs: Mapping[Point, tuple[Stage, ...]],
    measurements: Iterable[Measured],
) -> None:
    """Raise if the study does not say how the events are made that it needs."""
    for name, stages in _stages(jobs).items():
        sample = samples[name]
        made = "simulated" if "simulation" in stages else "reconstructed"
        if sample.source == "particle" and sample.events is None:
            message = f"nothing says how many events of {name} are simulated"
            hint = "events_per_point:, at the top or in the sample"
            raise _error("key-missing", message, sample.place, hint)
        if "reconstruction" in stages and "use" not in (sample.reconstruction or Map()):
            message = f"{name} is measured after its reconstruction, and nothing says which"
            hint = "reconstruction: the options file of k4run"
            raise _error("key-missing", message, sample.place, hint)
        if stages and "geometry" not in data:
            message = f"events of {name} are {made} here, and nothing says in which detector"
            raise _error("key-missing", message, sample.place, "geometry: the compact file")
        if stages and "seed" not in data:
            message = f"events of {name} are {made} here with random numbers, and seed: is missing"
            raise _error("key-missing", message, sample.place, "seed: 1, or any whole number")
    for measured in measurements:
        reads = bool(measured.cls.k4opt.geometry) or measured.settings.geometry
        if reads and "geometry" not in data:
            message = f"{measured.name} reads the detector, and nothing says which"
            raise _error("key-missing", message, measured.place, "geometry: the compact file")


# --- what the parameters change -------------------------------------------------------------------


def _varied_at(data: Map, name: str) -> Place | None:
    """Where the study says that the parameter ``name`` is varied."""
    search = _section(data, "optimize")
    blocks = (
        _section(data, "scan"),
        _section(search, "parameters"),
        _section(search, "inner", "parameters"),
    )
    return next((block.places[name] for block in blocks if name in block), None)


def _check_changes(
    data: Map,
    samples: Mapping[str, Sample],
    parameters: Parameters,
    jobs: Mapping[Point, tuple[Stage, ...]],
) -> None:
    """Raise for a parameter that would change events which are made already."""
    used = dict.fromkeys(point.sample for point in jobs)
    for name, parameter in parameters.each.items():
        for target in parameter.targets:
            if target.kind == "measurements":
                continue
            if not (parameter.moves or (target.of and parameter.known)):
                continue
            made = ("reconstructed",) + ("simulated",) * (target.kind != "reconstruction")
            for each in used if target.of is None else [target.of]:
                if samples[each].source in made:
                    message = (
                        f"{name} cannot change {each}: its events are already "
                        f"{samples[each].source}"
                    )
                    place = _varied_at(data, name) or parameter.place
                    raise _error("place-invalid", message, place, _only_for(target, used, each))


def _only_for(target: Target, used: Iterable[str], sample: str) -> str | None:
    if target.of is not None or target.kind == "geometry" or list(used) == [sample]:
        return None
    return f"to change it for other samples only: sets: samples.NAME.{target}"


def _check_effects(
    data: Map,
    parameters: Parameters,
    jobs: Mapping[Point, tuple[Stage, ...]],
    measurements: Iterable[Measured],
) -> None:
    """Raise for a parameter that is varied, and that nothing measured depends on."""
    detector = any(jobs.values()) or any(
        each.cls.k4opt.geometry or each.settings.geometry for each in measurements
    )

    def matters(target: Target) -> bool:
        if target.kind == "measurements":
            return True
        if target.kind == "geometry":
            return detector
        return any(
            target.kind in stages and target.of in (None, point.sample)
            for point, stages in jobs.items()
        )

    for name, parameter in parameters.each.items():
        if parameter.varied and not any(map(matters, parameters.reached(name))):
            place = _varied_at(data, name) or parameter.place
            message = f"{name} is varied, and no measurement depends on it"
            raise _error("parameter-invalid", message, place)


# --- notes ----------------------------------------------------------------------------------------

_VARIABLE = re.compile(r"\$\{?(\w+)")


def _unused(
    samples: Mapping[str, Sample], jobs: Mapping[Point, tuple[Stage, ...]]
) -> Iterator[str]:
    used = {point.sample for point in jobs}
    for name in samples:
        if name not in used:
            yield f"no measurement reads {name}, so its events are not made"


def _notes(
    data: Map,
    samples: Mapping[str, Sample],
    parameters: Parameters,
    jobs: Mapping[Point, tuple[Stage, ...]],
    measurements: Iterable[Measured],
) -> Iterator[str]:
    for name, parameter in parameters.each.items():
        reached = parameters.reached(name) if parameter.varied else ()
        only = " only" if any(target.kind != "measurements" for target in reached) else ""
        for of in dict.fromkeys(t.of for t in reached if t.kind == "measurements"):
            yield f"{name} changes what {of} measures, not{only} the detector"
    detector = _section(data, "geometry") if any(jobs.values()) else Map()
    paths = [str(detector.get("use", "")), *files_in(_section(detector, "with"))]
    paths += [path for measured in measurements for path in files_in(measured.given)]
    for name, stages in _stages(jobs).items():
        paths += samples[name].files
        if "simulation" in stages:
            paths += files_in(samples[name].simulation)
        if "reconstruction" in stages:
            how = samples[name].reconstruction or Map()
            paths += [str(how.get("use", "")), str(how.get("directory", "")), *files_in(how)]
    for variable in unset(paths):
        yield f"${variable} is not set here"


def files_in(raw: Raw) -> Iterator[str]:
    """The paths of all ``{file: ...}`` in ``raw``."""
    if isinstance(raw, Map) and raw.keys() == {"file"}:
        yield str(raw["file"])
    elif isinstance(raw, Map | List):
        for each in raw.values() if isinstance(raw, Map) else raw:
            yield from files_in(each)


def unset(paths: Iterable[str]) -> list[str]:
    """The variables in ``paths`` that are not set here."""
    names = dict.fromkeys(_VARIABLE.findall(" ".join(paths)))
    return [name for name in names if name not in os.environ]
