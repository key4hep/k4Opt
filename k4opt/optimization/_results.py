"""Internal: a study as its records hold it, read back and checked; nothing of Optuna.

:func:`k4opt.optimization.load_results` returns a :class:`StudyResults`: the problem as
``study.json`` records it, and every trial of the study with what its ``summary.json`` holds,
once that record has been checked against the study and against the record its ledger names. The
ledger says which trials there are and how each ended; how a record is read, the Pareto front and
the JSON form are decided here, the same whatever proposed the candidates. The JSON form
(:meth:`StudyResults.to_dict`) holds no location, so it can leave the machine (an export, a
publication), and :meth:`StudyResults.from_dict` reads it back, checked, without Optuna.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NoReturn

from k4opt.errors import is_io_failure
from k4opt.evaluation import Declaration, EvaluationContractError, Measurement, Scalar, Status
from k4opt.frozen import FrozenMap, Json, freeze, same_json, thaw
from k4opt.optimization._config import recorded_about, recorded_study
from k4opt.optimization._identity import digest
from k4opt.optimization._scope import StudyScope
from k4opt.optimization._spec import About, StudySpec, compared_levels
from k4opt.optimization._strategy import level_differences, node_differences
from k4opt.optimization._study import (
    STUDY_NAME,
    check_candidate_files,
    check_record,
    looked,
    portable,
    recorded_origins,
    trial_directory,
)
from k4opt.optimization.errors import OptimizationError, RecordUnavailable, StudyConfigError
from k4opt.optimization.studymap import study_map
from k4opt.problem import (
    CandidateError,
    Criteria,
    Domain,
    MetricRef,
    Names,
    ProblemConfigError,
    ProblemSpec,
    names,
    parse_problem,
)
from k4opt.problem.candidate import in_domain, validate_value
from k4opt.problem.contract import Demands, check_bindings, check_entries, check_measurements
from k4opt.problem.plan import Kind, Plan, TaskId, judged_plan
from k4opt.problem.statistics import Statistics, check_statistics
from k4opt.record import SUMMARY_NAME, Assessment, CheckedRecord, RecordedTask, RecordError
from k4opt.record.assess import judge_tasks
from k4opt.record.read import peak, seconds
from k4opt.record.results import (
    DONE,
    TaskResult,
    candidate_message,
    candidate_status,
    check_recorded,
    measured,
    recorded_diagnostics,
    settle,
    valid_measurements,
)
from k4opt.revision import Origin
from k4opt.software import Build, SoftwareError

RESULTS_FORMAT = "k4opt.study-results/1"
OUTCOMES = (
    "feasible",
    "infeasible",
    "invalid",
    "failed",
    "rejected",
    "malformed",
    "unscored",
    "error",
    "running",
)
"""How a trial ended (:attr:`TrialResult.outcome`), in the order reports list them."""


@dataclass(frozen=True, slots=True)
class TrialResult:
    """One trial of a study, as its record holds it.

    ``status`` is the candidate's (``valid``, ``invalid``, ``failed``) as its record says, or
    ``rejected`` for one whose candidate an evaluator's ``check`` rejected before anything of it
    was created (no record, no directory; ``message`` names the evaluation and says why),
    ``malformed`` for a proposal of the strategy that is no candidate of the study (nothing of it
    was evaluated; ``message`` says why, and ``candidate`` holds the values the study fixes),
    ``error`` for one that stopped the study (``message`` says why), and ``running`` for one the
    study's ledger holds as running: being evaluated, or left without a result by a session that
    stopped (Ctrl-C, a crash, evaluations lost, which ``message`` names), until a resume
    evaluates it again. A running trial is not checked and has no measurements.

    ``assessment`` (objectives with value, unit and uncertainty; limits with margin and whether
    each is satisfied; feasibility) is that of the record, ``None`` without one. ``record`` and
    ``sha256`` identify the
    ``summary.json`` read, which is ``trial-NNNNNN/summary.json`` in the study directory
    (:meth:`StudyResults.record_path`); ``elapsed_seconds`` is the wall-clock time of the whole
    evaluation it records, no estimate. ``tasks`` holds each task of the record as it is read back
    (:class:`~k4opt.record.RecordedTask`), by label (``geometry``, ``gamma/simulation``,
    ``gamma/calo.photon``), in plan order: how it ended, whether it is required, its time and
    peak memory, and an evaluation's own measurements, whatever its status; empty without a
    record. :attr:`measurements` are those of its valid evaluations, :attr:`stage_seconds` and
    :attr:`diagnostics` what its tasks say of the stages that ran and of the diagnostics that did
    not succeed. ``recovered``
    marks a trial a resume finished. A trial that stands for a study of the level below holds
    that study (``inner``) and the best trial of it, evaluated again for its record (``selected``:
    ``study``, ``trial`` and the ``values`` it adds to the candidate); it is ``unscored``, with
    no record, if that study has no feasible trial.
    """

    number: int
    status: str
    candidate: Mapping[str, Scalar]
    assessment: Assessment | None = None
    record: str | None = None
    sha256: str | None = None
    message: str | None = None
    elapsed_seconds: float | None = None
    tasks: Mapping[str, RecordedTask] = field(default_factory=lambda: FrozenMap({}))
    recovered: bool = False
    selected: Mapping[str, Json] | None = None
    inner: StudyResults | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "candidate", FrozenMap(self.candidate))
        object.__setattr__(self, "tasks", FrozenMap(self.tasks))

    @property
    def measurements(self) -> Mapping[MetricRef, Measurement]:
        """Every measurement of each ``valid`` evaluation of the trial, by the reference of its
        metric (``[sample/]evaluator/stage/metric``), in plan order, whatever the trial's status:
        an ``invalid`` or ``failed`` trial keeps those of the evaluations that were valid. The
        values an ``invalid`` or ``failed`` evaluation returned are only in its task
        (:attr:`tasks`); a trial without a record has none."""
        return valid_measurements(self.tasks)

    def measurement(self, ref: MetricRef | str) -> Measurement | None:
        """The measurement of the metric ``ref`` (a :class:`~k4opt.problem.MetricRef`, or its
        label: ``gamma/calo.photon/simulation/ecal_barrel.fired_cells``) by a ``valid``
        evaluation of the trial; ``None`` if there is none, never 0."""
        if isinstance(ref, MetricRef):
            return measured(self.tasks, ref)
        for task in self.tasks.values():
            if task.id.kind is Kind.EVALUATOR and task.status == Status.VALID:
                for m in task.measurements:
                    if MetricRef(task.id.name, m.stage, m.metric, task.id.sample).label == ref:
                        return m
        return None

    @property
    def stage_seconds(self) -> Mapping[str, float]:
        """The wall-clock time of each stage that ran, by label (``gamma/simulation``), as the
        record holds it: not of one that reused the output of another, nor of one that did not
        run."""
        return FrozenMap(
            {
                label: task.elapsed_seconds
                for label, task in self.tasks.items()
                if task.id.kind is Kind.STAGE
                and not task.reused
                and task.elapsed_seconds is not None
            }
        )

    @property
    def diagnostics(self) -> tuple[RecordedTask, ...]:
        """Each task that is not required and did not succeed, in plan order: what the status
        leaves out."""
        return recorded_diagnostics(self.tasks)

    @property
    def feasible(self) -> bool | None:
        """Whether every limit is satisfied; ``None`` unless the trial was assessed."""
        return None if self.assessment is None else self.assessment.feasible

    @property
    def objectives(self) -> Mapping[str, int | float] | None:
        """The objective values of a ``valid`` trial, by label, in the problem's order; ``None``
        for any other."""
        if self.assessment is None or self.assessment.objectives is None:
            return None
        return FrozenMap({o.label: o.value for o in self.assessment.objectives})

    @property
    def outcome(self) -> str:
        """``feasible`` or ``infeasible`` for a valid trial, its status otherwise."""
        if self.status == "valid":
            return "feasible" if self.feasible else "infeasible"
        return self.status

    def to_dict(self) -> dict[str, object]:
        """Plain JSON-compatible data, as the JSON export holds each trial."""
        return {
            "number": self.number,
            "status": self.status,
            "outcome": self.outcome,
            "recovered": self.recovered,
            "candidate": dict(self.candidate),
            "assessment": None if self.assessment is None else self.assessment.to_dict(),
            "elapsed_seconds": self.elapsed_seconds,
            "message": self.message,
            "tasks": {label: task.to_dict() for label, task in self.tasks.items()},
            "record": None if self.record is None else {"id": self.record, "sha256": self.sha256},
            "selected": None if self.selected is None else thaw(self.selected),
            "inner": None if self.inner is None else self.inner.to_dict(mapped=False),
        }


@dataclass(frozen=True, slots=True)
class StudyResults:
    """A study as :func:`k4opt.optimization.load_results` reads it back from its directory, or as
    :meth:`from_dict` reads its JSON form.

    ``problem`` is the problem as ``study.json`` records it (parameters with their domains and
    units, objectives with their directions, constraints), ``document`` ``study.json`` as a
    read-only mapping (what the study is made with, and its strategy), all of it when read from
    the directory, without its locations when read from the JSON form. ``trials`` holds every
    trial of the study, from all its sessions, by number; ``pareto`` the numbers of the trials on
    the Pareto front of the feasible ``valid`` ones; ``exhausted`` whether its strategy had
    nothing more to propose (a grid all of whose points were proposed, a search that ended).
    ``directory`` is the study directory it was read from, ``None`` for a study read from its JSON
    form; ``corrected`` what its authors say of it now, if they corrected what it was started with
    (``about.json``), which ``document`` still holds: :attr:`about` and the JSON form say it.
    ``warnings`` says what the records leave open (evaluator checkouts at another revision) and
    what the study directory holds besides its trials. Nothing in it is mutable or shared with the
    study's ledger.
    """

    name: str
    id: str
    created: str
    problem: ProblemSpec
    document: Mapping[str, Json]
    trials: tuple[TrialResult, ...]
    pareto: tuple[int, ...]
    directory: Path | None = None
    warnings: tuple[str, ...] = ()
    exhausted: bool = False
    corrected: About | None = None
    _numbered: Mapping[int, TrialResult] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_numbered", FrozenMap({t.number: t for t in self.trials}))

    @property
    def study_path(self) -> Path | None:
        """Its ``study.json``, ``None`` for a study read from its JSON form."""
        return None if self.directory is None else self.directory / STUDY_NAME

    def record_path(self, trial: TrialResult) -> Path | None:
        """The ``summary.json`` ``trial`` was read from, ``None`` without a record or without the
        study directory."""
        if trial.record is None or self.directory is None:
            return None
        return self.directory / trial_directory(trial.number) / SUMMARY_NAME

    @property
    def build(self) -> Build:
        """The Key4hep build the study ran on."""
        software = self.document["software"]
        assert isinstance(software, Mapping)  # checked when it was read
        return Build.from_dict(software["build"])

    @property
    def about(self) -> About | None:
        """What its authors say of the study: its title, description, topics and authors, as they
        corrected them last, or else as ``study.json`` records them; ``None`` if neither says."""
        return self.corrected or recorded_about(self.document.get("about"))

    @property
    def origins(self) -> Mapping[str, Origin | None]:
        """The commit the files of the ``study`` and of its ``problem`` are of, ``None`` for files
        no git repository has."""
        return FrozenMap(recorded_origins(self.document))

    @property
    def scope(self) -> StudyScope:
        """What the study searches and how its trials are judged (its parameters, but those it
        fixes, and the criteria of its level), as ``study.json`` records it; a flat study of
        :attr:`problem` for a document that records none (one made by hand: every study read
        back records it, checked)."""
        if "scope" not in self.document:
            return StudyScope.of(StudySpec.flat(self.problem))
        return StudyScope.recorded(self.study, self.document)

    @property
    def study(self) -> StudySpec:
        """How the study optimizes its problem, as ``study.json`` records it: the values it holds
        and its levels (a flat study of :attr:`problem` for a document that records none). It
        says nothing a run needs: a study read back is inspected, not run."""
        if "optimization" not in self.document:
            return StudySpec.flat(self.problem)
        try:
            return recorded_study(
                self.problem,
                self.document["optimization"],
                str(self.document.get("name")),
                self.statistics,
            )
        except StudyConfigError as exc:
            raise OptimizationError(f"{STUDY_NAME}: {exc}") from None

    @property
    def statistics(self) -> Statistics:
        """What the study evaluates every candidate with: the events of each sample and the seed
        every stage's derives from, as ``study.json`` records them. A document that records no
        optimization (one made by hand, shown flat, never read from a study) holds none."""
        if "optimization" not in self.document:
            return Statistics()
        return recorded_statistics(self.document, self.problem)

    @property
    def names(self) -> Names:
        """What the things of the study are called: its problem's, with the objectives and
        constraints of every level (:func:`~k4opt.problem.names`)."""
        study = self.study
        return names(self.problem, study.all_objectives, study.constraints)

    @property
    def unmoved(self) -> bool:
        """Whether valid trials of different candidates all have the same objective values: what was
        varied then had no effect on them, or the evaluators could not see it. Other metrics may
        differ."""
        valid = [t for t in self.trials if t.assessment is not None and t.assessment.objectives]
        measured = {
            tuple(m.value for m in t.assessment.objectives or ())
            for t in valid
            if t.assessment is not None
        }
        return len(measured) == 1 and len({frozenset(t.candidate.items()) for t in valid}) > 1

    @property
    def outcomes(self) -> Mapping[str, int]:
        """How many trials ended how, by :attr:`TrialResult.outcome`; every outcome is a key."""
        return FrozenMap({o: sum(t.outcome == o for t in self.trials) for o in OUTCOMES})

    def trial(self, number: int) -> TrialResult:
        """The trial numbered ``number``; :class:`OptimizationError` if the study has none."""
        found = self._numbered.get(number)
        if found is not None:
            return found
        if self.trials:
            held = f"trials {self.trials[0].number} to {self.trials[-1].number}"
        else:
            held = "no trials yet"
        raise OptimizationError(f"the study has no trial {number}: it has {held}")

    def to_dict(self, *, mapped: bool = True) -> dict[str, object]:
        """The JSON form of the study: plain JSON-compatible data
        without any location, a fresh copy on every call. :meth:`from_dict` reads it back. It says
        what the authors say of the study now (:attr:`about`), not what they corrected. Its
        ``map`` (:func:`~k4opt.optimization.studymap.study_map`) says what the study runs at each
        of its levels; a study of a level below, held in the trial of the study above it, has
        none of its own (not ``mapped``): the top study's says it."""
        front = set(self.pareto)
        mapping = {"map": study_map(self.study).to_dict()} if mapped else {}
        document = self.document
        if self.corrected is not None:
            document = {**document, "about": self.corrected.to_dict()}  # type: ignore[dict-item]
        return {
            "format": RESULTS_FORMAT,
            "study": portable(document),
            **mapping,
            "outcomes": dict(self.outcomes),
            "exhausted": self.exhausted,
            "pareto": list(self.pareto),
            "trials": [t.to_dict() | {"pareto": t.number in front} for t in self.trials],
        }

    def to_json(self) -> str:
        """:meth:`to_dict` as indented JSON text: the same study gives the same text every time;
        what a publication holds, and ``k4opt study export --format json`` writes with the averages
        of its parameters (:mod:`k4opt.optimization.effects`) added as ``effects``."""
        return json.dumps(self.to_dict(), indent=2, allow_nan=False) + "\n"

    @classmethod
    def from_dict(cls, data: object) -> StudyResults:
        """The study whose JSON form (:meth:`to_dict`) ``data`` is, checked.

        What is checked is what the form holds, never more than a record is checked:
        the identity digest of its ``study.json`` (so its problem
        definition and its evaluators' declarations are the study's); each trial's status,
        outcome, candidate and record; its tasks against the plan of its level (any order of
        their keys), each blocked exactly when a task it reads did not succeed, their
        measurements against what their evaluators declare and a valid one must carry, and the
        trial's status and message against its required tasks; its assessment, judged again from
        those measurements; and the outcome counts and the Pareto front, recomputed. That the
        measurements were made as they say only the records show, which the form does not hold. An
        export's ``effects`` are left aside: they are averages of what the form holds.
        Raises :class:`OptimizationError` naming what does not hold up. The study has no
        ``directory`` and no ``warnings``.
        """
        return _from_dict(data)


# --- reading ---------------------------------------------------------------------------------


def recorded_statistics(document: Mapping[str, Any], spec: ProblemSpec) -> Statistics:
    """The statistics ``study.json`` (``document``) records, checked against its problem
    (:func:`~k4opt.problem.statistics.check_statistics`): every study records them, as part of
    its identity, and one that does not is refused."""
    if "statistics" not in document:
        raise OptimizationError(
            f"{STUDY_NAME} records no statistics (the events and seed of its evaluations)"
        )
    try:
        statistics = Statistics.of(thaw(document["statistics"]))
        check_statistics(spec, statistics)
    except ProblemConfigError as exc:
        raise OptimizationError(f"{STUDY_NAME}: statistics: {exc}") from None
    return statistics


def recorded_scope(document: Mapping[str, Any]) -> StudyScope:
    """The scope of the study ``study.json`` records (:class:`StudyScope`, with its problem),
    once the document holds together: its identity digest is that of its parts, it says which
    build it ran on, and it names the study and its strategy. No geometry, file or evaluator the
    problem names is needed."""
    if digest(document) != document.get("identity"):
        raise OptimizationError(
            f"{STUDY_NAME} does not hold together: its identity digest is not that of its parts"
        )
    try:
        Build.from_dict(document["software"]["build"])
    except SoftwareError as exc:
        raise OptimizationError(f"{STUDY_NAME}: {exc}") from None
    try:
        spec = parse_problem(document["problem"]["definition"])
    except ProblemConfigError as exc:
        raise OptimizationError(
            f"{STUDY_NAME}: its problem is no problem k4opt reads: {exc}"
        ) from None
    try:
        recorded_about(document.get("about"))
        recorded_origins(document)
    except StudyConfigError as exc:
        raise OptimizationError(f"{STUDY_NAME}: {exc}") from None
    named = [document.get("id"), document.get("created"), document.get("name")]
    if not all(isinstance(value, str) for value in named):
        raise OptimizationError(f"{STUDY_NAME} lacks the study's id, its creation time or its name")
    strategy = document.get("strategy")
    if not isinstance(strategy, Mapping) or not isinstance(strategy.get("name"), str):
        raise OptimizationError(f"{STUDY_NAME} records no strategy of the study: {strategy!r}")
    statistics = recorded_statistics(document, spec)
    try:
        study = recorded_study(spec, document.get("optimization"), str(named[2]), statistics)
    except StudyConfigError as exc:
        raise OptimizationError(f"{STUDY_NAME}: {exc}") from None
    scope = StudyScope.recorded(study, document)
    # the study's own strategy is the one its level's gives it, for its path (a grid: its
    # values and points, those its level's search domains make)
    level = study.strategies[scope.level].record
    problems = node_differences(level, strategy, scope)
    if problems:
        raise OptimizationError(f"{STUDY_NAME}: its strategy: {'; '.join(problems)}")
    return scope


def record_of(
    directory: Path,
    document: Mapping[str, Any],
    scope: StudyScope,
    number: int,
    params: Mapping[str, Any],
    read: dict[str, tuple[int, object]],
    selected: Mapping[str, Any] | None = None,
) -> tuple[TrialResult, list[str]]:
    """Trial ``number`` of the study of ``scope`` as its record ``trial-NNNNNN/summary.json``
    holds it, checked before anything trusts it, with the warnings of
    :func:`~k4opt.optimization._study.check_record`.

    ``params`` is what the strategy proposed (the candidate, with the study's fixed values, and
    the values of the trial ``selected`` of its study of the level below, if it has one),
    and ``read`` what the external references
    only candidates name read for the earlier trials
    (:func:`~k4opt.optimization._study.check_candidate_files`). The record must be made for this
    trial of this study with its evaluators, stack and code, and its assessment must recompute
    from its measurements; otherwise :class:`OptimizationError`. The one reading of a trial's
    record, live (before the ledger holds it) and when a study is read back
    (:func:`recorded`)."""
    name = trial_directory(number)
    where = f"trial {number}: {name}/{SUMMARY_NAME}"
    try:
        data = (directory / name / SUMMARY_NAME).read_bytes()
    except OSError as exc:
        if is_io_failure(exc):  # there or not, the filesystem cannot say: no record that is wrong
            raise RecordUnavailable(f"{where} cannot be read ({exc.strerror or exc})") from None
        raise OptimizationError(f"{where} cannot be read ({exc.strerror or exc})") from None
    try:
        summary = json.loads(data)
    except ValueError as exc:
        raise OptimizationError(f"{where} is not JSON: {exc}") from None
    added = {} if selected is None else selected["values"]
    candidate = scope.candidate({**params, **added})
    found = check_record(
        document, summary, number, candidate, scope.replicate, scope.judging, selected
    )
    warnings = [f"trial {number}: {w}" for w in found]
    if not isinstance(summary.get("id"), str):
        raise OptimizationError(f"{where} has no record id")
    check_candidate_files(read, summary, number)
    try:
        checked = CheckedRecord.from_summary(scope.spec, summary)
    except RecordError as exc:
        raise OptimizationError(f"{where}: {exc}") from None
    references = [parameter.name for parameter in scope.spec.parameters]
    result = TrialResult(
        number=number,
        status=str(checked.status),
        candidate={key: summary["candidate"][key] for key in references},
        assessment=checked.assessment,
        record=summary["id"],
        sha256=hashlib.sha256(data).hexdigest(),
        message=checked.message,
        elapsed_seconds=checked.elapsed_seconds,
        tasks=checked.tasks,
        selected=selected,
    )
    return result, warnings


def recorded(
    directory: Path,
    document: Mapping[str, Any],
    scope: StudyScope,
    number: int,
    params: Mapping[str, Any],
    told: object,
    read: dict[str, tuple[int, object]],
    selected: Mapping[str, Any] | None = None,
) -> tuple[TrialResult, list[str]]:
    """Trial ``number`` as the record its ledger names holds it (:func:`record_of`).

    ``told`` is the reference the ledger holds (``id``, ``sha256``, and ``path`` in the
    study): the record must be ``trial-NNNNNN/summary.json`` with exactly those bytes and that
    id; otherwise :class:`OptimizationError`.
    """
    relative = f"{trial_directory(number)}/{SUMMARY_NAME}"
    where = f"trial {number}: {relative}"
    reference = told if isinstance(told, Mapping) else {}
    if reference.get("path") != relative:
        raise OptimizationError(
            f"trial {number}: the ledger names a record at {reference.get('path')!r}, not "
            f"at {relative}"
        )
    if not looked(directory / relative, error=RecordUnavailable):
        raise OptimizationError(
            f"{where} cannot be read (it is gone), though the ledger names it: nothing "
            "shows what the trial's values rest on"
        )
    result, warnings = record_of(directory, document, scope, number, params, read, selected)
    if result.sha256 != reference.get("sha256"):
        raise OptimizationError(f"{where} is not the record the ledger names (other bytes)")
    if result.record != reference.get("id"):
        raise OptimizationError(
            f"{where} has the id {result.record!r}, but the ledger names record "
            f"{reference.get('id')!r}"
        )
    return result, warnings


def _seconds(value: object, where: str) -> float | None:
    """A time the JSON form of a study holds, checked as a record's
    (:func:`k4opt.record.read.seconds`)."""
    try:
        return seconds(value, where)
    except RecordError as exc:
        raise OptimizationError(str(exc)) from None


def best_trial(trials: Sequence[TrialResult], criteria: Criteria) -> TrialResult | None:
    """The best feasible ``valid`` trial of a study of a level below the top, by the one objective
    of its ``criteria`` (the lowest number among equals), ``None`` without one: a pure function
    of the trials' records, so that it can be checked again whenever they are read."""
    (objective,) = criteria.objectives
    sign = 1 if objective.direction == "minimize" else -1
    feasible = [
        t
        for t in trials
        if t.status == "valid"
        and t.feasible is True
        and t.assessment is not None
        and t.assessment.objectives
    ]
    if not feasible:
        return None

    def value(trial: TrialResult) -> tuple[int | float, int]:
        assert trial.assessment is not None
        assert trial.assessment.objectives
        return sign * trial.assessment.objectives[0].value, trial.number

    return min(feasible, key=value)


def no_best_trial(trials: Sequence[TrialResult]) -> str:
    """Why a study of a level below the top has no best trial, for the trial it stands for."""
    outcomes = {o: sum(t.outcome == o for t in trials) for o in OUTCOMES}
    held = ", ".join(f"{count} {o}" for o, count in outcomes.items() if count)
    return f"no feasible trial among {len(trials)}: {held}"


def check_inner(document: Mapping[str, Any], scope: StudyScope, trial: TrialResult) -> None:
    """Refuse a trial of the study ``document`` of ``scope`` whose link to its study of the level
    below does not hold: that study must be the one started for this trial, of the same problem
    with the same files, code and stack (its identity digest) and programs, with its values. Once
    the trial selected, or is ``unscored``, that study must have ended: every one of its trials
    run (those an interruption stopped not counted), or its strategy exhausted, and none running;
    the selected trial must be the
    best of it by its records, and the trial's candidate its values with those of that trial."""
    where = f"trial {trial.number}"
    inner = trial.inner
    if inner is None:
        raise OptimizationError(f"{where} stands for a study of the level below, but has none")
    below = inner.scope
    made_for = {"study": document["id"], "trial": trial.number}
    if below.level != scope.level + 1 or below.parent != made_for:
        raise OptimizationError(
            f"{where}: its inner study was started for {below.parent!r} at level {below.level}, "
            "not for this trial"
        )
    if below.path != (*scope.path, trial.number):
        raise OptimizationError(
            f"{where}: its inner study is reached by the trials {list(below.path)}, not "
            f"{[*scope.path, trial.number]}"
        )
    # as a resume compares them: titles only name things for a reader, and each level's
    # strategy is compared by its method
    theirs, ours = inner.document.get("optimization"), document.get("optimization")
    problems = level_differences(theirs, scope.study)
    if not same_json(compared_levels(theirs), compared_levels(ours)) or problems:
        raise OptimizationError(
            f"{where}: its inner study is not of the study's optimization (its recorded levels "
            f"differ{': ' + '; '.join(problems) if problems else ''})"
        )
    # its own strategy is the one its level's gives it (checked as it was read back, too)
    problems = node_differences(
        below.study.strategies[below.level].record, inner.document.get("strategy"), below
    )
    if problems:
        raise OptimizationError(f"{where}: its inner study's strategy: {'; '.join(problems)}")
    if not same_json(inner.document.get("statistics"), document.get("statistics")):
        raise OptimizationError(
            f"{where}: its inner study evaluates its trials with the statistics "
            f"{inner.document.get('statistics')!r}, not the study's {document.get('statistics')!r}"
        )
    if inner.document.get("identity") != document.get("identity"):
        raise OptimizationError(
            f"{where}: its inner study is not of the study's problem, files, code and stack (its "
            "identity differs)"
        )
    theirs, ours = inner.document.get("programs"), document.get("programs")
    if not same_json(theirs, ours):
        raise OptimizationError(f"{where}: its inner study ran other programs than the study")
    for name, value in below.fixed.items():
        given = trial.candidate.get(name, _MISSING)
        if (type(given), given) != (type(value), value):
            raise OptimizationError(
                f"{where}: its inner study fixes {name} at {value!r}, but the trial gives {given!r}"
            )
    best = best_trial(inner.trials, below.criteria)
    if trial.status == "unscored" or trial.selected is not None:
        ran = sum(t.status != "running" for t in inner.trials)
        running = [t.number for t in inner.trials if t.status == "running"]
        if running or (ran != scope.child_trials and not inner.exhausted):
            raise OptimizationError(
                f"{where} rests on its inner study, which ran {ran} of its "
                f"{scope.child_trials} trials, its strategy not exhausted, and has "
                f"{len(running)} still running"
            )
    if trial.status == "unscored":
        if best is not None:
            raise OptimizationError(
                f"{where} is unscored, but its inner study has the feasible trial {best.number}"
            )
        return
    selected = trial.selected
    if selected is None:
        return  # not yet: it has no record, its inner study still goes on or was just chosen
    if best is None or selected.get("trial") != best.number or selected.get("study") != inner.id:
        raise OptimizationError(
            f"{where} selected {thaw(selected)!r}, but the best trial of its inner study "
            f"{inner.id} is {None if best is None else best.number}"
        )
    values = selected.get("values")
    added = {k: v for k, v in best.candidate.items() if k not in below.fixed}
    if not isinstance(values, Mapping) or not same_json(values, added):
        raise OptimizationError(
            f"{where} selected the values {values!r}, but its inner study's best trial has "
            f"{added!r}"
        )
    complete = {**below.fixed, **added}
    given = dict(trial.candidate)
    if not same_json(given, complete):
        raise OptimizationError(
            f"{where} gives the candidate {given!r}, but its inner study's fixed values and "
            f"selected trial make it {complete!r}"
        )


def pareto_front(trials: Sequence[TrialResult], criteria: Criteria) -> tuple[int, ...]:
    """The numbers of the feasible ``valid`` trials that no other one dominates.

    A trial dominates another when it is at least as good in every objective, in that
    objective's direction, and better in one; trials with equal values do not dominate each
    other, so all of them stay on the front. The values compared are the recorded ones,
    uncertainties play no part.

    Each distinct point (the values, each to be minimized) is judged once, in sorted order: a
    point can only be dominated by one before it, and if it is, then by one on the front found
    so far. With two objectives that is the last one on the front, so the front takes a sort
    and one pass; with one, the first point alone is on it.
    """
    signs = [1 if o.direction == "minimize" else -1 for o in criteria.objectives]
    points: dict[tuple[int | float, ...], list[int]] = {}
    for t in trials:
        if t.status != "valid" or t.feasible is not True or t.assessment is None:
            continue
        measured = t.assessment.objectives
        if measured is not None:
            point = tuple(sign * m.value for sign, m in zip(signs, measured, strict=True))
            points.setdefault(point, []).append(t.number)
    front: list[tuple[int | float, ...]] = []
    for point in sorted(points):
        if len(point) == 2:  # the front so far has falling second values: the last is least
            dominated = bool(front) and front[-1][1] <= point[1]
        else:
            dominated = any(all(x <= y for x, y in zip(o, point, strict=True)) for o in front)
        if not dominated:
            front.append(point)
    return tuple(sorted(number for point in front for number in points[point]))


# --- the JSON form, read back ----------------------------------------------------------------

_KEYS = ("format", "study", "outcomes", "exhausted", "pareto", "trials")
_MAPPED = ("format", "study", "map", "outcomes", "exhausted", "pareto", "trials")
_TRIAL = (
    "number",
    "status",
    "outcome",
    "recovered",
    "candidate",
    "assessment",
    "elapsed_seconds",
    "message",
    "tasks",
    "record",
    "selected",
    "inner",
    "pareto",
)
_RECORDED = ("valid", "invalid", "failed")  # with a record, always; an error trial may have one
_UNRECORDED = ("rejected", "malformed", "unscored", "running")  # never
_SHA256 = re.compile(r"[0-9a-f]{64}")
_TASK = (
    "status",
    "required",
    "message",
    "elapsed_seconds",
    "peak_memory_bytes",
    "reused",
    "measurements",
)
_MEASUREMENT = ("stage", "metric", "value", "unit", "uncertainty")
_STATUSES = {  # how a task of each kind can end, as a record says
    Kind.GEOMETRY: (DONE, Status.FAILED),
    Kind.STAGE: (DONE, Status.FAILED, Status.BLOCKED),
    Kind.EVALUATOR: tuple(Status),
}
_MISSING = object()  # a parameter a candidate gives no value


def _refuse(where: str, problem: str) -> NoReturn:
    raise OptimizationError(f"not the JSON form of a study: {where} {problem}")


def _mapping(value: object, where: str, keys: Sequence[str] | None) -> Mapping[str, Json]:
    """``value`` as an object, with exactly ``keys`` unless ``None``."""
    if not isinstance(value, Mapping):
        _refuse(where, "is not an object")
    if keys is not None and set(value) != set(keys):
        missing, extra = sorted(set(keys) - set(value)), sorted(set(value) - set(keys))
        _refuse(where, f"lacks {missing} and has {extra}, other than the keys {list(keys)}")
    return value


def _number(value: object, where: str, *, optional: bool = False) -> int | float | None:
    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _refuse(where, f"is {value!r}, not a number")
    return value


def _flag(value: object, where: str) -> bool:
    if not isinstance(value, bool):
        _refuse(where, f"is {value!r}, not true or false")
    return value


def _text(value: object, where: str, *, optional: bool = False) -> str | None:
    if value is None and optional:
        return None
    if not isinstance(value, str):
        _refuse(where, f"is {value!r}, not text")
    return value


def _from_dict(data: object, *, mapped: bool = True) -> StudyResults:
    """:meth:`StudyResults.from_dict`; of a study of a level below the top (not ``mapped``),
    which has no map of its own. The map is what the study's definition makes of it, and is made
    anew from it: it is checked to be an object, and nothing it says is taken."""
    if mapped and isinstance(data, Mapping):
        # what an export adds, made from the study: nothing is taken from it
        added = [key for key in ("commands", "effects") if key in data]
        for key in added:
            _mapping(data[key], key, None)
        data = {key: value for key, value in data.items() if key not in added}
    keys = _MAPPED if mapped else _KEYS
    form = _mapping(freeze(data, "the JSON form of a study", OptimizationError), "it", keys)
    if mapped:
        _mapping(form["map"], "map", ("levels", "nodes", "edges", "alike"))
    if form["format"] != RESULTS_FORMAT:
        _refuse("its format", f"is {form['format']!r}, not {RESULTS_FORMAT!r}")
    study = _mapping(form["study"], "study", None)
    document = thaw(study)
    assert isinstance(document, dict)
    scope = recorded_scope(document)  # its identity digest is that of its parts
    if portable(document) != document:
        _refuse("study", "holds more of study.json than its JSON form keeps")
    declared = _Declared.of(study, scope)
    entries = form["trials"]
    if not isinstance(entries, tuple):
        _refuse("trials", "is not a list")
    trials: list[TrialResult] = []
    flags: list[object] = []
    for index, entry in enumerate(entries):
        trial, flag = _trial(entry, scope, declared, f"trials[{index}]")
        if trials and trial.number <= trials[-1].number:
            _refuse(f"trials[{index}]", f"is trial {trial.number}, after trial {trials[-1].number}")
        held = trial.inner is not None or trial.selected is not None
        if scope.nested and (held or trial.status in (*_RECORDED, "unscored")):
            check_inner(document, scope, trial)
        elif not scope.nested and held:
            _refuse(f"trial {trial.number}", "has an inner study, of a study that has none")
        trials.append(trial)
        flags.append(flag)
    results = StudyResults(
        name=document["name"],  # checked by recorded_scope
        id=document["id"],
        created=document["created"],
        problem=scope.spec,
        document=study,
        trials=tuple(trials),
        pareto=pareto_front(trials, scope.criteria),
        exhausted=_flag(form["exhausted"], "exhausted"),
    )
    if form["pareto"] != results.pareto:
        _refuse("pareto", f"is {form['pareto']!r}, but the front of its trials is {results.pareto}")
    for trial, flag in zip(trials, flags, strict=True):
        if flag != (trial.number in results.pareto):
            _refuse(f"trial {trial.number}'s pareto", f"is {flag!r}, other than its front")
    outcomes = dict(_mapping(form["outcomes"], "outcomes", OUTCOMES))
    if outcomes != dict(results.outcomes):
        _refuse("outcomes", f"are {outcomes}, but its trials {dict(results.outcomes)}")
    return results


@dataclass(frozen=True, slots=True)
class _Declared:
    """What a study's evaluators declare, as its ``study.json`` records their implementations,
    and the level plan of its trials: what each trial's tasks are checked against."""

    plan: Plan
    implementations: Mapping[str, Declaration]  # by binding
    demands: Demands

    @classmethod
    def of(cls, study: Mapping[str, Json], scope: StudyScope) -> _Declared:
        spec = scope.spec
        recorded = _mapping(study.get("implementations"), "study's implementations", None)
        try:
            declared = {
                binding: Declaration.from_dict(_declared_name(binding, entry), entry, RecordError)
                for binding, entry in recorded.items()
            }
            check_entries(spec, declared, RecordError)
            criteria = [j.criteria for j in scope.study.judgings if j.criteria is not None]
            demands = check_bindings(spec, declared, RecordError, criteria)
        except (RecordError, KeyError, AttributeError) as exc:
            _refuse("study's implementations", f"do not declare what its problem binds: {exc}")
        bound = {entry.binding: declared[entry.binding] for entry in spec.evaluators}
        return cls(judged_plan(spec, scope.judging), FrozenMap(bound), demands)


def _declared_name(binding: str, entry: object) -> str:
    """The name of the evaluator the implementation of ``binding`` declares, as a study records
    it: the binding names the problem's use of it, never the implementation."""
    name = entry.get("name") if isinstance(entry, Mapping) else None
    if not isinstance(name, str) or not name.strip():
        raise RecordError(f"implementation of {binding!r} names no evaluator: {name!r}")
    return name


def _trial(
    entry: object, scope: StudyScope, declared: _Declared, where: str
) -> tuple[TrialResult, object]:
    """One trial of the JSON form, as :func:`record_of` and the ledger make it, and
    its ``pareto`` flag."""
    data = _mapping(entry, where, _TRIAL)
    number, status = data["number"], data["status"]
    if isinstance(number, bool) or not isinstance(number, int) or number < 0:
        _refuse(f"{where}.number", f"is {number!r}, not a trial number")
    where = f"trial {number}"
    if status not in (*_RECORDED, *_UNRECORDED, "error"):
        _refuse(f"{where}'s status", f"is {status!r}, not a status of a trial")
    assert isinstance(status, str)
    record_id, sha256 = _record(data["record"], where)
    held = record_id is not None
    if (status in _RECORDED and not held) or (status in _UNRECORDED and held):
        _refuse(where, f"is {status} {'with' if held else 'without'} a record")
    elapsed = _seconds(data["elapsed_seconds"], f"{where}'s elapsed_seconds")
    if not held and elapsed is not None:
        _refuse(where, "has the time of a record, without a record")
    message = _text(data["message"], f"{where}'s message", optional=True)
    tasks = _tasks(data["tasks"], scope, declared, status, message, where)
    trial = TrialResult(
        number=number,
        status=status,
        candidate=_candidate(data["candidate"], scope, held, where),
        assessment=_assessment(data["assessment"], scope, status, tasks, where),
        record=record_id,
        sha256=sha256,
        message=message,
        elapsed_seconds=elapsed,
        tasks=tasks,
        recovered=_flag(data["recovered"], f"{where}'s recovered"),
        selected=_selected(data["selected"], where),
        inner=None if data["inner"] is None else _from_dict(data["inner"], mapped=False),
    )
    if data["outcome"] != trial.outcome:
        _refuse(f"{where}'s outcome", f"is {data['outcome']!r}, its status gives {trial.outcome!r}")
    return trial, data["pareto"]


def _tasks(
    value: object,
    scope: StudyScope,
    declared: _Declared,
    status: str,
    message: str | None,
    where: str,
) -> dict[str, RecordedTask]:
    """The tasks of a trial of the JSON form, in plan order, checked as far as the JSON form
    allows, never further than a record is: those of the level plan,
    whatever the order of their keys, each with a status its kind can end with, required as the
    plan says, blocked exactly when a task it reads did not succeed, its measurements well formed
    and, for an evaluation that was called, what its implementation declares and a valid one must
    carry; and the trial's status and message those its required tasks give. None for a trial
    without a record of its evaluation (``valid``, ``invalid``, ``failed``)."""
    at = f"{where}'s tasks"
    named = _mapping(value, at, None)
    if status not in _RECORDED:
        if named:
            _refuse(at, f"are given, but the trial is {status}")
        return {}
    plan = declared.plan
    labels = [task.id.label for task in plan.tasks]
    if sorted(named) != sorted(labels):
        _refuse(at, f"are {sorted(named)}, not the tasks of its plan {labels}")
    tasks = {
        task.id.label: _task(named[task.id.label], task.id, task.required, f"{at}.{task.id.label}")
        for task in plan.tasks
    }
    ended = {
        task.id: TaskResult(task.id, tasks[task.id.label].status, tasks[task.id.label].message)
        for task in plan.tasks
    }
    try:
        settled = settle(plan, ended, RecordError)
        for task in plan.of(Kind.EVALUATOR):
            recorded = tasks[task.id.label]
            if recorded.status != Status.BLOCKED:
                check_measurements(
                    scope.spec,
                    task.id,
                    declared.implementations[task.id.name],
                    declared.demands.get(task.id, ()),
                    Status(recorded.status),
                    recorded.measurements,
                    RecordError,
                )
    except RecordError as exc:
        _refuse(at, f"do not hold up: {exc}")
    expected = (candidate_status(plan, settled), candidate_message(plan, settled))
    if (status, message) != expected:
        _refuse(
            where,
            f"is {status} ({message!r}), but its required tasks make it {expected[0]} "
            f"({expected[1]!r})",
        )
    return tasks


def _task(value: object, task: TaskId, required: bool, at: str) -> RecordedTask:
    """One task of a trial of the JSON form, as :meth:`~k4opt.record.RecordedTask.to_dict`
    writes it, checked as a record's is."""
    data = _mapping(value, at, _TASK)
    status = _text(data["status"], f"{at}.status")
    if status not in _STATUSES[task.kind]:
        _refuse(f"{at}.status", f"is {status!r}, not how a {task.kind} ends")
    if _flag(data["required"], f"{at}.required") is not required:
        _refuse(f"{at}.required", f"is {data['required']!r}, but its plan says {required!r}")
    message = _text(data["message"], f"{at}.message", optional=True)
    if status not in (DONE, Status.VALID) and not (message and message.strip()):
        _refuse(at, f"is {status}, without a message saying why")
    try:
        memory = peak(data["peak_memory_bytes"], f"{at}.peak_memory_bytes")
    except RecordError as exc:
        _refuse(at, str(exc))
    items = data["measurements"]
    if not isinstance(items, tuple):
        _refuse(f"{at}.measurements", "is not a list")
    recorded = RecordedTask(
        task,
        status,
        required,
        message,
        _seconds(data["elapsed_seconds"], f"{at}.elapsed_seconds"),
        memory,
        _flag(data["reused"], f"{at}.reused"),
        tuple(_measurement(item, f"{at}.measurements[{i}]") for i, item in enumerate(items)),
    )
    try:  # as a record's task is checked
        check_recorded(recorded, RecordError)
    except RecordError as exc:
        _refuse(at, f"does not hold up: {exc}")
    return recorded


def _measurement(value: object, at: str) -> Measurement:
    data = _mapping(value, at, _MEASUREMENT)
    try:
        return Measurement(
            _text(data["stage"], f"{at}.stage"),  # type: ignore[arg-type]
            _text(data["metric"], f"{at}.metric"),  # type: ignore[arg-type]
            _number(data["value"], f"{at}.value"),  # type: ignore[arg-type]
            _text(data["unit"], f"{at}.unit", optional=True),
            _number(data["uncertainty"], f"{at}.uncertainty", optional=True),
        )
    except EvaluationContractError as exc:
        _refuse(at, f"is no measurement: {exc}")


def _selected(value: object, where: str) -> Mapping[str, Json] | None:
    """The trial of its inner study a trial selected, ``None`` without one; checked against that
    study by :func:`check_inner`."""
    return (
        None
        if value is None
        else _mapping(value, f"{where}'s selected", ("study", "trial", "values"))
    )


def _record(value: object, where: str) -> tuple[str | None, str | None]:
    """The id and SHA-256 of the record a trial was read from; ``(None, None)`` without one."""
    if value is None:
        return None, None
    named = _mapping(value, f"{where}'s record", ("id", "sha256"))
    record_id, sha256 = named["id"], named["sha256"]
    if not isinstance(record_id, str):
        _refuse(f"{where}'s record id", f"is {record_id!r}, not text")
    if not isinstance(sha256, str) or not _SHA256.fullmatch(sha256):
        _refuse(f"{where}'s record sha256", f"is {sha256!r}, not a SHA-256")
    return record_id, sha256


def _candidate(value: object, scope: StudyScope, held: bool, where: str) -> dict[str, Scalar]:
    """The candidate of a trial, in the problem's order whatever the order of its keys: with a
    record, a value of every parameter; without one (running, rejected, an error),
    the values the study fixes and what the strategy proposed; always with the study's
    fixed values, type and value."""
    spec = scope.spec
    named = _mapping(value, f"{where}'s candidate", None)
    names = [parameter.name for parameter in spec.parameters]
    expected = names if held else [name for name in names if name in named]
    if sorted(named) != sorted(expected):
        _refuse(f"{where}'s candidate", f"names {list(named)}, not the parameters {expected}")
    candidate = {name: named[name] for name in expected}
    parameters = {parameter.name: parameter for parameter in spec.parameters}
    study = scope.study
    domains: dict[str, Domain] = {}  # what this level and those below it search
    for level in range(scope.level, study.depth + 1):
        domains |= dict(study.domains(level))
    for name, item in candidate.items():
        try:  # its type, and the search domain of a value searched, as the ledger checks them
            if name in domains and name not in scope.fixed:
                in_domain(parameters[name], domains[name], item)
            else:  # held: compared with the study's value below
                validate_value(parameters[name], item)
        except CandidateError as exc:
            _refuse(f"{where}'s candidate", f"does not hold up: {exc}")
    for name, fixed in scope.fixed.items():
        given = candidate.get(name, _MISSING)
        if given is _MISSING or (type(given), given) != (type(fixed), fixed):
            shown = "no value" if given is _MISSING else repr(given)
            _refuse(
                f"{where}'s candidate",
                f"gives {name} {shown}, but the study fixes it at {fixed!r}",
            )
    return candidate  # type: ignore[return-value]  # scalars, checked above


def _assessment(
    value: object, scope: StudyScope, status: str, tasks: Mapping[str, RecordedTask], where: str
) -> Assessment | None:
    """The assessment of a trial with a valid, invalid or failed record: exactly the one its
    tasks' measurements give against the criteria of its level, judged as a record is
    (:func:`~k4opt.record.assess.judge_tasks`; a study's trials represent their candidates)."""
    if status not in _RECORDED:
        if value is not None:
            _refuse(f"{where}'s assessment", f"is given, but the trial is {status}")
        return None
    try:
        judged = judge_tasks(scope.criteria, Status(status), True, tasks)
    except RecordError as exc:
        _refuse(f"{where}'s assessment", f"cannot be made from its tasks: {exc}")
    if not same_json(value, judged.to_dict()):
        _refuse(
            f"{where}'s assessment",
            f"is {thaw(value)!r}, but its tasks' measurements judge it {judged.to_dict()!r}",  # type: ignore[arg-type]
        )
    return judged
