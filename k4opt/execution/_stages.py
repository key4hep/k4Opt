"""Internal: how the pipeline stages of a sample run, each at most once per candidate.

What each stage type is (the stages it reads, its executors, its outputs) is
:mod:`k4opt.problem.stages`; how one runs is here, one runner by stage type (``_RUNNERS``). The
framework makes the stage an evaluator reads of each sample it measures, and the stages it
depends on, available and hands the evaluator the files of all of them as
``request.inputs[stage]``. However many evaluators read a stage of a sample, it runs once. An
evaluator therefore never builds a command, starts a tool or handles that tool's failures.

* a simulation or reconstruction read from ``files``: the events its candidate is evaluated on,
  copied into one file (:mod:`k4opt.event_files`), once for all candidates that read the same.
* ``generation``: the ``gun`` executor has no file of its own (``ddsim`` fires it); a
  generation given as a file (an event file such as HepMC) is checked, hashed and handed on as
  ``inputs["generation"]``.
* ``simulation``: ``ddsim`` on the prepared geometry. Its output, run or given, is checked to
  hold its events (the requested number, when it ran), so no evaluator has to.
* ``reconstruction``: a Gaudi job (``k4run``) on the prepared geometry and every event of the
  simulation, from a copy of the job's directory (:mod:`k4opt.execution._reconstruction`, with
  the job's dry runs).

Each stage of a candidate is one task (:mod:`k4opt.problem.plan`), whose work
:func:`make_stage` does in the task's own directory: a stage that fails blocks only the tasks
that read it. Each stage has named outputs (``events``); ``request.inputs[stage]`` is the main
one. The stages of a sample take their conditions from its
:class:`~k4opt.execution._conditions.StageContext`, never from the problem itself. A value a
parameter sets in a file of a stage that runs from a copy of a directory is found when the
session opens (:func:`resolve_edits`).

A file the caller supplies as ``inputs[stage]`` (``k4opt evaluate --input``) is authoritative:
that stage is not run, the stages that only it needs are not run either, and the file replaces
what the problem says. Unlike a ``file`` in the problem, it is recorded as ``supplied``: a
supplied stage that the parameters change was not made from the candidate.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath

from lxml import etree

from k4opt import event_files, k4run
from k4opt.ddsim import (
    FILE_OPTIONS,
    DdsimError,
    check_arguments,
    check_particle_gun,
    output_collections,
    simulate,
    threads,
)
from k4opt.errors import XmlError, is_file, is_io_failure
from k4opt.evaluation import EvaluationContractError, EvaluationFailed, count_events, ends_empty
from k4opt.execution._conditions import StageContext, StageOutcome, _program, provided_provenance
from k4opt.execution._files import inspected
from k4opt.execution._reconstruction import (
    _all_there,
    _check_reconstruction,
    _inspect_reconstruction,
    _job,
    _job_files,
    _run_reconstruction,
)
from k4opt.frozen import Json
from k4opt.geometry import Catalog
from k4opt.hashing import file_identity, readable_identity
from k4opt.problem.models import FileDestination, Parameter, Stage
from k4opt.problem.stages import (
    executors,
    graph,
    plan_stages,
    stage_output,
    stage_type,
)
from k4opt.xmlio import Location, identity, parse
from k4opt.xmlio import locate as locate_value


def _primaries(context: StageContext, given: Path | None) -> tuple[Json, Path | None]:
    """``(particle_gun, input_file)`` for ddsim: a generation file, given or supplied, wins."""
    if given is not None:
        return None, given
    generation = context.stages.get("generation")
    return (None if generation is None else generation.options), None


def _check_generation(context: StageContext, provided: Collection[str]) -> None:
    stage = context.stages.get("generation")
    if stage is None:
        raise EvaluationContractError(
            f"{context.where('generation')}: the sample has no generation stage to say where the "
            "particles come from"
        )
    if stage.executor is not None:
        check_particle_gun(stage.options, context.pending.get("generation", ()))


def _run_generation(
    context: StageContext, inputs: Mapping[str, Path], workdir: Path | None
) -> StageOutcome:
    # only a gun runs: a generation given as a file is not run
    return StageOutcome(provenance={"particle_gun": context.stages["generation"].options})


def _option_files(context: StageContext, options: Mapping[str, Json]) -> dict[str, Path]:
    """The files that ddsim options read, by option, as absolute paths."""
    return {
        key: context.path(value)
        for key, value in options.items()
        if key in FILE_OPTIONS and isinstance(value, str)
    }


def _check_simulation(context: StageContext, provided: Collection[str]) -> None:
    stage = context.stages.get("simulation")
    if stage is None or stage.executor is None:
        raise EvaluationContractError(
            f"{context.where('simulation')}: the sample has no simulation to run"
        )
    given = "generation" in provided or "generation" in context.files()
    particle_gun, input_file = _primaries(context, Path("generation") if given else None)
    try:
        check_arguments(
            # a study's, which each candidate is given with: one stands for them before any is
            events=1 if stage.events is None else stage.events,
            seed=stage.seed,
            particle_gun=particle_gun,
            input_file=input_file,
            options=stage.options,
            pending_gun=context.pending.get("generation", ()),
            pending_options=context.pending.get("simulation", ()),
        )
    except DdsimError as exc:
        raise DdsimError(f"samples.{context.sample}: {exc}") from None
    for key, path in _option_files(context, stage.options).items():
        if not is_file(path):  # a filesystem that cannot say raises: no file that is not there
            raise EvaluationContractError(
                f"{context.where('simulation')}.{key}: {path} is not a file"
            )


def _run_simulation(
    context: StageContext, inputs: Mapping[str, Path], workdir: Path | None
) -> StageOutcome:
    stage = context.stages["simulation"]
    assert stage.events is not None  # checked by _check_simulation
    assert workdir is not None  # a stage that writes files has one
    particle_gun, input_file = _primaries(context, inputs.get("generation"))
    files = _option_files(context, stage.options)
    read = {key: readable_identity(path) for key, path in files.items()}  # before ddsim does
    _all_there("simulation", {key: files[key] for key, identity in read.items() if not identity})
    run = simulate(
        compact=inputs["geometry"],
        workdir=workdir,
        events=stage.events,
        seed=stage.seed,
        particle_gun=particle_gun,
        input_file=input_file,
        first_event=stage.first_event,
        options={key: str(files[key]) if key in files else v for key, v in stage.options.items()},
        timeout=context.timeout,
        started=context.started,
        die_with_parent=context.die_with_parent,
        executable=context.executable("ddsim"),
        observe=context.observe,
    )
    # it ran in workdir, the stage's own directory, which the record names relative to the run
    provenance: dict[str, Json] = {
        "argv": run.argv,
        "returncode": run.returncode,
        "timeout": context.timeout,
    }
    error = run.error
    if files:
        recorded: dict[str, Json] = {}
        for key, path in files.items():
            identity = read[key]
            recorded[key] = {"path": str(path), **(identity or {})}
            now = readable_identity(path)
            if now is None:
                _all_there("simulation", {key: path})
            if now != identity:
                changed = f"{key}: {path} changed while ddsim ran; the record cannot say which"
                error = changed if error is None else f"{error}\n{changed}"
        provenance["files"] = recorded
    logs = {role: path for role, path in run.files.items() if role != "edm4hep"}
    outputs = {} if error is not None else {"events": run.output}
    return StageOutcome(
        outputs,
        logs,
        provenance,
        error,
        run.peak_memory_bytes,
        run.observed,
        run.trace,
        cwd=run.cwd,
        infrastructure=run.infrastructure,
    )


def _inspect_simulation(
    context: StageContext, path: Path, inputs: Mapping[str, Path]
) -> tuple[dict[str, Json], str | None]:
    """``(observations, error)`` for the EDM4hep file of the simulation stage."""
    try:
        # k4opt's own look: an unread file is no verdict, and one given to it (identified
        # just before) is known to be there
        given = "simulation" in context.supplied
        count = inspected(path, count_events, given=given)
        expected, _ = context.conditions("simulation")
        # ddsim ends well where its input file does, after one more event without particles: the
        # last it starts, so with threads one of the last that many it writes. Only a file that
        # ends one event early holds as many as were asked for
        ran_out = (
            "generation" in inputs
            and count == expected
            and inspected(
                path,
                lambda file: ends_empty(file, _simulation_cpus(context.stages["simulation"])),
                given=given,
            )
        )
    except EvaluationFailed as exc:
        return {}, str(exc)
    observed: dict[str, Json] = {"events_read": count}
    if expected is not None and count != expected:
        if "simulation" in context.supplied:  # never sliced: every event of it is read
            return observed, (
                f"{path.name} holds {count} events, but the study evaluates {expected} of "
                f"{context.sample}; to evaluate this file, give events: {{{context.sample}: "
                f"{count}}} in the study"
            )
        return observed, f"incomplete simulation: {count} of {expected} events in {path.name}"
    if count == 0:
        return observed, f"{path.name} contains no events"
    if ran_out:
        return observed, (
            f"one of the {count} events in {path.name} has no particles: {inputs['generation']} "
            "probably holds fewer events than were asked of it; lower events: in the study, or "
            "give a larger file"
        )
    return observed, None


def _simulation_cpus(stage: Stage) -> int:
    return threads(stage.options) if stage.executor == "ddsim" else 1


def _simulated_collections(stage: Stage, catalog: Catalog) -> list[str] | None:
    return sorted(output_collections(catalog.readouts)) if stage.executor == "ddsim" else None


@dataclass(frozen=True, slots=True)
class _Runner:
    """How a stage type runs: what checks that it can run in a context (``check``, given the
    stages the caller supplies), what runs it (``run``, given the files it reads and its
    directory), what checks its main output, whether it ran or was given (``inspect``, given the
    files the stage read, none if it was given), how many processors running a stage keeps busy
    (``cpus``), which collections it is expected to write for a geometry, if anything predicts
    them (``collections``), which files the problem names in a stage that runs, by where
    (``files``: ``physics.pdgfile``, ``directory/...``), and the directory it runs a private copy
    of, whose files a parameter may set values in (``root``: a reconstruction's ``directory``),
    ``None`` if it runs none; the labels of ``files`` name those as ``directory/<file>``."""

    check: Callable[[StageContext, Collection[str]], None]
    run: Callable[[StageContext, Mapping[str, Path], Path | None], StageOutcome]
    inspect: (
        Callable[[StageContext, Path, Mapping[str, Path]], tuple[dict[str, Json], str | None]]
        | None
    ) = None
    cpus: Callable[[Stage], int] = lambda stage: 1
    collections: Callable[[Stage, Catalog], list[str] | None] = lambda stage, catalog: None
    files: Callable[[StageContext, Stage], dict[str, Path]] = lambda context, stage: {}
    root: Callable[[StageContext, Stage], Path | None] = lambda context, stage: None


def _check_files(context: StageContext, provided: Collection[str]) -> None:
    (name,) = context.leaves()
    try:
        if context.event_files is None:  # nothing looked into them yet: whether they are there
            event_files.listed(event_files.texts(context.stages[name].options), context.path)
        elif not context.event_files:
            raise event_files.EventFilesError(
                "the session was not given its files (event_files); k4opt.optimization.evaluate "
                "and optimize find them"
            )
    except event_files.EventFilesError as exc:
        raise EvaluationContractError(f"{context.where(name)}.files: {exc}") from None


def _event_files(context: StageContext, stage: Stage) -> dict[str, Path]:
    files = context.event_files or ()
    return {f"files[{index}]": files[index].path for index, _, _ in context.read_from(stage.type)}


def _copy_events(
    context: StageContext, inputs: Mapping[str, Path], workdir: Path | None
) -> StageOutcome:
    (name,) = context.leaves()
    assert workdir is not None  # a stage that writes files has one
    files = _event_files(context, context.stages[name])
    read = {key: readable_identity(path) for key, path in files.items()}
    _all_there(name, {key: files[key] for key, identity in read.items() if not identity})
    provenance: dict[str, Json] = {}
    parts = []
    for index, first, stop in context.read_from(name):
        path = files[f"files[{index}]"]
        parts.append((path, first, stop))
        identity = read[f"files[{index}]"] or {}
        # its events first to stop - 1, counted from 0
        provenance[f"files[{index}]"] = {"path": str(path), **identity, "events": (first, stop)}
    provenance = {"files": provenance}
    output = workdir / "events.edm4hep.root"
    try:
        workdir.mkdir(parents=True)
        memory = event_files.copy_events(parts, output)
    except (OSError, event_files.EventFilesError) as exc:
        # each file was read before the study began, and every candidate needs these events: the
        # study stops
        return StageOutcome(
            provenance=provenance,
            error=f"its events could not be copied: {exc}",
            infrastructure=True,
        )
    return StageOutcome(
        {stage_output(name): output}, provenance=provenance, peak_memory_bytes=memory
    )


def _inspect_events(
    context: StageContext, path: Path, inputs: Mapping[str, Path]
) -> tuple[dict[str, Json], str | None]:
    (name,) = context.leaves()
    try:
        count = inspected(path, count_events, given=name in context.supplied)
    except EvaluationFailed as exc:
        return {}, str(exc)
    expected, _ = context.conditions(name)
    if count != expected:
        return {"events_read": count}, (
            f"{path.name} holds {count} events, but the study evaluates {expected} of "
            f"{context.sample}"
        )
    return {"events_read": count}, None


_FROM_FILES = _Runner(_check_files, _copy_events, _inspect_events, files=_event_files)

_RUNNERS: Mapping[str, _Runner] = {
    "generation": _Runner(_check_generation, _run_generation),
    "simulation": _Runner(
        _check_simulation,
        _run_simulation,
        _inspect_simulation,
        cpus=_simulation_cpus,
        collections=_simulated_collections,
        files=lambda context, stage: _option_files(context, stage.options),
    ),
    "reconstruction": _Runner(
        _check_reconstruction,
        _run_reconstruction,
        _inspect_reconstruction,
        files=_job_files,
        root=lambda context, stage: _job(context, stage)[1],
    ),
}


def _runner(name: str, stage: Stage | None) -> _Runner:
    """How ``stage``, of the type ``name``, runs."""
    return _FROM_FILES if stage is not None and stage.is_source else _RUNNERS[name]


@dataclass(frozen=True, slots=True)
class Resolved:
    """A value in a file of a stage of a sample that a parameter sets, as the session found it
    when it opened: the ``parameter``, the ``sample`` and ``stage``, where the value is and what
    it holds there (``location``), and the size and SHA-256 of the file it read (``source``)."""

    parameter: str
    sample: str
    stage: str
    location: Location
    source: Mapping[str, Json]

    @property
    def label(self) -> str:
        """The label of the file among the files the session identified
        (:func:`input_files`): ``samples.<sample>.<stage>.directory/<file>``."""
        return f"samples.{self.sample}.{self.stage}.directory/{self.location.file}"

    def to_dict(self) -> dict[str, Json]:
        """``{parameter, sample, stage, file, xpath, location, attribute, line, value}``: what
        the study identity says of it; the file's identity is among its inputs."""
        return {
            "parameter": self.parameter,
            "sample": self.sample,
            "stage": self.stage,
            **self.location.to_dict(),
        }


def resolve_edits(
    context: StageContext, name: str, targets: Sequence[tuple[Parameter, FileDestination]]
) -> tuple[Resolved, ...]:
    """Where each value of ``targets`` (each with its parameter) lies in the files of the stage
    ``name`` of ``context``'s sample, in their order: each file one of the directory the stage
    runs a private copy of, as the copy holds it (:func:`k4opt.k4run.job_files`), read once and
    parsed from what was read, and each expression landing on one value of its own
    (:func:`k4opt.xmlio.locate`). Raises :class:`EvaluationContractError`, naming the parameter,
    the stage, the file and the expression, for anything else, and for two that land on one value.
    ``context`` must have passed :func:`check_stages`."""
    stage = context.stages[name]
    where, sample = context.where(name), context.sample or ""
    root = _runner(name, stage).root(context, stage)
    if root is None:  # parse_problem refuses it: an executor that copies no directory
        raise EvaluationContractError(f"{where}: runs from no copy of a directory to edit")
    listed = k4run.job_files(root)
    read: dict[str, tuple[bytes, etree._ElementTree]] = {}
    found: list[Resolved] = []
    seen: dict[tuple[str, str, str | None], Resolved] = {}
    for parameter, destination in targets:
        at = f"parameters.{parameter.name}.targets.{name} ({where})"
        file = destination.file
        if file not in listed:
            close = ", ".join(sorted(f for f in listed if f.endswith(PurePosixPath(file).name)))
            hint = f"; files of that name: {close}" if close else ""
            raise EvaluationContractError(f"{at}: {file} is no file of {root}{hint}")
        if file not in read:
            try:
                data = listed[file].read_bytes()
                read[file] = (data, parse(data, file))
            except OSError as exc:
                if is_io_failure(exc):  # there, and the filesystem cannot give it: no contract
                    raise
                raise EvaluationContractError(f"{at}: {file} cannot be read: {exc}") from None
            except XmlError as exc:
                raise EvaluationContractError(f"{at}: {exc}") from None
        data, tree = read[file]
        try:
            location = locate_value(tree, file, destination.xpath)
        except XmlError as exc:
            raise EvaluationContractError(f"{at}: {exc}") from None
        resolved = Resolved(parameter.name, sample, name, location, identity(data))
        if location.key in seen:
            first = seen[location.key]
            what = location.location + (f"/@{location.attribute}" if location.attribute else "")
            raise EvaluationContractError(
                f"{at}: {destination.xpath!r} selects {what} in {file}, which "
                f"parameters.{first.parameter} sets already ({first.location.xpath!r})"
            )
        seen[location.key] = resolved
        found.append(resolved)
    return tuple(found)


def stage_cpus(name: str, stage: Stage) -> int:
    """How many processors running ``stage``, of the type ``name``, keeps busy: the threads of a
    simulation ddsim runs (``numberOfThreads``), one for anything else."""
    return _runner(name, stage).cpus(stage)


def expected_collections(name: str, stage: Stage, catalog: Catalog) -> list[str] | None:
    """The collections ``stage``, of the type ``name``, is expected to write for the geometry
    ``catalog``, sorted: for ddsim those of its readouts; ``None`` if nothing predicts them."""
    return _runner(name, stage).collections(stage, catalog)


def stage_logs(stage: str, directory: Path) -> dict[str, Path]:
    """The files besides its outputs (logs, the command) that ``stage`` left in its
    ``directory``, by role, as far as they exist: what a stage whose process died left."""
    files = {role: directory / name for role, name in stage_type(stage).logs.items()}
    return {role: path for role, path in files.items() if path.is_file()}


# podio reads EDM4hep written with ROOT (TTree or RNTuple) or SIO; other event files (HepMC, ...)
# are inputs of ddsim, not files an evaluator can read collections from
_PODIO_SUFFIXES = (".root", ".sio")


def no_edm4hep_file(
    context: StageContext, stage: str, supplied: Mapping[str, Path] | None = None
) -> str | None:
    """Why ``stage`` makes no EDM4hep file that an evaluator could read collections from,
    ``None`` if it does. A file the caller supplies or the problem gives must be one podio reads
    (``.root``, ``.sio``), not an event file such as HepMC; an executor that runs inside another
    stage (the gun, fired by ddsim) writes no file of its own."""
    path = (supplied or {}).get(stage) or context.files().get(stage)
    if path is not None:
        if path.suffix in _PODIO_SUFFIXES:
            return None
        readable = " or ".join(_PODIO_SUFFIXES)
        return (
            f"its file {path.name} is no EDM4hep file that podio reads ({readable}); read the "
            f"collections from a stage that writes one, such as {context.where('simulation')}"
        )
    spec = context.stages.get(stage)
    if spec is None or spec.executor is None:
        return None  # not defined: reported elsewhere
    inside = executors(stage)[spec.executor].inside
    if inside is None:
        return None
    return (
        f"executor {spec.executor!r} runs inside {context.where(inside)} and writes no file of "
        f"its own; read the collections from {context.where(inside)}, or give "
        f"{context.where(stage)} as a file"
    )


def check_stages(context: StageContext, *targets: str, provided: Collection[str] = ()) -> list[str]:
    """Raise if a stage of ``targets`` or one they need is unknown or cannot run in
    ``context``; return the plan.

    ``provided`` names the stages the caller supplies. A stage the problem gives as a file must
    exist. An option in ``context.pending`` is not missing: before any candidate, the stages are
    checked as they will be once a candidate gives it. Needs no geometry and starts nothing, so
    it can run before any file is prepared.
    """
    files = {name: path for name, path in context.files().items() if name not in provided}
    given = {*provided, *files}
    leaves = context.leaves()
    plan = plan_stages(*targets, provided=given, sources=leaves)
    for name in plan:
        _runner(name, context.stages.get(name)).check(context, given)
    for name, _ in graph(targets, {*given, *leaves}):
        if name in files and not is_file(files[name]):
            raise EvaluationContractError(
                f"{context.where(name)}.file: {files[name]} is not a file"
            )
    return plan


def input_files(
    context: StageContext, *targets: str, provided: Collection[str] = ()
) -> dict[str, Path]:
    """Every file the problem names that the stages of ``targets`` read, by where it is named.

    ``samples.<sample>.<stage>.file`` for a stage given as a file, ``….files[<n>]`` for each file
    its events are read from,
    ``samples.<sample>.<stage>.<option>`` for a file an executor option names
    (``samples.gamma.simulation.physics.pdgfile``). The stages in ``provided``, and those only
    they need, read none: the caller supplies their files.
    """
    files = {name: path for name, path in context.files().items() if name not in provided}
    named: dict[str, Path] = {}
    for name, _ in graph(targets, {*provided, *files, *context.leaves()}):
        stage = context.stages.get(name)  # each one is defined once check_stages() passed
        if name in files:
            named[f"{context.where(name)}.file"] = files[name]
        elif name not in provided and stage is not None and stage.executor is not None:
            options = _runner(name, stage).files(context, stage)
            named |= {f"{context.where(name)}.{key}": path for key, path in options.items()}
    return named


def run_stage(
    context: StageContext, stage: str, *, inputs: Mapping[str, Path], workdir: Path | None
) -> StageOutcome:
    """Run one ``stage`` in its own new directory ``workdir``; ``inputs`` holds the geometry and
    the main output of each stage it reads, by name."""
    return _runner(stage, context.stages.get(stage)).run(context, inputs, workdir)


def make_stage(
    context: StageContext,
    stage: str,
    *,
    inputs: Mapping[str, Path],
    workdir: Path | None,
    supplied: Path | None = None,
) -> tuple[StageOutcome, Path | None]:
    """Make ``stage`` available, the work of its task: ``(outcome, main output)``.

    A file the caller ``supplied`` stands in for the stage, then a ``file`` the problem gives
    (hashed: its size and SHA-256 are recorded); otherwise the stage runs (:func:`run_stage`).
    The main output, run or given, is then checked to hold what the stage promises (the requested
    events of a simulation). ``outcome.error`` says why the stage cannot be read; the main output
    is ``None`` then, and for a stage that gives no file (a particle gun).

    ``context`` must already have passed :func:`check_stages`; the preflight of a candidate does
    that before any file is prepared. It is not checked again here: a missing file is then a
    failed stage, not a contract error.
    """
    output = stage_output(stage)
    inspect = _runner(stage, context.stages.get(stage)).inspect
    path = context.files().get(stage)
    if supplied is not None:
        outcome = StageOutcome({output: supplied}, provenance=provided_provenance(supplied))
    elif path is not None:
        try:
            outcome = StageOutcome(
                {output: path}, provenance={"file": str(path)} | file_identity(path)
            )
        except OSError as exc:
            # a file that is not there is the problem's; one that is, and cannot be read now,
            # the filesystem's
            outcome = StageOutcome(
                provenance={"file": str(path)},
                error=f"cannot read {path}: {exc}",
                infrastructure=is_io_failure(exc),
            )
    elif (unfound := context.unfound(_program(context, stage))) is not None:
        outcome = StageOutcome(error=unfound)  # not looked for again: no record would name it
    else:
        outcome = run_stage(context, stage, inputs=inputs, workdir=workdir)
    main = outcome.outputs.get(output)
    if outcome.error is not None or main is None or inspect is None:
        return outcome, None if outcome.error is not None else main
    observed, error = inspect(context, main, inputs if path is None and supplied is None else {})
    provenance = {**outcome.provenance, **observed}
    outcome = replace(outcome, provenance=provenance, error=error)
    return outcome, None if error is not None else main
