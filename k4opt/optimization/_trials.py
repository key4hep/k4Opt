"""Internal: how each trial of a study ends, live or when a resume recovers it; nothing of any
strategy but what it is told.

What a study holds of a trial is what its ``summary.json`` holds (:func:`report`): the record is
read back from disk, checked against the study and the earlier trials, and its assessment
recomputed from its measurements, before anything is kept. A candidate an evaluator rejected
has no record (:func:`reject`); a trial whose study of the level below has no feasible trial is
``unscored`` (:func:`unscore`); a proposal that is no candidate ``malformed``
(:func:`malform`). :func:`settle` ends a trial as its evaluation ended, :func:`lose` keeps that
an evaluation of a trial was lost (the trial runs on, to be evaluated again),
:func:`close_unfinished` keeps a trial a stopped session published the record of, and
:func:`recover` the trials a session left running, before a resume asks for any.

A trial ends only with a result its strategy can learn from (a record, a rejection, no feasible
trial below it, a malformed proposal) or with the error that stops the study. One whose
evaluation stopped without a verdict (Ctrl-C, SIGTERM, a crash, a loss) stays running, whatever
stopped it, and is evaluated again under its number, with its values and statistics: no trial
is ever spent without a result, and no strategy is ever told of what stopped it.

Each ending is written to the study's ledger first, once checked as a reader checks it, and only
then is the strategy told (:func:`feedback`): a trial the ledger holds ended is never lost or
told twice, since a strategy is made anew whenever the study opens and told every proposal and
ending the ledger holds, in the order they were written (:func:`replay`), and one the ledger does
not hold ended is settled again by the next session, from its record. Each gives the trial as
:func:`~k4opt.optimization.load_results` reads it back.

A strategy that keeps a state of its own (:mod:`._checkpoint`) commits it as it goes
(:meth:`OpenStudy.decided`, :meth:`OpenStudy.commit`): with each decision, and once it took what
it was told; it is made from the state it committed last and told only what came after.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from k4opt.errors import K4OptError
from k4opt.execution import Rejected, RunOutcome
from k4opt.execution.errors import ChangedError
from k4opt.frozen import Json
from k4opt.optimization._checkpoint import StateFiles, encode
from k4opt.optimization._custom import Custom
from k4opt.optimization._keep import Keeper
from k4opt.optimization._ledger import Ending, Entry, Ledger, LedgerWriter
from k4opt.optimization._proposal import Feedback, Proposal, Strategy
from k4opt.optimization._read import trial_result
from k4opt.optimization._results import TrialResult, record_of
from k4opt.optimization._scope import StudyScope
from k4opt.optimization._study import looked, trial_directories, trial_directory
from k4opt.optimization.errors import OptimizationError, RecordUnavailable
from k4opt.record import SUMMARY_NAME, Assessment
from k4opt.usercode import raised

type Warn = Callable[[str], None]

type Progress = Callable[[TrialResult], None]


@dataclass(slots=True)
class OpenStudy:
    """A study opened to run trials: its directory, ``study.json``, scope and ledger; its
    strategy once made, the strategy of one's own the session runs it with (``custom``) and,
    for a strategy that keeps a state of its own, where its states are kept (``states``); and
    what the trials' records are checked against as they come."""

    directory: Path
    document: Mapping[str, Any]
    scope: StudyScope
    ledger: LedgerWriter
    warn: Warn
    keeper: Keeper | None = None  # what keeps, for a rerun, what each trial's stages read
    strategy: Strategy | None = None
    custom: Custom | None = None
    states: StateFiles | None = None
    # what each reference only candidates name read, and the first trial that read it
    read: dict[str, tuple[int, object]] = field(default_factory=dict)

    def record(self, number: int) -> Path:
        return self.directory / trial_directory(number) / SUMMARY_NAME

    def detach(self) -> None:
        """Tell the strategy nothing more, and commit nothing more of its state, for the rest of
        the session: something stopped it, perhaps the strategy itself halfway through a call,
        so its state may hold part of a call, and no state it has now may claim to have taken
        what the ledger holds. The trials still to be ended are kept in the ledger all the same
        (:func:`close_unfinished`); the next session tells them to the strategy it makes from
        the state committed before."""
        self.strategy = None

    def unchanged(self) -> None:
        """Refuse to go on with a strategy of one's own whose code or files changed since the
        session began (:meth:`~._custom.Custom.changed`): what it decided from them (that it is
        exhausted, what it learnt as it was told a trial, the state it would commit) is no part
        of the study. The trials the ledger kept stay; a resume with what the study was made
        with goes on from them."""
        changed = [] if self.custom is None else self.custom.changed()
        if changed:
            raise OptimizationError(
                f"{self.document['name']}: the strategy is asked nothing more: "
                f"{', '.join(changed)} changed since the session began, so what it decides from "
                "them would be no part of the study; resume the study with the strategy it was "
                "made with"
            )

    def decided(self, keep: Callable[[str | None], None]) -> None:
        """Keep a decision of the strategy, an event ``keep`` writes, with the state that made
        it: the state's file written and synced first, then the event that names it (``keep``
        is given its SHA-256, or ``None`` for a strategy that keeps no state), so that the
        ledger never holds the one without the other."""
        if self.states is None:
            keep(None)
            return
        previous = self.ledger.committed
        sha256 = self._save(previous)
        keep(sha256)
        self._settled(previous, sha256)

    def commit(self, *, observed: int | None = None, changed_only: bool = False) -> None:
        """Commit the state of a strategy that keeps one, now that it took what it was told
        (a ``state`` event, written even if the state is the same: the strategy is not told it
        again): every event the ledger holds, or as a resume tells it what came after its last
        state, those before event ``observed``. ``changed_only``, after a call that kept nothing
        (``WAITING``), the state is committed only if it changed. Nothing for a strategy that
        keeps no state, or one that was detached (:meth:`detach`)."""
        if self.states is None or self.strategy is None:
            return
        self.unchanged()  # what it learnt from what changed is not committed
        previous = self.ledger.committed
        if changed_only:
            data, sha256 = self._encode()
            if previous is not None and previous[1] == sha256:
                return
            self._write(data, sha256, previous)
        else:
            sha256 = self._save(previous)
        self.ledger.state(sha256, observed)
        self._settled(previous, sha256)

    def _encode(self) -> tuple[bytes, str]:
        try:
            return encode(self.strategy)
        except OptimizationError as exc:
            raise OptimizationError(f"{self.document['name']}: {exc}") from exc

    def _save(self, previous: tuple[int, str] | None) -> str:
        data, sha256 = self._encode()
        self._write(data, sha256, previous)
        return sha256

    def _write(self, data: bytes, sha256: str, previous: tuple[int, str] | None) -> None:
        assert self.states is not None
        if previous is None or previous[1] != sha256:  # the committed one is on disk already
            self.states.write(data, sha256)

    def _settled(self, previous: tuple[int, str] | None, sha256: str) -> None:
        """The state ``sha256`` is committed: the one committed before is no longer needed."""
        if self.states is not None and previous is not None and previous[1] != sha256:
            self.states.remove(previous[1])


# --- what a strategy is told -----------------------------------------------------------------


def feedback(result: TrialResult, record: Path | None) -> Feedback:
    """What a strategy is told of the trial ``result`` reads back as, whose ``summary.json`` is
    ``record`` if it has one. Raises :class:`OptimizationError` for a valid trial a value of
    which no float holds exactly: told as another value, it would not be what was measured."""
    result = replace(result, inner=None)
    if result.status != "valid":
        return Feedback(result.status, result, record=record, message=result.message)
    assessment = result.assessment
    assert assessment is not None
    return Feedback(
        "valid",
        result,
        objective_values(assessment),
        constraint_values(assessment),
        assessment.feasible,
        record,
        result.message,
    )


def objective_values(assessment: Assessment) -> tuple[float, ...]:
    """The objective values of a valid candidate, in the problem's order, as floats; a value no
    float holds exactly (an integer beyond 2**53) is refused."""
    assert assessment.objectives is not None
    values = []
    for objective in assessment.objectives:
        try:
            value = float(objective.value)
        except OverflowError:
            value = None
        if value is None or value != objective.value:
            raise OptimizationError(
                f"{objective.label}: no float holds {objective.value} exactly, so the strategy "
                "cannot be told it"
            )
        values.append(value)
    return tuple(values)


def constraint_values(assessment: Assessment) -> dict[str, float]:
    """The normalized margin of each limit of an assessed candidate, by limit name
    (:attr:`~k4opt.record.Limit.normalized`: the physical margin divided by the constraint's
    scale, ``margin / scale``), zero or below when the limit is satisfied; one no float holds is
    refused."""
    values = {}
    for limit in assessment.limits:
        assert limit.satisfied is not None  # assessed
        if limit.normalized is None:
            raise OptimizationError(
                f"{limit.name}: the margin of {limit.value} to {limit.limit} in units of its "
                f"scale {limit.scale} does not fit in a float, which the strategy is told"
            )
        values[limit.name] = limit.normalized
    return values


def _tell(study: OpenStudy, result: TrialResult) -> None:
    """Tell the study's strategy how trial ``result.number`` ended, once the ledger holds it,
    and commit the state it then has, if it keeps one."""
    if study.strategy is None:  # recovered before it is made, or ended after it was detached:
        return  # the strategy a session makes is told it then
    record = study.record(result.number) if result.record is not None else None
    told = feedback(result, record)
    try:
        study.strategy.tell(result.number, told)
    except Exception as exc:
        raise OptimizationError(
            f"trial {result.number}: the strategy could not take how it ended: "
            f"{raised(exc, type(study.strategy))}"
        ) from exc
    study.commit()


def proposal(study: OpenStudy, number: int) -> Proposal:
    """The proposal of trial ``number`` as the study's ledger holds it: what its strategy is told
    it proposed, live and when a session replays it alike."""
    entry = study.ledger.entry(number)
    return Proposal(entry.values, entry.proposal)


def told_proposed(study: OpenStudy, number: int, commit: bool = True) -> None:
    """Tell the study's strategy the ledger kept its proposal of trial ``number``, and commit
    the state it then has, if it keeps one (unless ``commit`` is false: it is told more of the
    same event first)."""
    assert study.strategy is not None
    try:
        study.strategy.proposed(number, proposal(study, number))
    except Exception as exc:
        raise OptimizationError(
            f"trial {number}: the strategy could not take its proposal as kept: "
            f"{raised(exc, type(study.strategy))}"
        ) from exc
    if commit:
        study.commit()


def replay(study: OpenStudy, results: Sequence[TrialResult], since: int = 0) -> int:
    """Tell the study's strategy, just made, every proposal and ending its ledger holds from
    event ``since`` on (every one, for a strategy that keeps no state; those after the state it
    committed last, for one that does), in the order they were written (by ``seq``), as a
    strategy that ran all along was told them: each proposal (malformed ones too) with
    ``proposed``, each ending with ``tell``, how trial ``n`` ended being ``results[n]``
    (:func:`check_trials`, after :func:`recover`). A malformed proposal is proposed and ended at
    once. A strategy that keeps a state commits it after each event it took, as one that runs
    does: a resume stopped while it tells them tells the next one only the events after it.
    Returns how many calls it was told. Raises :class:`OptimizationError` for a strategy that
    cannot take them: it cannot go on with the study."""
    assert study.strategy is not None
    events: list[tuple[int, int, int]] = []  # seq, proposed (0) before ended (1), number
    for entry in study.ledger.ledger.entries:
        if entry.seq >= since:
            events.append((entry.seq, 0, entry.number))
        if entry.ending is not None and entry.ending.seq >= since:
            events.append((entry.ending.seq, 1, entry.number))
    events.sort()
    for index, (seq, ended, number) in enumerate(events):
        try:
            if ended:
                result = results[number]
                record = study.record(number) if result.record is not None else None
                study.strategy.tell(number, feedback(result, record))
            else:
                study.strategy.proposed(number, proposal(study, number))
        except OptimizationError:
            raise
        except Exception as exc:
            raise OptimizationError(
                f"{study.document['name']}: the strategy could not be made from the study's "
                f"trials: trial {number}: {raised(exc, type(study.strategy))}"
            ) from exc
        if index + 1 == len(events) or events[index + 1][0] != seq:  # took all of event seq
            study.commit(observed=seq + 1)
    return len(events)


# --- the endings of a trial --------------------------------------------------------------------


def report(study: OpenStudy, number: int) -> TrialResult:
    """Keep trial ``number`` as its ``summary.json`` holds it, tell the strategy, and give the
    trial as that record holds it.

    The one way a trial gets its record, live or when a resume recovers it: the record is read
    back from disk and checked against the study and the earlier trials
    (:func:`~k4opt.optimization._results.record_of`), its assessment recomputed from its
    measurements, and what the strategy will be told computed, before the ledger holds it.
    Raises :class:`OptimizationError`, before anything is kept, for a record that does not hold
    up."""
    entry = study.ledger.entry(number)
    result, warnings = checked_record(
        study.directory, study.document, study.scope, entry, study.read
    )
    for warning in warnings:
        study.warn(warning)
    if study.keeper is not None:  # what its stages read, before anything of it can change
        study.keeper.trial(study.directory / trial_directory(number))
    assert result.record is not None
    assert result.sha256 is not None
    study.ledger.recorded(number, result.status, {"id": result.record, "sha256": result.sha256})
    result = replace(result, recovered=study.ledger.entry(number).recovered)
    _tell(study, result)
    return result


def checked_record(
    directory: Path,
    document: Mapping[str, Any],
    scope: StudyScope,
    entry: Entry,
    read: dict[str, tuple[int, object]],
) -> tuple[TrialResult, list[str]]:
    """The trial ``entry`` of the study ``document`` describes in ``directory`` as its
    ``summary.json`` holds it, with the warnings of its record, checked as :func:`report` keeps
    it: against the study and the earlier trials (``read``), a trial whose trials stand for a
    study of the level below having selected one, and what its strategy will be told holding up.
    Writes nothing, so that a resume checks a record before anything of the study changes.
    Raises :class:`OptimizationError`."""
    result, warnings = record_of(
        directory, document, scope, entry.number, entry.values, read, entry.selected
    )
    if scope.nested and entry.selected is None:
        raise OptimizationError(
            f"trial {entry.number} has a record, but selected no trial of its study of the level "
            "below"
        )
    record = directory / trial_directory(entry.number) / SUMMARY_NAME
    feedback(result, record)  # what the strategy is told holds up, as floats
    return result, warnings


def _end(study: OpenStudy, number: int, kind: str, **told: str) -> TrialResult:
    """End trial ``number`` without a record, as ``kind`` (an event of the ledger) with ``told``
    (``by``, ``message``), checked first as a reader reads it back."""
    entry = study.ledger.entry(number)
    session, seq = study.ledger.session_number, study.ledger.next_seq
    ending = Ending(kind, session, seq, by=told.get("by"), message=told.get("message"))
    result, _ = trial_result(
        study.directory, study.document, study.scope, replace(entry, ending=ending), {}
    )
    getattr(study.ledger, kind)(number, **told)
    _tell(study, result)
    return result


def reject(study: OpenStudy, number: int, rejected: Rejected) -> TrialResult:
    """An evaluation rejected the candidate of trial ``number``, by its ``check`` or a
    reconstruction's job: nothing of it was created, so there is no record."""
    return _end(study, number, "rejected", by=rejected.by, message=rejected.message)


def unscore(study: OpenStudy, number: int, message: str) -> TrialResult:
    """The study of the level below that trial ``number`` stands for has no feasible trial."""
    return _end(study, number, "unscored", message=message)


def malform(
    study: OpenStudy,
    number: int,
    values: Mapping[str, Json],
    note: Mapping[str, Json],
    message: str,
) -> TrialResult:
    """Trial ``number`` is a proposal of ``values`` that is no candidate of the study (``message``
    says why): nothing of it is evaluated, and the ledger keeps the values as given; the strategy
    is told it proposed them, then that the trial is malformed."""
    session, seq = study.ledger.session_number, study.ledger.next_seq
    ending = Ending("malformed", session, seq, message=message)
    entry = Entry(number, session, values, note, seq, None, ending)  # type: ignore[arg-type]
    result, _ = trial_result(study.directory, study.document, study.scope, entry, {})
    study.decided(lambda state: study.ledger.malformed(number, values, note, message, state))
    told_proposed(study, number, commit=False)  # proposed and ended at once: committed after both
    _tell(study, result)
    return result


def settle(
    study: OpenStudy, number: int, output: Path, outcome: RunOutcome | Rejected | Exception
) -> TrialResult:
    """End trial ``number`` as its evaluation into ``output`` ended, and give it as kept; raise
    to stop the study."""
    try:
        if isinstance(outcome, Exception):
            raise outcome
        if isinstance(outcome, Rejected):
            return reject(study, number, outcome)
        return report(study, number)
    except KeyboardInterrupt:  # perhaps as the strategy was told: it is told nothing more
        study.detach()
        with contextlib.suppress(Exception):  # one that cannot be kept is left to --resume
            close_unfinished(study, number, output)
        raise
    except RecordUnavailable as exc:
        # its record was published and cannot be read back now: no verdict on it, nor on its
        # candidate. The trial stays running; a resume keeps it with its record, once it can be
        # read, without evaluating it again
        raise OptimizationError(
            f"trial {number} stops the study ({trial_directory(number)} was left running: once "
            f"its record can be read, k4opt optimize --resume keeps it): {exc}"
        ) from exc
    except ChangedError as exc:
        # what every trial runs on changed: no verdict on this one, which stays running. A resume
        # is refused until that is as it was, and then evaluates the trial again
        raise OptimizationError(
            f"trial {number} stops the study ({trial_directory(number)} was left running: once "
            f"that is as it was, k4opt optimize --resume evaluates it again): {exc}"
        ) from exc
    except Exception as exc:
        error = str(exc) if isinstance(exc, K4OptError) else f"{type(exc).__name__}: {exc}"
        raise OptimizationError(
            f"trial {number} stops the study ({_failed(study, number, error)}): {error}"
        ) from exc


def _failed(study: OpenStudy, number: int, error: str) -> str:
    """End trial ``number`` as an ``error`` unless the ledger holds it ended; what became of it."""
    name = trial_directory(number)
    if not study.ledger.writable:  # a write failed: what the disk holds is the next session's
        return f"the ledger could not be written; k4opt optimize --resume settles {name}"
    entry = study.ledger.entry(number)
    if entry.ending is not None:
        return f"{name} is {entry.ending.kind}"
    if study.scope.nested:  # its study of the level below stays: a resume goes on from it
        return f"{name} was left running; k4opt optimize --resume goes on with it"
    try:
        study.ledger.error(number, error)
    except OptimizationError:
        return f"{name} could not be kept as an error; k4opt optimize --resume settles it"
    return f"{name} is an error"


def lose(study: OpenStudy, number: int, cause: str, message: str) -> None:
    """An evaluation of trial ``number`` was lost (``cause``, ``message``): the ledger keeps that
    it was, and the trial runs on, to be evaluated again. Its strategy is told nothing."""
    study.ledger.lost(number, cause, message)


def close_unfinished(study: OpenStudy, number: int, output: Path) -> None:
    """A trial that Ctrl-C, SIGTERM or another trial's error stopped: kept with its record if
    that was published just before; otherwise left running, its directory as it is, for the next
    session to evaluate again. Nothing if the ledger holds it ended already, or can be written no
    more (a resume settles it)."""
    if not study.ledger.writable or not study.ledger.entry(number).running:
        return
    if (output / SUMMARY_NAME).is_file():
        try:
            report(study, number)
        except K4OptError as exc:  # a record that does not hold up is no result
            if study.ledger.writable:
                study.warn(f"trial {number}: its record does not hold up ({exc}); left running")


def check_trials(
    directory: Path,
    document: Mapping[str, Any],
    scope: StudyScope,
    ledger: Ledger,
    read: dict[str, tuple[int, object]],
) -> list[TrialResult]:
    """Every trial of the study ``document`` describes in ``directory``, which a session opens
    again, by number, as it reads back from ``ledger``, before anything changes: refuse if a
    trial directory belongs to no trial, or if a trial does not hold up as
    :func:`~k4opt.optimization.load_results` checks it (its record is gone or was changed, is not
    the one the ledger names, or is not made for it). ``read`` is filled with what each reference
    only candidates name read (:attr:`OpenStudy.read`)."""
    entries = ledger.entries
    known = {trial_directory(entry.number) for entry in entries}
    stray = [name for name in trial_directories(directory) if name not in known]
    if stray:
        raise OptimizationError(
            f"{', '.join(stray)} in {directory} belong(s) to no trial of the study; move "
            "them out of the study directory to resume it"
        )
    results = []
    for entry in entries:
        # the trials still to come must read what the earlier candidates' own references read
        # (``read``); the warnings of a record were given when it was kept
        try:
            result, _ = trial_result(directory, document, scope, entry, read)
        except OptimizationError as exc:
            raise OptimizationError(
                f"{exc}; the study resumes only with every trial as its record holds it"
            ) from None
        results.append(result)
    return results


def recover(study: OpenStudy, results: list[TrialResult], progress: Progress) -> list[TrialResult]:
    """Keep the trials an earlier session left running that published their record, as
    :func:`check_trials` read them (``results``), once a new session of the study began; the
    trials, by number, as they read back then. A trial left running with a record is kept with
    it, after the same checks as a live one, and ``progress`` is called with it. One without
    stays running, to be evaluated again (its directory as it is, its tasks in new attempts
    beside what it left); one that stands for a study of the level below goes on with that
    study."""
    results = list(results)
    for entry in study.ledger.ledger.entries:
        if entry.running and looked(study.record(entry.number), error=RecordUnavailable):
            results[entry.number] = report(study, entry.number)
            progress(results[entry.number])
    return results
