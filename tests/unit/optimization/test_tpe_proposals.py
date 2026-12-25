"""Optuna's TPE proposes what a TPE sampler driven by the study's ledger proposes, event by event in
the order they were written: an ask at each proposal and a tell at each ending, in the order trials
end when several run at once, in one Optuna study however many sessions the study took. And what
it makes of what it is told: it leaves a region whose candidates give no values, and proposes no
candidate twice."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from k4opt.optimization import load_results, load_study
from k4opt.optimization._proposal import Feedback, Proposal
from k4opt.optimization._scope import StudyScope
from k4opt.problem import parse_problem
from tests.support.evaluators import trade_off
from tests.support.in_place import K4OPT
from tests.support.stack import alive, eventually
from tests.support.studies import optimize_problem, split, study_of, write_study
from tests.unit.optimization.conftest import PROBE, evaluator_from, problem_document

optuna = pytest.importorskip("optuna")

REPOSITORY = Path(__file__).resolve().parents[3]

A_MAX = {"stage": "analysis", "metric": "a", "max": 400, "unit": "mm"}
"""A limit some candidates keep and others do not: TPE is told every constraint value."""


def events(output: Path) -> list[dict[str, Any]]:
    """The events of a study's ledger, in the order they were written."""
    lines = (output / "trials.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def proposals(output: Path) -> dict[int, dict[str, Any]]:
    """The values the ledger holds proposed for each trial, by number."""
    return {e["trial"]: e["values"] for e in events(output) if e["event"] == "proposed"}


def ended(output: Path) -> dict[int, int]:
    """Where in the ledger each trial ended (its ending's ``seq``), by number."""
    endings = ("recorded", "rejected", "unscored", "error")
    return {e["trial"]: e["seq"] for e in events(output) if e["event"] in endings}


def driven(problem: Path, output: Path, seed: int) -> dict[int, dict[str, Any]]:
    """What a TPE sampler proposes for each trial of the study in ``output``, by number, driven by
    its ledger as if the study had never stopped: each proposal is an ask of a sampler seeded from
    ``seed`` and the trial's number, each ending a tell (COMPLETE with its objective values and
    constraint values; without values, PRUNED with a violated constraint), in ledger order."""
    from optuna.samplers import TPESampler
    from optuna.trial import TrialState

    from k4opt.optimization._optuna import CONSTANT_LIAR, STARTUP_TRIALS, search_space
    from k4opt.optimization._strategy import trial_seed

    spec = load_study(problem.with_name(f"{problem.stem}.study.yaml"))
    space = search_space(spec.problem, spec.domains(0))
    trials = {trial.number: trial for trial in load_results(output).trials}
    optuna.logging.set_verbosity(optuna.logging.WARNING)
    study = optuna.create_study(directions=[o.direction for o in spec.objectives])
    asked: dict[int, Any] = {}
    valued = False
    for event in events(output):
        if event["event"] == "proposed":
            number = event["trial"]
            study.sampler = TPESampler(
                seed=trial_seed(seed, number),
                n_startup_trials=STARTUP_TRIALS if valued else sys.maxsize,
                constant_liar=CONSTANT_LIAR,
            )
            asked[number] = study.ask(fixed_distributions=space)
            assert asked[number].number == number
        elif event["event"] in ("recorded", "rejected", "unscored"):
            trial, result = asked[event["trial"]], trials[event["trial"]]
            if result.status == "valid":
                assert result.assessment is not None and result.assessment.objectives is not None
                for limit in result.assessment.limits:
                    assert limit.normalized is not None
                    trial.set_constraint(limit.name, limit.normalized)
                study.tell(trial, [float(o.value) for o in result.assessment.objectives])
                valued = True
            else:
                trial.set_constraint("none", float("inf"))
                study.tell(trial, state=TrialState.PRUNED)
    return {number: trial.params for number, trial in asked.items()}


def test_tpe_proposes_as_its_ledger_drives_it_one_trial_after_another(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    settings = {"invalid_below": 250.0}  # some trials without values
    problem = write_problem(
        evaluators=[{"name": "test.trade_off", "version": "1", "settings": settings}],
        constraints=[A_MAX],
    )
    output, seed = tmp_path / "s", 17
    optimize_problem(problem, [trade_off()], output, trials=12, seed=seed)
    report = optimize_problem(problem, [trade_off()], output, more=4, resume=True)
    assert proposals(output) == driven(problem, output, seed)
    # every kind of outcome, so that the comparison means much
    assert {t.outcome for t in report.trials} == {"feasible", "infeasible", "invalid"}


def test_tpe_proposes_as_its_ledger_drives_it_with_trials_ending_out_of_order_and_killed(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    marks = tmp_path / "marks"
    marks.mkdir()
    problem = write_problem(constraints=[A_MAX])
    probe = evaluator_from(tmp_path / "evaluators", "probe", PROBE)
    never = str(marks / "never")
    told = {
        "marks": str(marks),
        # trial 0 ends only once trial 2 started: trial 1 ended first and freed its slot
        "await": {
            "trial-000000": str(marks / "trial-000002.started"),
            "trial-000012": never,
            "trial-000013": never,
        },
        "invalid": ["trial-000004"],
    }
    monkeypatch.setenv("PYTEST_K4OPT_PROBE", json.dumps(told))
    output, seed = tmp_path / "s", 5
    reference = f"{tmp_path / 'evaluators' / 'probe.py'}:Probe"
    study = write_study(problem, strategy="optuna", seed=seed)
    given = f"test.trade_off={reference}"
    command = [
        *(*K4OPT, "optimize", str(study), "--evaluator", given),
        *("--output", str(output), "--trials", "14", "--workers", "2"),
    ]
    process = subprocess.Popen(
        command,
        cwd=REPOSITORY,
        env=dict(os.environ),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        # the last two run, held, in both slots: every trial before them ended
        last = (marks / "trial-000012.started", marks / "trial-000013.started")
        assert eventually(lambda: all(path.exists() for path in last), timeout=120)
        process.send_signal(signal.SIGKILL)  # a batch in the middle of its trials
        process.communicate(timeout=60)
    finally:
        process.kill()
    workers = [int(path.read_text()) for path in marks.glob("*.started")]
    assert all(eventually(lambda pid=pid: not alive(pid)) for pid in workers)
    (output / ".lock").unlink()  # nothing works on the study any more
    monkeypatch.setenv("PYTEST_K4OPT_PROBE", json.dumps({"marks": str(marks)}))
    report = optimize_problem(problem, [probe], output, more=4, resume=True, workers=2)
    assert proposals(output) == driven(problem, output, seed)
    at = ended(output)
    assert at[1] < at[0]  # told in the order they ended, not by number
    statuses = {t.number: (t.status, t.recovered) for t in report.trials}
    assert statuses[4] == ("invalid", False)
    # the two the killed session left without a result: evaluated again, under their numbers
    assert all(statuses[n][0] in ("valid", "invalid") and statuses[n][1] for n in (12, 13))
    assert len(report.trials) == 18
    assert sum(t.outcome == "feasible" for t in report.trials) > 10  # TPE past its random start


# --- what it makes of what it is told -----------------------------------------------------------


def tpe(seed: int = 1, *, kind: str = "continuous", **domain: Any) -> Any:
    """The strategy of a study that searches ``radius`` in ``domain``, with one objective."""
    from k4opt.optimization._optuna import TPE

    choices = {"choices": domain["values"]} if kind == "categorical" else {"range": [0, 1000]}
    document = problem_document(
        parameter={"targets": {}, "type": kind, **choices},
        objectives=[("analysis", "a", "minimize")],
    )
    problem, study = split(document)
    study["optimization"]["parameters"]["radius"] = domain
    scope = StudyScope.of(study_of(parse_problem(problem), study["optimization"]))
    return TPE(scope, {"sampler": {"seed": seed}})


def ended_as(status: str, value: float | None = None) -> Any:
    values = None if value is None else (value,)
    return Feedback(status, None, values)  # type: ignore[arg-type]  # its result is not read


def drive(strategy: Any, outcome: Callable[[Any], Any], numbers: range) -> list[Any]:
    """The values of ``radius`` the strategy proposes for the trials ``numbers``, one after
    another, each told as ``outcome`` says of it."""
    found = []
    for number in numbers:
        proposal = strategy.propose(number)
        strategy.proposed(number, proposal)
        found.append(proposal.values["radius"])
        strategy.tell(number, outcome(found[-1]))
    return found


@pytest.mark.parametrize("status", ["invalid", "failed", "rejected", "unscored"])
def test_tpe_leaves_a_region_whose_candidates_give_no_values(status: str) -> None:
    # the best candidates lie next to those that give none: 50 is the largest that does
    def outcome(x: float) -> Any:
        return ended_as("valid", -x) if x <= 50 else ended_as(status)

    without = [
        sum(x > 50 for x in drive(tpe(seed, range=[0, 100]), outcome, range(40))[20:])
        for seed in range(5)
    ]
    assert sum(without) / 100 < 0.6  # nearly all of them when TPE is not told


def test_tpe_draws_at_random_until_a_candidate_has_values() -> None:
    drawn = drive(tpe(range=[0, 1]), lambda x: ended_as("invalid"), range(30))
    told = drive(tpe(range=[0, 1]), lambda x: ended_as("error"), range(30))
    assert drawn == told  # nothing to learn from yet
    assert min(drawn) < 0.1 and max(drawn) > 0.9


@pytest.mark.parametrize("kind", ["continuous", "integer", "categorical"])
def test_tpe_proposes_every_candidate_once_and_then_is_exhausted(kind: str) -> None:
    from k4opt.optimization import EXHAUSTED

    values = [40, 5, 20, 10, 80, 160, 1, 3, 7, 9, 11, 13]
    strategy = tpe(kind=kind, values=values)
    first = drive(strategy, lambda x: ended_as("valid", abs(x - 10)), range(7))
    assert not strategy.exhausted
    # a later session: told the trials so far, one of them still under way
    later = tpe(kind=kind, values=values)
    for number, value in enumerate(first):
        later.proposed(number, Proposal({"radius": value}))
        if number != 3:
            later.tell(number, ended_as("valid", abs(value - 10)))
    # and trials at once: none has ended when the next is proposed
    rest = []
    for number in range(7, 12):
        proposal = later.propose(number)
        later.proposed(number, proposal)
        rest.append(proposal.values["radius"])
    assert sorted(first + rest) == sorted(values)
    assert later.exhausted and later.propose(12) is EXHAUSTED


def test_tpe_takes_a_numbers_values_in_order() -> None:
    # given out of order; the best is 60 of 0, 10, ..., 190
    values = [(7 * n) % 20 * 10 for n in range(20)]
    tried = [
        drive(tpe(seed, values=values), lambda x: ended_as("valid", (x - 60) ** 2), range(15))
        for seed in range(10)
    ]
    near = [sum(abs(x - 60) <= 20 for x in each[10:]) for each in tried]
    assert sum(near) / 50 > 0.4  # a quarter of them if drawn at random
