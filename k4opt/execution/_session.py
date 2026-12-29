"""Candidates of a problem file, evaluated end to end.

:class:`EvaluationSession` loads the problem once, binds the evaluator classes by what they
declare (:mod:`k4opt.execution._binding`) and takes what it evaluates with, the identity of every
file the problem names included (:mod:`k4opt.execution._baseline`). For each candidate it then
validates the candidate, makes the request of each evaluation and asks each evaluator class's
``check`` about it (:mod:`k4opt.execution._preflight`), which may reject the candidate
(:class:`~k4opt.execution.Rejected`), and checks that none of what it evaluates with changed;
nothing is created before this succeeds. It then admits the candidate into a new run directory of
its own and runs its tasks there (:mod:`k4opt.execution._drive`): the geometry task materializes
the candidate's geometry into it, each pipeline stage of each sample runs once and each
evaluation measures its sample, or the candidate, with a new instance of its evaluator created
where it runs. Its record is then checked and published (:mod:`k4opt.execution._publish`).
:mod:`k4opt.execution._command` evaluates one candidate given as ``NAME=VALUE`` strings
(``k4opt evaluate``).
"""

from __future__ import annotations

import contextlib
import errno
import json
import os
import stat
import time
import uuid
import weakref
from collections.abc import Callable, Collection, Generator, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import zip_longest
from pathlib import Path, PurePosixPath
from types import TracebackType
from typing import Any

from k4opt.errors import K4OptError, is_dir, is_file, is_io_failure, realpath
from k4opt.evaluation import (
    CandidateKey,
    CandidateRejected,
    EvaluationContractError,
    Scalar,
)
from k4opt.event_files import EventFile, EventFilesError, find
from k4opt.execution import _where
from k4opt.execution._attempts import Authority, Owner, forget_accepted
from k4opt.execution._backends import Backend, InlineBackend
from k4opt.execution._baseline import (
    Baseline,
    candidate_added,
    candidate_reads,
    recorded_footprint,
)
from k4opt.execution._binding import (
    Implementations,
    _bind_problem,
    _Binding,
    _context,
    _edits,
    check_study_values,
    implementations_of,
)
from k4opt.execution._conditions import StageContext
from k4opt.execution._drive import ATTEMPT, WAIT, Activity, Wait, _drive, _Run, recover
from k4opt.execution._kept import keep_stage
from k4opt.execution._preflight import Rejected, _preflight, _Prepared
from k4opt.execution._process import ProcessBackend
from k4opt.execution._publish import RunOutcome, check_candidate_refs, publish, seen_here
from k4opt.execution._reconstruction import DryRuns, try_reconstruction
from k4opt.execution._reuse import REUSED, Reuse, is_run, resolved, run_directories
from k4opt.execution._schedule import Scheduler
from k4opt.execution._stages import Resolved, check_stages, input_files
from k4opt.execution._tasks import GeometryWork, TaskOutcome, Workspace
from k4opt.execution._work import content
from k4opt.execution._worker import session_spec
from k4opt.execution.batch import Batch, Timing, _schedulers
from k4opt.execution.batch._backend import BatchBackend
from k4opt.execution.errors import (
    InfrastructureLossError,
    LostError,
    ProvenanceError,
    RunError,
    UnfencedLossError,
    as_loss,
)
from k4opt.frozen import FrozenMap, Json, freeze, thaw
from k4opt.geometry import GeometryIOError, Override
from k4opt.geometry import Parameter as GeometryParameter
from k4opt.geometry.materialize import check_output_location, check_outside_source
from k4opt.hashing import readable_identity, stat_of
from k4opt.k4run import job_files
from k4opt.problem.candidate import (
    Configuration,
    check_replicate,
    configure,
    geometry_overrides,
    unseeded,
    validate_candidate,
    with_defaults,
)
from k4opt.problem.config import resolve_problem
from k4opt.problem.errors import CandidateError
from k4opt.problem.models import Domain, ProblemSpec, ResolvedProblem, same_problem
from k4opt.problem.plan import (
    GEOMETRY,
    Judging,
    Kind,
    Task,
    TaskId,
    read_stages,
    stage_task,
)
from k4opt.problem.stages import STAGE_TYPES, executors, plan_stages, stage_output
from k4opt.problem.statistics import Statistics, block, events_of, from_files
from k4opt.program import OBSERVATIONS, Observation, unobservable
from k4opt.record.results import DONE, TaskResult
from k4opt.record.signature import (
    SIGNATURE,
    geometry_identity,
    given_identity,
    made_identity,
    signed,
    stage_document,
)
from k4opt.record.write import SUMMARY_NAME, recorded_footprints, recorded_inputs
from k4opt.software import Local, Software, SoftwareError
from k4opt.software.observe import changed_inputs, changes
from k4opt.xrootd import Place, is_url


def _supplied(
    spec: ProblemSpec, inputs: Mapping[str, str | os.PathLike[str]]
) -> dict[TaskId, Path]:
    """The files that stand in for stages, by stage task, as absolute paths; each must be named
    ``SAMPLE/STAGE`` after a sample of ``spec`` and a stage, and be a file."""
    supplied: dict[TaskId, Path] = {}
    samples = ", ".join(spec.samples) or "none"
    for label, given in inputs.items():
        sample, separator, stage = label.partition("/")
        if not separator:
            raise RunError(
                f"input {label!r}: name the sample too, as SAMPLE/{label}; the problem's samples "
                f"are {samples}"
            )
        if sample not in spec.samples:
            raise RunError(f"input {label!r}: unknown sample {sample!r}; the samples are {samples}")
        if stage not in STAGE_TYPES:
            raise RunError(f"input {label!r}: unknown stage; use {', '.join(STAGE_TYPES)}")
        path = Path(os.path.abspath(Path(given).expanduser()))
        try:
            there = is_file(path)
        except OSError as exc:  # the filesystem cannot say: no verdict on the file
            raise RunError(
                f"input {label}={os.fspath(given)}: {path} cannot be looked at now "
                f"({exc.strerror or exc}); evaluate once it can"
            ) from exc
        if not there:
            raise RunError(f"input {label}={os.fspath(given)}: {path} is not a file")
        supplied[stage_task(stage, sample)] = path
    return supplied


def check_ready(
    problem_path: str | os.PathLike[str],
    root: str | os.PathLike[str] | None = None,
    inputs: Mapping[str, str | os.PathLike[str]] | None = None,
) -> None:
    """Raise a :class:`~k4opt.errors.K4OptError` for what keeps the problem from being evaluated
    here and shows without executing its code: a geometry, a file a stage reads,
    or the file of an evaluator that is not there, a value a parameter sets that is not found, or
    a program a stage runs (ddsim) that is not on ``PATH``. ``root`` and ``inputs`` are those of
    :meth:`EvaluationSession.open`, which checks all but the programs again, and the code."""
    problem = resolve_problem(problem_path, root)
    spec, supplied = problem.spec, _supplied(problem.spec, inputs or {})
    for entry in spec.evaluators:
        where = (entry.implementation or "").rpartition(":")[0]
        if where.endswith(".py") and not (problem.root / where).is_file():
            raise EvaluationContractError(
                f"evaluator {entry.binding!r}: evaluator file {problem.root / where} does not exist"
            )
    contexts = {name: StageContext.of(spec, name, problem.root) for name in spec.samples}
    runs: set[TaskId] = set()
    for sample, context in contexts.items():
        given = {task.name for task in supplied if task.sample == sample}
        stages = check_stages(context, *read_stages(sample, spec.evaluators), provided=given)
        runs |= {stage_task(stage, sample) for stage in stages}
        for program, found in context.running(stages).programs.items():
            if found is None:
                raise RunError(
                    f"{program} is not found on PATH, and sample {sample!r} needs it; "
                    "source the Key4hep stack (setup.sh)"
                )
    _edits(spec, contexts, runs)


def _named(binding: _Binding, supplied: Mapping[TaskId, Path]) -> dict[str, Place]:
    """Every file the stages of the session read, by where it is named
    (:func:`~k4opt.execution._stages.input_files`, ``supplied.<sample>.<stage>``), and that the
    evaluators read beyond them (``evaluators.<binding>.settings.<name>``, each file of a directory
    as ``.../<name>/<file>``), as the directories the problem names hold them now."""
    named: dict[str, Place] = {}
    for sample, context in binding.contexts.items():
        given = {task.name for task in supplied if task.sample == sample}
        named |= input_files(context, *binding.targets[sample], provided=given)
    named |= {f"supplied.{task.sample}.{task.name}": file for task, file in supplied.items()}
    for evaluator, data in binding.data.items():  # what evaluators read beyond the stages
        for name, path in data.items():
            label = f"evaluators.{evaluator}.settings.{name}"
            if is_dir(path):  # a filesystem that cannot say raises: nothing came or went
                named |= {f"{label}/{inner}": file for inner, file in job_files(path).items()}
            else:
                named[label] = path
    return named


def _try_reconstructions(
    problem: ResolvedProblem,
    binding: _Binding,
    runs: DryRuns,
    domains: Mapping[str, Domain] | None,
    fixed: Mapping[str, Scalar],
) -> None:
    """Raise :class:`~k4opt.evaluation.EvaluationContractError` if the job of a reconstruction
    that runs does not take its arguments
    (:func:`~k4opt.execution._reconstruction.try_reconstruction`, with the search ``domains`` and
    the ``fixed`` values the session's candidates take, the rest at the problem's defaults):
    before anything is simulated, so that a misspelt argument costs a second, not a simulation.
    Without ``domains`` (a standalone evaluation) the candidates may give any value, so a
    reconstruction a parameter reaches is not tried at the defaults, which no candidate need
    take: each candidate's own dry run tries it
    (:func:`~k4opt.execution._reconstruction.try_candidate`)."""
    defaults = problem.defaults if domains is not None else {}
    for task in binding.plan.of(Kind.STAGE):
        if task.id.name == "reconstruction" and task.given is None and task.id.sample is not None:
            context = binding.contexts[task.id.sample]
            if context.stages["reconstruction"].is_source:
                continue  # its events are read from files: no job runs
            try_reconstruction(context, problem.spec, runs, domains or {}, fixed, defaults)


def _files_read(baseline: Baseline) -> Iterator[tuple[str, Place, object]]:
    """Each file the events of a sample are read from (``files``): the sample, the file and its
    SHA-256."""
    for name, sample in baseline.spec.samples.items():
        at = f"samples.{name}.{from_files(sample)}.files["
        for label, (path, identity) in baseline.files.items():
            if label.startswith(at) and identity is not None:
                yield name, path, identity["sha256"]


def _read_once(baseline: Baseline) -> None:
    """Raise :class:`RunError` if a sample reads one file twice, under two names or as a copy: a
    replicate would then be evaluated on the events of another."""
    seen: dict[tuple[str, object], Place] = {}
    for name, path, sha256 in _files_read(baseline):
        if (other := seen.setdefault((name, sha256), path)) != path:
            raise RunError(
                f"samples.{name}: {path} holds the same as {other}, so its events would be read "
                "twice; list only one of them"
            )


def _still_there(event_files: Mapping[str, Sequence[EventFile]]) -> None:
    """Raise :class:`RunError` if a file of ``event_files`` was replaced since it was looked into:
    called once the session has identified them, whose events were counted before. A server may say
    the same of a file and of the one that replaced it: its files are looked into again."""
    same: set[tuple[EventFile, ...]] = set()
    for sample, files in event_files.items():
        changed = [
            file
            for file in files
            if file.stat is not None and stat_of(file.path, strict=True) != file.stat
        ]
        remote = tuple(file for file in files if is_url(file.path))
        if remote and not changed and remote not in same:
            try:
                now = find([file.path for file in remote], sum(file.events for file in remote))
            except EventFilesError as exc:
                raise RunError(f"samples.{sample}: {exc}") from None
            changed = [file for file, held in zip_longest(remote, now) if file != held]
            same.add(remote)
        if changed:
            raise RunError(
                f"samples.{sample}: {changed[0].path} changed while the session opened, after its "
                "events were counted; start again"
            )


def _simulated_with(
    problem: ResolvedProblem, event_files: Mapping[str, Sequence[EventFile]]
) -> list[str]:
    """What to warn of the detector that the events of ``event_files`` were simulated with. Raises
    :class:`RunError` if a run of a file says it is another than the problem's, by the name of its
    compact file. One outside CVMFS, such as that of a trial, may hold other values under that
    name."""
    ours = PurePosixPath(problem.source.compact).name
    warnings = []
    for sample, files in event_files.items():
        said = [(file.path, compact) for file in files for compact in file.compacts or (None,)]
        for path, compact in said:
            if compact is not None and PurePosixPath(compact).name != ours:
                raise RunError(
                    f"samples.{sample}: {path} was simulated with {compact}, but the problem's "
                    f"detector is {ours}"
                )
        if any(compact is None for _, compact in said):
            warnings.append(
                f"the files of {sample} do not all say which detector they were simulated with; "
                f"make sure that it is {ours}"
            )
        known = [(path, compact) for path, compact in said if compact is not None]
        if known and problem.spec.geometry_values:
            warnings.append(
                f"the files of {sample} were simulated with {ours}; whether with the values of "
                "geometry.set, they do not say"
            )
        own = next((each for each in known if not each[1].startswith("/cvmfs/")), None)
        if own is not None:
            path, compact = own
            warnings.append(
                f"{path} of {sample} was simulated with {compact}, which may be a changed copy of "
                f"{ours}; make sure that it is the problem's detector"
            )
    return warnings


def _run_reference(run: Mapping[str, Json] | None) -> object:
    """``run`` as the summary records it: a plain copy of JSON-compatible data, or ``None``."""
    if run is None:
        return None
    if not isinstance(run, Mapping):
        raise RunError(f"run must be a mapping, got {type(run).__name__}")
    return thaw(freeze(run, "run", RunError))


@dataclass(frozen=True, slots=True)
class RunRequest:
    """A candidate to evaluate into the new directory ``output`` with ``statistics`` (how many
    events of each sample, from which seed: a study's), as :meth:`EvaluationSession.evaluate`
    takes it; ``run`` is recorded as the summary's ``run``. Each request says its own
    statistics: the session holds none. With ``again``, ``output`` may be one an interrupted
    evaluation of the candidate left without a record: what it left stays, and no task reads it,
    since each runs in a new attempt."""

    candidate: Mapping[str, Scalar]
    output: str | os.PathLike[str]
    statistics: Statistics
    run: Mapping[str, Json] | None = None
    # the same candidate on other events: every seed of another replicate of its stream
    # (:func:`k4opt.problem.statistics.stage_seed`)
    replicate: int = 0
    # what it is evaluated for: the criteria that judge it, and whether diagnostics run (the
    # problem's own, with diagnostics, if None); one the session was opened for
    judging: Judging | None = None
    # ``output`` may hold what an interrupted evaluation of the candidate left, without a record:
    # it is evaluated there again, each task in a new attempt beside the attempts left there
    again: bool = False


class Evaluations:
    """The candidates of :meth:`EvaluationSession.evaluate_each`, each ``(request, outcome)`` as it
    ends. :meth:`close` (or leaving its ``with``) stops whatever still runs; it is never left to
    the garbage collector."""

    def __init__(
        self,
        session: EvaluationSession,
        generator: Generator[tuple[RunRequest, RunOutcome | Rejected | Exception]],
    ) -> None:
        self._session: EvaluationSession | None = session
        self._generator = generator

    def __iter__(self) -> Evaluations:
        return self

    def __next__(self) -> tuple[RunRequest, RunOutcome | Rejected | Exception]:
        try:
            return next(self._generator)
        except BaseException:  # it ended: nothing of it runs any more
            self._release()
            raise

    def close(self) -> None:
        """Stop whatever still runs and give the session back; closing again does nothing."""
        try:
            self._generator.close()
        finally:
            self._release()

    def _release(self) -> None:
        # here, not only in the generator: one closed before its first item never ran its body
        if self._session is not None and self._session._open is self:
            self._session._open = None
        self._session = None

    def __enter__(self) -> Evaluations:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()


def _kept_record(run: Path) -> Mapping[str, Any]:
    """The record of ``run``, a trial the resumed study kept (:meth:`EvaluationSession.reuse`).
    Raises :class:`~k4opt.execution.RunError` if it cannot be read now, or holds no record: a
    trial left out would leave what it read unchecked, and unwatched from now on."""
    try:
        summary = json.loads((run / SUMMARY_NAME).read_bytes())
    except OSError as exc:
        raise RunError(
            f"the record in {run} cannot be read now ({exc.strerror or exc}); resume once it can"
        ) from exc
    except ValueError:
        summary = None
    if not isinstance(summary, Mapping):
        raise RunError(f"{run / SUMMARY_NAME} holds no record of a trial of the study it resumes")
    return summary


def _on_batch(summary: Mapping[str, Any]) -> bool:
    """Whether the tasks of a record ran as a batch system's jobs, as it says."""
    entry: object = summary
    for key in ("environment", "observed", "execution", "backend"):
        entry = entry.get(key) if isinstance(entry, Mapping) else None
    return entry == "batch"


def _ran(summary: Mapping[str, Any], stage: str) -> object:
    """Where the stage labeled ``stage`` (``sample/name``) of a record ran, as it says."""
    sample, _, name = stage.partition("/")
    entry: object = summary
    for key in ("samples", sample, "stages", name):
        entry = entry.get(key) if isinstance(entry, Mapping) else None
    if not isinstance(entry, Mapping):
        return None
    reused = entry.get("reused")  # a stage that reused an output: where that one's stage ran
    return entry.get("ran") or (reused.get("ran") if isinstance(reused, Mapping) else None)


def _study_inputs(
    runs: Iterable[Path], local: Sequence[Local]
) -> tuple[dict[str, Json], set[tuple[str, str]], set[str]]:
    """The undeclared inputs the records in ``runs`` read, by path, each as it is now, the paths
    their stages looked for outside the stack and the software (``local``), with how they found
    them (:meth:`~k4opt.software.Footprint.looked`), and the paths they made. Raises
    :class:`ProvenanceError` if an input is not what a record says it read, two records read it as
    different files, or a stage would now find a path one looked for otherwise: one not found
    then that no stage of the study made (its footprint), one found then that is gone or refuses
    what was asked of it. A resume must not add trials made from other inputs."""
    held: dict[str, tuple[str, str]] = {}
    looked: list[tuple[str, set[tuple[str, str]]]] = []  # what each stage looked for, by it
    unfound: set[tuple[str, str]] = set()  # what the stages looked for, and how they found it
    made: set[str] = set()
    checked: set[Path] = set()  # a footprint many trials reused is read once
    for run in runs:
        summary = _kept_record(run)
        for stage, (file, sha256) in recorded_footprints(summary).items():
            # relative to the run: its own, or that of a trial of the study whose output it
            # reused; an absolute file is the one another study made
            at = resolved(run, file) if file else None
            if at is not None and at in checked:
                continue
            advice = _RESUMES if Path(file).is_absolute() else _OWN
            found = recorded_footprint(at, sha256, f"{run.name}/{stage}", advice)
            assert at is not None  # recorded_footprint refused a record that names none
            checked.add(at)
            made.update(found.made)  # only what the checks need is kept, not the footprint
            missed = seen_here(
                found.looked(local), _ran(summary, stage), elsewhere=_on_batch(summary)
            )
            unfound |= missed
            looked.append((f"{run.name}/{stage}", missed))
        for path, (then, (stage, *_)) in recorded_inputs(summary).items():
            first = held.setdefault(path, (then, f"{run.name}/{stage}"))
            if first[0] != then:
                raise ProvenanceError(
                    f"{path} was not the same file for {first[1]} and {run.name}/{stage}; a "
                    "study holds the trials of one set of inputs: start a new study"
                )
    changed = changed_inputs({path: then for path, (then, _) in held.items()})
    if changed:
        raise ProvenanceError(
            f"{', '.join(changed)}, read by the study's trials, changed since: a resume would add "
            "trials made from other inputs; restore it as it was, or start a new study"
        )
    for stage, there in looked:
        appeared = changes(there, made)
        if appeared:
            listed = "\n".join(f"  - {line}" for line in appeared)
            raise ProvenanceError(
                f"files {stage} looked for changed since it ran\n{listed}\n"
                "Resumed, the study would add trials that read other files. Restore them as "
                "they were, or start a new study."
            )
    return {path: then for path, (then, _) in held.items()}, unfound, made


def _study_geometry(
    runs: Iterable[Path], root: Path
) -> tuple[dict[str, Mapping[str, Json]], dict[str, str]]:
    """What the references only candidates name read for the records in ``runs`` (by reference,
    without the path), and each file below the geometry's ``root`` that only candidates reached
    (its SHA-256, by root-relative path): what every candidate of the study it resumes reads,
    at any level of it. Raises :class:`ProvenanceError` if two records read one of them as other
    files, or a file of the second kind is not what they read: a resume must not add trials made
    from another geometry."""
    externals: dict[str, tuple[Mapping[str, Json], str]] = {}
    added: dict[str, tuple[str, str]] = {}
    for run in runs:
        summary = _kept_record(run)
        geometry = summary.get("geometry")
        if not isinstance(geometry, Mapping) or geometry.get("status") != DONE:
            continue  # a geometry that was not made read nothing
        reads, files = geometry.get("candidate_externals"), geometry.get("candidate_files")
        for ref, entry in reads.items() if isinstance(reads, Mapping) else ():
            first = externals.setdefault(ref, (entry, run.name))
            if content(first[0]) != content(entry):
                raise ProvenanceError(
                    f"geometry: {ref} did not read the same files for {first[1]} and {run.name}; "
                    "a study holds the trials of one geometry: start a new study"
                )
        for path, sha256 in files.items() if isinstance(files, Mapping) else ():
            first_ = added.setdefault(path, (str(sha256), run.name))
            if first_[0] != sha256:
                raise ProvenanceError(
                    f"geometry: {path} was not the same file for {first_[1]} and {run.name}; a "
                    "study holds the trials of one geometry: start a new study"
                )
    for path, (sha256, run_name) in added.items():
        now = readable_identity(root / path)
        if now is None or now["sha256"] != sha256:
            raise ProvenanceError(
                f"geometry: {root / path}, which the candidate of {run_name} read, changed since: "
                "a resume would add trials made from another geometry; restore it as it was, or "
                "start a new study"
            )
    return {ref: entry for ref, (entry, _) in externals.items()}, {
        path: sha256 for path, (sha256, _) in added.items()
    }


_RESUMES = "a study that reused another's outputs resumes while they are there"
_OWN = "a study resumes with every trial's files as its trials made them"


def _observation(asked: Observation) -> tuple[Observation, str | None]:
    """How closely the session observes the programs of its stages: ``asked``, or the next level
    that works here (:func:`k4opt.program.unobservable`), with why it is not ``asked`` then."""
    if asked not in OBSERVATIONS:
        raise RunError(f"observe must be one of {', '.join(OBSERVATIONS)}, got {asked!r}")
    levels = OBSERVATIONS[OBSERVATIONS.index(asked) :]
    why = None
    for level in levels:
        problem = unobservable(level)
        if problem is None:
            break
        why = why or problem
    if level == asked:
        return level, None
    return level, (
        f"stages are observed at the {level} level, not {asked}: {why}; what they read beyond "
        "the libraries they load is not known, and no other study can reuse what they make"
    )


class EvaluationSession:
    """Candidates of one problem, evaluated with the same evaluators: one task after another in
    the caller's thread, or as many at once as it has worker processes (:meth:`open`).

    :meth:`open` loads the problem file once, so later edits to it do not reach the session,
    binds the evaluator implementations to it and checks what does not depend on a candidate.
    It also records the identity (size and SHA-256) of every file the stages read: a stage given
    as a ``file``, a file a ddsim option names, a file the caller supplies, and what the
    geometry's external references read. Every candidate gets a new instance of each evaluator,
    so no state of one reaches another candidate; it must declare what the first instance,
    created when the session opened, declared (its class, stage, settings,
    collections, metrics, artifacts and roles).
    Each candidate is then checked afresh, by :meth:`check` and again by :meth:`evaluate`: its
    values against the parameter domains, the ``check()`` of each new instance with a request
    made for this candidate, and that none of those files, the environment or k4opt's
    code changed, which :meth:`evaluate` checks again before it writes the record. A candidate
    whose values change a ``ref`` can name an external file of its own; what it reads is
    recorded, and must not change while the candidate runs nor between the candidates that name
    it. A session coordinates its candidates from one thread: it is not thread-safe. Close it
    (:meth:`close`, or ``with``) to stop its worker processes.
    """

    __slots__ = (
        "__weakref__",
        "_authority",
        "_backend",
        "_baseline",
        "_binding",
        "_context",
        "_dry_runs",
        "_inputs",
        "_open",
        "_owner",
        "_placed",
        "_reuse",
        "_warnings",
    )

    def __init__(
        self,
        baseline: Baseline,
        binding: _Binding,
        inputs: Mapping[TaskId, Path],
        warnings: tuple[str, ...],
        workers: _where.Where = None,
        dry_runs: DryRuns | None = None,
        observe: Observation = "none",
    ) -> None:
        """Use :meth:`open`."""
        self._baseline = baseline
        self._binding = binding
        problem = baseline.problem
        self._dry_runs = dry_runs or DryRuns(problem.source.root / problem.source.compact)
        weakref.finalize(self, self._dry_runs.close)  # a backstop: close() removes its scratch
        self._inputs = FrozenMap(inputs)
        self._warnings = warnings
        # what every task needs, wherever it runs
        self._context = replace(
            _context(problem.spec, binding, baseline.externals, problem.source, problem.catalog),
            observe=observe,
            local=baseline.software.local,
        )
        self._placed = workers  # where its tasks run, which a record says as it is written
        self._open: Evaluations | None = None
        # who the session works for (:meth:`owned`), and over which run directories
        self._authority: Authority | None = None
        self._owner: str | None = None
        # observing files, a stage whose edits were not shown to be read is not reused either
        self._reuse = Reuse(verified=observe == "files")
        self._backend: ProcessBackend | BatchBackend | None = None
        if workers is not None:  # one worker started at once: one that cannot work refuses here
            environment = baseline.process["environment"]
            assert isinstance(environment, Mapping)
            described = session_spec(
                self._context, binding.evaluations, environment, baseline.software
            )
            # before anything is written for them: what its jobs would not see, where they run
            roots = [problem.root, problem.source.root]
            files = [file for file, _ in baseline.files.values() if isinstance(file, Path)]
            unseen = (
                workers.jobs.unreachable(_where.paths(workers, files, roots))
                if isinstance(workers, Batch)
                else []
            )
            if unseen:
                raise RunError("; ".join(unseen))
            backend = self._backend = _where.started(workers, described, self._context, binding)
            weakref.finalize(self, backend.close)  # a backstop: close() stops the workers

    @classmethod
    def open(
        cls,
        problem_path: str | os.PathLike[str],
        implementations: Implementations | None = None,
        *,
        root: str | os.PathLike[str] | None = None,
        expect: ProblemSpec | None = None,
        judgings: Sequence[Judging] = (),
        domains: Mapping[str, Domain] | None = None,
        fixed: Mapping[str, Scalar] | None = None,
        inputs: Mapping[str, str | os.PathLike[str]] | None = None,
        event_files: Mapping[str, Sequence[EventFile]] | None = None,
        workers: _where.Workers = "inline",
        observe: Observation = "files",
    ) -> EvaluationSession:
        """Load the problem file ``problem_path`` to evaluate its candidates.

        Each binding of the problem's ``evaluators`` is measured by the class its entry names
        (``implementation:``), or by the one ``implementations`` gives for it (evaluator classes
        by binding, as :func:`~k4opt.evaluation.load_evaluator` returns them); each is bound
        without creating it, and every evaluation of every candidate creates one new instance
        where it runs. ``judgings`` are what the candidates are evaluated for (a study's levels: the
        first is the default of a request); without them each is a standalone evaluation, every
        evaluation required. ``expect`` is the problem the caller read from the file before (a
        study's): the file must still say it, to the letter
        (:func:`~k4opt.problem.models.same_problem`), which is checked once it is read again, before
        any of its code is imported or anything runs. ``domains`` and ``fixed`` are the search
        domains and held values of a study, which the settings of the evaluators must take
        (:func:`check_study_values`) and at whose edges the reconstructions are dry-run when the
        session opens (with the parameters' defaults for the rest); without ``domains``, the
        candidates are anyone's, and a reconstruction a parameter reaches is dry-run with each
        candidate's values instead. ``inputs`` maps a stage of a sample, ``SAMPLE/STAGE``, to a file
        that stands in for it (``k4opt evaluate --input``): that stage does not run, nor do the
        stages of the sample only it needs, and a supplied stage that the parameters change was not
        made from the candidate, which every outcome says (``represents_candidate``).
        ``event_files`` are the files each sample read from ``files`` takes its events of
        (:func:`k4opt.event_files.find`), by sample: enough for every candidate; they are refused
        if they were simulated with another detector. A stage or an
        evaluation that runs longer than the problem's ``timeout`` for it is stopped and fails, its
        candidate with it, and its logs are kept. ``workers`` says where the tasks (geometries,
        simulations, evaluations) run: ``"inline"``, in this process, one after another, with the
        implementations as given (classes defined in a script or a notebook included); or a number
        of worker processes, each running one task at a time, of one candidate and of several
        (:meth:`evaluate_each`), so that a crash or an OOM kill of an evaluator fails its task, not
        the session. Workers load the implementations again by their references, so they must be
        loaded by :func:`~k4opt.evaluation.load_evaluator` (a :class:`~k4opt.execution.RunError`
        otherwise, never a fallback to ``"inline"``); one worker is started and checked now. A
        :class:`~k4opt.execution.batch.Batch` runs each task that writes files as a job of a batch
        system, in the environment its recipe makes, checked here first; jobs are submitted only
        while the session is :meth:`owned`. ``"auto"`` is as many workers as the processors this
        process may use (its affinity, at most its cgroup's quota). A simulation on several threads
        (``numberOfThreads``) holds as many workers while it runs. Each evaluator class's ``check``
        is still called in this process, without a time limit, before anything of its candidate is
        created. Inline, nothing stops the Python of a task, so a problem that limits its
        evaluations (its ``timeout``) needs workers to evaluate candidates, though not to check them
        (:meth:`check_limits`); a stage's limit stops the program the stage runs. Close a session
        (:meth:`close`, or ``with``) to stop its workers. ``observe`` says how closely the program
        of each stage is observed while it runs (:data:`k4opt.program.Observation`): ``files``,
        under ``strace``, records each file it read (its footprint, :mod:`k4opt.software.observe`),
        which a later study needs to reuse its output; ``libraries`` only the libraries it loaded;
        ``none`` nothing. Where programs cannot be observed as asked (no ``strace``, or tracing
        forbidden), the session observes them at the next level that works, and says so in
        :attr:`warnings`. Observation never changes what a stage makes, nor which stages of the
        session share an output. Raises a :class:`~k4opt.errors.K4OptError` for an invalid problem,
        evaluator, stage or input (an :class:`~k4opt.evaluation.EvaluationContractError` for an
        evaluator class that declares anything but plain data, too), and
        :class:`~k4opt.execution.ProvenanceError` if k4opt's own files changed since this process
        first identified them (:func:`k4opt.revision.code_unchanged`).
        """
        path = Path(problem_path).expanduser()  # expanded once: loaded and recorded alike
        where = _where.settled(workers)
        observed, unobserved = _observation(observe)
        problem = resolve_problem(path, root)
        spec = problem.spec
        if expect is not None and not same_problem(spec, expect):
            raise RunError(
                f"{problem.path} changed since it was read: it is not the problem read then; "
                "read it again (the study that names it)"
            )
        supplied = _supplied(spec, inputs or {})
        classes = implementations_of(spec, problem.root, implementations)
        binding = _bind_problem(
            spec,
            classes,
            supplied,
            root=problem.root,
            catalog=problem.catalog,
            judgings=judgings,
            event_files=event_files,
        )
        unknown = _simulated_with(problem, event_files or {})
        if domains is not None:  # a study: without, each candidate is checked as it comes
            held = {**problem.defaults, **(fixed or {})}
            check_study_values(spec, binding.evaluators, domains, held)
        for sample in binding.contexts:
            given = {task.name for task in supplied if task.sample == sample}
            targets = binding.targets[sample]
            for stage in given:  # read by an evaluator, given the other supplied stages
                leaves = binding.contexts[sample].leaves()
                if stage not in plan_stages(*targets, provided=given - {stage}, sources=leaves):
                    raise RunError(
                        f"input {sample}/{stage}: no evaluator of the problem reads that stage of "
                        f"{sample}"
                    )
        runs = DryRuns(problem.source.root / problem.source.compact)
        try:
            _try_reconstructions(problem, binding, runs, domains, fixed or {})
            baseline = Baseline.take(problem, binding, lambda: _named(binding, supplied))
            _still_there(event_files or {})
            _read_once(baseline)
        except BaseException:
            runs.close()
            raise
        # of how the session runs, or what it is given: no summary keeps these
        try:
            crowded = [*_where.crowding(binding, where), *_where.fitting(binding, spec, where)]
        except BaseException:
            runs.close()
            raise
        if supplied:
            crowded.append(
                f"supplied {', '.join(sorted(task.label for task in supplied))}: each file is "
                "identified (size and SHA-256), not verified to be the output of the stage the "
                "problem defines; the records list it as supplied"
            )
        if binding.edits and observed != "files":
            edited = sorted({f"{found.sample}/{found.stage}" for found in binding.edits})
            if unobserved is not None:  # not what was asked: refused, not taken in its place
                runs.close()
                raise RunError(
                    f"parameters set values in files of {', '.join(edited)}, and only observing "
                    "the files a program opens shows that it read them, which cannot be done "
                    f"here: {unobservable('files')}. Observe at the {observed} level (--observe "
                    f"{observed}) to evaluate without knowing"
                )
            crowded.append(
                f"stages are observed at the {observed} level: whether {', '.join(edited)} read "
                "the files in which parameters set values is not known (their records say "
                "opened: null), so the values may have had no effect"
            )
        if unobserved is not None:
            crowded.append(unobserved)
        crowded += unknown
        warned = (*binding.warnings, *crowded)
        return cls(baseline, binding, supplied, warned, where, runs, observed)

    @property
    def spec(self) -> ProblemSpec:
        """The problem, as loaded when the session was opened."""
        return self._baseline.spec

    @property
    def targets(self) -> tuple[GeometryParameter, ...]:
        """The attribute each geometry destination of the parameters sets, with its value in the
        unmodified geometry, in the order of
        :attr:`~k4opt.problem.ProblemSpec.geometry_destinations`."""
        return self._baseline.problem.targets

    @property
    def set_targets(self) -> tuple[GeometryParameter, ...]:
        """The attribute each value of the problem's ``geometry.set`` is written to, with its
        value in the unmodified geometry, in the order of
        :attr:`~k4opt.problem.ProblemSpec.geometry_values`."""
        return self._baseline.problem.set_targets

    @property
    def edits(self) -> tuple[Resolved, ...]:
        """Each value in a file of a stage that a parameter sets, where the session found it, with
        its value there, in problem order."""
        return self._baseline.edits

    @property
    def problem_path(self) -> Path:
        """The absolute path of the problem file."""
        return self._baseline.path

    @property
    def defaults(self) -> Mapping[str, Scalar]:
        """The reference value of each parameter that has one, by name: its ``default``, or what
        the geometry holds for one whose default is the geometry's."""
        return self._baseline.problem.defaults

    @property
    def unsettled(self) -> Mapping[str, str]:
        """Why the geometry gives no reference value to a parameter whose default is the
        geometry's, by name: a candidate that gives it no value is refused with this."""
        return self._baseline.problem.unsettled

    @property
    def root(self) -> Path:
        """The root of the problem's workspace (:mod:`k4opt.workspace`), against which every
        relative path it names is read."""
        return self._baseline.problem.root

    @property
    def observe(self) -> Observation:
        """How closely the session observes the program of each stage: the level asked for, or
        the one it fell back to where that could not be had (:meth:`open`)."""
        return self._context.observe

    @property
    def warnings(self) -> tuple[str, ...]:
        """Constants the problem sets that nothing in the geometry uses, and collections an
        evaluator reads that the simulation is not expected to write: neither stops an evaluation
        (each summary keeps them too). Then how the session's workers suit what it runs: a
        simulation on more threads than there are workers, more workers than processors; and that
        a file the caller supplies is identified, not verified to be the stage it stands for (no
        summary keeps these)."""
        return self._warnings

    def diagnostics(self, judging: Judging | None = None) -> tuple[str, ...]:
        """The evaluations that no objective, constraint or required evaluator of ``judging``
        (the problem's own by default) reads, by label (``zz/calo.occupancy``), in plan order:
        each is run and recorded, but whatever its result, the status of a candidate evaluated
        for it does not depend on it. Raises :class:`ValueError` for a judging the session was
        not opened for."""
        binding = self._binding
        return tuple(
            task.id.label
            for task in binding.plans[binding.judged(judging)].of(Kind.EVALUATOR)
            if not task.required
        )

    def notice(self) -> str | None:
        """What to tell someone who starts the session of its :meth:`diagnostics` that decide
        nothing for any of its judgings either (an inner level may judge by them), ``None``
        without one: a check meant to veto candidates that is not marked ``required: true`` would
        otherwise veto nothing, unnoticed."""
        plans = self._binding.plans.values()
        decide = {task.id.label for plan in plans for task in plan.tasks if task.required}
        idle = [label for label in self.diagnostics() if label not in decide]
        if not idle:
            return None
        return (
            f"recorded, but not part of the result: {', '.join(idle)}; "
            "mark an evaluator required: true if its result must count"
        )

    def identity(self) -> dict[str, object]:
        """What this session evaluates with, as plain JSON-compatible data.

        ``problem``: the path, the workspace root, the files it was composed of (each with its
        name in the workspace, path, size and SHA-256) and the normalized definition; ``inputs``:
        the path, size and SHA-256
        of each file the stages read, by where it is named (``samples.gamma.generation.file``) or
        supplied (``supplied.gamma.simulation``), a file that could not be read with its path
        only; a file that several samples read is named for each, and hashed once;
        ``implementations``: the class, stage, source identity and declared metrics, artifacts and
        roles of the implementation of each binding, by binding, in problem order; ``geometry``: the
        compact file, the source root, the fingerprint of the unmodified geometry and what its
        external references read (:meth:`~k4opt.geometry.GeometrySource.external_files`);
        ``environment``: ``KEY4HEP_STACK`` and ``K4GEO``; ``programs``: each program of the stack
        the stages run, by name, as the executable the session runs (its path, size and SHA-256,
        ``None`` if it cannot be read); ``software``: what it runs on, the build of the stack, the
        system and the variables (:class:`k4opt.software.Software`); ``k4opt``: its version, the
        SHA-256 of its code and its git checkout, as every summary records them. The environment,
        the programs, the software, k4opt and the external files are taken when the session opened.
        A fresh copy on every call.
        """
        return self._baseline.identity()

    def reuse(self, directories: Iterable[str | os.PathLike[str]], *, resumed: bool = False) -> int:
        """Let the stages of this session's candidates reuse what the stages of the records in
        ``directories`` made; how many recorded outputs that adds, each checked only when a stage
        would reuse it.

        Each directory is a run directory (it holds a ``summary.json``: ``k4opt evaluate``'s
        output, a trial of a study) or holds run directories at any depth (a study, the studies
        of every level of a nested one). A stage of a candidate is not run when one with its
        signature (:mod:`k4opt.record.signature`: the same definition, inputs, geometry, files,
        programs, software and k4opt code) made an output that is still there with the size
        and SHA-256 its record holds, hashed when it would be reused: its record then says
        ``reused``, with where the output comes from. The session's own stages are reused the
        same way, without being named here. A record already read is not read again.

        An output recorded by an earlier session serves only while its stage's footprint holds
        (:mod:`k4opt.software.observe`: what it read is the same, what it did not find is still
        not there, what it found without opening it still is); one of another study only with a
        complete footprint and no network either.
        ``resumed`` says the directories are the run directories of the study this session
        resumes, each as its ledger names it (a trial of any level whose record the study kept),
        read as they are and never searched: what else lies in the study's directory (a link to
        another study, an abandoned run) is no trial of it. Their records need no complete
        footprint: one study holds one set of inputs, so every undeclared input its records name
        must be what they read, and the session watches them from now on as its own. Raises
        :class:`~k4opt.execution.RunError` for a directory that does not exist (or, resumed, holds
        no record), and :class:`~k4opt.execution.ProvenanceError` for a resumed study one of
        whose undeclared inputs changed since a trial read it, or whose candidates' geometries read
        other files than the trials of the study read (:func:`_study_geometry`). A directory
        none of whose outputs can serve, whatever a candidate asks for, is said in
        :attr:`warnings`, with why (:meth:`_useless`)."""
        runs: list[Path] = []
        named: list[tuple[Path, list[Path]]] = []  # each directory given, and its runs
        for given in directories:
            path = Path(os.path.abspath(Path(given).expanduser()))
            try:
                there = is_dir(path)
            except OSError as exc:  # the filesystem cannot say: no verdict on the directory
                raise RunError(
                    f"reuse {os.fspath(given)}: {path} cannot be looked at now "
                    f"({exc.strerror or exc}); try again once it can"
                ) from exc
            if not there:
                raise RunError(f"reuse {os.fspath(given)}: {path} is no directory")
            if not resumed:
                named.append((path, run_directories(path)))
                runs += named[-1][1]
            else:
                try:  # a trial the study kept with its record: no "none" from a failing look
                    held = is_run(path / SUMMARY_NAME, strict=True)
                except OSError as exc:
                    raise RunError(
                        f"the record in {path} cannot be looked at now ({exc.strerror or exc}); "
                        "resume once it can"
                    ) from exc
                if not held:
                    raise RunError(f"{path} holds no record of a trial of the study it resumes")
                runs.append(path)
        if resumed:
            local = self._baseline.software.local
            inputs, looked, made = _study_inputs(runs, local)
            self._baseline.remember_observed(inputs)
            self._baseline.remember_looked(looked, made)
            externals, added = _study_geometry(runs, self._baseline.problem.source.root)
            self._baseline.remember(externals, added)
        kept = self._reuse.index(runs, across=not resumed)
        self._warnings += tuple(filter(None, (self._useless(*each) for each in named)))
        return kept

    def _useless(self, directory: Path, runs: Sequence[Path]) -> str | None:
        """Why no output of the ``runs`` in ``directory`` can stand in for a stage of this
        session, whatever its candidates ask for: there is none, or all were made on other
        software or by other code of k4opt that runs stages, which each stage's signature holds, or
        by stages it is not known what they read (:meth:`Source.never`). ``None`` where one may."""
        sources = self._reuse.made_in(runs)
        if not sources:
            return f"nothing to reuse in {directory}: its runs made no simulation or reconstruction"
        process = self._baseline.process
        software, k4opt = process["software"], process["k4opt"]
        assert isinstance(software, Mapping)
        assert isinstance(k4opt, Mapping)
        refused = [
            source.never()
            for source in sources
            if source.software == software["id"] and source.k4opt == k4opt["stages"]
        ]
        if None in refused:
            return None
        if refused:
            why = str(refused[0])
        elif all(source.software != software["id"] for source in sources):
            why = f"it ran on other software: {self._other_software(directory)}"
        else:
            why = "the code of k4opt that runs simulations and reconstructions changed since"
        return f"nothing of {directory} can be reused, so every stage runs again: {why}"

    def _other_software(self, directory: Path) -> str:
        """How the software of the study in ``directory`` differs from this session's, for a
        person; of a single run, whose record does not name what differs, only that it does."""
        try:
            study = json.loads((directory / "study.json").read_bytes())  # optimization's
            then = Software.from_dict(study["software"])
        except (OSError, ValueError, LookupError, TypeError, SoftwareError):
            return "its environment, its build or its system differ"
        return "; ".join(then.differences(self._baseline.software))

    def recover(self, interrupted: Mapping[Path, Mapping[str, Json]]) -> int:
        """Let the stages of this session's candidates reuse what the study it resumes finished
        in trials that have no record: how many stages that adds, each checked only when one
        would reuse it, as a recorded one of the study is (:meth:`reuse`). ``interrupted`` gives
        the run directory of each such trial with what it was evaluated for (its study and
        number, as its record's ``run`` would say): a stage made for anything else is left out.
        Only what a coordinator accepted and kept counts
        (:func:`~k4opt.execution._kept.keep_stage`), and no record is read here: those of the
        study are :meth:`reuse`'s, with all it checks of them."""
        return sum(self._reuse.recover(run, made_for) for run, made_for in interrupted.items())

    def unknown_inputs(self) -> str | None:
        """That it is not known which files some stages of the study this session resumes read
        (:meth:`reuse`, :meth:`recover`), so that no change of one is noticed, for a person;
        ``None`` where all are known."""
        unknown = self._reuse.unknown()
        if not unknown:
            return None
        first, more = unknown[0], len(unknown) - 1
        which = f"{first.task} of {first.run_dir.name}"
        if more:
            which += f" and {more} more {'stage' if more == 1 else 'stages'}"
        return (
            f"k4opt did not record all files that {which} read (see --observe), so it cannot tell "
            "whether one changed since; if you changed one, start a new study, or this one mixes "
            "trials made from both"
        )

    def check_limits(self) -> None:
        """Raise :class:`~k4opt.execution.RunError` if this session could not keep the time
        limits of the problem's evaluations: inline, nothing stops an evaluation that runs in
        this process when its time runs out, and no limit is claimed that is not kept. Checking a
        candidate (:meth:`check`) needs none of that; evaluating one does, so :meth:`evaluate`
        and :meth:`evaluate_each` refuse such a session before they create anything."""
        if self._backend is not None:
            return
        spec = self.spec
        limited = [f"evaluators[{i}].timeout" for i, e in enumerate(spec.evaluators) if e.timeout]
        if limited or spec.timeout is not None:
            raise RunError(
                f"{', '.join(limited) or 'timeout'}: an evaluation that runs in the session's own "
                "process cannot be stopped when its time runs out; evaluate with worker processes "
                "(--workers 1, or more)"
            )

    def verify_inputs(self) -> None:
        """Raise :class:`~k4opt.execution.RunError` if a file the stages read (named by the problem
        or supplied) is not the file it was when the session opened: other bytes, or now readable
        or unreadable.

        A file is hashed again only when its size, times or inode changed.
        """
        self._baseline.verify_inputs()

    def check_events(self, statistics: Statistics, replicate: int) -> None:
        """Raise :class:`~k4opt.problem.CandidateError` if the replicates up to ``replicate`` of two
        samples would share events: if their generation files are one, by its content, that the
        problem names differently (a link, a copy), and :func:`~k4opt.problem.statistics.block`
        so sets different numbers of its events aside for each replicate; or if two samples read
        from ``files`` list one file, but not the same files."""
        if replicate == 0:
            return
        seen: dict[object, tuple[str, int]] = {}
        for name in self._baseline.spec.samples:
            size = block(self._baseline.spec, name, statistics)
            label = f"samples.{name}.generation.file"
            _, identity = self._baseline.files.get(label, (None, None))
            if size is None or identity is None:
                continue
            other, blocks = seen.setdefault(identity["sha256"], (name, size))
            if blocks != size:
                raise CandidateError(
                    f"{label} and samples.{other}.generation.file name one file differently, or "
                    "copies of it: name the same one in both, so that a replicate of one sample "
                    "does not read events that another replicate of the other did"
                )
        listing: dict[object, tuple[str, object]] = {}
        for name, path, sha256 in _files_read(self._baseline):
            files = events_of(self._baseline.spec.samples[name])
            first, others = listing.setdefault(sha256, (name, files))
            if others != files:
                raise CandidateError(
                    f"samples {first} and {name} both read {os.path.basename(path)}, but name "
                    "their files differently: write the same `files` in both, so that a replicate "
                    "of one does not read events that another replicate of the other did"
                )

    def check(
        self,
        candidate: Mapping[str, Scalar],
        statistics: Statistics,
        replicate: int = 0,
        judging: Judging | None = None,
    ) -> Configuration:
        """Check ``candidate`` as :meth:`evaluate` does before it creates anything, and stop there;
        what the candidate configures, each value written where its parameter sends it, each
        stage with the events and the seed (of ``replicate``) that ``statistics`` give it; the
        evaluations that may reject it are those required by ``judging`` (the problem's own
        criteria by default).

        ``candidate`` maps the name of each parameter to its value. Raises
        :class:`~k4opt.problem.CandidateError` for a value outside its domain, what creating an
        evaluator or its ``check()`` raises for the request this candidate gives it, and
        :class:`~k4opt.execution.RunError` for a file the stages or the geometry read, the
        environment or k4opt's code that changed since the session opened.
        """
        _, _, prepared, _ = self._prepare(candidate, statistics, replicate, judging)
        if isinstance(prepared, Rejected):
            raise CandidateRejected(str(prepared))
        return prepared.configuration

    def evaluate(
        self,
        candidate: Mapping[str, Scalar],
        output: str | os.PathLike[str],
        statistics: Statistics,
        *,
        run: Mapping[str, Json] | None = None,
        replicate: int = 0,
        judging: Judging | None = None,
        activity: Callable[[Activity], None] | None = None,
    ) -> RunOutcome | Rejected:
        """Evaluate ``candidate`` into the new directory ``output`` with ``statistics`` and write
        its summary there; :class:`Rejected`, with nothing created, if an evaluator's ``check``
        rejects it. ``activity`` is told what runs, as :meth:`evaluate_each` tells it.

        ``candidate`` maps the name of each parameter to its value. ``statistics`` say how many
        events of each sample it is evaluated on and the seed every stage's derives from
        (:class:`~k4opt.problem.Statistics`, a study's: they must fit the problem). ``run`` is
        recorded as the summary's ``run``: JSON-compatible data that says what the record was
        made for (a study and a trial, say). ``replicate`` above 0 evaluates the candidate on
        other events: each stage's seed another of its stream
        (:func:`k4opt.problem.statistics.stage_seed`), for a problem whose samples make their
        events from random numbers and with no stage supplied. ``judging`` is what it is evaluated
        for (:class:`~k4opt.problem.plan.Judging`: the criteria that judge it, and whether the
        problem's other evaluations run as diagnostics), the problem's own by default; one the
        session was opened for. Raises a
        :class:`~k4opt.errors.K4OptError` before anything is created for what :meth:`check`
        refuses, an existing ``output`` or an unusable location. Execution problems are
        ``failed`` or ``invalid`` results in the outcome; a result that breaks the evaluation
        contract raises an
        :class:`~k4opt.evaluation.EvaluationContractError` after the stages ran, and no summary
        is written. Nor is one written if what :meth:`check` verifies changed while the
        candidate ran: that raises a :class:`~k4opt.execution.RunError`, since the record could not
        say which files or code the candidate was evaluated with.
        """
        request = RunRequest(candidate, output, statistics, run, replicate, judging)
        with self.evaluate_each([request], activity=activity) as evaluations:
            for _, result in evaluations:
                if isinstance(result, Exception):
                    raise result
                return result
        raise AssertionError("the candidate was never evaluated")  # pragma: no cover

    def evaluate_each(
        self,
        requests: Iterable[RunRequest | Wait],
        *,
        activity: Callable[[Activity], None] | None = None,
    ) -> Evaluations:
        """Evaluate the candidate of each of ``requests``, as :meth:`evaluate` does, and give
        each ``(request, outcome)`` as its candidate ends: its :class:`RunOutcome`, the
        :class:`Rejected` of a candidate an evaluator rejected (nothing of it was created), or the
        exception that stopped it, if one did (nothing else is then written for it).

        The next request is taken from ``requests`` only once the candidates under way leave a
        slot idle (none of their tasks is ready to take it), fewer of them are without an
        outcome than there are slots (under way, or ended but held until the candidate whose
        output they reused is published), and every candidate that ended was yielded before; a
        stage that waits for another with its signature holds no slot, which goes to the other
        tasks under way, but counts with its candidate, so that no request is taken only to wait
        too.
        :data:`~k4opt.execution.WAIT` in place of a request says there is none
        now, and the next is taken only once a candidate under way was yielded (it raises a
        :class:`~k4opt.execution.RunError` if none is under way), so whatever makes the
        requests (an optimizer) learns from every outcome it can before it proposes again. With
        one slot, that is one candidate at a time, each yielded before the next is taken; with
        more, the candidates end in any order, each with its own record. Close what this
        returns (``with``) when done with it: that stops whatever still runs, as leaving the
        loop early does not by itself. One at a time per session. ``activity`` is told what runs
        (:class:`~k4opt.execution.Activity`) whenever that changes, in this thread.
        """
        if self._open is not None:
            raise RunError("the session is evaluating already; close that evaluation first")
        self.check_limits()  # before anything is created
        evaluations = Evaluations(self, self._evaluations(iter(requests), activity))
        self._open = evaluations
        return evaluations

    @contextlib.contextmanager
    def owned(
        self,
        authority: Authority | None,
        owner: str,
        *,
        read: Collection[Path] = (),
        write: Path | None = None,
        status: Callable[[str], None] | None = None,
    ) -> Iterator[None]:
        """Evaluate, while the context lasts, for ``owner`` (a study's id), under ``authority``
        (the study's lock, held): the one coordinator of the run directories below
        ``authority.directory``, which takes over one that a coordinator of this host that no
        longer runs left owned (:class:`~k4opt.execution._attempts.Owner`). Nothing else gives a
        session that right: a request ``again`` only evaluates into a directory an earlier
        evaluation left. Raises :class:`RunError` for an authority not held, or a session owned
        already.

        Before anything is evaluated, no job of the owner is left that this session does not
        watch: on the batch system the session submits to, and, under an authority, on every one
        its directory says the owner submitted to before (``schedulers.json``,
        :mod:`k4opt.execution.batch._schedulers`), whatever the session runs on now. Then one
        short job checks where the jobs run (:meth:`BatchBackend.preflight
        <k4opt.execution.batch._backend.BatchBackend.preflight>`): that each of ``read`` is seen
        there and files can be made in ``write``, besides the session's own paths. ``status`` is
        told what is waited for. :class:`RunError` if a batch system cannot be cleaned, or its
        machines could not run the jobs: nothing is evaluated then."""
        if authority is not None and not authority.held:
            raise RunError(f"{authority.directory} is not held: the session cannot own it")
        if self._owner is not None:
            raise RunError("the session is owned already")
        batch = self._backend if isinstance(self._backend, BatchBackend) else None
        kept = None if authority is None else authority.directory  # where its schedulers are
        timing = Timing() if batch is None else batch.timing
        if batch is not None:  # the jobs a dead coordinator of the owner left: removed first
            self._unseen([*read, *([] if write is None else [write])])
            batch.own(owner)

        def cleared() -> None:
            """No job of the owner is left on the session's batch system: said, if kept."""
            if batch is not None and kept is not None:
                with contextlib.suppress(OSError):  # still active: cleaned again next time
                    _schedulers.mark(kept, batch.where, "cleared", owner)

        def given_up(batch: BatchBackend, stopped: BaseException) -> None:
            """Remove its jobs, as ``stopped`` ends the session: that is what is said, then, as
            a note, why some may run on (a second Ctrl-C, too)."""
            try:
                batch.disown()
                cleared()
            except KeyboardInterrupt:
                stopped.add_note(
                    f"interrupted while the jobs of {owner} were being removed: they may run on"
                    + _schedulers.by_hand(batch.where, owner)
                )
            except Exception as exc:
                stopped.add_note(str(exc))

        try:
            if kept is not None:
                _schedulers.clean(
                    kept, owner, None if batch is None else batch.where, timing, status
                )
                if batch is not None:
                    try:  # before the first job is submitted there
                        _schedulers.mark(kept, batch.where, "active", owner)
                    except OSError as exc:
                        raise RunError(
                            f"cannot write in {kept}, which must say where the study's jobs "
                            f"are before any is submitted: {exc.strerror or exc}"
                        ) from None
            if batch is not None:
                batch.preflight(read, write, status)
        except BaseException as stopped:
            if batch is not None:
                given_up(batch, stopped)
            raise
        self._authority, self._owner = authority, owner
        try:
            yield
        except BaseException as stopped:
            if batch is not None:
                given_up(batch, stopped)
            raise
        else:
            if batch is not None:  # every job of the owner removed before its lock is released
                batch.disown()
                cleared()
        finally:
            self._authority = self._owner = None

    @property
    def _execution(self) -> Mapping[str, Json]:
        """What a record says of how its tasks ran, as it is now: a batch system's manager may
        learn its scheduler's name only once it asked it something."""
        return _where.recorded(self._placed)

    def check_output(self, output: str | os.PathLike[str]) -> None:
        """Raise :class:`RunError` unless ``output`` can be a candidate's own new run directory,
        as :meth:`evaluate` checks it: for a caller that has something to wait for before it
        evaluates (a batch system's check of where its jobs run), and would not wait in vain."""
        _check_output(Path(os.path.abspath(Path(output).expanduser())), [])

    def _unseen(self, paths: Collection[Path]) -> None:
        """Raise :class:`RunError` if the machines that run the session's jobs would not see one
        of ``paths``, as far as this machine can tell."""
        assert isinstance(self._backend, BatchBackend)
        unseen = self._backend.unreachable(paths)
        if unseen:
            raise RunError("; ".join(unseen))

    def close(self) -> None:
        """Stop whatever an open :meth:`evaluate_each` still runs, and the session's worker
        processes; a later evaluation starts new ones."""
        try:
            if self._open is not None:
                self._open.close()
        finally:
            self._dry_runs.close()
            if self._backend is not None:
                self._backend.close()

    def __enter__(self) -> EvaluationSession:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def _evaluations(
        self, requests: Iterator[RunRequest | Wait], activity: Callable[[Activity], None] | None
    ) -> Generator[tuple[RunRequest, RunOutcome | Rejected | Exception]]:
        runs: dict[str, _Run] = {}
        backend: Backend = self._backend or InlineBackend(
            self._context, dict(self._binding.evaluations)
        )
        # the owner of the run directory of each candidate under way, until it was published or
        # its error given: no other coordinator works there meanwhile
        owners: dict[str, Owner] = {}

        def pull() -> _Run | Wait | None:
            request = next(requests, _END)
            if request is _END:
                return None
            if request is WAIT:
                return WAIT
            if not isinstance(request, RunRequest):  # the caller's mistake, not a candidate's
                raise RunError(f"expected a RunRequest, got {type(request).__name__}")
            try:
                run = self._start(request, {run.workspace.root for run in runs.values()})
                if run.prepared is not None:  # owned before any of its tasks is handed out
                    owners[run.workspace.id] = _own(run, request.again, self._authority)
                return run
            except Exception as exc:  # before anything was created
                return _Run(Workspace("", None), None, error=exc, request=request)

        def release(run: _Run) -> None:
            owner = owners.pop(run.workspace.id, None)
            if owner is not None:
                owner.release()

        driven = _drive(
            Scheduler(backend.capacity),
            backend,
            runs,
            pull,
            self._checked,
            activity,
            sign=self._sign,
            reuse=self._reuse,
            keep=self._keep,
        )
        # the candidates whose evaluation was lost, by workspace: one that reused a stage of
        # theirs is lost with them, not refused
        lost: dict[str, LostError] = {}
        try:
            for run in driven:
                request = run.request
                assert isinstance(request, RunRequest)
                if run.error is not None:
                    if isinstance(run.error, LostError):
                        lost[run.workspace.id] = run.error
                    release(run)
                    yield request, run.error
                    continue
                if run.rejected is not None:
                    yield request, run.rejected
                    continue
                try:
                    self._check_relied(run, lost)
                    outcome = publish(run, self._baseline, self._execution)
                except Exception as raised:
                    # k4opt's own work, all of it: a machine or a filesystem that fails it (the
                    # geometry's files read again, the record written) is a loss, never an error
                    # that would end the candidate's trial
                    exc = as_loss(raised, f"the record of the candidate in {run.workspace.root}")
                    if isinstance(exc, LostError):
                        lost[run.workspace.id] = exc
                    self._reuse.withdraw(run.workspace.id)  # no record says where they come from
                    if isinstance(exc, LostError):  # evaluated again: not without its stages
                        recover(run, self._reuse)
                    release(run)
                    yield request, exc
                    continue
                release(run)
                self._reuse.published(run.workspace.id)
                yield request, outcome
        finally:
            driven.close()  # which stops the tasks of the candidates still under way
            for owner in owners.values():
                owner.release()
            owners.clear()
            if backend is not self._backend:  # the session's workers serve its next evaluation
                backend.close()

    def _check_relied(self, run: _Run, lost: Mapping[str, LostError]) -> None:
        """Raise :class:`ProvenanceError` if ``run`` reused the output of another candidate of
        this session that was not published: its record would name one that does not exist. If
        that candidate's evaluation was ``lost``, so is this one's, in the same way
        (:class:`~k4opt.execution.errors.LostError`): what stopped the other says nothing about
        either, and whoever asked for this one evaluates it again."""
        missing = sorted(record for record in run.relies if not self._reuse.is_published(record))
        gone = [record for record in missing if record in lost]
        if gone:
            first = lost[gone[0]]
            said = (
                f"a stage reused the output of the candidate(s) {', '.join(gone)}, whose "
                f"evaluation was lost ({first.cause}: {first}), so this one's is lost with it (the "
                f"candidate in {run.workspace.root} was not recorded)"
            )
            raise type(first)(said)
        if missing:
            raise ProvenanceError(
                f"a stage reused the output of the candidate(s) {', '.join(missing)}, which were "
                f"not published, so the record could not say where it comes from (the "
                f"candidate in {run.workspace.root} was not recorded)"
            )

    def _start(self, request: RunRequest, under_way: Collection[Path | None] = ()) -> _Run:
        """A candidate checked and prepared as :meth:`check` does, with its own new run directory
        (not yet created) as its workspace (:func:`_check_output`); one an evaluator rejected,
        with no workspace."""
        reference = _run_reference(request.run)
        started = time.perf_counter()
        values, key, prepared, overrides = self._prepare(
            request.candidate, request.statistics, request.replicate, request.judging
        )
        if isinstance(prepared, Rejected):
            return _Run(
                Workspace("", None), None, key, rejected=prepared, request=request, values=values
            )
        spec = self._baseline.spec
        # what geometry.set writes comes first in the overrides, by no parameter
        parameters = (None,) * len(spec.geometry_values) + tuple(
            p.name for p, _ in spec.geometry_destinations
        )
        run_dir = Path(os.path.abspath(request.output))
        _check_output(run_dir, [root for root in under_way if root is not None], request.again)
        # never inside the geometry it copies: refused before anything is made, an interrupted
        # evaluation's directory too
        source = self._baseline.problem.source.root
        try:
            if request.again:
                check_outside_source(source, run_dir / GEOMETRY.name)
            else:
                check_output_location(source, run_dir / GEOMETRY.name)
        except OSError as exc:  # whether it is there, or where it leads, cannot be said now
            raise as_loss(exc, f"output {run_dir / GEOMETRY.name} cannot be looked at") from exc
        return _Run(
            Workspace(str(uuid.uuid4()), run_dir),
            prepared,
            key,
            self._inputs,
            GeometryWork(tuple(overrides), parameters),
            started,
            request=request,
            values=values,
            reference=reference,
            statistics=request.statistics,
            replicate=request.replicate,
            judging=prepared.judging,  # the one the session settled: a study's, by default
        )

    def _checked(self, run: _Run, outcome: TaskOutcome | None, result: TaskResult) -> None:
        """What is checked of each result as it comes: that the geometry made changes the
        attributes the session resolved, to the values the candidate's configuration gives them,
        and that the references only the candidate's geometry names read what they read for the
        candidates already recorded; that a stage prepared with values in its files set them where
        the session found them, in the files it identified; that a stage that copied its events
        read them from the files the session identified. A geometry that was not made (it ran
        out of time, its worker died) has none to check, nor a stage that was not prepared."""
        if result.id.kind is Kind.STAGE:
            assert run.prepared is not None
            assert result.id.sample is not None
            made = result.provenance
            source = from_files(self._baseline.spec.samples[result.id.sample])
            try:
                if "edits" in made:
                    self._baseline.check_edits(result, run.prepared.configuration)
                elif result.id.name == source and "files" in made and REUSED not in made:
                    self._baseline.check_copied(result)
            except RunError as exc:
                run_dir = run.workspace.root
                raise type(exc)(f"{exc} (the candidate in {run_dir} was not recorded)") from None
            return
        if result.id != GEOMETRY or result.status != DONE or outcome is None:
            return
        run.own_refs = outcome.own_refs
        assert run.prepared is not None
        try:
            self._baseline.check_changes(result, run.prepared.configuration)
            self._baseline.check_read(candidate_reads(result), candidate_added(result))
        except RunError as exc:  # of the kind it is: a ProvenanceError stays one
            run_dir = run.workspace.root
            raise type(exc)(f"{exc} (the candidate in {run_dir} was not recorded)") from None

    def _keep(
        self, run: _Run, result: TaskResult, results: Mapping[TaskId, TaskResult], outcome: str
    ) -> None:
        """Keep the accepted stage that ended with ``result``
        (:func:`~k4opt.execution._kept.keep_stage`), if its signature still says what it was
        made from: nothing the session identified changed, nor what only its candidate's geometry
        refers to. What the stages before it made was looked at where it ran, before and after;
        what it read besides, and its output, are checked when it is reused.

        It is kept for what may come after the candidate, so nothing here stops the candidate: a
        change is refused when its record is published, as ever, and where the file cannot be
        written the stage is only not found again."""
        root, task = run.workspace.root, run.specs[result.id].task
        assert root is not None
        assert task.directory is not None
        with contextlib.suppress(K4OptError, OSError):
            self._baseline.verify_stages()
            if GEOMETRY in results:
                check_candidate_refs(run, self._baseline, results[GEOMETRY])
            keep_stage(
                root,
                task.directory,
                task.id,
                str(result.provenance[ATTEMPT]),
                outcome,
                run.workspace.id,
                run.reference,
                run.signatures[task.id],
                result.provenance.get("ran"),
            )

    def _sign(
        self, run: _Run, task: Task, results: Mapping[TaskId, TaskResult]
    ) -> Mapping[str, Json] | None:
        """The signature of ``task`` of ``run`` (:mod:`k4opt.record.signature`), from the results
        of what it reads: for a stage that runs, what it is made from, the very files it reads
        included; ``None`` for anything else, and for a stage that reads a geometry without a
        fingerprint or an output that was not hashed."""
        if task.id.kind is not Kind.STAGE or task.given is not None:
            return None
        sample, name = task.id.sample, task.id.name
        assert sample is not None
        assert run.prepared is not None
        stage = run.prepared.contexts[sample].stages[name]
        reads: dict[str, object] = {}
        for need in task.needs:
            provenance = results[need].provenance
            if need == GEOMETRY:
                reads[need.name] = geometry_identity(provenance)
            elif self._binding.plan[need].given is not None:
                reads[need.name] = given_identity(provenance)
            else:  # the file it reads, which a run of its signature may have made otherwise
                output: object = provenance.get(REUSED)
                if output is None and (made := results[need].made.get(stage_output(need.name))):
                    output = {"bytes": made.bytes, "sha256": made.sha256}
                reads[need.name] = made_identity(provenance.get(SIGNATURE), output)
        if any(identity is None for identity in reads.values()):
            return None  # what it reads is not identified: neither is what it makes
        prefix = f"samples.{sample}.{name}."
        files = {
            label.removeprefix(prefix): identity
            for label, (_, identity) in self._baseline.files.items()
            if label.startswith(prefix)
        }
        if stage.is_source:  # of the study's, those that hold the events of this replicate
            parts = run.prepared.contexts[sample].read_from(name)
            files = {
                key: {**identity, "events": (first, stop)}
                for index, first, stop in parts
                if (identity := files[key := f"files[{index}]"]) is not None
            }
        process = self._baseline.process
        programs, software, k4opt = process["programs"], process["software"], process["k4opt"]
        assert isinstance(programs, Mapping)
        assert isinstance(software, Mapping)
        assert isinstance(k4opt, Mapping)
        program = None if stage.executor is None else executors(name)[stage.executor].program
        document = stage_document(
            name,
            stage,
            reads=reads,
            files=files,
            program=None if program is None else programs.get(program),
            software=software.get("id"),
            k4opt=k4opt.get("stages"),
        )
        signature = freeze(signed(document), SIGNATURE, RunError)
        assert isinstance(signature, Mapping)
        return signature

    def _prepare(
        self,
        candidate: Mapping[str, Scalar],
        statistics: Statistics,
        replicate: int = 0,
        judging: Judging | None = None,
    ) -> tuple[dict[str, Scalar], CandidateKey, _Prepared | Rejected, list[Override]]:
        """The checked candidate, its key, what its preflight prepared (its configuration and
        the requests made for it, or why an evaluator rejected it) and its overrides; with the
        events and seeds of ``statistics`` and ``replicate``, which a stage the caller supplies
        would not follow (its seed is none: k4opt did not make it), judged by ``judging``."""
        spec = self._baseline.spec
        values, key = validate_candidate(
            spec, with_defaults(spec, candidate, self.defaults, self.unsettled)
        )
        try:
            judging = self._binding.judged(judging)
        except ValueError as exc:
            raise CandidateError(str(exc)) from None
        check_replicate(spec, replicate, [task.label for task in self._inputs])
        configuration = unseeded(
            configure(spec, values, statistics, replicate),
            {(task.sample or "", task.name) for task in self._inputs},
        )
        self.check_events(statistics, replicate)
        # first: a file that is gone changed, more than it is missing; a local build's files are
        # looked at before the record, which a change refuses
        try:
            self._baseline.verify(local=False)
        except (OSError, GeometryIOError) as exc:  # nothing could be checked: no verdict
            raise as_loss(exc, "what the session evaluates with") from exc
        prepared = _preflight(self._binding, configuration, self._dry_runs, judging)
        if isinstance(prepared, Rejected):
            return values, key, prepared, []
        overrides = geometry_overrides(self._baseline.problem, configuration)
        return values, key, prepared, overrides


_END = object()  # what the requests give once there are none left; no request is it


def _own(run: _Run, again: bool, authority: Authority | None) -> Owner:
    """Own the run directory of ``run`` (:class:`~k4opt.execution._attempts.Owner`), created now
    unless ``again``: then what an earlier evaluation there accepted is forgotten, and each task
    names the attempt of this one it ends with, or none; under ``authority``, one a coordinator of
    this host that no longer runs left owned is taken over.

    Where the filesystem fails any of it, nothing of the candidate ran: an
    :class:`~k4opt.execution.errors.UnfencedLossError`, never an error of the candidate's, so that
    whoever asked for it evaluates it again, under its number, once the directory can be written."""
    root = run.workspace.root
    assert root is not None
    assert run.prepared is not None
    owner = Owner(root, run.workspace.id)
    try:
        owner.acquire(again, authority)
        if again:
            # checked again now that no other coordinator can publish one here
            if _there(root / SUMMARY_NAME):
                raise RunError(f"output {root} holds a record already; choose a new directory")
            forget_accepted(root, run.prepared.plan)
    except OSError as exc:
        owner.release()
        raise UnfencedLossError(
            f"what an earlier evaluation left in {root} could not be taken over: "
            f"{exc.strerror or exc}" + (f" ({exc.filename})" if exc.filename else "")
        ) from None
    except BaseException:
        owner.release()
        raise
    return owner


def _there(path: Path) -> bool:
    """Whether ``path`` exists; raises :class:`OSError` if the filesystem cannot say
    (:meth:`~pathlib.Path.exists` would answer that it does not)."""
    try:
        os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    return True


def _status(path: Path, *, follow: bool = False, refused: bool = False) -> os.stat_result | None:
    """What is at ``path`` (``follow``: where a link there leads), ``None`` if nothing is (or,
    with ``refused``, if looking is not allowed: a directory of someone else's). Raises
    :class:`~k4opt.execution.errors.InfrastructureLossError` where the filesystem cannot say (an
    I/O error, a stale handle, :func:`k4opt.errors.is_io_failure`): nothing was created or run,
    and nothing is known of the directory, so nothing ends the candidate's trial."""
    try:
        return os.stat(path) if follow else os.lstat(path)
    except OSError as exc:
        if refused and exc.errno in (errno.EACCES, errno.EPERM):
            return None
        if is_io_failure(exc):
            raise InfrastructureLossError(
                f"output {path} cannot be looked at: {exc.strerror or exc}"
            ) from None
        return None


def _real(path: Path) -> Path:
    """Where ``path`` leads, its links followed, as far as they lead
    (:func:`k4opt.errors.realpath`). Raises
    :class:`~k4opt.execution.errors.InfrastructureLossError` where the filesystem cannot say,
    which :func:`os.path.realpath` takes for a path that leads nowhere."""
    try:
        return Path(realpath(path))
    except OSError as exc:
        raise InfrastructureLossError(
            f"output {path} cannot be looked at: {exc.strerror or exc}"
        ) from None


def _check_output(run_dir: Path, under_way: Iterable[Path], again: bool = False) -> None:
    """Raise :class:`RunError` unless ``run_dir`` can be a candidate's own new run directory: it
    does not exist (nor is it a symlink, a dangling one included), or, evaluated ``again``, it is
    a directory an interrupted evaluation left without a record; it is neither the directory of
    a candidate ``under_way`` (which its geometry may not have made yet), nor inside or around
    one, and it is not inside the run directory of a recorded candidate. Each is compared where
    its symlinks lead (:func:`os.path.realpath`); ``run_dir`` itself is created as given. A
    filesystem that cannot say raises
    :class:`~k4opt.execution.errors.InfrastructureLossError` (:func:`_status`)."""
    real = _real(run_dir)
    # first: a candidate under way owns its directory, and those above it, from its start
    for root in under_way:
        other = _real(root)
        if real == other:
            raise RunError(f"output {run_dir} already exists; choose a new directory")
        if other in real.parents or real in other.parents:
            raise RunError(
                f"output {run_dir} overlaps {root}, the run directory of a candidate under way; "
                "choose a separate directory"
            )
    here = _status(run_dir)
    left = again and here is not None and stat.S_ISDIR(here.st_mode)
    if left and _status(run_dir / SUMMARY_NAME, follow=True) is not None:
        raise RunError(f"output {run_dir} holds a record already; choose a new directory")
    if here is not None and not left:
        raise RunError(f"output {run_dir} already exists; choose a new directory")
    for parent in real.parents:
        held = parent / SUMMARY_NAME
        try:  # where others' directories refuse a look, none is there
            recorded = is_run(held, strict=True)
        except OSError as exc:
            raise InfrastructureLossError(
                f"output {held} cannot be looked at: {exc.strerror or exc}"
            ) from None
        if recorded:
            raise RunError(
                f"output {run_dir} is inside {parent}, the run directory of a recorded "
                "candidate; choose a directory outside it"
            )
