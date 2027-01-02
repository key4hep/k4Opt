"""How many events a candidate is evaluated on, and the seed of their random numbers: the
*statistics* of an evaluation, which a study states and a problem never does.

A problem says how the events of each of its samples are made (their stages); how many of them a
candidate is evaluated on, and from which seed, are a study's (``seed`` and ``events`` of a study
file, :mod:`k4opt.run`), so that a problem means the same whatever budget evaluates it.
:class:`Statistics` holds them; :func:`check_statistics` checks them against a problem:
``events`` for each sample that simulates its events (ddsim) or reads them from ``files``, and none
for another, and a ``seed`` wherever a stage that runs draws random numbers (ddsim,
k4run). Every evaluation of a candidate is made with concrete statistics
(:func:`k4opt.problem.candidate.configure`), never with ones the problem holds.

Seeds. A study gives one seed; each stage that draws random numbers gets one of its own from it,
what its sample's events are made from (the particle gun as the problem writes it, or the file
that holds them), its stage type and the replicate (:func:`stage_seed`). A *replicate* of a
candidate is the same candidate on other events: replicate 0 is the study's own, replicate
``r > 0`` gives each stage another seed of its stream. What that guarantees, and what not:

* the same seed, events, stage type and replicate give the same stage seed on every machine,
  whatever the sample or the study is called or wherever it is, whichever strategy proposed the
  candidate, however many workers run it and in which order;
* the replicates of one stage have distinct seeds, for replicates below :data:`REPLICATES`;
* two samples with the same gun or file have the same seeds, whatever else differs between them:
  one simulation serves both if they simulate alike (:mod:`k4opt.execution._reuse`), and the
  same particles start both if they do not;
* the seeds of other samples, and of different stages, are distinct only with high probability (a
  64-bit digest reduced modulo :data:`REPLICATES`), which nothing checks;
* distinct seeds start distinct pseudorandom streams; that those are statistically independent
  is a property of the program's generator, not one k4opt proves;
* the candidates of a study are evaluated with the same seeds (common random numbers): a particle
  gun gives them the same primaries, event by event (:func:`k4opt.ddsim.command.ddsim_arguments`),
  but two candidates whose geometry or options draw their random numbers otherwise do not see the
  same showers.

Seeds lie in ``[1, 2**31 - 1]``: within what ddsim draws itself when given none
(``--random.seed``) and what Gaudi's random engine and ``UniqueIDGenSvc`` take, and never 0,
which some engines read as "no seed".

The events of a generation file, or of the ``files`` of a simulation or reconstruction
(:mod:`k4opt.event_files`), are their own, whatever the seed. So a sample that reads them is
evaluated on ``N`` other events instead: replicate 0 on the first ``N``, replicate
``r`` on the ``N`` after ``r * N`` (:func:`first_event`), each simulated once and with the
replicate's seed. For samples that read one file, or the same files, ``r`` counts blocks of the
largest ``N`` among them, so that no replicate of one reads what another replicate of the other did.
No two replicates share an event, for the same ``events``, and a file holds only so many.

Whether a candidate can be evaluated on new events at all is a question of the workflow, not of
any seed a problem holds (it holds none): :func:`fixed_events` says why not, if a sample has no
stage that draws random numbers or reads others.
"""

from __future__ import annotations

import hashlib
import json
import posixpath
from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from k4opt import event_files
from k4opt.frozen import FrozenMap, thaw
from k4opt.problem._scans import named
from k4opt.problem.errors import ProblemConfigError
from k4opt.problem.models import ProblemSpec, Sample, Stage
from k4opt.problem.stages import executors
from k4opt.xrootd import is_url

REPLICATES = 2**31 - 1
"""How many replicates a candidate has (0 to ``REPLICATES - 1``), and the modulus of the seeds:
a prime, so that each replicate of a stage has a seed of its own (:func:`stage_seed`)."""

_STRIDE = 0x9E3779B1  # not a multiple of REPLICATES, so replicate -> seed is one-to-one


_GIVEN = ("seeds", "first")


@dataclass(frozen=True, slots=True)
class Statistics:
    """What a candidate is evaluated with: the number of ``events`` of each sample that simulates
    them, by sample name, and the ``seed`` every stage's seed derives from (``None`` for a
    problem none of whose stages draws random numbers). A study's (:mod:`k4opt.run`);
    checked against a problem by :func:`check_statistics`."""

    seed: int | None = None
    events: Mapping[str, int] = field(default_factory=lambda: FrozenMap({}))
    # the seed of each stage, by ``sample/stage``, instead of one derived from ``seed``, and the
    # first event that a sample reads of its files: whoever gives them makes no replicates
    seeds: Mapping[str, int] = field(default_factory=lambda: FrozenMap({}))
    first: Mapping[str, int] = field(default_factory=lambda: FrozenMap({}))

    def __post_init__(self) -> None:
        for name in ("events", "seeds", "first"):
            object.__setattr__(self, name, FrozenMap(getattr(self, name)))

    def to_dict(self) -> dict[str, object]:
        """What records hold of it: ``{"seed": …, "events": {sample: n}}``, and ``seeds`` and
        ``first`` if they are given."""
        data: dict[str, object] = {"seed": self.seed, "events": dict(self.events)}
        return data | {key: dict(getattr(self, key)) for key in _GIVEN if getattr(self, key)}

    @classmethod
    def of(cls, data: object) -> Statistics:
        """The statistics a record holds (:meth:`to_dict`), their form checked: a seed that is
        ``None`` or a non-negative integer, events that map sample names to positive integers.
        Raises :class:`~k4opt.problem.ProblemConfigError`; whether they fit a problem is
        :func:`check_statistics`'s."""
        if not isinstance(data, Mapping) or set(data) - {*_GIVEN} != {"seed", "events"}:
            raise ProblemConfigError(f"statistics must be {{seed, events}}, got {data!r}")
        seed, events = data["seed"], data["events"]
        if seed is not None:
            check_seed(seed, "seed")
        if not isinstance(events, Mapping):
            raise ProblemConfigError(f"events must map samples to numbers, got {events!r}")
        for sample, count in events.items():
            check_events(count, f"events.{sample}")
        seeds, first = (data.get(key, {}) for key in _GIVEN)
        for key, given in (("seeds", seeds), ("first", first)):
            if not isinstance(given, Mapping):
                raise ProblemConfigError(f"{key} must be a mapping, got {given!r}")
            for name, value in given.items():
                check_seed(value, f"{key}.{name}")
        return cls(seed, {str(sample): count for sample, count in events.items()}, seeds, first)


def check_seed(value: object, where: str) -> int:
    """``value`` as a seed: a non-negative integer (``True`` is none). Raises
    :class:`~k4opt.problem.ProblemConfigError` naming ``where``."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ProblemConfigError(f"{where}: must be a non-negative integer, got {value!r}")
    return value


def check_events(value: object, where: str) -> int:
    """``value`` as a number of events: a positive integer. Raises
    :class:`~k4opt.problem.ProblemConfigError` naming ``where``."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ProblemConfigError(f"{where}: must be a positive integer, got {value!r}")
    return value


def counted(sample: Sample) -> str | None:
    """The stage of ``sample`` that makes as many events as a study says (ddsim's simulation, or
    the one read from ``files``), ``None`` if none does: it has a generation file alone."""
    for name, stage in sample.stages.items():
        if stage.executor is not None and executors(name)[stage.executor].events:
            return name
    return None


def from_files(sample: Sample) -> str | None:
    """The stage of ``sample`` whose events are read from ``files``, ``None`` if none is."""
    return next((name for name, stage in sample.stages.items() if stage.is_source), None)


def seeded(sample: Sample) -> tuple[str, ...]:
    """The stages of ``sample`` that run and draw random numbers from a seed k4opt gives them
    (ddsim, k4run), in pipeline order."""
    return tuple(
        name
        for name, stage in sample.stages.items()
        if stage.executor is not None and executors(name)[stage.executor].seed
    )


def check_statistics(spec: ProblemSpec, statistics: Statistics) -> None:
    """Raise :class:`~k4opt.problem.ProblemConfigError` unless ``statistics`` fit ``spec``: events
    for each sample that simulates them and for no other, each a positive integer, and a seed
    (a non-negative integer) if a stage that runs draws random numbers, and none otherwise. The
    message names the study's key (``events.gamma``, ``seed``)."""
    points = {point for scan in spec.scans.values() for point in scan}
    names = named({**spec.scans, **{s: (s,) for s in spec.samples if s not in points}}) or "none"
    for sample, count in statistics.events.items():
        if sample not in spec.samples:
            raise ProblemConfigError(
                f"events.{sample}: the problem has no sample {sample!r}; its samples are {names}"
            )
        if counted(spec.samples[sample]) is None:
            given = [
                f"{name} {stage.file}"
                for name, stage in spec.samples[sample].stages.items()
                if stage.file is not None
            ]
            raise ProblemConfigError(
                f"events.{sample}: the sample simulates no events of its own: they are those of "
                f"its {', '.join(given) or 'stages'}; leave it out"
            )
        check_events(count, f"events.{sample}")
    missing = [
        name
        for name, sample in spec.samples.items()
        if counted(sample) is not None and name not in statistics.events
    ]
    if missing:
        maker = counted(spec.samples[missing[0]])
        for scan, made in spec.scans.items():  # said once, by the name that is written
            if set(made) <= set(missing):
                missing[missing.index(made[0])] = scan
                missing = [name for name in missing if name not in made]
        raise ProblemConfigError(
            f"events: how many events of {', '.join(missing)} each candidate is evaluated on "
            f"(the sample's {maker} makes them): N for every sample, or "
            f"{{{', '.join(f'{name}: N' for name in missing)}}}"
        )
    drawing = [f"{name}/{stage}" for name, s in spec.samples.items() for stage in seeded(s)]
    if statistics.seed is None and drawing:
        raise ProblemConfigError(
            f"seed: required, since {', '.join(drawing)} draw random numbers: every stage's seed "
            "derives from it"
        )
    if statistics.seed is not None:
        check_seed(statistics.seed, "seed")
        if not drawing:
            raise ProblemConfigError(
                "seed: no stage of the problem that runs draws random numbers; leave it out"
            )


def _held_in(sample: Sample) -> list[str]:
    """The files that hold the events of ``sample``, as the problem names them, without their
    detours (``./zh.hepmc``): those its simulation or reconstruction is read from, or its generation
    file; none for the particle gun's."""
    read = from_files(sample)
    if read is not None:
        written = event_files.texts(sample.stages[read].options)
        return [text if is_url(text) else posixpath.normpath(text) for text in written]
    generation = sample.stages.get("generation")
    if generation is None or generation.file is None:
        return []
    return [posixpath.normpath(generation.file)]


def block(spec: ProblemSpec, name: str, statistics: Statistics) -> int | None:
    """How many events of its generation file, or of its ``files``, each replicate of the sample
    ``name`` sets aside: the most that any sample reading the same is evaluated on; ``None`` for a
    sample whose events come from no such file."""
    files = _held_in(spec.samples[name])
    if not files or name not in statistics.events:
        return None
    return max(
        statistics.events[other]
        for other, sample in spec.samples.items()
        if other in statistics.events and _held_in(sample) == files
    )


def first_event(spec: ProblemSpec, name: str, statistics: Statistics, replicate: int) -> int | None:
    """The event of the generation file, or of the ``files``, of the sample ``name``, counted from
    0, that ``replicate`` starts at; ``None`` for the first, and for a sample whose events come from
    no such file."""
    if name in statistics.first:
        return statistics.first[name]
    size = block(spec, name, statistics)
    return None if replicate == 0 or size is None else replicate * size


def realize(
    stage: Stage, spec: ProblemSpec, name: str, statistics: Statistics, replicate: int = 0
) -> Stage:
    """``stage`` of the sample ``name`` of ``spec`` with the events and the seed of
    ``replicate`` that ``statistics`` give it, where its executor takes them (a stage given as a
    file takes neither); what it has no value for (statistics that do not fit the problem, a
    problem shown without a study) stays ``None``.
    :func:`k4opt.problem.candidate.configure` realizes every stage so, once the statistics are
    checked."""
    if stage.executor is None:
        return stage
    executor = executors(stage.type)[stage.executor]
    events = statistics.events.get(name) if executor.events else None
    first = first_event(spec, name, statistics, replicate) if executor.events else None
    seed = None
    if executor.seed and statistics.seed is not None:
        seed = statistics.seeds.get(f"{name}/{stage.type}")
        if seed is None:
            seed = stage_seed(statistics.seed, spec.samples[name], stage.type, replicate)
    return replace(stage, events=events, first_event=first, seed=seed)


def probing(spec: ProblemSpec) -> Statistics:
    """Statistics that fit ``spec``, for what makes no events of it (a reconstruction's dry run,
    which reads one empty event): one event of each sample that simulates them and the seed 0
    where a stage draws random numbers, so that every stage that draws them is given a seed, as
    it is when it runs. Never recorded: any seed is taken alike."""
    events = {name: 1 for name, sample in spec.samples.items() if counted(sample) is not None}
    drawing = any(seeded(sample) for sample in spec.samples.values())
    return Statistics(0 if drawing else None, events)


def events_of(sample: Sample) -> object:
    """What the events of ``sample`` are made from, as the problem writes it: the file that holds
    them (without its detours), or the list of several, or the options of its first stage (the
    particle gun; ``10`` and ``10.0`` alike), without the values a parameter sets: the seeds of all
    candidates are the same."""
    if files := _held_in(sample):
        return files if len(files) > 1 else files[0]
    gun = next(iter(sample.stages.values())).options
    return json.loads(json.dumps(thaw(gun)), parse_int=float)


def stage_seed(seed: int, sample: Sample, stage: str, replicate: int = 0) -> int:
    """The seed of the stage ``stage`` of ``sample`` (the problem's, not a candidate's) in
    replicate ``replicate`` of a study whose seed is ``seed``:
    ``1 + (base + replicate * K) mod M``, where ``M`` is :data:`REPLICATES` (a prime) and ``K`` a
    constant that is not a multiple of it, and ``base`` the first 8 bytes of the SHA-256 of
    ``["k4opt.seed", seed, events, stage]`` (canonical JSON, ``events`` what the sample's events
    are made from) modulo ``M``. In ``[1, 2**31 - 1]``; the same everywhere; one-to-one in
    ``replicate`` below ``M`` (``K`` has an inverse modulo the prime). See the module's docstring
    for what it does not guarantee."""
    text = json.dumps(
        ["k4opt.seed", seed, events_of(sample), stage], separators=(",", ":"), sort_keys=True
    )
    base = int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big") % REPLICATES
    return 1 + (base + replicate * _STRIDE) % REPLICATES


def fixed_events(spec: ProblemSpec) -> str | None:
    """Why the candidates of ``spec`` cannot be evaluated on new events (a replicate,
    :func:`k4opt.problem.candidate.check_replicate`), ``None`` if they can: every sample must
    simulate its events, those of the particle gun or of a generation file, or read them from
    ``files``; of either files a replicate reads others (:func:`first_event`). A sample of a
    generation file alone, which nothing simulates, is refused: it is always read whole."""
    for name, sample in spec.samples.items():
        if counted(sample) is None:
            return f"samples.{name} simulates no events, so every replicate would be the same"
    if not spec.samples:
        return "the problem makes no events (it has no samples)"
    return None
