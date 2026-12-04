"""What a study and its strategy say to each other, whatever the strategy: scripted strategies
that propose what a study must not trust (malformed proposals, and proposals it cannot keep), wait
for trials, or are exhausted, and are made again from the ledger as they were told it live; and
Optuna's TPE, which proposes what a sampler holding the study all along would."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from k4opt.optimization import OptimizationError, StudyResults, load_results
from k4opt.optimization._proposal import EXHAUSTED, LIMIT, WAITING, Proposal
from tests.support.evaluators import candidate_check, trade_off
from tests.support.studies import budget, optimize_problem
from tests.unit.optimization.conftest import RADIUS, endings, ledger

DOMAIN = [150.0, 175.0, 200.0, 225.0, 250.0, 300.0, 400.0]
GRID = {"strategy": "grid", "grid": {RADIUS: DOMAIN}}
"""What ``study.json`` records, a grid of the values the tests here propose; the scripted
strategies take its place when it runs."""


def run(problem: Path, output: Path, trials: int, **kwargs: Any) -> StudyResults:
    kwargs = kwargs if kwargs.get("resume") else GRID | kwargs
    evaluators = kwargs.pop("evaluators", [trade_off()])
    return optimize_problem(
        problem, evaluators, output, **budget(trials, kwargs.get("resume", False)), **kwargs
    )


MALFORMED = [
    (
        Proposal({RADIUS: 700.0}),
        r"outside the study's domain: radius: 700\.0 is not one of \[150\.0, ",
    ),
    (Proposal({RADIUS: "far"}), "radius: expected a number, got 'far'"),
    (Proposal({RADIUS: True}), "expected a number, got True"),
    (Proposal({RADIUS: [300.0]}), r"expected a number, got \(300\.0,\)"),
    (Proposal({}), "no value of radius"),
    (Proposal({RADIUS: 300.0, "depth": 1}), "'depth', which the study does not search"),
]
"""Proposals the ledger keeps as given, which are no candidate of the study, and why."""

UNKEPT = [
    (None, "it proposed None, neither a Proposal nor WAITING or EXHAUSTED"),
    ({RADIUS: 300.0}, r"it proposed \{'radius': 300\.0\}, neither a Proposal"),
    (Proposal({RADIUS: float("nan")}), "its values .* are no plain JSON: .*non-finite number nan"),
    (Proposal({RADIUS: 300.0}, {"model": object()}), "its note .* are no plain JSON"),
    (Proposal({RADIUS: 300.0}, {"blob": "x" * LIMIT}), "more than a study keeps of a proposal"),
    (
        Proposal({RADIUS: 300.0}, {"api_key": "sk-ant-0123456789abcdef"}),
        r"its note\.api_key \(line 1\) looks like it holds a secret, by the key it is under",
    ),
]
"""Proposals the ledger cannot keep as given, and why: the study stops, and keeps nothing."""


def test_a_malformed_proposal_ends_its_trial_unevaluated_and_the_study_goes_on(
    tmp_path: Path, write_problem: Callable[..., Path], scripted: Any
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    made = scripted([proposal for proposal, _ in MALFORMED] + [Proposal({RADIUS: 300.0})])
    report = run(problem, output, len(MALFORMED) + 1)
    *wrong, right = report.trials
    assert [t.status for t in wrong] == ["malformed"] * len(MALFORMED)
    assert right.status == "valid"
    for trial, (_, message) in zip(wrong, MALFORMED, strict=True):
        assert trial.message is not None
        assert re.search(message, trial.message), trial.message
        # nothing of it was made: no directory, no record, no value of what it proposed
        assert not (output / f"trial-{trial.number:06d}").exists()
        assert (trial.record, trial.assessment, dict(trial.candidate)) == (None, None, {})
    (strategy,) = made
    # it was told each proposal kept as given, then at once that it is no candidate
    for number, (proposal, _) in enumerate(MALFORMED):
        kept, ended = strategy.calls[2 * number : 2 * number + 2]
        assert kept[:2] == ("proposed", number) and ended[:2] == ("told", number)
        assert json.dumps(kept[2].values, default=dict) == json.dumps(proposal.values)
        assert (ended[2].status, ended[2].values, ended[2].record) == ("malformed", None, None)
        assert ended[2].result.assessment is None
    assert report.outcomes["malformed"] == len(MALFORMED) and report.outcomes["rejected"] == 0
    assert load_results(output).to_dict() == report.to_dict()
    assert StudyResults.from_dict(json.loads(report.to_json())).to_dict() == report.to_dict()
    assert endings(output) == ["malformed"] * len(MALFORMED) + ["recorded"]
    assert dict(ledger(output).entries[0].values) == {RADIUS: 700.0}  # as it was given


@pytest.mark.parametrize(("proposal", "message"), UNKEPT)
def test_a_proposal_the_ledger_cannot_keep_stops_the_study_and_keeps_nothing(
    tmp_path: Path, write_problem: Callable[..., Path], scripted: Any, proposal: Any, message: str
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    scripted([Proposal({RADIUS: 300.0}), proposal])
    with pytest.raises(
        OptimizationError, match="the strategy's proposal for trial 1 cannot"
    ) as info:
        run(problem, output, 3)
    assert re.search(message, str(info.value)), str(info.value)
    assert endings(output) == ["recorded"]  # no trial of it, no number spent on it
    assert not (output / ".lock").exists()
    scripted([Proposal({RADIUS: 400.0})])
    report = run(problem, output, 1, resume=True)  # the study goes on
    assert [t.status for t in report.trials] == ["valid", "valid"]


def test_a_malformed_proposal_is_not_a_rejected_candidate(
    tmp_path: Path, write_problem: Callable[..., Path], scripted: Any
) -> None:
    problem = write_problem(
        evaluators=[{"name": "test.candidate_check", "version": "1", "settings": {"reject": 250}}],
        objectives=[("analysis", "seen", "minimize")],
    )
    scripted([Proposal({RADIUS: 250.0}), Proposal({RADIUS: 50.0}), Proposal({RADIUS: 300.0})])
    report = run(problem, tmp_path / "s", 3, evaluators=[candidate_check()])
    assert [t.status for t in report.trials] == ["rejected", "malformed", "valid"]
    rejected, malformed, _ = report.trials
    assert rejected.message == "test.candidate_check: this evaluator cannot measure 250.0"
    assert rejected.candidate == {RADIUS: 250.0}  # a candidate of the study, which it refused
    assert malformed.candidate == {} and "is not one of" in (malformed.message or "")


def test_a_strategy_that_waits_with_nothing_under_way_stops_the_study(
    tmp_path: Path, write_problem: Callable[..., Path], scripted: Any
) -> None:
    scripted([Proposal({RADIUS: 300.0}), WAITING])
    with pytest.raises(OptimizationError, match="waits for a trial to end, but none of the"):
        run(write_problem(), tmp_path / "s", 3)
    assert endings(tmp_path / "s") == ["recorded"]  # what ended before stays
    assert not (tmp_path / "s" / ".lock").exists()


def test_a_strategy_that_waits_is_asked_again_once_a_trial_ended(
    tmp_path: Path, write_problem: Callable[..., Path], scripted: Any
) -> None:
    # two at once, then waiting until both were told, then two more: a batch strategy
    batch = iter([Proposal({RADIUS: 150.0}), Proposal({RADIUS: 175.0})])
    later = iter([Proposal({RADIUS: 200.0}), Proposal({RADIUS: 225.0})])

    def step(told: list[Any]) -> Any:
        if len(told) < 2:
            return next(batch, WAITING)
        return next(later, EXHAUSTED)

    made = scripted([step] * 8)
    report = run(write_problem(), tmp_path / "s", 4, workers=2)
    assert [t.status for t in report.trials] == ["valid"] * 4
    (strategy,) = made
    # the first two proposed before anything was told, the others once both had been
    assert strategy.asked == [(0, 0), (1, 0), (2, 2), (3, 2)]
    assert sorted(n for n, _ in strategy.told) == [0, 1, 2, 3]
    assert not report.exhausted  # its budget ended first


def test_a_strategy_exhausted_at_once_runs_no_trial(
    tmp_path: Path, write_problem: Callable[..., Path], scripted: Any
) -> None:
    scripted([EXHAUSTED])
    report = run(write_problem(), tmp_path / "s", 3)
    assert report.trials == () and report.exhausted
    assert ledger(tmp_path / "s").exhausted


def test_a_resumed_strategy_is_told_every_trial_as_the_live_one_was(
    tmp_path: Path, write_problem: Callable[..., Path], scripted: Any
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    made = scripted([Proposal({RADIUS: 150.0}, {"why": "low"}), Proposal({RADIUS: 50.0})])
    run(problem, output, 2)
    run(problem, output, 0, resume=True)
    first, resumed = made
    # the same calls, in the same order, with the same proposals and feedback: what the live
    # strategy was told, the resumed one is told as it is made
    assert resumed.calls == first.calls
    assert [(kind, number) for kind, number, _ in first.calls] == [
        ("proposed", 0),
        ("told", 0),
        ("proposed", 1),
        ("told", 1),
    ]
    assert dict(first.calls[0][2].note) == {"why": "low"}
    assert dict(first.calls[2][2].values) == {RADIUS: 50.0}  # malformed, as it was given
    assert first.calls[1][2].result == load_results(output).trial(0)  # as the study reads it


# --- Optuna's TPE ----------------------------------------------------------------------------


def test_optuna_proposes_what_a_sampler_that_held_the_study_all_along_would(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    optuna = pytest.importorskip("optuna")
    from optuna.trial import TrialState, create_trial

    from k4opt.optimization import load_study
    from k4opt.optimization._optuna import CONSTANT_LIAR, STARTUP_TRIALS, search_space, session_seed

    settings = {"invalid_below": 250.0}  # some trials without values: FAIL for TPE
    problem = write_problem(
        evaluators=[{"name": "test.trade_off", "version": "1", "settings": settings}]
    )
    output, seed = tmp_path / "s", 17
    first = optimize_problem(problem, [trade_off()], output, trials=12, seed=seed)
    resumed = optimize_problem(problem, [trade_off()], output, more=4, resume=True)
    study = load_study(problem.with_name(f"{problem.stem}.study.yaml"))
    space = search_space(study.problem, study.domains(0))

    def tpe(session: int) -> Any:
        sampler = optuna.samplers.TPESampler(
            seed=session_seed(seed, session),
            n_startup_trials=STARTUP_TRIALS,
            constant_liar=CONSTANT_LIAR,
        )
        optuna.logging.set_verbosity(optuna.logging.WARNING)
        return optuna.create_study(directions=["minimize", "minimize"], sampler=sampler)

    def tell(study: Any, trial: Any, result: Any) -> None:
        if result.status == "valid":
            study.tell(trial, [float(v) for v in result.objectives.values()])
        else:
            study.tell(trial, state=TrialState.FAIL)

    # one session after another, each told every trial as it ended: the proposals of the study
    alone = tpe(0)
    for result in first.trials:
        trial = alone.ask(fixed_distributions=space)
        assert trial.params == dict(result.candidate)
        tell(alone, trial, result)
    # the resumed session: a sampler seeded anew, holding every trial of the first session
    again = tpe(12)
    for result in first.trials:
        values = (
            [float(v) for v in result.objectives.values()] if result.status == "valid" else None
        )
        state = TrialState.COMPLETE if values else TrialState.FAIL
        again.add_trial(
            create_trial(
                state=state, values=values, params=dict(result.candidate), distributions=space
            )
        )
    for result in resumed.trials[12:]:
        trial = again.ask(fixed_distributions=space)
        assert trial.params == dict(result.candidate)
        tell(again, trial, result)
    assert {t.status for t in first.trials} == {"valid", "invalid"}  # both kinds, to mean much
