"""Internal: the work of one task, done from a description that holds no local object.

What a task does is the same wherever it runs: in the process that coordinates the candidates,
in a worker process of the same machine, or (later) in a batch job. :func:`execute_task` is that
work, for each kind of task: it materializes the candidate's geometry, makes a stage of a sample
(:func:`~k4opt.execution._stages.make_stage`), or calls an evaluator and checks what it returned.
It reads nothing of the session that coordinates it: whatever it needs comes in the description
of the task (:mod:`k4opt.execution._tasks`), the root of the candidate's workspace on the
machine that runs it and the :class:`~k4opt.execution._tasks.Observations` taken of the files
its reads made, which it checks before and after it runs.
"""

from __future__ import annotations

import contextlib
import os
import time
import traceback
from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from pathlib import Path

from k4opt.errors import MACHINE, K4OptError, exists, is_dir, is_io_failure
from k4opt.evaluation import (
    Artifact,
    CandidateRejected,
    EvaluationContractError,
    EvaluationFailed,
    EvaluationInvalid,
    EvaluationRequest,
    EvaluationResult,
    EvaluatorProtocol,
    ReaderUnavailable,
    RoleInput,
    Status,
    available_collections,
    collection_types,
    collections_stage,
    declared_collections,
    result_from,
)
from k4opt.evaluation.base import Values
from k4opt.evaluation.declaration import Collection as Declared
from k4opt.execution._conditions import StageOutcome
from k4opt.execution._files import (
    Made,
    Tree,
    artifacts,
    inspected,
    local,
    local_artifact,
    portable,
    portable_artifact,
    unless_read_lost,
)
from k4opt.execution._instances import (
    _Bound,
    _instance,
    check_kept_nothing,
    held_by_class,
)
from k4opt.execution._stages import make_stage
from k4opt.execution._tasks import (
    Measuring,
    Observations,
    Output,
    SessionContext,
    TaskOutcome,
    TaskSpec,
)
from k4opt.execution.errors import (
    EnvironmentLossError,
    InfrastructureLossError,
    LostError,
    ProvenanceError,
    RunError,
    UnexplainedLossError,
    UnfencedLossError,
    as_loss,
)
from k4opt.frozen import Json, thaw
from k4opt.geometry import GeometryError, GeometryIOError, GeometrySource, ResolvedOverride
from k4opt.hashing import Stat, stat_of
from k4opt.problem.contract import check_result
from k4opt.problem.plan import GEOMETRY, Kind, TaskId
from k4opt.problem.stages import stage_output
from k4opt.program import crashed
from k4opt.program import ended as how_ended
from k4opt.record.results import DONE, PeakMemory, declined
from k4opt.software.observe import covered, identity, observe
from k4opt.software.reads import Opened, below, inputs, reading
from k4opt.usercode import code_of, imported_elsewhere, raised, read_at_import

LOG_NAME = "evaluator.log"
"""The file in an evaluation's own directory that holds what its evaluator prints."""


def candidate_externals(
    compact: str, output_root: Path, own_refs: bool, externals: Mapping[str, Json]
) -> dict[str, dict[str, Json]]:
    """What the external references of a candidate's geometry, made in ``output_root``, read that
    those of the session's (``externals``) do not: a ``ref`` the candidate changes (``own_refs``)
    can name another file (``${CAD}/other.stl``)."""
    if not own_refs:
        return {}
    try:
        now = GeometrySource(compact, root=output_root).external_files()
    except GeometryIOError:
        raise  # a file that cannot be read now: the filesystem's, not the geometry's
    except GeometryError as exc:
        raise RunError(f"geometry: {exc}") from exc
    opened = thaw(externals)
    assert isinstance(opened, dict)
    return {ref: entry for ref, entry in now.items() if content(entry) != content(opened.get(ref))}


def content(entry: object) -> Json:
    """What an external reference reads (:func:`~k4opt.geometry.includes.external_files`),
    without where the files are: the same files in another snapshot read alike."""
    if not isinstance(entry, Mapping):
        return None
    return {key: value for key, value in entry.items() if key != "path"}


def execute_task(
    context: SessionContext,
    spec: TaskSpec,
    root: Path | None,
    seen: Observations,
    bound: _Bound | None = None,
    output: Output | None = None,
) -> tuple[TaskOutcome, Observations]:
    """Do the work of the task ``spec`` in the workspace whose directory is ``root`` here
    (``None``: the candidate has no directory, so no task of it writes).

    ``seen`` holds the stats taken of the files the task's reads made, which it checks before and
    after it runs. An evaluation creates its one instance of the implementation ``bound`` to it
    and calls it, both within ``output`` of its own directory if given (a worker process points
    the evaluator's output at a log there), so that creating it counts as the task's work.
    Returns what the task left behind and the stats of what it made. Raises what the work of the
    task raises: a geometry that cannot be made, an
    :class:`~k4opt.evaluation.EvaluationContractError` for an instance that cannot be created or
    a result that breaks the evaluation contract, or any exception of an evaluator other than
    :class:`~k4opt.evaluation.EvaluationFailed` and :class:`~k4opt.evaluation.EvaluationInvalid`.
    The outcome holds the time and the peak memory of this process while it did the task, the
    creation of its instance included, and the peak memory of the program a stage ran.
    """
    began, measuring = time.perf_counter(), _reset_peak()
    outcome, observed = _run_task(context, spec, root, seen, bound, output, began)
    program = None if outcome.memory is None else outcome.memory.program
    process = _process_peak() if measuring else None
    return replace(outcome, memory=PeakMemory(process, program)), observed


_STATUS = Path("/proc/self/status")
_CLEAR_REFS = Path("/proc/self/clear_refs")


def _reset_peak() -> bool:
    """Start this process's peak resident memory afresh, at what it holds now (Linux); whether
    it could."""
    try:
        _CLEAR_REFS.write_text("5")  # 5: reset the peak RSS (proc(5))
    except OSError:
        return False
    return True


def _process_peak() -> int | None:
    """This process's peak resident memory in bytes since :func:`_reset_peak` (``VmHWM``)."""
    try:
        lines = _STATUS.read_text().splitlines()
    except OSError:
        return None
    for line in lines:
        if line.startswith("VmHWM:"):
            value, unit = line.split()[1:3]
            return int(value) * 1024 if unit == "kB" else None
    return None


def _run_task(
    context: SessionContext,
    spec: TaskSpec,
    root: Path | None,
    seen: Observations,
    bound: _Bound | None,
    output: Output | None,
    began: float,
) -> tuple[TaskOutcome, Observations]:
    kind = spec.task.id.kind
    if kind is Kind.EVALUATOR:
        # an evaluator's own errors are its own, an OSError too: only k4opt's work around its
        # call (the files it reads checked and looked into, its directory and its log, what it
        # returned hashed) is told from it there, each where it is done
        assert bound is not None
        return _evaluation(context, spec, root, seen, bound, began, output)
    try:
        if kind is Kind.GEOMETRY:
            return _geometry(context, spec, root, began)
        return _stage(context, spec, root, seen, began)
    except (OSError, GeometryIOError, ReaderUnavailable) as exc:
        # k4opt's own work on files and processes (no code of the problem's runs here): where
        # the machine, its filesystem or its software fails it, that says nothing about the
        # candidate (the geometry component says so itself: a geometry that is wrong never
        # raises a GeometryIOError)
        raise as_loss(exc, spec.task.id.label) from exc


def _since(started: float) -> float:
    return time.perf_counter() - started


def _own(spec: TaskSpec, root: Path | None) -> Path | None:
    """Where the task writes here: its attempt's own directory in the workspace ``root``."""
    own = spec.own
    return None if root is None or own is None else root / own


def _whatinputs(summary: Mapping[str, Json]) -> list[str]:
    """The undeclared files a stage read that could not be identified when it ended: changed
    while it ran (or gone since), so no record could say what it read, and no later candidate
    could be compared with it. A directory listed while it changed is not one: another stage's
    first ``__pycache__`` changes the directory it is in; it only keeps the output from being
    reused (:meth:`k4opt.software.Footprint.changes`)."""
    undeclared = summary.get("undeclared")
    entries = undeclared.items() if isinstance(undeclared, Mapping) else ()
    return [path for path, then in entries if then is None and not is_dir(path)]


def _declared(provenance: Mapping[str, Json]) -> list[Path]:
    """The files a stage's provenance says it was given by the problem (``files``: those a ddsim
    option names, a reconstruction's job and data), which its signature identifies."""
    files = provenance.get("files")
    entries = files.values() if isinstance(files, Mapping) else ()
    return [
        Path(path)
        for entry in entries
        if isinstance(entry, Mapping) and isinstance(path := entry.get("path"), str)
    ]


def _change(change: ResolvedOverride) -> dict[str, Json]:
    """What a record says of an attribute the geometry changed: where it is, and its text before
    and after."""
    return {
        "target": change.target,
        "file": change.file,
        "locator": change.locator,
        "attribute": change.attribute,
        "old_value": change.old_value,
        "new_value": change.new_value,
    }


def _geometry(
    context: SessionContext, spec: TaskSpec, root: Path | None, began: float
) -> tuple[TaskOutcome, Observations]:
    task, work, own = spec.task.id, spec.geometry, _own(spec, root)
    if work is None:
        return TaskOutcome(task, DONE), Observations()
    if work.given is not None:
        # every simulation of every sample reads these files: watched like what a stage made
        tree = Tree.of(own) if own is not None and is_dir(own) else None
        # an input the caller gave: named by its absolute path, even inside the workspace
        given = Path(os.path.abspath(work.given))
        outcome = TaskOutcome(task, DONE, output=given, elapsed_seconds=_since(began))
        return outcome, _tree_observed(tree)
    source, catalog = context.source, context.catalog
    assert source is not None
    assert root is not None
    assert own is not None
    # materialize() validates the location (not inside the geometry source) before it creates
    # the workspace's directory, so a rejected location leaves nothing behind
    try:
        snapshot = source.materialize(work.overrides, own, catalog=catalog)
    except BaseException:
        with contextlib.suppress(OSError):
            root.rmdir()  # created by the failed attempt; only removed while empty
        raise
    refs = any(change.attribute == "ref" and change.changed for change in snapshot.changes)
    try:
        externals = candidate_externals(
            source.compact, snapshot.output_root, refs, context.externals
        )
    except RunError as exc:
        raise RunError(f"{exc} (the candidate in {root} was not recorded)") from None
    provenance: dict[str, Json] = {
        "fingerprint": snapshot.fingerprint,
        "compact": portable(snapshot.compact_path, root).as_posix(),
        "manifest": portable(snapshot.manifest_path, root).as_posix(),
        "source_root": str(snapshot.source_root),
        # each attribute the candidate's parameters set, with the parameter that sets it
        "changes": tuple(
            {"parameter": parameter, **_change(c)}
            for parameter, c in zip(work.parameters, snapshot.changes, strict=True)
            if parameter is not None
        ),
        # each attribute the problem's geometry.set writes for every candidate, if it writes any
        **(
            {
                "set": tuple(
                    _change(c)
                    for parameter, c in zip(work.parameters, snapshot.changes, strict=True)
                    if parameter is None
                )
            }
            if None in work.parameters
            else {}
        ),
        "externals": context.externals,
        "candidate_externals": externals,
        "candidate_files": snapshot.manifest["added"],
    }
    tree = Tree.of(own) if is_dir(own) else None
    outcome = TaskOutcome(
        task,
        DONE,
        output=portable(snapshot.compact_path, root),
        provenance=provenance,
        elapsed_seconds=_since(began),
        own_refs=refs,
    )
    return outcome, _tree_observed(tree)


def _tree_observed(tree: Tree | None) -> Observations:
    """What is observed of the geometry a task made: the stat and the SHA-256 of each file."""
    return Observations() if tree is None else Observations(tree=tree.stats, hashes=tree.hashes)


def reads(spec: TaskSpec, root: Path | None, seen: Observations) -> tuple[list[str], list[str]]:
    """The files the task reads that are not there where it runs, and those that changed since
    they were made: the reference of each, or for the geometry its path below the task
    (``geometry/compact/ECalBarrel.xml``). A file whose stat is another here than where it was
    made is unchanged if it holds the same bytes. One look at each file decides which
    (:meth:`~k4opt.execution._files.Made.look`), so that a file which goes between two
    looks is never taken for one that changed. Where a task runs is not always where its files
    were made (a job of a batch system, on a filesystem its machine shares): a file that machine
    does not see, yet or at all, says nothing about the file, and nothing about the candidate.
    The files it is given to read (``spec.inputs``: made by a task, or supplied) count too.
    Raises :class:`OSError` if the filesystem cannot say."""
    missing: list[str] = []
    changed: list[str] = []
    if spec.tree is not None and seen.tree is not None:
        tree = Tree(local(spec.tree, root), seen.tree, seen.hashes)
        for name, look in tree.looks().items():
            (missing if look == "gone" else changed).append(f"{GEOMETRY.label}/{name}")
    gone: set[Path] = set()
    for artifact in spec.watched:
        made = Made(local_artifact(artifact, root), seen.made[artifact.ref])
        look = made.look()
        if look == "gone":
            missing.append(artifact.ref)
            gone.add(made.artifact.path)
        elif look == "changed":
            changed.append(artifact.ref)
    for name, path in _given(spec, root):
        if path not in gone and not exists(path):
            missing.append(f"{name} ({path})")
    return missing, changed


def _given(spec: TaskSpec, root: Path | None) -> list[tuple[str, Path]]:
    """What a task is given to read, each named as a message names it: its inputs (made by a
    task, or supplied); for a combined evaluator, what every item of each of its roles reads
    (several samples may fill one role); and the data its problem gives an evaluator (files,
    or directories of them). Each of them once, however many times it is given."""
    given = [(f"its input {name}", path) for name, path in _inputs(spec, root).items()]
    for role, items in spec.roles.items():
        for item in items:
            for name, artifact in item.artifacts.items():
                who = "/".join(part for part in (role, item.sample, item.binding, name) if part)
                given.append((f"its input {who}", local_artifact(artifact, root).path))
    if spec.request is not None:
        given += [(f"its data {name}", path) for name, path in spec.request.data.items()]
    once: dict[Path, str] = {}
    for name, path in given:
        once.setdefault(path, name)
    return [(name, path) for path, name in once.items()]


def _not_there(label: str, refs: Sequence[str]) -> InfrastructureLossError:
    return InfrastructureLossError(
        f"{label}: {', '.join(refs)} not there where the task ran (a filesystem that did not "
        "show what was made on another machine): no verdict on the candidate"
    )


def _changed_before(refs: Sequence[str]) -> str:
    return f"not run: {', '.join(refs)} changed after it was made"


def _opened(
    outcome: StageOutcome, opened: frozenset[str] | None, required: bool, label: str
) -> StageOutcome:
    """``outcome`` with whether its program opened each file k4opt prepared for it (``opened``:
    the paths it opened, ``None`` if that is not known): ``edited.<file>.opened``, ``True``,
    ``False`` or ``None``. A file a complete trace says it never opened fails the stage: the
    values set in it reached nothing, so every candidate that differs only in them would measure
    the same. One of which that is not known, if it is ``required`` (the session observes files),
    says nothing of the candidate: where the stage ran could not trace its program (no ``strace``
    there), an :class:`~k4opt.execution.errors.EnvironmentLossError`, or its trace is incomplete,
    an :class:`~k4opt.execution.errors.InfrastructureLossError` (``label`` names the task); the
    attempt is lost, and runs again. Only a session told to observe less leaves it unknown, and
    says so."""
    edited = outcome.provenance.get("edited")
    assert isinstance(edited, Mapping)
    said = {
        file: None if opened is None else str(path) in opened
        for file, path in outcome.prepared.items()
    }
    provenance = {
        **outcome.provenance,
        "edited": {
            file: {**found, "opened": said[file]}
            for file, found in edited.items()
            if isinstance(found, Mapping)
        },
    }
    unopened = [file for file, was in said.items() if was is False]
    unknown = [file for file, was in said.items() if was is None] if required else []
    error = outcome.error
    if unopened and error is None:
        paths = ", ".join(str(outcome.prepared[file]) for file in unopened)
        error = (
            f"the program never opened {paths}, in which k4opt set the values the parameters give "
            "it: they had no effect. Does the job read its settings from the directory it runs "
            "in, or from where they were copied?"
        )
    elif unknown and error is None:
        paths = ", ".join(str(outcome.prepared[file]) for file in unknown)
        what = (
            f"{label}: whether its program opened {paths}, in which k4opt set the values the "
            "parameters give it, is not known"
        )
        if outcome.observed != "files":  # the session's level, not this machine's
            raise EnvironmentLossError(
                f"{what}: where it ran, its program could not be traced (no strace on PATH, "
                "one that may not trace there, or no directory for its traces); the session "
                "observes files"
            )
        observed = outcome.provenance.get("observed")
        why = observed.get("problem") if isinstance(observed, Mapping) else None
        raise InfrastructureLossError(f"{what}: its trace is incomplete ({why or 'no footprint'})")
    return replace(outcome, provenance=provenance, error=error)


def _changed_during(refs: Sequence[str]) -> str:
    return f"{', '.join(refs)} changed while it ran, so the record cannot say what it read"


def _inputs(spec: TaskSpec, root: Path | None) -> dict[str, Path]:
    return {name: local(path, root) for name, path in spec.inputs.items()}


def _stage(
    context: SessionContext, spec: TaskSpec, root: Path | None, seen: Observations, began: float
) -> tuple[TaskOutcome, Observations]:
    task, own = spec.task.id, _own(spec, root)
    assert task.sample is not None
    missing, changed = reads(spec, root, seen)
    if missing:
        raise _not_there(task.label, missing)
    if changed:
        return TaskOutcome(task, Status.FAILED, _changed_before(changed)), Observations()
    # as its candidate configures them, the program it runs stopped at the task's time limit
    stages = replace(
        context.contexts[task.sample].configured(spec.stages),
        timeout=spec.timeout,
        observe=context.observe,
    )
    inputs = _inputs(spec, root)
    since = time.time_ns()  # what changed from now on need not be what it read
    try:
        outcome, main = make_stage(
            stages, task.name, inputs=inputs, workdir=own, supplied=spec.supplied
        )
    except LostError as exc:  # its file cannot be looked into here, for now
        raise type(exc)(f"{task.label}: {exc}") from None
    if outcome.infrastructure:
        # its program never ran, or what it left could not be kept or read: the machine's or
        # its filesystem's doing, no verdict on the candidate
        raise InfrastructureLossError(f"{task.label}: {outcome.error}")
    returncode = outcome.provenance.get("returncode")
    if isinstance(returncode, int) and not crashed(returncode):
        # killed from outside (the kernel out of memory, a batch system): no verdict on the
        # candidate; its logs stay in the attempt's directory, which nobody accepts
        raise UnexplainedLossError(
            f"{task.label}: its program {how_ended(returncode)}, which k4opt did not do; its "
            f"logs are in {own}"
        )
    if "argv" in outcome.provenance and own is not None:  # it ran a program
        declared = [*inputs.values(), *_declared(outcome.provenance), *stages.files().values()]
        summary, footprint, opened = observe(
            outcome.trace,
            outcome.observed,
            directory=own,
            own=[p for p in (root, spec.tree, own) if p is not None] + declared,
            local=context.local,
            since=since,
            watched=list(outcome.prepared.values()),
            cwd=outcome.cwd,
        )
        artifacts = dict(outcome.artifacts)
        if footprint is not None:
            artifacts["footprint"] = footprint
        outcome = replace(
            outcome,
            artifacts=artifacts,
            provenance={**outcome.provenance, "observed": summary},
        )
        if outcome.prepared:
            outcome = _opened(outcome, opened, context.observe == "files", task.label)
        unknown = _whatinputs(summary)
        if unknown and outcome.error is None:
            # another program wrote it meanwhile, whatever the candidate: no verdict on it
            raise InfrastructureLossError(
                f"{task.label}: {_changed_during(unknown)} (if it changes all the time and does "
                "not matter to the result, --observe libraries leaves it out)"
            )
    error = outcome.error
    made: dict[str, Artifact] = {}
    stats: dict[str, Stat] = {}
    if error is None and main is not None and spec.task.given is None:
        name = stage_output(task.name)  # made in its directory: hashed once, now
        try:
            file = Made.file(task, name, main, hashed=True)
        except FileNotFoundError as exc:  # it said it made it, and did not: the stage's
            error, main = f"cannot read its output: {exc}", None
        except OSError as exc:  # there, and not read: the filesystem's, for now
            raise InfrastructureLossError(
                f"{task.label}: its output {main} cannot be read: {exc.strerror or exc}"
            ) from None
        else:
            made[name] = portable_artifact(file.artifact, root)
            stats[file.artifact.ref] = file.stat
    missing, changed = reads(spec, root, seen)
    if missing:  # no longer seen where it ran: no saying what it read, and no verdict
        raise _not_there(task.label, missing)
    if changed and error is None:
        error, main, made, stats = _changed_during(changed), None, {}, {}
    return TaskOutcome(
        task,
        DONE if error is None else Status.FAILED,
        error,
        None if main is None else portable(main, root),
        {role: portable(path, root) for role, path in outcome.artifacts.items()},
        outcome.provenance,
        _since(began),
        made=made,
        memory=PeakMemory(program=outcome.peak_memory_bytes),
    ), Observations(made=stats)


def _evaluation(
    context: SessionContext,
    spec: TaskSpec,
    root: Path | None,
    seen: Observations,
    bound: _Bound,
    began: float,
    output: Output | None = None,
) -> tuple[TaskOutcome, Observations]:
    """An evaluator created and called once on the files the task reads, which all succeeded,
    and the artifacts it made, hashed once, when it returns.

    An evaluator whose stage's file lacks a collection it declares (or holds it with another type),
    or reads a file that changed since its task made it, gets a ``failed`` result saying so and is
    neither created nor called; a diagnostic whose ``check`` rejected the candidate
    (``spec.declined``) gets an ``invalid`` one. Its own directory is created first, then its
    instance within ``output``, then it is called; ``call_seconds`` is the time of the call alone. A
    file it reads that changes during the call fails it too: the record could not say what it read.
    A :class:`~k4opt.evaluation.CandidateRejected` it raises breaks the contract: a candidate is
    rejected in ``check`` alone, before anything of it runs.
    """
    task = spec.task.id
    measuring = context.evaluations[task]
    request = asked(spec, root)

    def ended(result: EvaluationResult) -> tuple[TaskOutcome, Observations]:
        """A result of an evaluator that was not called."""
        _check_result(context, task, measuring, result)
        return TaskOutcome(
            task, result.status, result.message, elapsed_seconds=_since(began), result=result
        ), Observations()

    def watched() -> list[str]:
        """The files it reads that changed (:func:`reads`); one that is not there where it
        runs, or a filesystem that cannot say, is no change of them, and no failure of an
        evaluator."""
        try:
            missing, changed = reads(spec, root, seen)
        except OSError as exc:
            raise InfrastructureLossError(
                f"{task.label}: the files it reads cannot be checked: {exc.strerror or exc}"
                + (f" ({exc.filename})" if exc.filename else "")
            ) from None
        if missing:
            raise _not_there(task.label, missing)
        return changed

    if spec.declined is not None:  # a diagnostic whose check() rejected the candidate
        return ended(EvaluationResult.invalid(declined(spec.declined)))
    changed = watched()
    if changed:
        return ended(EvaluationResult.failed(_changed_before(changed)))
    # every file it is given to read, with the SHA-256 of those a task made
    made_as: dict[Path, str | None] = {path: None for _, path in _given(spec, root)}
    made_as |= {local_artifact(a, root).path: a.sha256 for a in spec.watched}
    try:
        error = collection_error(bound.implementation, request, context.listed, made_as)
    except LostError as exc:  # its stage's file cannot be looked into here, for now
        raise type(exc)(f"{task.label}: {exc}") from None
    if error is not None:
        return ended(EvaluationResult.failed(error))
    workdir = _own(spec, root)
    if workdir is not None:
        try:
            workdir.mkdir(parents=True)
        except OSError as exc:  # never called: the run directory's failure, not its verdict
            raise UnfencedLossError(
                f"{task.label}: cannot create evaluator directory {workdir}: {exc.strerror or exc}"
            ) from None
    request = replace(request, workdir=workdir)
    surrounding = contextlib.nullcontext() if output is None or workdir is None else output(workdir)
    started, held = None, {}
    try:
        # what its __init__ prints goes where its evaluate() prints
        with surrounding, reading() as opened:
            held = held_by_class(bound.implementation)
            evaluator = _instance(bound)
            started = time.perf_counter()
            logged = None if output is None or workdir is None else portable(workdir, root)
            answer = _called(bound, evaluator, request, logged)
            result = result_from(evaluator, answer, measuring.declaration)
    except (EvaluationFailed, EvaluationInvalid) as exc:
        # k4opt's EDM4hep reader, which the evaluator read with, cannot be loaded here or was
        # failed by the filesystem: the machine's failure, never the evaluator's verdict on the
        # candidate. Any other verdict is the evaluator's own
        unless_read_lost(exc, task.label, made_as)
        if isinstance(exc, EvaluationFailed):
            result = EvaluationResult.failed(str(exc))
        else:
            result = EvaluationResult.invalid(str(exc))
    except OSError as exc:
        if exc.errno not in MACHINE:  # a mistake of the evaluator's, or a file that is not there
            raise
        raise InfrastructureLossError(
            f"{task.label}: the machine failed its evaluator: {exc.strerror or exc}"
            + (f" ({exc.filename})" if exc.filename else "")
        ) from exc
    except CandidateRejected as exc:
        raise EvaluationContractError(
            f"evaluator {bound.entry.binding!r}: evaluate() rejected the candidate ({exc}); a "
            "candidate is rejected in check() alone, before anything of it runs: end an "
            "evaluation that found it unusable with self.invalid('...')"
        ) from exc
    assert started is not None  # an instance that cannot be created raises
    elapsed = time.perf_counter() - started
    check_kept_nothing(bound, held)  # whatever its verdict: the next one runs all the same
    _check_result(context, task, measuring, result)
    made = artifacts(task, result, workdir)
    besides = _read_besides(context, spec, root, bound, opened, made_as)
    changed = watched()
    if changed:  # what it returned stays, as diagnostics of a failed result
        result = EvaluationResult.failed(
            _changed_during(changed),
            result.measurements,
            artifacts=result.artifacts,
            provenance=result.provenance,
        )
    returned = {name: portable(path, root) for name, path in result.artifacts.items()}
    return TaskOutcome(
        task,
        result.status,
        result.message,
        elapsed_seconds=_since(began),
        made={name: portable_artifact(file.artifact, root) for name, file in made.items()},
        provenance={"observed": {"undeclared": dict(besides)}} if besides else {},
        result=replace(result, artifacts=returned),
        workdir=None if workdir is None else portable(workdir, root),
        call_seconds=elapsed,
    ), Observations(made={file.artifact.ref: file.stat for file in made.values()})


def _called(
    bound: _Bound, evaluator: EvaluatorProtocol, request: EvaluationRequest, logged: Path | None
) -> EvaluationResult | Values:
    """What ``evaluator`` returns for ``request``. An exception that is a mistake in it (none of
    those that are a verdict, nor k4opt's own or the filesystem's) is an
    :class:`EvaluationContractError` that says the line of its code it came through; its traceback
    goes where the evaluator prints: its log in ``logged``, the terminal if that is ``None``."""
    try:
        return evaluator.evaluate(request)
    except (EvaluationFailed, EvaluationInvalid, CandidateRejected):
        raise
    except Exception as exc:
        if isinstance(exc, OSError) and is_io_failure(exc):
            raise
        if isinstance(exc, K4OptError) and not isinstance(exc, EvaluationContractError):
            raise
        traceback.print_exc()
        log = "" if logged is None else f"; see {logged}/{LOG_NAME}"
        raise EvaluationContractError(
            f"evaluator {bound.entry.binding!r}: evaluate() failed: "
            f"{raised(exc, bound.implementation)}{log}"
        ) from exc


def _read_besides(
    context: SessionContext,
    spec: TaskSpec,
    root: Path | None,
    bound: _Bound,
    opened: Opened,
    given: Collection[Path],
) -> dict[str, str]:
    """The files the evaluator of an evaluation read besides those ``given`` to it, by path, each
    with what it was, as the provenance of a stage says it (``undeclared``): those it ``opened`` as
    it was called, those its module read as it was imported, and the modules it imports from
    elsewhere than beside it, whichever call imported them. Not those of the run, nor of the local
    software, nor the code its identity names.

    One that changed after it was opened, whoever changed it, is an
    :class:`~k4opt.execution.errors.InfrastructureLossError`: that says nothing of the candidate,
    and another attempt reads it as it is now. One that is no longer what the module read
    is a :class:`~k4opt.execution.errors.ProvenanceError`: every attempt in this process would
    measure with both versions."""
    label = spec.task.id.label
    run = [str(path) for path in (root, spec.tree) if path is not None]
    named = [str(path) for path in given]  # watched by themselves
    code = {os.path.realpath(path) for path in code_of(bound.implementation)}  # its identity

    def besides(files: Mapping[str, str | None]) -> dict[str, str | None]:
        return {
            path: then
            for path, then in files.items()
            if not below(path, run)
            and not covered(path, context.local)
            and os.path.realpath(path) not in code
        }

    try:
        read = besides(inputs(opened))
        cls = bound.implementation
        imported = besides(read_at_import(cls) | imported_elsewhere(cls, read))
        now = {path: read[path] if path in read else identity(path) for path in imported}
    except OSError as exc:
        raise as_loss(exc, f"{label}: a file it read cannot be identified") from exc
    changed = [path for path, then in read.items() if then is None and not below(path, named)]
    if changed:
        raise InfrastructureLossError(
            f"{label}: {_changed_during(changed)} (what the evaluator "
            "makes belongs in request.workdir, and a cache it keeps for later in ~/.cache)"
        )
    other = [path for path, then in imported.items() if now[path] != then]
    if other:
        raise ProvenanceError(
            f"{label}: {', '.join(other)} changed since the evaluator's module read it as it was "
            "imported, so the evaluator may measure with two versions of it; restore it as it was "
            "or start again, in a new process"
        )
    return {
        path: then
        for path, then in (imported | read).items()
        if then is not None and not below(path, named)
    }


def _check_result(
    context: SessionContext, task: TaskId, measuring: Measuring, result: EvaluationResult
) -> None:
    """The result of the evaluation ``task`` against what the problem asks of it
    (:func:`~k4opt.problem.contract.check_result`), raising
    :class:`~k4opt.evaluation.EvaluationContractError`."""
    check_result(
        context.spec,
        task,
        measuring.declaration,
        measuring.demanded,
        result.status,
        result.measurements,
        list(result.artifacts),
        EvaluationContractError,
    )


def asked(spec: TaskSpec, root: Path | None) -> EvaluationRequest:
    """The request the evaluation ``spec`` gets, its files where the workspace ``root`` is here,
    before its own directory exists."""
    assert spec.request is not None
    return replace(spec.request, inputs=_inputs(spec, root), roles=_roles(spec, root))


def _roles(spec: TaskSpec, root: Path | None) -> dict[str, tuple[RoleInput, ...]]:
    """What each role of a combined evaluator reads, its files where the workspace is here."""
    return {
        role: tuple(
            replace(
                item,
                artifacts={
                    name: local_artifact(artifact, root)
                    for name, artifact in item.artifacts.items()
                },
            )
            for item in items
        )
        for role, items in spec.roles.items()
    }


def _unless_gone(path: Path) -> None:
    """Raise an :class:`~k4opt.execution.errors.InfrastructureLossError` if ``path``, a file an
    evaluation reads (there when its look began), is not there now: a reader that failed on a
    file that went as it read says nothing of the file."""
    try:
        there = exists(path)
    except OSError as exc:
        raise InfrastructureLossError(
            f"{path} cannot be looked at now: {exc.strerror or exc}"
        ) from None
    if not there:
        raise InfrastructureLossError(f"{path} is not there where it is read")


def collection_error(
    evaluator: object,
    request: EvaluationRequest,
    listed: dict[tuple[Path, Stat], tuple[str, ...] | str],
    made_as: Mapping[Path, str | None] | None = None,
) -> str | None:
    """Why the file of the evaluator's stage, or one that a role of a combined evaluator reads,
    lacks a collection it declares, or holds it with another type; ``None`` if every one is there.
    Only the declared collections are read, so one the evaluator does not read cannot fail it.
    ``listed`` keeps the collection names of each file (or why they cannot be listed), so a file
    read by several evaluators is listed once.

    This is k4opt's own look into the file, before the evaluator is called: a file the
    filesystem cannot give now, or gives with other bytes than its task made (``made_as``: the
    SHA-256 of each file a task made, by its path), raises an
    :class:`~k4opt.execution.errors.InfrastructureLossError` and is never a reason
    (:func:`~k4opt.execution._files.inspected`)."""
    declared, stage = declared_collections(evaluator), collections_stage(evaluator)
    if not declared or stage is None:
        return None
    paths = {request.inputs[stage]: ""} if stage in request.inputs else {}
    for items in request.roles.values():
        paths |= {
            item.artifacts[stage].path: f"{item.label}: " for item in items if item.stage == stage
        }
    names = {role: request.collections[role] for role in declared}
    for path, whose in paths.items():
        error = _file_error(path, declared, names, listed, made_as)
        if error is not None:
            return f"{whose}{error}"
    return None


def _file_error(
    path: Path,
    declared: Mapping[str, Declared],
    names: Mapping[str, str],
    listed: dict[tuple[Path, Stat], tuple[str, ...] | str],
    made_as: Mapping[Path, str | None] | None,
) -> str | None:
    """:func:`collection_error` for the one file ``path``, of the collections ``declared``, which
    the request calls ``names``."""
    sha256 = (made_as or {}).get(path)
    try:
        status = stat_of(path, strict=True)
    except OSError as exc:  # the filesystem cannot say which file is there: nothing is listed
        raise InfrastructureLossError(
            f"{path} cannot be looked at now: {exc.strerror or exc}"
        ) from None
    if status is None:
        # its stage made it, or it was supplied and there when the session opened: not there
        # where this evaluation runs says nothing of the file, and nothing of the candidate
        raise InfrastructureLossError(f"{path} is not there where it is read")
    available = listed.get((path, status))
    if available is None:
        try:
            available = inspected(path, available_collections, sha256, given=True)
        except EvaluationFailed as exc:
            _unless_gone(path)
            available = str(exc)
        if len(listed) >= _LISTED:  # earlier candidates' files, named nowhere any more
            del listed[next(iter(listed))]
        listed[(path, status)] = available
    if isinstance(available, str):
        return available
    for role, name in names.items():
        if name not in available:
            listing = ", ".join(available) or "no collections"
            return f"collection {name!r} ({role}) is not in {path.name}, which holds: {listing}"
    try:
        types = inspected(
            path, lambda file: collection_types(file, names.values()), sha256, given=True
        )
    except EvaluationFailed as exc:
        _unless_gone(path)
        return str(exc)
    for role, collection in declared.items():
        name, held = names[role], types.get(names[role])
        if held != collection.podio_type:
            return (
                f"collection {name!r} ({role}) holds {held!r}, but the evaluator reads "
                f"{collection.podio_type!r}"
            )
    return None


_LISTED = 64  # stage files whose collections are kept listed: those of a few candidates
