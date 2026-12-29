"""Internal: the ``samples`` of a problem document and the ``stages`` they share, parsed and
checked against each other and against the evaluators that measure them.

A stage is read in two phases. :func:`_samples` reads each one on its own, as the document
writes it; :func:`_check_options` checks its options as its executor would run them, once the
parameters are known: an option a parameter sets is not written in the stage but given by
every candidate, so it is pending, and the executor checks what the stage writes around it and
the value at each end of the parameter's domain written in (never stored)."""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Any

from k4opt.ddsim import check_gun_is_not_boosted
from k4opt.event_files import FILES
from k4opt.frozen import FrozenMap, Json
from k4opt.problem._fields import (
    _choice,
    _fail,
    _mapping,
    _seconds,
    _show,
    _text,
    _title,
)
from k4opt.problem._scans import Point, points, written_name
from k4opt.problem.errors import ProblemConfigError
from k4opt.problem.models import (
    STAGE_KEYS,
    EvaluatorSpec,
    Parameter,
    Sample,
    Stage,
    StageDestination,
    freeze,
)
from k4opt.problem.plan import TaskId, stage_task, varied
from k4opt.problem.stages import STAGE_TYPES, default_executor, executors, stage_reads
from k4opt.program import ProgramError

# lowercase, so that no two names differ only in case (run directories are named after them)
_SAMPLE_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")


_ABSENT = object()  # a key the document leaves out, unlike one written as null


def _shared_stages(raw: object) -> dict[str, Mapping[str, Any]]:
    """The top-level ``stages``: by stage type, what that stage of every sample starts from.

    Each is run by its ``executor`` (the stage type's default if it names none), read from
    ``files``, or given as a ``file``; whether it is complete is decided for each sample that takes
    it, once the sample's own keys are added."""
    m = _mapping(raw, "stages", STAGE_TYPES)
    if not m:
        raise _fail("stages", f"must name at least one stage: {', '.join(STAGE_TYPES)}")
    shared: dict[str, Mapping[str, Any]] = {}
    for name in STAGE_TYPES:
        if name not in m:
            continue
        path = f"stages.{name}"
        entry = _mapping(m[name], path, tuple(m[name]) if isinstance(m[name], Mapping) else ())
        others = [key for key in entry if key != "file"]
        if "file" in entry and others:
            raise _fail(path, f"a stage given as a file is not run, so it takes no {others}")
        shared[name] = entry
    return shared


@dataclass(frozen=True, slots=True)
class _Place:
    """Where the stage ``stage`` of the sample ``sample`` was written: in the sample (``own``),
    in the shared ``stages`` (the keys in ``shared``), or completed from both; of a sample made
    from ``values``, where each value it takes was written
    (:attr:`~k4opt.problem._scans.Point.written`)."""

    sample: str
    stage: str
    own: bool = True
    shared: frozenset[str] = frozenset()
    values: Mapping[str, str] = field(default_factory=lambda: FrozenMap({}))

    @property
    def path(self) -> str:
        """The stage, for messages: ``samples.zh.simulation (completing stages.simulation)``."""
        path = f"samples.{self.sample}.{self.stage}"
        if not self.shared:
            return path
        return f"{path} ({'completing' if self.own else 'from'} stages.{self.stage})"

    def key(self, key: str) -> str:
        """Where the key ``key`` of the stage was written."""
        if key in self.shared:
            return f"stages.{self.stage}.{key}"
        return f"samples.{self.sample}.{self.stage}.{key}"


def _samples(
    raw: object, shared: Mapping[str, Mapping[str, Any]]
) -> tuple[dict[str, Sample], dict[tuple[str, str], _Place], dict[str, tuple[str, ...]]]:
    """The ``samples`` mapping in the document's order, each sample's stages in pipeline order
    whatever the order of the document, where each stage was written, and the samples that the
    document writes under each name: itself, or one for each of the ``values`` its particle gun
    gives (:mod:`k4opt.problem._scans`).

    A sample takes each ``shared`` stage it does not define, and completes one it defines: its keys
    win, and a nested value replaces the shared one whole. A stage it defines with ``file``, with
    ``files`` or with another executor than the shared one's replaces the shared one."""
    m = _mapping(raw, "samples", tuple(raw) if isinstance(raw, Mapping) else ())
    if not m:
        raise _fail("samples", "must name at least one sample")
    samples: dict[str, Sample] = {}
    places: dict[tuple[str, str], _Place] = {}
    written: dict[str, tuple[str, ...]] = {}
    taken: set[str] = set()  # the shared stages some sample takes or completes
    for name, value in m.items():
        if not _SAMPLE_NAME.fullmatch(name):
            raise _fail(
                "samples",
                f"sample name {_show(name)} must start with a lowercase letter and hold only "
                "lowercase letters, digits and '_', at most 64 characters",
            )
        where = f"samples.{name}"
        stages = _mapping(value, where, ("title", *STAGE_TYPES, "properties"))
        entries: dict[str, tuple[Mapping[str, Any], _Place]] = {}
        # nothing before a stage read from files is run, so it takes no shared one
        read = [s for s in STAGE_TYPES if isinstance(stages.get(s), Mapping) and FILES in stages[s]]
        before = STAGE_TYPES[: STAGE_TYPES.index(read[-1])] if read else ()
        for stage in STAGE_TYPES:
            if stage not in stages and (stage not in shared or stage in before):
                continue
            own = stages.get(stage, _ABSENT)  # null is written, not absent
            entry, place = entries[stage] = _completed(name, stage, own, shared.get(stage))
            if place.shared:
                taken.add(stage)
        if not entries:
            raise _fail(where, f"must define its stages: {', '.join(STAGE_TYPES)}")
        properties: Mapping[str, Json] = {}
        if "properties" in stages:
            at, raw = f"{where}.properties", stages["properties"]
            # any JSON, which evaluators read and k4opt does not: a mapping with string keys
            frozen = freeze(_mapping(raw, at, tuple(raw) if isinstance(raw, Mapping) else ()), at)
            assert isinstance(frozen, Mapping)
            properties = frozen
        title = _title(stages, where)
        made: list[Sample] = []
        scanned: list[Point | None] = [*points(*_gun(entries))]
        for point in scanned or [None]:
            called, label = name, title
            if point is not None:
                called = f"{name}_{point.suffix}"
                label = title and f"{title} ({point.label})"
                if not _SAMPLE_NAME.fullmatch(called):
                    raise _fail(
                        where,
                        f"with its values, a sample is called {called}, which is over 64 "
                        f"characters: shorten {name}, or give fewer settings values",
                    )
            if called in samples or called in {*m, *(s.name for s in made)} - {name}:
                raise _fail(where, f"two samples would be called {called}; rename one")
            parsed: dict[str, Stage] = {}
            for stage, (entry, place) in entries.items():
                if point is not None and stage == "generation":
                    entry, place = point.generation, replace(place, values=point.written)
                parsed[stage] = _stage(where, place, entry)
                places[called, stage] = place
            made.append(Sample(called, parsed, properties, label))
        samples.update({sample.name: sample for sample in made})
        written[name] = tuple(sample.name for sample in made)
    for stage in shared:
        if stage not in taken:
            raise _fail(
                f"stages.{stage}",
                "is not used: every sample replaces it (file:, or another executor:); remove it, "
                "or let the samples that should complete it do so",
            )
    return samples, places, written


def _gun(
    entries: Mapping[str, tuple[Mapping[str, Any], _Place]],
) -> tuple[Mapping[str, Any], Callable[[str], str]]:
    """The generation of a sample as written, and where each of its keys was."""
    if "generation" not in entries:
        return {}, str
    generation, place = entries["generation"]
    return generation, place.key


def _completed(
    sample: str, stage: str, own: object, shared: Mapping[str, Any] | None
) -> tuple[Mapping[str, Any], _Place]:
    """The stage ``stage`` of the sample ``sample``: its ``own`` entry (``_ABSENT`` if it defines
    none), the ``shared`` one, or the shared one completed by its own, and where it came from."""
    if own is _ABSENT:
        assert shared is not None
        return shared, _Place(sample, stage, own=False, shared=frozenset(shared))
    path = f"samples.{sample}.{stage}"
    m = dict(_mapping(own, path, tuple(own) if isinstance(own, Mapping) else ()))
    if shared is None or "file" in m:
        return m, _Place(sample, stage)
    if {"executor", FILES} & m.keys() and _executor(stage, m) != _executor(stage, shared):
        return m, _Place(sample, stage)  # another executor: a stage of its own
    if "file" in shared:
        raise _fail(
            path,
            f"stages.{stage} gives a file, which takes no other keys; give the file in the samples "
            "that read it instead",
        )
    taken = frozenset(key for key in shared if key not in m)
    return {**shared, **m}, _Place(sample, stage, shared=taken)


def _executor(stage: str, m: Mapping[str, Any]) -> object:
    """What makes the ``stage`` written as ``m``: the executor it names, the one that reads the
    ``files`` it lists, or the stage type's default."""
    listed = FILES in m and FILES in executors(stage)
    return m.get("executor", FILES if listed else default_executor(stage))


def _study_owned(key: str, sample: str) -> str:
    """Why a problem's stage does not take ``key`` (``events``, ``first_event``, ``seed``) of
    ``sample``."""
    if key == "events":
        return (
            "how many events a candidate is evaluated on is a study's, not the problem's: write "
            f"events: {{{sample}: N}} in the study"
        )
    if key == "first_event":
        return (
            "k4opt chooses which events of a file are read: the first ones, or for a replicate "
            "those after them"
        )
    return (
        "the seed of the random numbers is a study's, not the problem's: write seed: N in the "
        "study, from which k4opt derives the seed of every stage that draws random numbers"
    )


def _stage(where: str, place: _Place, m: Mapping[str, Any]) -> Stage:
    """The stage at ``place`` of the sample at ``where`` (``samples.gamma``), from its keys
    ``m``: the sample's own, the shared ones, or both."""
    name, path = place.stage, place.path
    if "executor" in m and "file" in m:
        raise _fail(
            path,
            "needs one of 'executor' (k4opt runs it; the stage's default without either) and "
            "'file' (its output exists)",
        )
    if "file" in m and FILES in executors(name):
        raise _fail(
            place.key("file"),
            f"events that exist already are listed as files: write {name}: {{files: ...}}",
        )
    if "file" in m:
        others = [key for key in m if key != "file"]
        if others:
            raise _fail(path, f"a stage given as a file is not run, so it takes no {others}")
        return Stage(name, file=_text(m["file"], place.key("file")))
    allowed = executors(name)
    if "executor" in m:
        _choice(m["executor"], place.key("executor"), tuple(allowed))
    executor = str(_executor(name, m))
    for key in ("events", "first_event", "seed"):
        if key in m:
            raise _fail(place.key(key), _study_owned(key, place.sample))
    if "edits" in m:
        raise _fail(
            place.key("edits"),
            "is what parameters write into the files of the stage, each candidate its own "
            "(parameters.<name>.targets: {file, xpath}); a problem does not write it",
        )
    if "timeout" in m and allowed[executor].source:
        raise _fail(place.key("timeout"), "events read from files take no time limit; remove it")
    timeout = _seconds(m["timeout"], place.key("timeout")) if "timeout" in m else None
    raw = {key: value for key, value in m.items() if key not in STAGE_KEYS}
    try:
        options = freeze(raw, path)
    except ProblemConfigError as exc:  # its message starts with the stage: samples.g.simulation...
        raise ProblemConfigError(_relocated(str(exc), place, raw)) from exc
    assert isinstance(options, Mapping)
    return Stage(name, executor=executor, options=options, timeout=timeout)


def _relocated(message: str, place: _Place, options: Mapping[str, object]) -> str:
    """A ``message`` about an option of the stage at ``place`` that names the whole stage
    (``samples.g.simulation (from stages.simulation).physics.list: ...``), pointing at where
    the option was written."""
    for key in sorted(options, key=len, reverse=True):  # options may hold dots: physics.list
        prefix = f"{place.path}.{key}"
        if message.startswith(prefix) and message[len(prefix) : len(prefix) + 1] in (".", "[", ":"):
            return f"{place.key(key)}{message[len(prefix) :]}"
    return message


def _located(message: str, place: _Place, options: Mapping[str, Json]) -> str:
    """A ddsim ``message`` about the stage at ``place`` (``simulation.physics.list: ...``),
    pointing at where the option it names was written."""
    head, _, rest = message.partition(": ")
    for key, written in place.values.items():
        prefix = f"{place.stage}.{key}"
        if head == prefix or head.startswith((f"{prefix}.", f"{prefix}[")):
            head = f"{place.stage}.{written}{head[len(prefix) :]}"
            break
    if head == place.stage:
        return f"{place.path}: {rest}"
    for key in sorted(options, key=len, reverse=True):  # options may hold dots: physics.list
        prefix = f"{place.stage}.{key}"
        if head == prefix or head.startswith((f"{prefix}.", f"{prefix}[")):
            return f"{place.key(key)}{head[len(prefix) :]}: {rest}"
    return f"samples.{place.sample}.{message}"


def _check_options(
    samples: Mapping[str, Sample],
    places: Mapping[tuple[str, str], _Place],
    parameters: tuple[Parameter, ...],
) -> None:
    """The options of each stage that runs, as its executor checks them: as the problem writes
    them, with the options parameters set pending. Each value a study searches is checked when
    the study is read (:func:`k4opt.problem.domains.check_domains`), and each candidate's when it
    is evaluated."""
    for name, sample in samples.items():
        fired = "generation" in sample.stages and sample.stages["generation"].executor == "gun"
        for stage_name, stage in sample.stages.items():
            pending = frozenset(
                destination.option
                for parameter in parameters
                for destination in parameter.targets
                if isinstance(destination, StageDestination)
                and destination.stage == stage_name
                and name in destination.samples
            )
            place = places[name, stage_name]
            _check_stage(stage, place, pending=pending)
            if fired and stage.executor == "ddsim":
                _check_stage(stage, place, partial(check_gun_is_not_boosted, pending=pending))


def _check_stage(
    stage: Stage,
    place: _Place,
    check: Callable[[Mapping[str, Json]], None] | None = None,
    pending: Collection[str] = (),
) -> None:
    """The options of ``stage``, written at ``place``, by ``check``, or as its executor checks them
    without the ``pending`` ones. A stage given as a file has none."""
    if stage.executor is None:
        return
    try:
        if check is not None:
            check(stage.options)
        else:
            executors(place.stage)[stage.executor].options(stage.options, pending)
    except ProgramError as exc:  # its message starts with the stage: generation.particle
        raise ProblemConfigError(_located(str(exc), place, stage.options)) from exc


def _check_pipeline(
    samples: Mapping[str, Sample],
    written: Mapping[str, Sequence[str]],
    places: Mapping[tuple[str, str], _Place],
    evaluators: tuple[EvaluatorSpec, ...],
    parameters: tuple[Parameter, ...],
) -> None:
    """Each sample's stages fit together and fit the evaluators that measure it.

    Every stage an evaluator reads is defined in each sample it measures; a stage that runs has
    the stages it reads; no file stands in for a stage a parameter reaches (it was not made
    from the candidate, :func:`~k4opt.problem.plan.varied`); every sample is measured by an
    evaluator, and every stage of a sample is used, by an evaluator that measures it or by a
    stage that runs.
    """
    for evaluator in evaluators:
        reads_file = any(item.stage is not None for item in evaluator.reads)
        if evaluator.collections and evaluator.stage is None and not reads_file:
            raise _fail(
                f"evaluators.{evaluator.binding}.collections",
                "collections are those of the events an evaluator reads, and k4opt knows of none; "
                "add stage:, such as stage: simulation, if it reads events, or remove them",
            )
        for sample in evaluator.samples:
            if evaluator.stage not in samples[sample].stages:
                called = written_name(sample, written)
                raise _fail(
                    f"evaluators.{evaluator.binding}.stage",
                    f"sample {called} defines no {evaluator.stage} stage; add "
                    f"samples.{called}.{evaluator.stage}",
                )
    read: dict[str, list[str]] = {name: [] for name in samples}  # the stages roles read, by sample
    for evaluator in evaluators:
        for role, items in evaluator.roles.items():
            for item in items:
                if item.stage is None or item.sample is None:
                    continue
                stages = samples[item.sample].stages
                where = f"evaluators.{evaluator.binding}.inputs.{role}"
                called = written_name(item.sample, written)
                if item.stage not in stages:
                    raise _fail(
                        where,
                        f"sample {called} defines no {item.stage} stage; "
                        f"add samples.{called}.{item.stage}",
                    )
                executor = stages[item.stage].executor
                inside = None if executor is None else executors(item.stage)[executor].inside
                if inside is not None:
                    raise _fail(
                        where,
                        f"{item.label} is fired inside samples.{called}.{inside} and makes "
                        f"no file of its own; read samples.{called}.{inside} instead",
                    )
                read[item.sample].append(item.stage)
    reach = varied(samples, evaluators, parameters)
    for spec in samples.values():
        measuring = [e for e in evaluators if spec.name in e.samples]
        places_of = {stage: places[spec.name, stage] for stage in spec.stages}
        called = written_name(spec.name, written)
        _check_sample(spec, called, places_of, measuring, read[spec.name], reach)


def _check_sample(
    sample: Sample,
    called: str,
    places: Mapping[str, _Place],
    evaluators: list[EvaluatorSpec],
    read: list[str],
    reach: Mapping[TaskId, tuple[str, ...]],
) -> None:
    """The stages of one sample fit together and fit the ``evaluators`` that measure it and the
    stages of it that roles ``read``. The problem writes it as ``called``; ``places`` says where
    each stage was written, ``reach`` which parameters reach each task."""
    where, stages = f"samples.{called}", sample.stages
    for name, stage in stages.items():
        if stage.executor is None:
            continue
        if stage.is_source:
            before = list(stages)[: list(stages).index(name)]
            if before:
                raise _fail(
                    places[name].path,
                    "its events are read from files, so nothing before it is run: remove "
                    f"{' and '.join(before)} of this sample",
                )
            continue
        for need in stage_reads(name):
            if need not in stages:
                known = "file:" if FILES not in executors(need) else "files:"
                raise _fail(
                    places[name].path,
                    f"{name} reads {need}: add {where}.{need} with executor: "
                    f"{default_executor(need)}, or name the events that exist with {known}",
                )
    for name, stage in stages.items():
        varies = reach.get(stage_task(name, sample.name), ())
        if varies and (stage.is_source or stage.file is not None):
            raise _fail(
                places[name].key(FILES if stage.is_source else "file"),
                f"{', '.join(f'parameters.{p}' for p in varies)} reach this stage, but its files "
                "were not made from a candidate's values, so every candidate would measure the "
                f"same events; let an executor run the stage (to try an evaluator on an existing "
                f"file, use k4opt evaluate --input {sample.name}/{name}=FILE)",
            )
    if not evaluators and not read:
        raise _fail(
            where,
            ("" if called == sample.name else f"its {sample.name} ")
            + "is measured by no evaluator; list it in the samples of one, have an input read one "
            "of its stages, or remove it",
        )
    used: set[str] = set()

    def use(name: str) -> None:
        if name not in used:
            used.add(name)
            if stages[name].executor is not None and not stages[name].is_source:
                for need in stage_reads(name):
                    use(need)

    for evaluator in evaluators:
        assert evaluator.stage is not None  # an evaluator without a stage measures no sample
        use(evaluator.stage)
    for name in read:
        use(name)
    for name in stages:
        if name not in used:
            hint = ""
            if not places[name].own:
                hint = (
                    f"; every sample takes stages.{name}, so define {name} in the samples that "
                    "use it instead"
                )
            raise _fail(
                places[name].path,
                "is not used: no evaluator of the sample reads it, no input, and no stage that "
                f"runs{hint}",
            )
