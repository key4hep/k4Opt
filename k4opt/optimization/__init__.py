"""Optimization component: search a problem's parameters for its best candidates.

A *study* says what to optimize of a problem, and how (:class:`StudySpec`): the objectives and
constraints its candidates are judged by, the parameters it searches, each in a search domain,
those it holds at one value, its levels (one for a flat study; a level below the top tunes, for
each candidate of the level above, its own parameters by an objective of its own) and the
*strategy* that proposes the candidates. A study file (:func:`load_study`,
``k4opt.study/v1alpha1``) names its problem and says all that; :func:`parse_study` reads one from
a document. Neither changes the problem, which means the same whichever study runs it.

:func:`optimize` runs a study: the strategy proposes candidates, each is evaluated as ``k4opt
evaluate`` evaluates one, into a trial directory of the study, and the study keeps each trial in
its ledger as the trial's ``summary.json`` holds it, then tells the strategy. The strategy is
Optuna's TPE sampler by default (``optuna``, imported only when a study runs with it), a grid of
every point of the study's finite search domains (``grid``), which needs nothing besides k4opt,
or a strategy of one's own: a class with ``propose``, ``proposed`` and ``tell``
(:class:`Strategy`), made for the study with a
:class:`StudyContext` and its settings, which proposes :class:`Proposal` values (or answers
:data:`WAITING` or :data:`EXHAUSTED`) and is told each trial's :class:`Feedback`. A study keeps
everything it is made with in ``study.json``, its trials in its own ledger whatever the strategy,
and can be resumed with exactly that. :func:`load_results` reads a study back, checked and
without changing it, for inspection and export, and needs no strategy, problem file or code;
:func:`trade_offs` asks it which feasible trials give up at most so much of some objectives
against a reference trial for at least so much of others. :func:`study_map` says what a study
runs at each of its levels, before it runs: what reads what, what sets what, what decides and how
often each task runs anew (:class:`StudyMap`). See https://key4hep.github.io/k4Opt/reference/study/.

Typical use::

    from k4opt.optimization import Rule, load_results, load_study, optimize, trade_offs

    study = load_study("studies/cld-pi0-explore.yaml")  # its problem, strategy and budget
    report = optimize(study, "runs/cld-pi0-explore", workers=8)
    report.pareto  # the trials on the Pareto front of the feasible valid ones

    results = load_results("runs/cld-pi0-explore")  # later, anywhere the directory is
    results.trial(12).assessment.objectives  # each with its value, unit and uncertainty
    results.trial(12).measurements  # every measurement of its valid evaluations, by MetricRef
    trade_offs(results, 12, [Rule("gamma/calo.photon/simulation/res", "worsen", 0.05)]).matches
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from typing import Literal

from k4opt.evaluation import Scalar
from k4opt.execution import Activity, Implementations, Rejected, RunOutcome
from k4opt.execution.batch import Batch
from k4opt.execution.profiles import resolve
from k4opt.optimization import _evaluate, _run
from k4opt.optimization._config import SCHEMA_VERSION, load_study, parse_study
from k4opt.optimization._custom import load_strategy
from k4opt.optimization._proposal import (
    EXHAUSTED,
    WAITING,
    Answer,
    Checkpointing,
    Feedback,
    Proposal,
    Strategy,
    StudyContext,
)
from k4opt.optimization._read import load
from k4opt.optimization._results import OUTCOMES, StudyResults, TrialResult
from k4opt.optimization._spec import About, Level, StrategySpec, StudySpec
from k4opt.optimization._strategy import STRATEGIES
from k4opt.optimization._study import STUDY_NAME
from k4opt.optimization._tradeoffs import RULE_KINDS, Rule, TradeOffs, trade_offs
from k4opt.optimization.about import load_about
from k4opt.optimization.errors import OptimizationError, StudyConfigError
from k4opt.optimization.studymap import (
    MapEdge,
    MapLevel,
    MapNode,
    StudyMap,
    planned_runs,
    study_map,
)
from k4opt.program import Observation

__all__ = [
    "EXHAUSTED",
    "OUTCOMES",
    "RULE_KINDS",
    "SCHEMA_VERSION",
    "STRATEGIES",
    "STUDY_NAME",
    "WAITING",
    "About",
    "Answer",
    "Checkpointing",
    "Feedback",
    "Level",
    "MapEdge",
    "MapLevel",
    "MapNode",
    "OptimizationError",
    "Proposal",
    "Rule",
    "Strategy",
    "StrategySpec",
    "StudyConfigError",
    "StudyContext",
    "StudyMap",
    "StudyResults",
    "StudySpec",
    "TradeOffs",
    "TrialResult",
    "evaluate",
    "load_about",
    "load_results",
    "load_strategy",
    "load_study",
    "optimize",
    "parse_study",
    "planned_runs",
    "study_map",
    "trade_offs",
]


def optimize(
    study: StudySpec | str | os.PathLike[str],
    output: str | os.PathLike[str],
    *,
    trials: int | None = None,
    implementations: Implementations = (),
    resume: bool = False,
    workers: int | Literal["auto", "inline"] | Batch | None = None,
    on: str | None = None,
    jobs: int | None = None,
    reuse: Sequence[str | os.PathLike[str]] = (),
    observe: Observation = "files",
    warn: Callable[[str], None] | None = None,
    progress: Callable[[TrialResult], None] | None = None,
    activity: Callable[[Activity], None] | None = None,
    status: Callable[[str], None] | None = None,
) -> StudyResults:
    """Run ``study`` in ``output`` until it has ``trials`` trials in all (the study's own total
    without it, or a grid's every point), or its strategy has nothing more to propose.

    ``study`` is a :class:`StudySpec` or the path of a study file (:func:`load_study`). The
    problem's evaluators are measured by the classes their entries name; ``implementations``
    (evaluator classes, as :func:`~k4opt.evaluation.load_evaluator` returns them: by binding, or
    each for the binding named as the evaluator it declares) supply those whose entries name none,
    and a class given for one that names its own is refused. Every trial gets new
    instances. A new study needs an ``output`` that does not exist or is empty. ``resume``
    continues the study in ``output``: it must have been made with the same problem, files,
    evaluators, geometry, Key4hep stack and k4opt code (and Optuna version, for its strategy), the
    same optimization (values held, levels, their budgets and objectives below the top) and the
    same strategy, and is refused otherwise; the study must state the recorded strategy (a seed it
    leaves out is the recorded one). Trials a stopped session left without a result are
    evaluated again first, under their numbers; ``trials`` counts every trial, and each ends with
    a result, so a resume with as many as the study has only finishes those. An evaluation lost
    to what is no evidence against the candidate (the infrastructure, a process killed from
    outside, another software environment) is no result: its trial is evaluated again, and its
    strategy never hears of it; a trial lost three times in a session stops the study, still
    running, for a resume. Each trial of a study with levels below its top stands for
    a study of the level below, in ``output/inner``. ``workers`` says
    where the tasks run, as for :meth:`~k4opt.execution.EvaluationSession.open`: ``"inline"``
    (the default), one after another in this process (an evaluator that crashes the process ends
    the study, which ``resume`` continues), or that many worker processes, of one trial and of
    several (``k4opt optimize`` runs one by default); the strategy is asked for a candidate only
    when a slot would otherwise be idle, and told each trial as it ends. ``on`` names an
    execution profile instead (:mod:`k4opt.execution.profiles`: ``workers`` for one of this
    machine, ``jobs`` at once for one of a batch system, whose jobs must find this process's
    software: start it in the environment the profile's recipe makes, as ``k4opt optimize --on``
    does by itself). None of it is part of the study. A
    trial a stage or an evaluation of which runs longer than the problem's ``timeout`` for it
    fails, and the study goes on. A stage of a trial is not run again when a stage with its
    signature made its output already (the same definition, inputs, geometry, files, programs,
    environment and k4opt code): in this session, in an earlier trial
    of the study (on a resume), or in the runs and studies ``reuse`` names; its record says where
    the output comes from. Neither is part of the study, nor is ``observe``: how closely each
    stage's program is watched, as for :meth:`~k4opt.execution.EvaluationSession.open`; another
    study reuses an output only if its stage was watched at the ``files`` level.

    ``warn`` is called with each warning, ``progress`` with each trial as it ends, the trials a
    resume finishes first (``recovered``), ``activity`` with what runs whenever that changes
    (:class:`~k4opt.execution.Activity`: trials under way, busy slots), and ``status`` with what
    is waited for before the first trial on a batch system (jobs an earlier session left being
    removed, the job that checks where the jobs run); each trial is given as
    :func:`load_results` reads it back, and so is the study once the trials ended. Invalid and
    failed candidates, those an evaluator rejects and proposals that are no candidate end their
    trial, and the study goes on. Raises :class:`OptimizationError` for a study that cannot start
    or resume, and when a trial stops it (a broken evaluation contract, a record that does not
    hold up); a :class:`~k4opt.errors.K4OptError` for an invalid study, problem or evaluator,
    before anything is created. Ctrl-C, SIGTERM and SIGHUP stop the running trials (kept with their
    records if published, left running otherwise, for a resume), remove the lock and raise
    :class:`KeyboardInterrupt`; a trial that stops the study stops the others the same way.
    """
    if not isinstance(study, StudySpec):
        study = load_study(study)
    return _run.optimize(
        study,
        output,
        trials=trials,
        implementations=implementations,
        resume=resume,
        workers=resolve(on, workers=workers, jobs=jobs),
        reuse=reuse,
        observe=observe,
        warn=warn or (lambda message: None),
        progress=progress or (lambda trial: None),
        activity=activity,
        status=status,
    )


def evaluate(
    study: StudySpec | str | os.PathLike[str],
    output: str | os.PathLike[str],
    *,
    values: Mapping[str, Scalar] | None = None,
    replicate: int | None = None,
    implementations: Implementations = (),
    inputs: Mapping[str, str | os.PathLike[str]] | None = None,
    workers: int | Literal["auto", "inline"] | Batch | None = None,
    on: str | None = None,
    jobs: int | None = None,
    reuse: Sequence[str | os.PathLike[str]] = (),
    observe: Observation = "files",
    warn: Callable[[str], None] | None = None,
    status: Callable[[str], None] | None = None,
    activity: Callable[[Activity], None] | None = None,
) -> RunOutcome | Rejected:
    """Evaluate the one candidate of ``study``, a study that searches nothing (no
    ``optimization``), into ``output``, which must not exist: ``k4opt evaluate``.

    ``study`` is a :class:`StudySpec` or the path of a study file (:func:`load_study`). The
    candidate is the values the study fixes, ``values`` for parameters it does not fix (one it
    fixes is refused: a study's value is never overridden), and the problem's defaults for the
    rest; it is evaluated with the study's statistics (the events of each sample and the seed
    every stage's derives from), or with the seeds of ``replicate``: the same candidate on other
    events (a study that checks a trial states its own). No criteria judge it: every evaluation
    is required, and none is assessed.
    ``implementations``, ``inputs`` (``{"SAMPLE/STAGE": file}``, a file that stands in for a
    stage: it must hold as many events as the study evaluates of the sample, and no seed is
    claimed for it), ``workers`` and ``observe`` are those of
    :meth:`~k4opt.execution.EvaluationSession.open` (``on`` and ``jobs`` as for
    :func:`optimize`), ``reuse`` the runs and studies whose stages a
    stage with the same signature reuses. ``warn`` is called with each warning, ``status`` with
    what is waited for before the candidate runs on a batch system, ``activity`` with what runs
    (:class:`~k4opt.execution.Activity`) whenever that changes. An evaluator's
    ``check`` may reject the candidate (:class:`~k4opt.execution.Rejected`, nothing created).
    Raises :class:`OptimizationError` for a study that searches something, and a
    :class:`~k4opt.errors.K4OptError` for an invalid study, problem, candidate or evaluator,
    before anything is created."""
    if not isinstance(study, StudySpec):
        study = load_study(study)
    return _evaluate.evaluate(
        study,
        output,
        values=values,
        replicate=replicate,
        implementations=implementations,
        inputs=inputs,
        workers=resolve(on, workers=workers, jobs=jobs),
        reuse=reuse,
        observe=observe,
        warn=warn,
        status=status,
        activity=activity,
    )


def load_results(directory: str | os.PathLike[str]) -> StudyResults:
    """The study in ``directory``, as its ledger and records hold it, for inspection and export.

    Nothing is evaluated, created, locked, recovered or written, no strategy is needed (nor
    Optuna, for a study it ran), and the problem, its workspace, geometry and evaluators the study
    was made with need not exist any more: nothing of them is read or imported. Every trial the
    ledger holds is read back and checked: a trial with a record has the bytes its ledger names,
    belongs to this trial of this study, and its assessment recomputes from its measurements. A
    study in progress is read as it is at that moment.

    Raises :class:`OptimizationError` for a directory that is no study, a ledger that is missing
    or does not hold up, and any record that does not hold up; a record is never skipped.
    """
    return load(directory)
