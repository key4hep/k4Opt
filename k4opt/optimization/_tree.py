"""Internal: the studies of one run, a tree of them: an ordinary study alone, or a study each of
whose trials stands for a study of the level below; the same whatever strategy proposes.

One session evaluates the candidates of every study of the tree, so that they share its workers
and its stages. :class:`Tree` is the source of those candidates
(:meth:`~k4opt.execution.EvaluationSession.evaluate_each`): each is asked for when a slot would
otherwise be idle, from the open studies below first, then a new trial of a study above; it gives
``WAIT`` while what it could do next waits for what runs. Each study's strategy proposes its
trials (:mod:`._proposal`), and each trial ends as any trial does (:mod:`._trials`): kept in the
study's ledger first, its strategy told after.

A strategy may answer that it waits for a trial under way to end, which holds no slot, or that it
is exhausted, or say so itself after its last proposal (a grid all of whose points were
proposed): its study keeps that in its ledger, asks for no more trials, and is done once those
under way ended. A proposal that is no candidate of the study is a ``malformed`` trial, and the
study asks again; one its ledger cannot keep as given stops the study.

A study below the top whose trials share a stage (:func:`_shares`) asks for one trial, then
holds back until something it started ended: the others would only wait for that stage, and their
proposals would know nothing yet. A stage that waits holds no slot, but the candidates under way
are as many as the slots at most (:meth:`~k4opt.execution.EvaluationSession.evaluate_each`), so
each place they would take is one another study could use. Meanwhile the places go to the other
studies, and to new trials above; one nothing else would use goes to a study held back all the
same. A resumed study is held back again until something it started ended: what its trials share
may never have been made, or be gone. The top study is never held back: nothing else would use
the places.

A trial of a study with a level below (a *parent* trial) goes through these states, each decided
from what its ledger and the study below hold, so that a run stopped anywhere goes on from where it
was:

- proposed, then the study of the level below created, with the id the trial decides
  (:func:`~k4opt.optimization._read.inner_id`), so that creating it again is making the same one;
- that study runs until ``trials`` of its trials ended, or its strategy is exhausted;
- its best feasible trial is selected from the records (``selected`` in the ledger), or, without
  one, the parent is ``unscored``. Selected once: a selection that later differs stops the run;
- the selected candidate is evaluated once more, on new events (the scope's replicate), into the
  parent's trial directory; what an interruption left there stays, beside the new attempts;
- the parent gets that record, as any trial gets its own.

No trial is ever ended by what stopped its evaluation without a verdict: Ctrl-C, SIGTERM, a crash or
a loss (:class:`~k4opt.execution.errors.LostError`: the infrastructure, a process killed from
outside, another software environment where it ran). It stays running, and is evaluated again under
its number, with its values and statistics: a lost one at once, in new attempts beside what the lost
evaluation left (the ledger keeps each loss), one a session left by the next session (``pending``).
Its strategy is told nothing until it ends with a result, so no trial is spent on what is no
evidence, and no strategy needs to know. A trial lost :data:`MAX_LOSSES` times in one session stops
the study, still running, for a resume; so does one whose run directory cannot be written
(:class:`~k4opt.execution.errors.UnfencedLossError`), at once: evaluated again where nothing can be
written, it could only fail as an error of its own; and one whose job went beyond a limit of its
batch system (:class:`~k4opt.execution.errors.ResourceLossError`: its memory, scratch disk or run
time), or is one the batch system never runs as it is asked for
(:class:`~k4opt.execution.errors.RefusedLossError`), at once: every new attempt would end the same
way until the execution profile changed.
A parent trial goes on with its study, and its selected candidate is evaluated again as above.
The root's lock covers the tree, and a study of a level below is run through its root alone.
"""

from __future__ import annotations

import contextlib
import json
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from k4opt.errors import exists, make_dirs
from k4opt.execution import WAIT, EvaluationSession, Rejected, RunOutcome, RunRequest, Wait
from k4opt.execution.errors import (
    InfrastructureLossError,
    LostError,
    OwnedError,
    ResourceLossError,
    UnfencedLossError,
)
from k4opt.frozen import same_json
from k4opt.optimization._checkpoint import StateFiles, capable, restored
from k4opt.optimization._custom import Custom
from k4opt.optimization._keep import Keeper
from k4opt.optimization._ledger import (
    LEDGER_NAME,
    Ledger,
    LedgerWriter,
    NotSetUpError,
    read_ledger,
)
from k4opt.optimization._proposal import (
    EXHAUSTED,
    WAITING,
    MalformedError,
    Strategy,
    checked,
    exhausted,
    recordable,
)
from k4opt.optimization._read import inner_id, results_of, trial_result
from k4opt.optimization._results import TrialResult, best_trial, no_best_trial
from k4opt.optimization._scope import StudyScope
from k4opt.optimization._strategy import node_record, open_strategy
from k4opt.optimization._study import (
    INNER_NAME,
    STUDY_NAME,
    inner_directory,
    looked,
    new_document,
    now,
    read_study,
    strategy_digest,
    trial_directories,
    trial_directory,
    write_study,
)
from k4opt.optimization._trials import (
    OpenStudy,
    Progress,
    Warn,
    check_trials,
    checked_record,
    close_unfinished,
    lose,
    malform,
    recover,
    replay,
    settle,
    told_proposed,
    unscore,
)
from k4opt.optimization.errors import OptimizationError, RecordUnavailable
from k4opt.problem.plan import Kind, judged_plan
from k4opt.record import SUMMARY_NAME, unverified_edits
from k4opt.usercode import raised

type Check = Callable[[Mapping[str, Any], Mapping[str, Any], StudyScope], None]
"""What refuses to resume a study with what this session runs: ``study.json``, the session's
identity and the scope the study must have."""


class _Opened:
    """What :meth:`Tree._ask` answers once it opened the study a new parent trial stands for."""


_OPENED = _Opened()


@dataclass(slots=True)
class _Node:
    """One study of the tree: its ``budget`` of trials still to ask for, its trials being
    evaluated (``in_flight``: their directories, by number), those to evaluate again before any
    new one (``pending``: running, without a result, as a session left them or a loss), the
    evaluations of each lost in this session (``losses``) and the trials that stand for an open
    study of the level below (``open``: that study, by number)."""

    study: OpenStudy
    budget: int
    in_flight: dict[int, Path] = field(default_factory=dict)
    pending: deque[int] = field(default_factory=deque)
    losses: dict[int, int] = field(default_factory=dict)
    open: dict[int, _Node] = field(default_factory=dict)
    # asks for no more while something of it is under way, until something it started ended
    held: bool = False
    # its strategy has nothing more to propose
    exhausted: bool = False
    # how the trials of the studies below ended that its ``unscored`` trials stand for, at the
    # level where something ran
    below: set[str] = field(default_factory=set)
    parent: _Node | None = None


def _shares(scope: StudyScope) -> bool:
    """Whether the candidates a study of ``scope`` below the top has evaluated share a stage that
    makes files: one that no parameter it or a level below it searches reaches, which the first
    candidate makes and the others reuse (or would wait for). Its candidates are those of its own
    level (its trials, or for a study whose trials stand for studies below, their selected
    candidates on new events) and those of every level below it, each evaluated as its level
    plans it."""
    study = scope.study
    levels = range(scope.level, study.depth + 1)
    searched = {n for level in levels for n in study.parameters_of(level)} - set(scope.fixed)
    return any(
        task.id.kind is Kind.STAGE
        and task.given is None
        and task.directory is not None
        and not searched & set(task.varies)
        for level in levels
        for task in judged_plan(study.problem, study.judging(level)).tasks
    )


def open_ledger(
    directory: Path, document: Mapping[str, Any], resume: bool, states: bool = False
) -> tuple[LedgerWriter, bool]:
    """The ledger of the study ``document`` describes in ``directory`` to write, committed to its
    strategy, which keeps a state of its own if ``states``: made for a new study; for a resumed
    one opened, a line a killed process cut short removed (then ``True``), or made if the process
    that made the study stopped before it made its ledger (nothing ran in it)."""
    study, strategy = document["id"], strategy_digest(document["strategy"])
    if not resume:
        return LedgerWriter.create(directory, study, strategy, states=states), False
    try:
        return LedgerWriter.open(directory, study, strategy)
    except NotSetUpError:
        if trial_directories(directory) or looked(directory / INNER_NAME, exists):
            raise OptimizationError(
                f"{directory} has trials, but no ledger that holds them; the study cannot go on "
                "without it"
            ) from None
    (directory / LEDGER_NAME).unlink(missing_ok=True)  # not one line of it was written
    return LedgerWriter.create(directory, study, strategy, states=states), False


@dataclass(slots=True)
class _Validated:
    """A study of the tree, read and checked before anything of the tree is written: where it is,
    its ``study.json``, scope and ledger as read (``None`` for one that has none yet), whether it
    goes on (``resumed``: its ledger is opened as a resume opens one, whatever is left of it) or
    is still to create (``created``: its directory and ``study.json`` are made first), its
    strategy made and given the state it committed (``states``, and ``since``: the ``seq`` of the
    first event it is still to be told), its trials as they read back (``results``, ``read``: what
    reference-only candidates read), and the studies of the level below its running trials stand
    for, likewise (``children``, by trial)."""

    directory: Path
    document: Mapping[str, Any]
    scope: StudyScope
    ledger: Ledger | None
    resumed: bool
    strategy: Strategy
    states: StateFiles | None
    since: int
    results: list[TrialResult]
    read: dict[str, tuple[int, object]] = field(default_factory=dict)
    children: dict[int, _Validated] = field(default_factory=dict)
    created: bool = False


def read_study_ledger(directory: Path, document: Mapping[str, Any]) -> Ledger | None:
    """The ledger of the study ``document`` describes in ``directory``, read without writing
    anything (a line a killed process cut short left out); ``None`` if the process that made the
    study stopped before its ledger held a line (nothing ran in it). Raises
    :class:`OptimizationError` for a study that has trials but no ledger, and for a ledger that
    does not hold up."""
    try:
        return read_ledger(directory, document["id"], strategy_digest(document["strategy"]))
    except NotSetUpError:
        if trial_directories(directory) or looked(directory / INNER_NAME, exists):
            raise OptimizationError(
                f"{directory} has trials, but no ledger that holds them; the study cannot go on "
                "without it"
            ) from None
        return None


def _refuse_unverified(directory: Path, runs: Iterable[Path]) -> None:
    """Raise :class:`OptimizationError` if a trial of ``runs`` (the run directories of the
    trials of the study in ``directory``, of every level, each checked) was made with values its
    parameters set in files that a program may not have read
    (:func:`~k4opt.record.unverified_edits`): a session observing files cannot hold those
    trials to what it shows of new ones, yet they would stay members of the study, told to its
    strategies and on its front, as though it did."""
    found = []
    for run in runs:
        try:  # read and checked as the tree opened
            summary = json.loads((run / SUMMARY_NAME).read_bytes())
        except (OSError, ValueError) as exc:
            raise OptimizationError(f"{run / SUMMARY_NAME} cannot be read: {exc}") from None
        held = unverified_edits(summary)
        if held:
            files = ", ".join(f"{label}: {file}" for label, file in held)
            found.append(f"{run.relative_to(directory).as_posix()} ({files})")
    if found:
        raise OptimizationError(
            f"the trials {'; '.join(found)} were made without observing whether their programs "
            "read the files in which the parameters set values, so a session observing files "
            "cannot hold them to it; resume with the observation the study was made with "
            "(--observe libraries or --observe none), or start a new study"
        )


class Tree:
    """The studies of a run under the study ``document`` describes in ``directory`` (of
    ``scope``; its ``study.json`` written, and its lock held, by the caller), evaluated in
    ``session``. ``identity`` is the session's, ``check`` refuses to resume a study of the level
    below with it; ``progress`` is told each trial of the top study as it ends, those a resume
    recovers first. ``customs`` holds the strategy of one's own of each level that runs one (by
    level), and ``strategy`` is the top study's, if the caller made it already (a new study's,
    made before anything of it was created). ``keeper`` keeps what the session runs with (and
    the code of the strategies of one's own), once the tree holds up.

    The tree is opened in two phases, the top study as each below it, so that one that does not
    hold up changes nothing: every study of it is read and checked first, its trials to their
    records (those an earlier session left running too), its strategy made and given the state it
    committed (:meth:`_validate`), with nothing written and no ledger opened to write; then, from
    the top down, each ledger is opened (a line a killed process cut short removed), the session
    begins in it, and what an earlier session left is recovered and told its strategy
    (:meth:`_commit`). Between the two, a resumed tree's records are given to the session
    (:meth:`~k4opt.execution.EvaluationSession.reuse`), which refuses them if what they read
    changed since. Whatever fails while the tree, or a study added to it, opens closes every
    ledger it opened; no trial is proposed before the whole tree is open. A study that ended is
    released at once: the run holds its open studies, however many it made."""

    def __init__(
        self,
        session: EvaluationSession,
        directory: Path,
        document: Mapping[str, Any],
        scope: StudyScope,
        trials: int,
        identity: Mapping[str, Any],
        check: Check,
        progress: Progress,
        warn: Warn,
        resume: bool = False,
        *,
        keeper: Keeper,
        customs: Mapping[int, Custom] | None = None,
        strategy: Strategy | None = None,
    ) -> None:
        self._session = session
        self._identity = identity
        self._check = check
        self._progress = progress
        self._warn = warn
        self._customs = dict(customs or {})
        self._nodes: dict[str, _Node] = {}
        self._opened: list[LedgerWriter] | None = None  # while studies open: their ledgers
        self._runs: dict[Path, None] = {}  # the run directories of the trials checked, in order
        # those of the trials without a record, with the study and the number of each
        self._unrecorded: dict[Path, dict[str, Any]] = {}
        self.recovered = 0  # the stages found finished in them, to be reused if they hold up
        # the failed trials of a new study in which nothing worked yet; None once something did,
        # and for a resumed one: who resumes it has seen how its trials ended
        self._failures: set[int] | None = None if resume else set()
        with self._opening():
            ledger = read_study_ledger(directory, document) if resume else None
            validated = self._validate(directory, document, scope, ledger, resume, made=strategy)
            if session.observe == "files":  # before anything is written
                _refuse_unverified(directory, self.runs)
            if resume:  # every record of every level held up: their stages serve, wherever;
                # refused before anything is written: inputs or a geometry changed since
                session.reuse(self.runs, resumed=True)
                self.recovered = session.recover(self._unrecorded)
                if (unknown := session.unknown_inputs()) is not None:
                    warn(unknown)
            kept = {level: custom.kept() for level, custom in self._customs.items()}
            self._root = self._commit(validated, trials, progress, keeper=keeper, keeps=kept)

    @property
    def ledger(self) -> LedgerWriter:
        """The ledger of the top study, which the caller closes once the run ended."""
        return self._root.study.ledger

    @property
    def runs(self) -> list[Path]:
        """The run directories of the trials of every study of the tree that kept a record when
        it opened, each checked to it as its ledger names it (those an earlier session left
        running with a record too): the study's own records, which a resume reuses the stages of,
        and nothing else that lies in its directory."""
        return list(self._runs)

    @contextlib.contextmanager
    def _opening(self) -> Iterator[None]:
        """Open studies: every ledger opened meanwhile is closed if anything fails."""
        opened: list[LedgerWriter] = []
        self._opened = opened
        try:
            yield
        except BaseException:
            for writer in opened:
                writer.close()
            raise
        finally:
            self._opened = None

    def _validate(
        self,
        directory: Path,
        document: Mapping[str, Any],
        scope: StudyScope,
        ledger: Ledger | None,
        resumed: bool,
        made: Strategy | None = None,
    ) -> _Validated:
        """Read and check the study ``document`` describes in ``directory`` (of ``scope``, whose
        trials ``ledger`` holds; ``None`` for one that has none yet; ``resumed`` for one that goes
        on) and the studies below it that its running trials stand for, writing nothing: every
        trial checked to its record, one an earlier session left running with a record as a
        resume will keep it, and every study of the level below to its own (as
        :func:`~k4opt.optimization.load_results` checks them); its strategy made (``made``, if it
        was made already) and, if it keeps a state of its own, given the state it committed last
        (:func:`~._checkpoint.restored`). Raises :class:`OptimizationError`, naming the study, for
        one that does not hold up."""
        name = document["name"]
        results: list[TrialResult] = []
        read: dict[str, tuple[int, object]] = {}
        if ledger is not None:
            if scope.nested:  # with the study of the level below each trial stands for
                self._keep_runs(directory, results_of(directory, document, scope, ledger).trials)
            results = check_trials(directory, document, scope, ledger, read)
            self._keep_runs(directory, results)
        try:
            if made is None:
                made = open_strategy(
                    document["strategy"],
                    scope,
                    study=document["id"],
                    custom=self._customs.get(scope.level),
                )
            if ledger is None:  # its ledger is made anew: nothing to restore
                states = StateFiles(directory, self._warn) if capable(made) else None
                since = 0
            else:  # refused before anything is written: a strategy made otherwise than it was
                states, since = restored(made, ledger, directory, self._warn)
        except OptimizationError as exc:
            raise OptimizationError(f"{name}: {exc}") from exc
        validated = _Validated(
            directory, document, scope, ledger, resumed, made, states, since, results, read
        )
        recovered = dict(read)  # what the records a resume keeps read, as recover reads them
        for entry in [] if ledger is None else ledger.entries:
            if not entry.running:
                continue
            record = directory / trial_directory(entry.number) / SUMMARY_NAME
            # one that cannot be looked at now is neither kept nor evaluated again: no resume
            # until it can (evaluated again, it would find its record and end as an error)
            if looked(record, error=RecordUnavailable):
                # kept with its record once the session began (recover): checked as it will be,
                # in number order, each against the others too
                checked_record(directory, document, scope, entry, recovered)
                self._runs[directory / trial_directory(entry.number)] = None
            elif scope.nested:  # it stands for a study of the level below, which goes on
                validated.children[entry.number] = self._child(
                    directory, document, scope, entry.number, entry.values
                )
        for entry in [] if ledger is None else ledger.entries:
            run = directory / trial_directory(entry.number)
            if run not in self._runs:
                self._unrecorded[run] = {"study": document["id"], "trial": entry.number}
        return validated

    def _keep_runs(self, directory: Path, results: Iterable[TrialResult]) -> None:
        """Keep the run directory of each trial of ``results`` (of the study in ``directory``)
        that has a record, and of those of each study of the level below it holds."""
        for result in results:
            if result.record is not None:
                self._runs[directory / trial_directory(result.number)] = None
            inner = result.inner
            if inner is not None and inner.directory is not None:
                self._keep_runs(inner.directory, inner.trials)

    def _child(
        self,
        directory: Path,
        document: Mapping[str, Any],
        scope: StudyScope,
        number: int,
        values: Mapping[str, Any],
    ) -> _Validated:
        """The study of the level below that trial ``number`` (proposed with ``values``) of the
        study ``document`` describes in ``directory`` (of ``scope``) stands for, read and checked
        (:meth:`_validate`): one made before (its ``study.json`` written, whatever its ledger
        holds), checked to be the one the trial stands for, of the study's identity,
        optimization, strategies and scope (``check``); or one still to create, whose strategy is
        made first, so that a strategy that cannot be made creates nothing."""
        above = scope
        scope = StudyScope.of(
            above.study,
            {**above.fixed, **values},
            level=above.level + 1,
            parent={"study": document["id"], "trial": number},
            path=(*above.path, number),
        )
        study_id = inner_id(document["id"], number)
        optimization = document["optimization"]
        directory = inner_directory(directory, number)
        if looked(directory / STUDY_NAME):
            document = read_study(directory)
            if document["id"] != study_id:
                raise OptimizationError(
                    f"{directory} holds the study {document['id']!r}, not {study_id!r}, which "
                    f"trial {number} stands for"
                )
            self._check(document, self._identity, scope)
            ledger = read_study_ledger(directory, document)
            return self._validate(directory, document, scope, ledger, resumed=True)
        level = scope.study.levels[scope.level].strategy.record
        assert level is not None  # the study is resolved before its tree opens
        strategy = node_record(level, scope, self._customs.get(scope.level))
        document = new_document(scope, self._identity, strategy, study_id, optimization)
        validated = self._validate(directory, document, scope, None, resumed=False)
        validated.created = True
        return validated

    def _commit(
        self,
        validated: _Validated,
        budget: int,
        progress: Progress,
        keeper: Keeper | None = None,
        keeps: Mapping[int, Mapping[str, Any]] | None = None,
    ) -> _Node:
        """The node of the study ``validated`` holds, opened to run: created if it is still to
        create, its ledger opened (as a resume opens one, for a study that goes on), with
        ``budget`` the total of trials it runs to: every trial the study has, ended with a result
        or running (no trial ends without one), so that a study runs as many trials as its
        budget, each with a result. Of the top study (``keeps`` given: the strategies of one's
        own, by level), ``keeper`` keeps what the session runs with before anything is
        recovered. The session begins in its ledger, the trials it left running are recovered
        (``progress``) or, without a record and standing for no study below, queued to be
        evaluated again (``pending``), its strategy (made and restored already) is told every
        proposal and ending the ledger holds after the state it committed, in order
        (:func:`~._trials.replay`; for one that keeps a state, each committed as it took it, and
        then the states it no longer needs removed),
        and the studies its running trials stand for are opened so, each in turn."""
        assert self._opened is not None  # within _opening
        directory, document = validated.directory, validated.document
        if validated.created:
            try:
                make_dirs(directory)
            except OSError as exc:
                raise OptimizationError(f"cannot create {directory}: {exc}") from exc
            write_study(directory, document)
        writer, cut = open_ledger(
            directory, document, validated.resumed, validated.states is not None
        )
        self._opened.append(writer)
        if cut:
            self._warn(f"{writer.path}: a line a killed process cut short was removed")
        if keeper is not None and keeps is not None:  # before a trial runs, or one is recovered
            keeper.open(self._identity, keeps)
        study = OpenStudy(
            directory,
            document,
            validated.scope,
            writer,
            self._warn,
            keeper=keeper,
            custom=self._customs.get(validated.scope.level),
            read=validated.read,
        )
        study.states = validated.states
        study.ledger.session(now())
        results = validated.results
        if validated.ledger is not None:
            results = recover(study, results, progress)
        study.strategy = validated.strategy
        replay(study, results, validated.since)  # each event it took committed, if it keeps one
        if study.states is not None:
            committed = study.ledger.committed
            study.states.prune(None if committed is None else committed[1])
        # resumed too: what its trials share may never have been made, or be gone since
        held = study.scope.level > 0 and _shares(study.scope)
        node = _Node(study, budget, held=held)
        # a strategy whose last proposal an interrupted session kept, but not that it was the last
        self._exhausted(node)
        self._nodes[study.document["id"]] = node
        for number, child in validated.children.items():
            self._attach(node, number, child)
        node.budget = max(node.budget - len(results), 0)  # every trial, also one that goes on
        if not study.scope.nested:  # its own candidates, evaluated again before any new one
            node.pending.extend(r.number for r in results if r.status == "running")
        return node

    def _attach(self, node: _Node, number: int, validated: _Validated) -> None:
        """Open the study of the level below that trial ``number`` of ``node`` stands for, read
        and checked already (``validated``), as a node below it."""
        parent = node.study
        opened = self._commit(
            validated,
            parent.scope.child_trials,
            _quiet,
            keeper=parent.keeper,
        )
        opened.parent = node
        node.open[number] = opened

    def _open(self, node: _Node, number: int) -> None:
        """Open the study of the level below that trial ``number`` of ``node``, just proposed,
        stands for: read and checked first, its strategy made before anything of it is created
        (:meth:`_child`), then created and opened (:meth:`_attach`)."""
        parent = node.study
        values = parent.ledger.entry(number).values
        with self._opening():
            validated = self._child(parent.directory, parent.document, parent.scope, number, values)
            self._attach(node, number, validated)

    def requests(self) -> Iterator[RunRequest | Wait]:
        """The candidates of the tree, each when a slot would otherwise be idle."""
        while (request := self._next(self._root)) is not None:
            if request is WAIT:  # nothing else would use the slot: a study held back may
                request = self._next(self._root, eager=True) or WAIT
            yield request

    def _next(self, node: _Node, eager: bool = False) -> RunRequest | Wait | None:
        """What ``node`` and the studies below it have to evaluate next: a candidate, ``WAIT``
        while all of that waits for what runs, or ``None`` once all of it ended. A study held
        back asks for a new trial only if ``eager``. Iterative over the trials of ``node``: only a
        level below adds a call, so that however many of its trials end at once (studies of the
        level below that evaluate nothing), the stack is only as deep as the levels."""
        while True:
            if node.pending:  # a trial without a result, evaluated again before any new one
                requested = self._request(node, node.pending.popleft())
                if requested is not None:
                    return requested
                continue  # lost as it was requested: pending again, or its study stopped
            waiting = lost = False
            for number, below in list(node.open.items()):
                if number in node.in_flight:
                    waiting = True  # the selected candidate is evaluated on new events
                    continue
                request = self._next(below, eager)
                if request is WAIT:
                    waiting = True
                elif request is not None:
                    return request
                else:
                    request = self._score(node, number, below)
                    if request is not None:
                        return request
                    # still open: its selected candidate was lost as it was requested
                    lost = lost or number in node.open
            if lost:
                continue  # scored again, before anything new; or its study stopped
            asked: RunRequest | Wait | _Opened | None = None
            while node.budget > 0 and not node.exhausted:
                if node.held and bool(node.in_flight or node.open) and not eager:
                    break
                asked = self._ask(node)
                if isinstance(asked, _Opened) or asked is WAIT:
                    break
                if asked is not None:
                    return asked
                if node.pending:  # its proposal was lost as it was requested: evaluated first
                    break
            if node.pending:
                continue
            if not isinstance(asked, _Opened):
                return WAIT if waiting or asked is WAIT or node.in_flight else None
            eager = False  # a study opened below it: looked at again, as when it was first asked

    def _ask(self, node: _Node) -> RunRequest | Wait | _Opened | None:
        """A new trial of ``node``: the candidate to evaluate, or for a parent trial ``_OPENED``,
        the study of the level below it stands for opened, for :meth:`_next` to look at;
        ``WAIT`` while its strategy waits, ``None`` when it proposed nothing to evaluate (it is
        exhausted, or its proposal is malformed)."""
        study = node.study
        number = study.ledger.next_number
        assert study.strategy is not None
        try:
            answer = study.strategy.propose(number)
        except Exception as exc:
            raise OptimizationError(
                f"{study.document['name']}: the strategy could not propose trial {number}: "
                f"{raised(exc, type(study.strategy))}"
            ) from exc
        if answer is EXHAUSTED:
            self._exhausted(node, asked=True)
            return None
        if answer is WAITING:
            if not node.in_flight and not node.open:
                raise OptimizationError(
                    f"{study.document['name']}: the strategy waits for a trial to end, but none "
                    "of the study's trials is under way"
                )
            study.commit(changed_only=True)  # what it did as it decided to wait, if anything
            return WAIT
        try:
            given, note = recordable(answer)
        except OptimizationError as exc:
            raise OptimizationError(
                f"{study.document['name']}: the strategy's proposal for trial {number} cannot be "
                f"kept: {exc}"
            ) from None
        changed = [] if study.custom is None else study.custom.changed()
        if changed:  # what proposed it is no longer what the study records
            raise OptimizationError(
                f"{study.document['name']}: the strategy's proposal for trial {number} is not "
                f"kept: {', '.join(changed)} changed since the session began; resume the study "
                "with the strategy it was made with"
            )
        node.budget -= 1
        try:
            values = checked(study.scope, given)
        except MalformedError as exc:
            result = malform(study, number, given, note, str(exc))
            self._exhausted(node)
            if node is self._root:
                self._progress(result)
            return None
        study.decided(lambda state: study.ledger.proposed(number, values, note, state))
        told_proposed(study, number)
        self._exhausted(node)  # its last proposal: kept as such at once, whatever the budget
        if study.scope.nested:
            self._open(node, number)
            return _OPENED
        return self._request(node, number)

    def _request(self, node: _Node, number: int) -> RunRequest | None:
        """The evaluation of trial ``number`` of ``node``, into its trial directory: a new one, or
        one where an evaluation of it that ended without a result left what it made (``again``:
        its tasks run in new attempts beside that, and its record names those alone); ``None``
        if the filesystem cannot say which (the trial is lost, and pending again)."""
        study = node.study
        output = study.directory / trial_directory(number)
        again = self._left(node, number, output, selected=False)
        if again is None:
            return None
        node.in_flight[number] = output
        # the complete candidate: what the strategy proposed, with the values the study fixes
        candidate = study.scope.candidate(study.ledger.entry(number).values)
        made_for = {"study": study.document["id"], "trial": number}
        return RunRequest(
            candidate,
            output,
            study.scope.study.statistics,
            made_for,
            study.scope.replicate,
            study.scope.judging,
            again,
        )

    def _left(self, node: _Node, number: int, output: Path, selected: bool) -> bool | None:
        """Whether an evaluation of trial ``number`` of ``node`` left anything in ``output``, its
        trial directory (it is then evaluated ``again``, beside that); ``None`` if the filesystem
        cannot say: the trial is lost (:meth:`_lost`, ``selected`` as its candidate is), to be
        evaluated again once it can. Taken for a directory that is not there, as pathlib would
        have it, the evaluation would have found one and ended the trial with an error, for
        good."""
        try:
            return exists(output)
        except OSError as exc:
            lost = InfrastructureLossError(
                f"its trial directory cannot be looked at: {exc.strerror or exc} ({output})"
            )
            self._lost(node, number, lost, selected)
            return None

    def _score(self, node: _Node, number: int, below: _Node) -> RunRequest | None:
        """The study ``below`` that trial ``number`` of ``node`` stands for ended: its best trial,
        selected from its records, evaluated on new events (the request); ``None`` once the trial
        is ``unscored``, without a feasible trial."""
        parent, inner = node.study, below.study
        results = [
            trial_result(inner.directory, inner.document, inner.scope, entry, {})[0]
            for entry in inner.ledger.ledger.entries
        ]
        best = best_trial(results, inner.scope.criteria)
        entry = parent.ledger.entry(number)
        stored = entry.selected
        if best is None:
            if stored is not None:
                raise OptimizationError(
                    f"trial {number} selected {stored!r}, but its inner study has no feasible "
                    "trial any more"
                )
            told = unscore(parent, number, no_best_trial(results))
            self._release(node, number)
            self._exhausted(node)
            ended = below.below | {trial.status for trial in results} - {"unscored"}
            node.below |= ended
            if node is self._root:
                self._progress(told)
                self._judge(number, ended)
            return None
        selected = {
            "study": inner.document["id"],
            "trial": best.number,
            "values": {k: v for k, v in best.candidate.items() if k not in inner.scope.fixed},
        }
        if stored is None:
            parent.ledger.selected(number, selected)
        elif not same_json(stored, selected):
            raise OptimizationError(
                f"trial {number} selected {stored!r}, but the best trial of its inner study is "
                f"now {selected!r}: the study changed"
            )
        output = parent.directory / trial_directory(number)
        # what an interrupted evaluation left there stays, without a record; this one runs its
        # tasks in new attempts beside it, and its record names those alone
        again = self._left(node, number, output, selected=True)
        if again is None:
            return None
        node.in_flight[number] = output
        made_for = {
            "study": parent.document["id"],
            "trial": number,
            "selected": {"study": selected["study"], "trial": selected["trial"]},
        }
        candidate = parent.scope.candidate({**entry.values, **selected["values"]})
        return RunRequest(
            candidate,
            output,
            parent.scope.study.statistics,
            made_for,
            parent.scope.replicate,
            parent.scope.judging,
            again,
        )

    def ended(self, request: RunRequest, result: RunOutcome | Rejected | Exception) -> None:
        """End the trial of ``request`` as its candidate's evaluation ended; raise to stop the
        run."""
        assert isinstance(request.run, Mapping)
        node, number = self._nodes[str(request.run["study"])], request.run["trial"]
        assert isinstance(number, int)
        output = node.in_flight.pop(number)  # settled by settle, whatever it raises
        above: _Node | None = node
        while above is not None:  # what it shares with the others of each study above it ended
            above.held, above = False, above.parent
        if isinstance(result, LostError):
            self._lost(node, number, result, "selected" in request.run)
            return
        if isinstance(result, OwnedError):  # no verdict: the trial waits for its directory
            raise OptimizationError(
                f"{node.study.document['name']}: trial {number} cannot be evaluated again: "
                f"{result}; it is still to be evaluated"
            )
        told = settle(node.study, number, output, result)
        self._release(node, number)
        self._exhausted(node)  # what it was told may end its search: kept, asked again or not
        if node is self._root:
            self._progress(told)
            self._judge(number, [told.status])

    def _judge(self, number: int, statuses: Iterable[str]) -> None:
        """Stop a new study whose first :data:`FIRST_FAILURES` trials all failed, once trial
        ``number`` of the top study ended: with ``statuses``, its own, or those of all trials of
        the studies below it, at every level, if none of them was feasible. The first by number,
        with none before them still under way: of trials that run at once, those that fail end
        first."""
        if self._failures is None:
            return
        found = set(statuses) - {"rejected", "malformed"}  # nothing ran: they say nothing
        if found - {"failed"}:
            self._failures = None
        elif found:
            self._failures.add(number)
        if self._failures is None or len(self._failures) < FIRST_FAILURES:
            return
        root = self._root
        running = {*root.in_flight, *root.open, *root.pending}
        first = sorted(self._failures)[:FIRST_FAILURES]
        if min(running, default=first[-1]) < first[-1]:
            return
        if running or (root.budget > 0 and not root.exhausted):  # it would go on
            where = root.study.directory
            raise OptimizationError(
                f"{root.study.document['name']} stopped: its first {FIRST_FAILURES} trials all "
                f"failed. See why with: k4opt study trial {where} {first[-1]}. Once that is "
                "corrected, start a new study; if only these candidates fail, --resume goes on "
                "with the others"
            )

    def _lost(self, node: _Node, number: int, lost: LostError, selected: bool) -> None:
        """The evaluation of trial ``number`` of ``node`` was ``lost``: kept in its ledger, and
        evaluated again (a parent's ``selected`` candidate, by :meth:`_score`, once its study is
        looked at again), unless it was lost :data:`MAX_LOSSES` times in this session, which stops
        the study, the trial still running for a resume."""
        study = node.study
        lose(study, number, lost.cause, str(lost))
        losses = node.losses[number] = node.losses.get(number, 0) + 1
        name = f"{study.document['name']}: trial {number}"
        if isinstance(lost, UnfencedLossError):
            # where its candidate is evaluated cannot be written: evaluating it again now would
            # fail the same way, perhaps as an error that would end the trial for good
            raise OptimizationError(
                f"{name}: its evaluation was lost, and its run directory cannot be written: "
                f"{lost}; it is still to be evaluated: once the directory can be written again, "
                "k4opt optimize --resume evaluates it"
            )
        if isinstance(lost, ResourceLossError):
            # a limit of the batch system, which every new attempt would meet again: no verdict,
            # and nothing to gain from evaluating it again before the profile was changed
            raise OptimizationError(
                f"{name}: its evaluation went beyond a limit of the batch system: {lost}; it is "
                "still to be evaluated: once the execution profile allows more, k4opt optimize "
                "--resume evaluates it again"
            )
        if lost.final:
            raise OptimizationError(
                f"{name}: the batch system does not run its jobs: {lost}; it is still to be "
                "evaluated: once that is changed, k4opt optimize --resume evaluates it"
            )
        if losses >= MAX_LOSSES:
            raise OptimizationError(
                f"{name}: its evaluation was lost {losses} times ({lost.cause}): {lost}; it is "
                "still to be evaluated: k4opt optimize --resume evaluates it again"
            )
        study.warn(f"{name}: its evaluation was lost ({lost.cause}), and runs again: {lost}")
        if not selected:
            node.pending.append(number)

    def _release(self, node: _Node, number: int) -> None:
        """Trial ``number`` of ``node`` ended: the study it stood for ended, and what is kept of
        it is on disk, so that a run holds its open studies, however many it made."""
        opened = node.open.pop(number, None)
        if opened is None:
            return
        del self._nodes[opened.study.document["id"]]
        opened.study.ledger.close()

    def _exhausted(self, node: _Node, asked: bool = False) -> None:
        """Keep that the strategy of ``node`` has nothing more to propose, once it says so: it
        answered so when ``asked``, or says it after a proposal or an ending it was told (its
        last proposal, or a result that ends its search), whether or not it is asked again; once
        only. Asked after every call that tells a strategy of one's own something, it is where
        what it runs and reads is checked again (:meth:`~._trials.OpenStudy.unchanged`), before
        anything it decided from them is kept. ``exhausted`` is asked, never changes the
        strategy: a decision it says is kept with the state the strategy has."""
        study = node.study
        assert study.strategy is not None
        try:
            said = asked or exhausted(study.strategy)
        except OptimizationError as exc:
            raise OptimizationError(f"{study.document['name']}: {exc}") from exc
        study.unchanged()
        if not said:
            node.exhausted = study.ledger.exhausted
            return
        if not study.ledger.exhausted:
            study.decided(study.ledger.exhaust)
        node.exhausted = True

    def close(self) -> None:
        """Nothing runs any more: keep the trials still under way that published their record,
        in number order, and leave the others running, for a resume to evaluate again; close the
        ledgers of the studies below.

        Trials are under way here only when something stopped the run, which may be a strategy
        that failed halfway through a call, or was interrupted in one: no strategy is told
        anything any more, nor is its state committed (:meth:`~._trials.OpenStudy.detach`). What
        the ledger keeps here, a resume tells the strategy, made from the state it committed
        before."""
        for node in self._nodes.values():
            node.study.detach()
        for node in self._nodes.values():
            for number in sorted(node.in_flight):
                with contextlib.suppress(Exception):  # one that cannot be kept: --resume
                    close_unfinished(node.study, number, node.in_flight[number])
        for node in self._nodes.values():
            if node is not self._root:
                node.study.ledger.close()


MAX_LOSSES = 3
"""How many evaluations of one trial a session may lose before it stops: each was retried by
the session already (:attr:`~k4opt.execution._backends.Backend.retries`), so the cause lasts, and
a person should look at it; the trial stays running, and a resume evaluates it again."""


FIRST_FAILURES = 5
"""How many trials of a new study may fail, before any did not, until it stops: a mistake in the
problem or the setup fails every candidate, and the rest would only spend the computing time."""


def _quiet(result: TrialResult) -> None:
    """The trials a resume recovers in a study below the top are not reported one by one."""
