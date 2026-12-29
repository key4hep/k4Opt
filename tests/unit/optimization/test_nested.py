"""Nested studies: each trial of the top study stands for a study of the level below, whose best
trial is evaluated again on new events and is the trial's record."""

from __future__ import annotations

import copy
import io
import json
import re
import shlex
import shutil
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.cli import main
from k4opt.evaluation import edm4hep
from k4opt.execution import EvaluationSession, _session
from k4opt.optimization import (
    OptimizationError,
    StudyConfigError,
    StudyResults,
    evaluate,
    load_results,
    load_study,
)
from k4opt.optimization import _tree as tree
from k4opt.optimization._check import write_check
from k4opt.optimization._evaluate import preview
from k4opt.optimization._ledger import LEDGER_NAME
from k4opt.optimization._show import render_results
from k4opt.optimization._study import trial_directory
from k4opt.optimization.studymap import study_map
from k4opt.problem.statistics import stage_seed
from tests.support import simulation, stack
from tests.support.common import accepted
from tests.support.evaluators import CELL_COUNT, by_name, candidate_check, cell_count, trade_off
from tests.support.geometry import MINI_COMPACT, MINI_GEO
from tests.support.problems import GAMMA
from tests.support.problems import SEED as STUDY_SEED
from tests.support.studies import bindings_of, budget, optimize_problem, write_study
from tests.unit.optimization.conftest import GUN, RADIUS, Told, ledger, summary


def seed_of(replicate: int) -> int:
    """The seed of the simulation of ``gamma`` in ``replicate``, of the tests' study seed."""
    return stage_seed(STUDY_SEED, GAMMA, "simulation", replicate)


SEED = seed_of(0)  # the simulation's, of the study's seed
EVENTS = 2  # of gamma, which the tests' event lists hold
CELLS = ("test.cell_count", "ecal_barrel.mean_hit_cells", "minimize")
SEEN = {
    "evaluator": "test.candidate_check",
    "metric": "seen",
    "direction": "minimize",
}


@pytest.fixture
def nested(write_problem: Callable[..., Path]) -> Path:
    """The problem of :func:`nested_problem`."""
    return nested_problem(write_problem)


def nested_problem(write_problem: Callable[..., Path]) -> Path:
    """The radius of the geometry at the top, compared by the cells of the simulation; for each
    radius, three trials of the setting ``x`` of ``test.candidate_check``, tuned by its metric
    ``seen``, which no objective of the problem names, and which reads no stage."""
    path = write_problem(
        evaluators=[
            {
                "name": "test.cell_count",
                "stage": "simulation",
                "collections": {"hits": "ECalBarrelCollection"},
            },
            {"name": "test.candidate_check"},
        ],
        objectives=[CELLS],
    )
    document = yaml.safe_load(path.read_text())
    document["parameters"][RADIUS]["targets"] = {"geometry": "Study_radius"}
    document["parameters"]["x"] = {
        "type": "continuous",
        "range": [1.0, 2.0],
        "targets": {"evaluators": {"test.candidate_check": "x"}},
    }
    document["samples"] = {
        "gamma": {
            "generation": GUN | {"particle": "gamma"},
            "simulation": {"executor": "ddsim"},
        }
    }
    document["optimization"] = {
        "parameters": [RADIUS],
        "inner": {"parameters": ["x"], "trials": 3, "objective": SEEN},
    }
    path.write_text(yaml.safe_dump(document))
    return path


GRID = {RADIUS: [200.0, 300.0, 400.0], "x": [1.5, 1.0, 2.0], "z": [1.0, 2.0]}
"""The values a grid takes, at every level of the problems here."""


def chosen(strategy: str, resume: bool = False) -> dict[str, Any]:
    """How a new study of ``strategy`` is made: Optuna's seeded, or the grid of :data:`GRID`."""
    if resume:
        return {}
    if strategy == "grid":
        return {"strategy": "grid", "grid": GRID}
    pytest.importorskip("optuna")
    return {"seed": 1}


def run(problem: Path, output: Path, trials: int, strategy: str = "optuna", **kwargs: Any) -> Any:
    document = yaml.safe_load(problem.read_text())
    kwargs = chosen(strategy, kwargs.get("resume", False)) | {"events": EVENTS} | kwargs
    if "grid" in kwargs:  # the values of the parameters the problem has
        kwargs["grid"] = {k: v for k, v in kwargs["grid"].items() if k in document["parameters"]}
    return optimize_problem(
        problem,
        [cell_count(), candidate_check()],
        output,
        **budget(trials, kwargs.get("resume", False)),
        **kwargs,
    )


def record(output: Path, number: int) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((output / f"trial-{number:06d}" / "summary.json").read_text())
    return data


def seeds(fake: simulation.FakeDdsim) -> list[int]:
    return [
        int(argument.partition("=")[2])
        for argv, _ in fake.calls
        for argument in argv
        if argument.startswith("--random.seed=")
    ]


def test_each_top_trial_is_its_inner_studys_best_trial_on_new_events(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch, strategy: str
) -> None:
    fake = simulation.install(monkeypatch)
    output = tmp_path / "s"
    study = run(nested, output, 2, strategy)
    assert [t.status for t in study.trials] == ["valid", "valid"]
    # the inner trials read no stage: only the records of the top trials simulate, on new events
    assert seeds(fake) == [seed_of(1)] * 2
    for trial in study.trials:
        inner = trial.inner
        assert inner is not None and inner.scope.level == 1
        assert inner.scope.parent == {"study": study.id, "trial": trial.number}
        assert inner.scope.fixed == {RADIUS: trial.candidate[RADIUS]}
        assert len(inner.trials) == 3 and {t.status for t in inner.trials} == {"valid"}
        best = min(inner.trials, key=lambda t: t.candidate["x"])
        assert trial.selected == {
            "study": inner.id,
            "trial": best.number,
            "values": {"x": best.candidate["x"]},
        }
        assert trial.candidate == {RADIUS: trial.candidate[RADIUS], "x": best.candidate["x"]}
        made = record(output, trial.number)
        assert (made["diagnosed"], made["replicate"]) == (True, 1)
        # judged by the top's criteria, the inner study's by its own objective
        assert [o["metric"] for o in made["criteria"]["objectives"]] == [CELLS[1]]
        assert made["run"] == {
            "study": study.id,
            "trial": trial.number,
            "selected": {"study": inner.id, "trial": best.number},
        }
        # the top is compared by its own objectives: the inner one stays out of its front
        assert [o.metric for o in trial.assessment.objectives] == [CELLS[1]]
        below = record(output / "inner" / f"trial-{trial.number:06d}", best.number)
        assert (below["diagnosed"], below["replicate"]) == (False, 0)
        assert [o["metric"] for o in below["criteria"]["objectives"]] == ["seen"]
        assert below["samples"]["gamma"]["stages"] == {}  # nothing of the sample ran
    read = load_results(output)
    assert read.to_dict() == study.to_dict()


def drop_inner_trial(trial: dict[str, Any], number: int) -> None:
    """The form of ``trial`` whose inner study ran one trial less, which holds together."""
    inner = trial["inner"]
    inner["trials"] = [t for t in inner["trials"] if t["number"] != number]
    inner["outcomes"]["feasible"] -= 1


def test_the_json_form_holds_the_inner_studies_and_checks_their_links(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    study = run(nested, tmp_path / "s", 1)
    data = json.loads(study.to_json())
    assert StudyResults.from_dict(data).to_dict() == data
    other = next(
        t["number"]
        for t in data["trials"][0]["inner"]["trials"]
        if t["number"] != data["trials"][0]["selected"]["trial"]
    )
    for change, message in (
        (lambda t: t["selected"].update(trial=other), "the best trial of its inner study"),
        (lambda t: t["selected"]["values"].update(x=1.5), "selected the values"),
        (lambda t: t["candidate"].update(x=1.5), "selected trial make it"),
        (lambda t: t.update(inner=None), "stands for a study of the level below"),
        (lambda t: drop_inner_trial(t, other), "ran 2 of its 3 trials"),
    ):
        edited = copy.deepcopy(data)
        change(edited["trials"][0])
        with pytest.raises(OptimizationError, match=message):
            StudyResults.from_dict(edited)


def reordered(value: Any, keep: bool = False, within: str = "") -> Any:
    """``value`` with the keys of each JSON object in reverse order: the same study, but for the
    orders that mean something: a problem definition's ``parameters``, ``samples`` and
    ``evaluators`` (the problem's order), and the parameters each level of the optimization
    searches and the values it holds (in problem order)."""
    ordered = {
        "definition": ("parameters", "samples", "evaluators"),
        "optimization": ("parameters", "fixed"),
        "inner": ("parameters",),
    }
    if isinstance(value, dict):
        return {
            key: reordered(value[key], keep=key in ordered.get(within, ()), within=key)
            for key in (value if keep else reversed(value))
        }
    if isinstance(value, list):
        return [reordered(item) for item in value]
    return value


def test_the_json_form_reads_back_whatever_the_order_of_its_keys(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    document = yaml.safe_load(nested.read_text())
    document["parameters"]["r"] = {  # never x, so never rejected: a second inner value
        "type": "continuous",
        "range": [10.0, 20.0],
        "targets": {"evaluators": {"test.candidate_check": "rejects"}},
    }
    document["optimization"]["inner"]["parameters"] = ["x", "r"]
    nested.write_text(yaml.safe_dump(document))
    study = run(nested, tmp_path / "s", 1)
    data = json.loads(study.to_json())
    assert len(data["trials"][0]["selected"]["values"]) == 2
    assert StudyResults.from_dict(reordered(data)).to_dict() == data
    studies = sorted((tmp_path / "s").rglob("study.json"))  # a JSON tool may rewrite those too
    assert len(studies) == 2  # the top study's, and its inner study's, which searches x and r
    for study_json in studies:
        study_json.write_text(json.dumps(reordered(json.loads(study_json.read_text()))))
    assert load_results(tmp_path / "s").to_dict() == data
    assert run(nested, tmp_path / "s", 2, resume=True).to_dict()["trials"][0] == data["trials"][0]


def test_a_study_of_a_level_below_is_not_resumed_on_its_own(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    run(nested, tmp_path / "s", 1)
    with pytest.raises(OptimizationError, match="a study of a level below the top"):
        run(nested, tmp_path / "s" / "inner" / "trial-000000", 1, resume=True)


def constrained(problem: Path, **constraint: Any) -> Path:
    document = yaml.safe_load(problem.read_text())
    document["constraints"] = [constraint]
    problem.write_text(yaml.safe_dump(document))
    return problem


def test_a_top_trial_without_a_feasible_inner_trial_is_unscored_and_says_why(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch, strategy: str
) -> None:
    fake = simulation.install(monkeypatch)
    limited = constrained(nested, evaluator="test.candidate_check", metric="seen", max=0.5)
    study = run(limited, tmp_path / "s", 2, strategy)
    assert [t.status for t in study.trials] == ["unscored", "unscored"]
    assert study.trials[0].message == "no feasible trial among 3: 3 infeasible"
    assert study.trials[0].record is None and study.trials[0].assessment is None
    assert study.pareto == () and study.outcomes["unscored"] == 2
    assert fake.calls == [] and not (tmp_path / "s" / "trial-000000").exists()
    assert load_results(tmp_path / "s").to_dict() == study.to_dict()
    assert StudyResults.from_dict(json.loads(study.to_json())).to_dict() == study.to_dict()


@pytest.mark.parametrize("fails", ["selected", "inner"])
def test_a_nested_study_whose_first_trials_all_fail_stops(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch, fails: str
) -> None:
    simulation.install(monkeypatch, returncode=1)
    if fails == "inner":  # tuned by what the simulation gives: no trial of the inner study works
        document = yaml.safe_load(nested.read_text())
        evaluator, metric, direction = CELLS
        document["optimization"]["inner"]["objective"] = {
            "sample": "gamma",
            "evaluator": evaluator,
            "metric": metric,
            "direction": direction,
        }
        nested.write_text(yaml.safe_dump(document))
    with pytest.raises(OptimizationError, match="its first 5 trials all failed"):
        run(nested, tmp_path / "s", 7)
    study = load_results(tmp_path / "s")
    assert [t.status for t in study.trials] == (
        ["unscored"] * 5 if fails == "inner" else ["failed"] * 5
    )


def test_a_selection_infeasible_on_new_events_makes_its_top_trial_infeasible(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch, strategy: str
) -> None:
    fake = simulation.install(monkeypatch)

    def read(path: Path) -> list[Any]:  # few cells on the tuning events, many on new ones
        tuning = seeds(fake)[-1] == SEED
        return simulation.events_with(*([[1], [2]] if tuning else [[1, 2, 3], [4, 5, 6]]))

    monkeypatch.setattr(edm4hep, "_frames", read)
    limited = constrained(
        nested,
        evaluator="test.cell_count",
        sample="gamma",
        metric="ecal_barrel.mean_hit_cells",
        max=2,
    )
    study = run(limited, tmp_path / "s", 1, strategy)
    (trial,) = study.trials
    assert {t.outcome for t in trial.inner.trials} == {"feasible"}
    assert trial.status == "valid" and trial.outcome == "infeasible"
    assert study.pareto == ()


def three_levels(nested: Path) -> Path:
    """The problem with a third level below the second: the setting of ``test.trade_off``."""
    document = yaml.safe_load(nested.read_text())
    document["parameters"]["z"] = {
        "type": "continuous",
        "range": [1.0, 2.0],
        "targets": {"evaluators": {"test.trade_off": "x"}},
    }
    document["evaluators"].append({"name": "test.trade_off"})
    document["optimization"]["inner"]["trials"] = 2
    document["optimization"]["inner"]["inner"] = {
        "parameters": ["z"],
        "trials": 2,
        "objective": {
            "evaluator": "test.trade_off",
            "metric": "a",
            "direction": "minimize",
        },
    }
    document["objectives"][0]["sample"] = "gamma"
    nested.write_text(yaml.safe_dump(document))
    return nested


@pytest.mark.parametrize("fails", [True, False])
def test_a_study_of_three_levels_stops_only_if_all_that_ran_at_the_bottom_failed(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch, fails: bool
) -> None:
    """The trials of the middle level are then ``unscored``, which says nothing of why."""
    simulation.install(monkeypatch, returncode=1 if fails else 0)
    document = yaml.safe_load(three_levels(nested).read_text())
    evaluator, metric, direction = CELLS
    cells = {"sample": "gamma", "evaluator": evaluator, "metric": metric}
    middle = document["optimization"]["inner"]
    for level in (middle, middle["inner"]):
        level["objective"] = cells | {"direction": direction}
    if not fails:  # it works, and no candidate keeps the limit
        document["constraints"] = [cells | {"max": 0}]
    nested.write_text(yaml.safe_dump(document))
    implementations = [cell_count(), candidate_check(), trade_off()]
    kwargs = chosen("optuna")
    stops = pytest.raises(OptimizationError, match="its first 5 trials all failed")
    with stops if fails else nullcontext():
        optimize_problem(nested, implementations, tmp_path / "s", trials=6, **kwargs)
    trials = load_results(tmp_path / "s").trials
    assert [t.status for t in trials] == ["unscored"] * (5 if fails else 6)
    assert {t.status for t in trials[0].inner.trials} == {"unscored"}
    bottom = {t.status for t in trials[0].inner.trials[0].inner.trials}
    assert bottom == {"failed" if fails else "valid"}


def test_three_levels_each_select_on_events_the_level_below_did_not_tune_on(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch, strategy: str
) -> None:
    simulation.install(monkeypatch)
    output = tmp_path / "s"
    implementations = [cell_count(), candidate_check(), trade_off()]
    kwargs = chosen(strategy)
    study = optimize_problem(three_levels(nested), implementations, output, trials=1, **kwargs)
    (top,) = study.trials
    assert top.status == "valid" and set(top.candidate) == {RADIUS, "x", "z"}
    middle = top.inner
    assert [t.status for t in middle.trials] == ["valid", "valid"]
    assert record(output, 0)["replicate"] == 2
    assert record(output / "inner" / "trial-000000", 0)["replicate"] == 1
    bottom = middle.trials[0].inner
    assert bottom.scope.level == 2 and len(bottom.trials) == 2
    assert bottom.scope.fixed == {
        RADIUS: top.candidate[RADIUS],
        "x": middle.trials[0].candidate["x"],
    }
    assert record(output / "inner" / "trial-000000" / "inner" / "trial-000000", 0)["replicate"] == 0
    assert load_results(output).to_dict() == study.to_dict()


def test_with_workers_the_inner_studies_run_side_by_side(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch, strategy: str
) -> None:
    stack.install(monkeypatch)
    study = run(nested, tmp_path / "s", 3, strategy, workers=2)
    assert [t.status for t in study.trials] == ["valid"] * 3
    assert all(len(t.inner.trials) == 3 for t in study.trials)
    assert load_results(tmp_path / "s").to_dict() == study.to_dict()


def test_stages_are_shared_within_an_inner_study_and_across_a_resume(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the inner level judged by the simulation too: its trials share one simulation of the
    # geometry, and the new events are one more
    document = yaml.safe_load(nested.read_text())
    del document["optimization"]["inner"]["objective"]  # the problem's one objective
    nested.write_text(yaml.safe_dump(document))
    fake = simulation.install(monkeypatch)
    output = tmp_path / "s"
    with monkeypatch.context() as patched:
        stop_at_settle(1, 2)(patched)
        with pytest.raises(Stop):
            run(nested, output, 1)
    (output / ".lock").unlink(missing_ok=True)
    assert seeds(fake) == [SEED]
    study = run(nested, output, 0, resume=True)
    assert study.trials[0].status == "valid"
    assert seeds(fake) == [SEED, seed_of(1)]  # none of the tuning simulated again


@pytest.mark.parametrize("observe", ["files", "libraries", "none", "unavailable"])
def test_a_nested_study_shares_as_much_however_its_stages_are_observed(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch, observe: str
) -> None:
    # sharing within a study never depends on observation, even one that does not work here
    document = yaml.safe_load(nested.read_text())
    del document["optimization"]["inner"]["objective"]  # the problem's one objective
    nested.write_text(yaml.safe_dump(document))
    fake = simulation.install(monkeypatch)
    if observe == "unavailable":
        monkeypatch.setattr(_session, "unobservable", lambda level: "no ptrace here")
    level = "files" if observe == "unavailable" else observe
    study = run(nested, tmp_path / "s", 1, observe=level)
    assert study.trials[0].status == "valid"
    assert seeds(fake) == [SEED, seed_of(1)]  # one simulation, and the new events


def test_study_show_lists_the_inner_studies(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    limited = run(nested, tmp_path / "s", 1)
    out = io.StringIO()
    render_results(limited, out)
    best = limited.trials[0].selected["trial"]
    assert f"trial 0:  best trial {best}, " in out.getvalue()
    assert "inner/trial-000000" in out.getvalue()
    assert "k4opt study check DIR NUMBER --output FILE" in out.getvalue()


IDS = dict.fromkeys(("measured", "software", "k4opt"), "0" * 64)


def command(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main([*argv], stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


@pytest.mark.parametrize("inner", [False, True])
def test_a_trial_is_checked_on_events_the_study_never_used(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch, inner: bool
) -> None:
    fake = simulation.install(monkeypatch)
    trial = run(nested, tmp_path / "s", 1).trials[0]
    used = set(seeds(fake))
    directory = tmp_path / "s"
    if inner:  # a trial of the level below, which its study directory holds
        directory, trial = directory / "inner" / "trial-000000", trial.inner.trials[1]
        monkeypatch.chdir(directory.parent)  # named from where the user is, as a shell completes it
    file = tmp_path / "check.yaml"  # of the problem's workspace, or of its own
    given = directory.name if inner else str(directory)
    code, out, err = command("study", "check", given, str(trial.number), "--output", str(file))
    assert (code, err) == (0, "")
    study = load_study(file)
    assert not study.optimizes and dict(study.fixed) == dict(trial.candidate)
    assert study.statistics.to_dict() == {"seed": STUDY_SEED, "events": {"gamma": EVENTS}}
    # the command it prints runs as it is, on new events, into a directory beside the study
    printed = next(line for line in out.splitlines() if line.startswith("run it"))
    argv = shlex.split(printed.removeprefix("run it"))[1:]
    assert command(*argv)[0] == 0
    assert set(seeds(fake)) - used == {seed_of(2)}
    within = "s-trial-000000" if inner else "s"
    made = tmp_path / f"{within}-check-trial-{trial.number}"
    assert json.loads((made / "summary.json").read_text())["replicate"] == 2
    # never over a file there is
    code, _, err = command("study", "check", str(directory), "0", "--output", str(file))
    assert code == 1 and "already exists" in err


def test_a_check_is_of_the_problem_the_study_optimized(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    study = run(nested, tmp_path / "s", 1)
    problem = Path(study.document["problem"]["path"])
    file = tmp_path / "check.yaml"
    ask = ("study", "check", str(tmp_path / "s"), "0", "--output", str(file))
    text = problem.read_text()
    problem.write_text(text.replace("value: 10", "value: 11"))
    assert problem.read_text() != text
    code, out, err = command(*ask)
    assert (code, out) == (1, "") and "it would check another problem" in err
    problem.unlink()
    code, out, err = command(*ask)
    assert (code, out) == (1, "") and "is not there any more" in err
    assert not file.exists()


def test_a_check_is_of_the_geometry_and_the_evaluators_the_study_ran_with(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    geometry = tmp_path / "geometry"
    shutil.copytree(MINI_GEO, geometry)
    monkeypatch.setenv("K4GEO", str(geometry))
    problem = Path(run(nested, tmp_path / "s", 1).document["problem"]["path"])
    file = tmp_path / "check.yaml"
    ask = ("study", "check", str(tmp_path / "s"), "0", "--output", str(file))
    # the problem names the class now: another one is refused, the study's own not given twice
    document = yaml.safe_load(problem.read_text())
    counted = Path(CELL_COUNT.rpartition(":")[0]).read_text()
    for name, text in (("other", f"{counted}\n# changed\n"), ("same", counted)):
        (problem.parent / name).mkdir()
        (problem.parent / name / "cell_count.py").write_text(text)
    entry = document["evaluators"]["test.cell_count"]
    entry["implementation"] = "other/cell_count.py:CellCount"
    problem.write_text(yaml.safe_dump(document, sort_keys=False))
    code, out, err = command(*ask)
    assert (code, out) == (1, "") and "evaluator 'test.cell_count'" in err and "changed" in err
    entry["implementation"] = "same/cell_count.py:CellCount"
    problem.write_text(yaml.safe_dump(document, sort_keys=False))
    compact = geometry / MINI_COMPACT
    written = compact.read_text()
    compact.write_text(written.replace("</lccdd>", "<comment>other</comment></lccdd>"))
    code, out, err = command(*ask)
    assert (code, out) == (1, "") and "the geometry the candidates start from changed" in err
    assert not file.exists()
    compact.write_text(written)
    code, out, err = command(*ask)
    assert (code, err) == (0, "") and "test.cell_count=" not in out
    printed = next(line for line in out.splitlines() if line.startswith("run it"))
    assert command(*shlex.split(printed.removeprefix("run it"))[1:])[0] == 0


def test_a_check_holds_to_what_the_study_measured_until_it_runs(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    problem = Path(run(nested, tmp_path / "s", 1).document["problem"]["path"])
    file, before = tmp_path / "check.yaml", len(fake.calls)
    _, out, _ = command("study", "check", str(tmp_path / "s"), "0", "--output", str(file))
    printed = next(line for line in out.splitlines() if line.startswith("run it"))
    argv = shlex.split(printed.removeprefix("run it"))[1:]
    assert "--replicate" not in argv  # the file states it, so that no one can forget it
    dry = [*argv[: argv.index("--output")], "--dry-run"]
    code, out, _ = command(*dry)
    assert code == 0 and "replicate 2" in out
    code, _, err = command(*argv, "--replicate", "1")
    assert code == 1 and "checks a trial as replicate 2" in err
    text = problem.read_text()
    problem.write_text(text.replace("value: 10", "value: 11"))
    for asked in (argv, dry):
        code, _, err = command(*asked)
        assert code == 1 and "changed since k4opt study check wrote the file" in err
    problem.write_text(text)
    written = yaml.safe_load(file.read_text())
    other = {**written["fixed"], "radius": written["fixed"]["radius"] + 1.0}
    file.write_text(yaml.safe_dump({**written, "fixed": other}))
    code, _, err = command(*argv)
    assert code == 1 and "the values in fixed:" in err
    file.write_text(yaml.safe_dump(written))
    # what is shown of it is what runs
    study = load_study(file)
    shown = preview(
        study,
        implementations={
            "test.cell_count": cell_count(),
            "test.candidate_check": candidate_check(),
        },
    )
    map_ = study_map(study)
    (stage,) = [n for n in map_.nodes if n.kind == "stage" and n.name == "simulation"]
    ran = shown.configuration.samples["gamma"].stages["simulation"]
    assert [level.replicate for level in map_.levels] == [shown.replicate] == [2]
    assert stage.seed == ran.seed == seed_of(2)
    assert len(fake.calls) == before
    assert command(*argv)[0] == 0


@pytest.mark.parametrize(
    ("change", "says"),
    [
        ({"check": {"replicate": 0, **IDS}}, "check.replicate"),
        ({"check": {"replicate": 1, **IDS, "measured": "?"}}, "check.measured: is not as"),
        ({"check": {"replicate": 1}}, "measured"),
        (
            {"check": {"replicate": 1, **IDS, "events": {"gamma": EVENTS + 1}}},
            f"events.gamma: must be at least {EVENTS + 1}, as in the study this checks",
        ),
        ({"check": {"replicate": 1, **IDS}, "optimization": {}}, "without optim"),
    ],
)
def test_a_check_no_study_check_wrote_is_refused(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch, change: Any, says: str
) -> None:
    simulation.install(monkeypatch)
    run(nested, tmp_path / "s", 1)
    file = tmp_path / "check.yaml"
    command("study", "check", str(tmp_path / "s"), "0", "--output", str(file))
    file.write_text(yaml.safe_dump(yaml.safe_load(file.read_text()) | change))
    with pytest.raises(StudyConfigError, match=re.escape(says)):
        load_study(file)


@pytest.mark.parametrize(("held", "ends"), [(5, 1), (6, 0)])
def test_a_check_reads_the_events_of_a_file_after_those_of_every_level(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch, held: int, ends: int
) -> None:
    fake = simulation.install(monkeypatch)
    document = yaml.safe_load(nested.read_text())
    document["samples"]["gamma"]["generation"] = {"file": "zh.hepmc"}
    nested.write_text(yaml.safe_dump(document, sort_keys=False))
    event = "E {} 1 1\nU GEV MM\nP 1 0 22 1 0 0 1 0 1\n"
    events = "".join(event.format(number) for number in range(held))
    (nested.parent / "zh.hepmc").write_text(events)
    run(nested, tmp_path / "s", 1)
    file = str(tmp_path / "check.yaml")
    code, out, err = command("study", "check", str(tmp_path / "s"), "0", "--output", file)
    assert code == ends and ("needs 6 events of" in err and "too few that" in err) is bool(ends)
    if ends:  # said now, not once the file it wrote is evaluated
        assert not Path(file).exists()
        return
    assert "never fewer" in out
    assert yaml.safe_load(Path(file).read_text())["check"]["events"] == {"gamma": 2}
    printed = next(line for line in out.splitlines() if line.startswith("run it"))
    assert command(*shlex.split(printed.removeprefix("run it"))[1:])[0] == 0
    skipped = [a for argv, _ in fake.calls for a in argv if a.startswith("--skipNEvents")]
    # the inner trials on events 0 and 1, the outer one on 2 and 3, the check on 4 and 5
    assert skipped == ["--skipNEvents=2", "--skipNEvents=4"]


def test_a_check_on_another_stack_is_warned_of(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    results = run(nested, tmp_path / "s", 1)
    known = EvaluationSession.identity
    for part, says in (("software", "another software stack"), ("k4opt", "k4opt's code")):

        def identity(session: EvaluationSession, part: str = part) -> dict[str, Any]:
            found: dict[str, Any] = known(session)
            key = "id" if part == "software" else "sha256"
            return {**found, part: {**found[part], key: "0" * 64}}

        monkeypatch.setattr(EvaluationSession, "identity", identity)
        said: list[str] = []
        write_check(results, 0, tmp_path / f"{part}.yaml", warn=said.append)
        assert len(said) == 1 and says in said[0]
    # and again where the check runs, if that is not what the study ran on
    monkeypatch.setattr(EvaluationSession, "identity", known)
    study, classes = load_study(tmp_path / "k4opt.yaml"), by_name(cell_count(), candidate_check())
    said = []
    preview(study, implementations=classes, warn=said.append)
    assert not any("the study" in warning for warning in said)
    assert study.check is not None
    # replicate 1 is that of the outer trials: the check would have their seeds
    again = replace(study, check=replace(study.check, replicate=1))
    with pytest.raises(OptimizationError, match=r"what is in check:, .* changed since"):
        evaluate(again, tmp_path / "again", implementations=classes)
    moved = replace(study, check=replace(study.check, software="0" * 64, k4opt="0" * 64))
    evaluate(moved, tmp_path / "e", implementations=classes, warn=said.append)
    assert "another software stack" in str(said) and "k4opt's code changed" in str(said)


# --- a run stopped anywhere goes on from where it was ------------------------------------------


class Stop(BaseException):
    """What stops the process at a chosen point, as a kill would: nothing is cleaned up."""


def stop_at_settle(level: int, nth: int = 1) -> Callable[[pytest.MonkeyPatch], None]:
    """Stop when a trial of ``level`` ended, before it is told: its record is written."""

    def install(monkeypatch: pytest.MonkeyPatch) -> None:
        settle, seen = tree.settle, []

        def stopping(study: Any, *args: Any) -> Any:
            if study.scope.level == level:
                seen.append(1)
                if len(seen) == nth:
                    raise Stop
            return settle(study, *args)

        monkeypatch.setattr(tree, "settle", stopping)

    return install


def stop_in(name: str) -> Callable[[pytest.MonkeyPatch], None]:
    """Stop when ``Tree`` is about to do ``name``."""

    def install(monkeypatch: pytest.MonkeyPatch) -> None:
        def stopping(*args: Any, **kwargs: Any) -> Any:
            raise Stop

        monkeypatch.setattr(tree.Tree, name, stopping)

    return install


def stop_before_the_new_events(monkeypatch: pytest.MonkeyPatch) -> None:
    made = tree.RunRequest

    def stopping(candidate: Any, output: Any, statistics: Any, run: Any, *args: Any) -> Any:
        if "selected" in run:
            raise Stop
        return made(candidate, output, statistics, run, *args)

    monkeypatch.setattr(tree, "RunRequest", stopping)


@pytest.mark.parametrize(
    "stop",
    [
        pytest.param(stop_in("_open"), id="asked, no inner study yet"),
        pytest.param(stop_at_settle(1, 2), id="inner study under way"),
        pytest.param(stop_in("_score"), id="inner study done, nothing selected"),
        pytest.param(stop_before_the_new_events, id="selected, not evaluated"),
        pytest.param(stop_at_settle(0), id="record written, top trial not told"),
    ],
)
def test_a_run_stopped_anywhere_goes_on_from_where_it_was(
    tmp_path: Path,
    nested: Path,
    monkeypatch: pytest.MonkeyPatch,
    stop: Callable[[pytest.MonkeyPatch], None],
    strategy: str,
) -> None:
    fake = simulation.install(monkeypatch)
    output = tmp_path / "s"
    with monkeypatch.context() as patched:
        stop(patched)
        with pytest.raises(Stop):
            run(nested, output, 1, strategy)
    (output / ".lock").unlink(missing_ok=True)  # a kill leaves it
    told: list[Any] = []
    # no new trial: it goes on with the one it has
    study = run(nested, output, 0, strategy, resume=True, progress=told.append)
    (trial,) = study.trials
    assert trial.status == "valid" and trial.selected is not None
    assert trial.recovered and [(t.number, t.recovered) for t in told] == [(0, True)]
    assert len([t for t in trial.inner.trials if t.status == "valid"]) == 3
    assert len(fake.calls) == 1  # the new events, once
    assert load_results(output).to_dict() == study.to_dict()
    # each inner trial proposed once, whatever the strategy: none twice, none lost
    proposed = [e.values["x"] for e in ledger(output / "inner" / "trial-000000").entries]
    assert len(proposed) == 3 and len(set(proposed)) == 3
    if strategy == "grid":
        assert proposed == GRID["x"]  # in the grid's order
    again = run(nested, output, 0, resume=True)  # nothing is left to do, and nothing changes
    assert again.to_dict() == study.to_dict() and len(fake.calls) == 1


def test_what_an_interrupted_evaluation_left_is_kept_where_it_is(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    output = tmp_path / "s"
    with monkeypatch.context() as patched:
        stop_before_the_new_events(patched)
        with pytest.raises(Stop):
            run(nested, output, 1)
    (output / ".lock").unlink(missing_ok=True)
    (output / "trial-000000").mkdir()  # as a kill during its evaluation leaves it
    (output / "trial-000000" / "half").write_text("written")
    study = run(nested, output, 0, resume=True)
    assert study.trials[0].status == "valid"
    # nothing is moved: the evaluation on new events ran beside it, each task in a new attempt
    assert (output / "trial-000000" / "half").read_text() == "written"
    assert not list((output / "inner").glob("interrupted-*"))
    summary = json.loads((output / "trial-000000" / "summary.json").read_text())
    simulated = summary["samples"]["gamma"]["stages"]["simulation"]
    assert (
        simulated["attempt"] == accepted(output / "trial-000000", "samples/gamma/simulation").name
    )


def test_a_selection_that_later_differs_stops_the_run(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    output = tmp_path / "s"
    with monkeypatch.context() as patched:
        stop_before_the_new_events(patched)
        with pytest.raises(Stop):
            run(nested, output, 1)
    (output / ".lock").unlink(missing_ok=True)
    held = output / LEDGER_NAME
    events = [json.loads(line) for line in held.read_text().splitlines()]
    for event in events:
        if event["event"] == "selected":
            event["selected"]["trial"] = 99
    held.write_text("".join(json.dumps(event) + "\n" for event in events))
    with pytest.raises(OptimizationError, match="but the best trial of its inner study"):
        run(nested, output, 0, resume=True)


def test_an_inner_trial_left_without_a_result_is_evaluated_again_within_its_studys_budget(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch, strategy: str
) -> None:
    simulation.install(monkeypatch)
    output = tmp_path / "s"
    with monkeypatch.context() as patched:
        stop_at_settle(1, 2)(patched)  # the second inner trial has its record, not yet kept
        with pytest.raises(Stop):
            run(nested, output, 1, strategy)
    (output / ".lock").unlink(missing_ok=True)
    (output / "inner" / "trial-000000" / "trial-000001" / "summary.json").unlink()
    study = run(nested, output, 0, strategy, resume=True)
    inner = study.trials[0].inner
    # its three trials, each with a result: the one a stopped session left is evaluated again
    # under its number, so the grid loses no point and no strategy a trial
    assert [(t.status, t.recovered) for t in inner.trials] == [
        ("valid", False),
        ("valid", True),
        ("valid", False),
    ]
    if strategy == "grid":
        assert [t.candidate["x"] for t in inner.trials] == GRID["x"] and inner.exhausted
    assert study.trials[0].status == "valid"
    assert load_results(output).to_dict() == study.to_dict()


@pytest.mark.parametrize(
    "corrupt",
    [
        pytest.param(lambda path: path.unlink(), id="record gone"),
        pytest.param(lambda path: path.write_text(path.read_text() + " "), id="record changed"),
    ],
)
def test_a_resume_refuses_a_tree_that_does_not_hold_up_before_anything_new_runs(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch, corrupt: Callable[[Path], object]
) -> None:
    fake = simulation.install(monkeypatch)
    output = tmp_path / "s"
    run(nested, output, 1)
    corrupt(output / "inner" / "trial-000000" / "trial-000001" / "summary.json")
    calls = len(fake.calls)
    with pytest.raises(OptimizationError, match="trial 1"):
        run(nested, output, 1, resume=True)
    assert len(ledger(output).entries) == 1 and len(fake.calls) == calls
    assert not (output / "inner" / "trial-000001").exists()


def test_a_running_trial_does_not_hide_an_inner_study_that_does_not_hold_up(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    output = tmp_path / "s"
    with monkeypatch.context() as patched:
        stop_at_settle(1, 2)(patched)
        with pytest.raises(Stop):
            run(nested, output, 1)
    (output / ".lock").unlink(missing_ok=True)
    assert load_results(output).trials[0].inner is not None  # as it stands, it reads back
    path = output / "inner" / "trial-000000" / "trial-000000" / "summary.json"
    path.write_text(path.read_text() + " ")
    with pytest.raises(OptimizationError, match="is not the record the ledger names"):
        load_results(output)


def test_an_inner_study_whose_making_was_cut_short_is_no_error_and_is_made_on_resume(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    output = tmp_path / "s"

    opening = tree.open_ledger

    def stopping(directory: Path, document: Any, *args: Any) -> Any:
        if document["scope"]["level"] > 0:  # the inner study's: its study.json written
            raise Stop
        return opening(directory, document, *args)

    with monkeypatch.context() as patched:
        patched.setattr(tree, "open_ledger", stopping)  # its study.json written, no ledger
        with pytest.raises(Stop):
            run(nested, output, 1)
    (output / ".lock").unlink(missing_ok=True)
    assert (output / "inner" / "trial-000000" / "study.json").is_file()
    read = load_results(output)
    assert read.trials[0].status == "running" and read.trials[0].inner is None
    study = run(nested, output, 0, resume=True)
    assert study.trials[0].status == "valid" and len(study.trials[0].inner.trials) == 3


def _restrategize(directory: Path, change: Callable[[dict[str, Any]], None]) -> None:
    """Change the strategy the study in ``directory`` records, in its ``study.json`` and the
    commitment its ledger holds alike: a change that holds together within the study."""
    from k4opt.optimization._study import strategy_digest

    path = directory / "study.json"
    document = json.loads(path.read_text())
    change(document["strategy"])
    path.write_text(json.dumps(document))
    lines = (directory / LEDGER_NAME).read_text().splitlines()
    head = json.loads(lines[0]) | {"strategy": strategy_digest(document["strategy"])}
    (directory / LEDGER_NAME).write_text("\n".join([json.dumps(head), *lines[1:]]) + "\n")


def test_an_inner_study_runs_the_strategy_its_parent_derives_or_is_refused(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch, strategy: str
) -> None:
    simulation.install(monkeypatch)
    output = tmp_path / "s"
    with monkeypatch.context() as patched:
        stop_at_settle(1, 2)(patched)  # the inner study under way
        with pytest.raises(Stop):
            run(nested, output, 1, strategy)
    (output / ".lock").unlink(missing_ok=True)
    inner = output / "inner" / "trial-000000"

    def change(recorded: dict[str, Any]) -> None:
        if strategy == "grid":  # still a grid of its parameters, but not its parent's
            recorded["values"]["x"] = [1.5, 1.0, 1.9]
        else:  # still a sampler of its parameters, but not seeded from its parent's
            recorded["sampler"]["seed"] = 7

    _restrategize(inner, change)
    message = "is not its level's"
    # on its own too: its strategy is not the one its level's gives it, for its path
    with pytest.raises(OptimizationError, match=message):
        load_results(inner)
    with pytest.raises(OptimizationError, match=message):
        run(nested, output, 0, strategy, resume=True)
    # a tree that ended reads back, and its JSON form, only with each inner study's own
    finished = tmp_path / "f"
    run(nested, finished, 1, strategy)
    data = json.loads(load_results(finished).to_json())
    change(data["trials"][0]["inner"]["study"]["strategy"])
    with pytest.raises(OptimizationError, match=message):
        StudyResults.from_dict(data)
    _restrategize(finished / "inner" / "trial-000000", change)
    with pytest.raises(OptimizationError, match=message):
        load_results(finished)


def test_an_inner_study_of_other_statistics_is_refused(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # each valid alone, of one problem and code: the inner study of a study of more events
    # stands for no trial of this one
    simulation.install(monkeypatch)
    data = json.loads(run(nested, tmp_path / "a", 1).to_json())
    theirs = json.loads(run(nested, tmp_path / "b", 1, events=3).to_json())["trials"][0]["inner"]
    theirs["study"]["scope"]["parent"]["study"] = data["study"]["id"]
    edited = copy.deepcopy(data)
    edited["trials"][0]["inner"] = theirs
    with pytest.raises(OptimizationError, match="its inner study evaluates its trials with the"):
        StudyResults.from_dict(edited)
    assert data["study"]["statistics"] == {"seed": STUDY_SEED, "events": {"gamma": EVENTS}}
    assert theirs["study"]["statistics"]["events"] == {"gamma": 3}


def test_an_inner_study_of_another_problem_or_other_programs_is_refused(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    data = json.loads(run(nested, tmp_path / "a", 1).to_json())
    document = yaml.safe_load(nested.read_text())
    document["samples"]["gamma"]["simulation"]["physics.list"] = "QGSP_BERT"
    other = tmp_path / "other.yaml"
    other.write_text(yaml.safe_dump(document))
    theirs = json.loads(run(other, tmp_path / "b", 1).to_json())["trials"][0]["inner"]
    theirs["study"]["scope"]["parent"]["study"] = data["study"]["id"]  # linked, each valid alone
    edited = copy.deepcopy(data)
    edited["trials"][0]["inner"] = theirs
    with pytest.raises(OptimizationError, match="its inner study is not of the study's problem"):
        StudyResults.from_dict(edited)
    edited = copy.deepcopy(data)
    edited["trials"][0]["inner"]["study"]["programs"] = {"ddsim": None}
    with pytest.raises(OptimizationError, match="its inner study ran other programs"):
        StudyResults.from_dict(edited)


def test_a_run_keeps_only_its_open_studies(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    held: list[int] = []
    close = tree.Tree.close

    def closing(self: Any) -> None:
        held.append(len(self._nodes))
        close(self)

    monkeypatch.setattr(tree.Tree, "close", closing)
    run(nested, tmp_path / "s", 3)
    assert held == [1]  # the top study: those of its three trials were let go as they ended


@pytest.mark.parametrize("lost", ["study.json", LEDGER_NAME])
def test_a_selection_needs_its_inner_study_though_its_trial_still_runs(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch, lost: str
) -> None:
    simulation.install(monkeypatch)
    output = tmp_path / "s"
    with monkeypatch.context() as patched:
        stop_before_the_new_events(patched)
        with pytest.raises(Stop):
            run(nested, output, 1)
    (output / ".lock").unlink(missing_ok=True)
    assert load_results(output).trials[0].selected is not None  # as it stands, it reads back
    (output / "inner" / "trial-000000" / lost).unlink()
    with pytest.raises(OptimizationError):
        load_results(output)
    with pytest.raises(OptimizationError):
        run(nested, output, 0, resume=True)


def test_a_lost_ledger_is_no_study_never_set_up_once_trials_ran(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    output = tmp_path / "s"
    with monkeypatch.context() as patched:
        stop_at_settle(1, 2)(patched)
        with pytest.raises(Stop):
            run(nested, output, 1)
    (output / ".lock").unlink(missing_ok=True)
    (output / "inner" / "trial-000000" / LEDGER_NAME).unlink()  # its trials' records stay
    with pytest.raises(OptimizationError, match=r"trials\.jsonl does not exist"):
        load_results(output)
    with pytest.raises(OptimizationError, match=r"trials\.jsonl does not exist"):
        run(nested, output, 0, resume=True)  # refused as the tree is read, before anything runs


def test_the_json_form_of_a_running_trial_that_selected_needs_its_inner_study(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    output = tmp_path / "s"
    with monkeypatch.context() as patched:
        stop_before_the_new_events(patched)
        with pytest.raises(Stop):
            run(nested, output, 1)
    data = json.loads(load_results(output).to_json())
    assert data["trials"][0]["status"] == "running" and data["trials"][0]["selected"] is not None
    assert StudyResults.from_dict(data).to_dict() == data  # as it stands, it reads back
    data["trials"][0]["inner"] = None
    with pytest.raises(OptimizationError, match="stands for a study of the level below"):
        StudyResults.from_dict(data)


def test_a_running_trial_does_not_hide_an_inner_study_that_lost_its_study_json(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    output = tmp_path / "s"
    with monkeypatch.context() as patched:
        stop_at_settle(1, 2)(patched)
        with pytest.raises(Stop):
            run(nested, output, 1)
    (output / ".lock").unlink(missing_ok=True)
    (output / "inner" / "trial-000000" / "study.json").unlink()  # its ledger and records stay
    with pytest.raises(OptimizationError, match=r"holds a study's files, but no study\.json"):
        load_results(output)
    with pytest.raises(OptimizationError, match=r"holds a study's files, but no study\.json"):
        run(nested, output, 0, resume=True)  # not a new study over what is there


def test_an_empty_inner_directory_is_a_study_not_made_yet(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    output = tmp_path / "s"
    with monkeypatch.context() as patched:
        patched.setattr(tree, "write_study", lambda *args: (_ for _ in ()).throw(Stop()))
        with pytest.raises(Stop):
            run(nested, output, 1)
    (output / ".lock").unlink(missing_ok=True)
    assert (output / "inner" / "trial-000000").is_dir()
    assert load_results(output).trials[0].inner is None
    assert run(nested, output, 0, resume=True).trials[0].status == "valid"


@pytest.fixture
def shared(nested: Path) -> Path:
    """:func:`nested`, whose inner studies tune ``x`` of ``test.candidate_check`` (required, so
    that it runs) by the cells of the simulation, which ``x`` does not reach: all the trials of an
    inner study share it."""
    document = yaml.safe_load(nested.read_text())
    document["evaluators"][1]["required"] = True
    cells = dict(zip(("evaluator", "metric", "direction"), CELLS, strict=True))
    document["optimization"]["inner"]["objective"] = cells
    nested.write_text(yaml.safe_dump(document))
    return nested


def asked(told: Told, output: Path, number: int) -> list[tuple[int, int]]:
    """When each trial of the study top trial ``number`` stands for was proposed and told, in
    number order, as positions in the order of everything proposed and told."""
    study = json.loads((output / "study.json").read_text())["id"]
    return told.order(f"{study}:{number}")


def test_a_slot_goes_to_another_study_before_one_whose_trials_wait_for_what_they_share(
    tmp_path: Path, shared: Path, monkeypatch: pytest.MonkeyPatch, strategy: str, told: Told
) -> None:
    stack.install(monkeypatch, **{"*": {"sleep": 1}})
    output = tmp_path / "s"
    study = run(shared, output, 2, strategy, workers=2)
    assert [t.status for t in study.trials] == ["valid", "valid"]
    first, second = (asked(told, output, n) for n in (0, 1))
    # while the first study's first trial made what its trials share, the other study began
    assert second[0][0] < first[1][0]
    # one simulation for each inner study, which its other trials reused, and one on new events
    made = [
        summary(directory, number)["samples"]["gamma"]["stages"]["simulation"]
        for directory in (
            output / "inner" / trial_directory(0),
            output / "inner" / trial_directory(1),
        )
        for number in range(3)
    ]
    assert sum("reused" not in stage for stage in made) == 2


def test_a_slot_no_other_study_would_use_goes_to_a_study_held_back(
    tmp_path: Path, shared: Path, monkeypatch: pytest.MonkeyPatch, told: Told
) -> None:
    stack.install(monkeypatch, **{"*": {"sleep": 1}})
    output = tmp_path / "s"
    run(shared, output, 1, workers=2)  # one study below: nothing else to run
    (_, ended), (start, _), _ = asked(told, output, 0)
    assert start < ended


def test_an_inner_study_that_shares_no_stage_asks_for_its_trials_at_once(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch, told: Told
) -> None:
    document = yaml.safe_load(nested.read_text())
    document["parameters"]["x"] = {  # the energy of the gun: each trial simulates its own
        "type": "continuous",
        "range": [5.0, 10.0],
        "unit": "GeV",
        "targets": {"generation": "energy"},
    }
    del document["samples"]["gamma"]["generation"]["energy"]
    document["evaluators"] = document["evaluators"][:1]  # x reaches no evaluator now
    cells = dict(zip(("evaluator", "metric", "direction"), CELLS, strict=True))
    document["optimization"]["inner"]["objective"] = cells
    nested.write_text(yaml.safe_dump(document))
    stack.install(monkeypatch, **{"*": {"sleep": 1}})
    output = tmp_path / "s"
    grid = {"strategy": "grid", "grid": {RADIUS: [300.0], "x": [5.0, 7.5, 10.0]}}
    optimize_problem(nested, [cell_count()], output, trials=1, workers=2, **grid)
    (_, ended), (start, _), _ = asked(told, output, 0)
    assert start < ended  # nothing to wait for: the second ran beside the first


# --- what a resume reuses, at every level --------------------------------------------------------


@pytest.fixture
def repeated(nested: Path) -> Path:
    """:func:`nested`, whose inner studies are judged by the cells of the simulation (which ``x``
    does not reach), with a second parameter at the top, ``y``, which reaches no stage: with the
    radius fixed, every top trial simulates one geometry."""
    document = yaml.safe_load(nested.read_text())
    del document["optimization"]["inner"]["objective"]  # the problem's one objective
    document["evaluators"].append({"name": "test.trade_off", "as": "outer"})
    document["parameters"]["y"] = {
        "type": "continuous",
        "range": [1.0, 2.0],
        "targets": {"evaluators": {"outer": "x"}},
    }
    document["optimization"]["parameters"] = [RADIUS, "y"]
    nested.write_text(yaml.safe_dump(document))
    return nested


FIXED = {RADIUS: 450.0}


def optimize_repeated(problem: Path, output: Path, trials: int, **kwargs: Any) -> StudyResults:
    implementations = [cell_count(), candidate_check(), trade_off()]
    kwargs.setdefault("seed", None if kwargs.get("resume") else 1)
    return optimize_problem(
        problem,
        implementations,
        output,
        **budget(trials, kwargs.get("resume", False)),
        fixed=FIXED,
        **kwargs,
    )


def simulation_of(run_dir: Path) -> dict[str, Any]:
    data = json.loads((run_dir / "summary.json").read_text())
    stage: dict[str, Any] = data["samples"]["gamma"]["stages"]["simulation"]
    return stage


def test_a_resume_reuses_what_the_inner_studies_of_ended_top_trials_made(
    tmp_path: Path, repeated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    output = tmp_path / "s"
    optimize_repeated(repeated, output, 1)
    assert seeds(fake) == [SEED, seed_of(1)]  # tuning, then the new events
    study = optimize_repeated(repeated, output, 1, resume=True)  # a second top trial
    assert [t.status for t in study.trials] == ["valid", "valid"]
    assert seeds(fake) == [SEED, seed_of(1)]  # nothing simulated again
    first = output / "inner" / trial_directory(0) / trial_directory(0)
    made = json.loads((first / "summary.json").read_text())["id"]
    second = output / "inner" / trial_directory(1)
    assert all(
        simulation_of(second / trial_directory(n))["reused"]["record"] == made for n in range(3)
    )
    assert load_results(output).to_dict() == study.to_dict()


def test_a_resume_of_three_levels_reuses_what_every_level_made(
    tmp_path: Path, repeated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    three = yaml.safe_load(three_levels(repeated).read_text())
    del three["optimization"]["inner"]["inner"]["objective"]  # each level by the cells
    repeated.write_text(yaml.safe_dump(three))
    fake = simulation.install(monkeypatch)
    output = tmp_path / "s"
    optimize_repeated(repeated, output, 1)
    made = sorted(seeds(fake))
    assert made == sorted([SEED, seed_of(1), seed_of(2)])
    study = optimize_repeated(repeated, output, 1, resume=True)
    assert [t.status for t in study.trials] == ["valid", "valid"]
    assert sorted(seeds(fake)) == made  # every level of the second top trial reused
    assert load_results(output).to_dict() == study.to_dict()


@pytest.mark.parametrize("change", ["rewritten", "removed"])
def test_a_resume_simulates_again_what_an_inner_trial_made_that_changed_since(
    tmp_path: Path, repeated: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    fake = simulation.install(monkeypatch)
    output = tmp_path / "s"
    optimize_repeated(repeated, output, 1)
    first = output / "inner" / trial_directory(0) / trial_directory(0)
    events = first / simulation_of(first)["outputs"]["events"]["path"]
    if change == "rewritten":
        events.write_text(events.read_text() + " ")
    else:
        events.unlink()
    study = optimize_repeated(repeated, output, 1, resume=True)
    assert [t.status for t in study.trials] == ["valid", "valid"]
    assert seeds(fake) == [SEED, seed_of(1), SEED]  # the tuning's, once more
    again = output / "inner" / trial_directory(1) / trial_directory(0)
    assert "reused" not in simulation_of(again)
    # the new events of the first top trial still serve, named from the second, in the study
    assert simulation_of(output / trial_directory(1))["reused"]["run_dir"] == "../trial-000000"


def test_a_session_given_a_nested_study_reuses_the_outputs_of_its_every_level(
    tmp_path: Path, repeated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.execution import EvaluationSession

    simulation.install(monkeypatch)
    output = tmp_path / "s"
    optimize_repeated(repeated, output, 1)
    study = load_study(repeated.with_name(f"{repeated.stem}.study.yaml"))
    classes = [cell_count(), candidate_check(), trade_off()]
    given = bindings_of(yaml.safe_load(repeated.read_text()), classes)
    with EvaluationSession.open(
        repeated.with_name(f"{repeated.stem}.problem.yaml"),
        given,
        judgings=study.judgings,
        domains=study.all_domains,
        fixed=study.fixed,
    ) as s:
        # the inner study's simulation (its other trials reused it) and the new events
        assert s.reuse([output]) == 2


def test_a_middle_level_shares_what_only_its_own_plan_reads(
    nested: Path,
) -> None:
    """Three levels: the middle one judged by a sample the deepest does not read, whose
    simulation no parameter of the levels below the top reaches."""
    from k4opt.optimization._scope import StudyScope

    document = yaml.safe_load(nested.read_text())
    pion = copy.deepcopy(document["samples"]["gamma"])
    pion["generation"]["particle"] = "pi-"
    pion["generation"]["momentum"] = pion["generation"].pop("energy")
    document["samples"]["pion"] = pion
    del document["samples"]["gamma"]["generation"]["energy"]
    document["parameters"]["z"] = {
        "type": "continuous",
        "range": [5.0, 10.0],
        "unit": "GeV",
        "targets": {"generation": {"option": "energy", "samples": ["gamma"]}},
    }
    document["evaluators"][0]["samples"] = ["gamma", "pion"]
    cells = dict(zip(("evaluator", "metric", "direction"), CELLS, strict=True))
    document["objectives"] = [cells | {"sample": "gamma"}]
    document["optimization"]["inner"]["trials"] = 2
    document["optimization"]["inner"]["objective"] = cells | {"sample": "pion"}
    document["optimization"]["inner"]["inner"] = {
        "parameters": ["z"],
        "trials": 2,
        "objective": cells | {"sample": "gamma"},
    }
    nested.write_text(yaml.safe_dump(document))
    spec = load_study(write_study(nested))
    # the deepest level simulates gamma, which z reaches: its trials share nothing
    assert not tree._shares(StudyScope.of(spec, {RADIUS: 450.0, "x": 1.5}, level=2, path=(0, 0)))
    # the middle level's own candidates simulate pion, which neither x nor z reaches
    assert tree._shares(StudyScope.of(spec, {RADIUS: 450.0}, level=1, path=(0,)))


def test_a_resumed_inner_study_that_shares_a_stage_is_held_back_again(
    tmp_path: Path, shared: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    output = tmp_path / "s"
    with monkeypatch.context() as patched:
        stop_at_settle(1, 1)(patched)  # its first trial's record written
        with pytest.raises(Stop):
            run(shared, output, 1)
    (output / ".lock").unlink(missing_ok=True)
    made, held = tree.Tree._commit, []

    def watched(self: tree.Tree, validated: Any, *args: Any, **kwargs: Any) -> Any:
        node = made(self, validated, *args, **kwargs)
        study = node.study
        held.append((study.scope.level, len(study.ledger.ledger.entries), node.held))
        return node

    monkeypatch.setattr(tree.Tree, "_commit", watched)
    study = run(shared, output, 0, resume=True)
    assert study.trials[0].status == "valid"
    by_level = {level: (trials, flag) for level, trials, flag in held}
    assert by_level[0] == (1, False)  # the top study is never held back
    trials, inner = by_level[1]
    assert trials >= 1 and inner  # though it has trials, it waits again
