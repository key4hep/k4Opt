"""A study whose parameters reach no stage simulates once: every trial reuses the first trial's
simulation, after a resume too, and so does another study given it to reuse."""

from __future__ import annotations

import io
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.errors import K4OptError
from k4opt.optimization import OptimizationError, load_results
from k4opt.optimization._show import render_trial
from tests.support import simulation, stack
from tests.support.evaluators import candidate_check, cell_count
from tests.support.studies import budget, optimize_problem
from tests.support.tracing import needs_tracing
from tests.unit.optimization.conftest import GUN, summary


@pytest.fixture
def analysis_problem(write_problem: Callable[..., Path]) -> Path:
    """A problem whose one parameter sets a setting of an evaluator alone: its sample's
    simulation is the same for every candidate."""
    path = write_problem(
        evaluators=[
            {
                "name": "test.cell_count",
                "version": "1",
                "stage": "simulation",
                "collections": {"hits": "ECalBarrelCollection"},
            },
            {"name": "test.candidate_check", "version": "1"},
        ],
        parameter={"type": "continuous", "range": [1.0, 2.0], "targets": {}},
        objectives=[
            ("test.cell_count", "simulation", "ecal_barrel.mean_hit_cells", "minimize"),
            ("test.candidate_check", "analysis", "seen", "minimize"),
        ],
    )
    document = yaml.safe_load(path.read_text())
    document["samples"] = {
        "gamma": {
            "generation": GUN | {"particle": "gamma"},
            "simulation": {"executor": "ddsim"},
        }
    }
    path.write_text(yaml.safe_dump(document))
    return path


def _optimize(problem: Path, output: Path, trials: int, **kwargs: Any) -> Any:
    return optimize_problem(
        problem,
        [cell_count(), candidate_check()],
        output,
        **budget(trials, kwargs.get("resume", False)),
        **kwargs,
    )


def _reused(study: Path, number: int) -> dict[str, Any] | None:
    stage = summary(study, number)["samples"]["gamma"]["stages"]["simulation"]
    found: dict[str, Any] | None = stage.get("reused")
    return found


def test_the_trials_of_a_study_reuse_its_one_simulation_also_after_a_resume(
    tmp_path: Path, analysis_problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    output = tmp_path / "s"
    first = _optimize(analysis_problem, output, 3, seed=1)
    assert [t.status for t in first.trials] == ["valid"] * 3
    assert len(fake.calls) == 1
    made = summary(output, 0)["id"]
    assert _reused(output, 0) is None
    assert [_reused(output, n)["record"] for n in (1, 2)] == [made, made]  # type: ignore[index]
    # a resumed session reuses what the study's trials made
    resumed = _optimize(analysis_problem, output, 2, resume=True)
    assert len(fake.calls) == 1
    assert [t.status for t in resumed.trials] == ["valid"] * 5
    assert _reused(output, 4)["record"] == made  # type: ignore[index]
    assert [t.status for t in load_results(output).trials] == ["valid"] * 5


def test_a_resume_reuses_its_own_trials_not_a_study_linked_into_its_directory(
    tmp_path: Path, analysis_problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    _optimize(analysis_problem, tmp_path / "a", 1, seed=1)
    _optimize(analysis_problem, tmp_path / "b", 1, seed=1)
    assert len(fake.calls) == 2  # another study: nothing of a was given to b
    made = summary(tmp_path / "b", 0)["samples"]["gamma"]["stages"]["simulation"]
    (tmp_path / "b" / "trial-000000" / made["outputs"]["events"]["path"]).unlink()
    (tmp_path / "b" / "elsewhere").symlink_to(tmp_path / "a")  # a's trials, in b's directory
    _optimize(analysis_problem, tmp_path / "b", 1, resume=True)
    assert len(fake.calls) == 3  # simulated again: a's simulation is no trial of b
    assert _reused(tmp_path / "b", 1) is None


def test_a_study_moved_after_a_resume_resumes_again(
    tmp_path: Path, analysis_problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    _optimize(analysis_problem, tmp_path / "s", 1, seed=1)
    _optimize(analysis_problem, tmp_path / "s", 1, resume=True)  # trial 1 reuses trial 0's
    (tmp_path / "s").rename(tmp_path / "moved")
    moved = _optimize(analysis_problem, tmp_path / "moved", 1, resume=True)
    assert [t.status for t in moved.trials] == ["valid"] * 3
    assert len(fake.calls) == 1  # what the study made still serves where it is now
    assert _reused(tmp_path / "moved", 1)["run_dir"] == "../trial-000000"  # type: ignore[index]
    assert _reused(tmp_path / "moved", 2)["run_dir"] == "../trial-000000"  # type: ignore[index]


def test_a_stage_that_reused_an_output_ran_nothing_and_has_no_time(
    tmp_path: Path, analysis_problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    _optimize(analysis_problem, tmp_path / "s", 3, seed=1)
    results = load_results(tmp_path / "s")
    # its record says 0 s, which a median of the stage's times must not count
    assert summary(tmp_path / "s", 1)["samples"]["gamma"]["stages"]["simulation"]["reused"]
    assert ["gamma/simulation" in t.stage_seconds for t in results.trials] == [True, False, False]


@needs_tracing
def test_a_study_reuses_what_another_one_it_is_given_made(
    tmp_path: Path, analysis_problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    _optimize(analysis_problem, tmp_path / "first", 1, seed=1)
    _optimize(analysis_problem, tmp_path / "second", 2, seed=2, reuse=[tmp_path / "first"])
    assert len(fake.calls) == 1
    record = json.loads((tmp_path / "first" / "trial-000000" / "summary.json").read_text())
    assert _reused(tmp_path / "second", 0)["record"] == record["id"]  # type: ignore[index]


@needs_tracing
def test_a_study_says_why_nothing_of_another_can_be_reused(
    tmp_path: Path, analysis_problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """All was simulated again, and nothing said so."""
    fake = simulation.install(monkeypatch)
    said: list[str] = []
    monkeypatch.setenv("TMUX", "/tmp/tmux-1/default,100,0")
    _optimize(analysis_problem, tmp_path / "first", 1, seed=1)
    monkeypatch.setenv("TMUX", "/tmp/tmux-1/default,200,0")  # another terminal: no matter
    given = {"reuse": [tmp_path / "first"], "warn": said.append}
    _optimize(analysis_problem, tmp_path / "second", 1, seed=2, **given)
    assert len(fake.calls) == 1 and not [each for each in said if "reuse" in each]
    monkeypatch.setenv("MY_SCALE", "2")
    _optimize(analysis_problem, tmp_path / "third", 1, seed=2, **given)
    assert len(fake.calls) == 2
    (why,) = [each for each in said if "reuse" in each]
    assert why.startswith(f"nothing of {tmp_path / 'first'} can be reused, so every stage runs")
    assert why.endswith("it ran on other software: the environment differs in MY_SCALE")
    (tmp_path / "empty").mkdir()
    _optimize(
        analysis_problem, tmp_path / "fourth", 1, reuse=[tmp_path / "empty"], warn=said.append
    )
    assert [each for each in said if each.startswith(f"nothing to reuse in {tmp_path / 'empty'}: ")]


@pytest.mark.parametrize("observe", ["libraries", "none"])
def test_a_study_says_that_nothing_of_one_whose_files_were_not_observed_can_be_reused(
    tmp_path: Path, analysis_problem: Path, monkeypatch: pytest.MonkeyPatch, observe: str
) -> None:
    fake = simulation.install(monkeypatch)
    said: list[str] = []
    _optimize(analysis_problem, tmp_path / "first", 1, seed=1, observe=observe)
    given = {"reuse": [tmp_path / "first"], "warn": said.append, "observe": observe}
    _optimize(analysis_problem, tmp_path / "second", 1, seed=2, **given)
    assert len(fake.calls) == 2  # simulated again
    (why,) = [each for each in said if "reuse" in each]
    assert why.startswith(f"nothing of {tmp_path / 'first'} can be reused, so every stage runs")
    assert why.endswith("not observed at the files level, so what it read is not known")


@pytest.fixture
def private(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A file the fake ddsim of a study reads, which the problem does not name."""
    path = tmp_path / "private" / "calibration.json"
    path.parent.mkdir()
    path.write_text("{}\n")
    stack.install(monkeypatch, **{"*": {"read": [str(path)]}})
    return path


@needs_tracing
def test_a_trial_says_what_its_stages_used_and_a_published_study_does_not(
    tmp_path: Path, analysis_problem: Path, private: Path
) -> None:
    output = tmp_path / "s"
    _optimize(analysis_problem, output, 1, seed=1)
    study = load_results(output)
    out = io.StringIO()
    render_trial(study, study.trials[0], out)
    (line,) = [text for text in out.getvalue().splitlines() if "gamma/simulation: " in text]
    assert "undeclared inputs" in line and str(private) in line
    public = json.dumps(study.to_dict())
    assert str(private) not in public and "undeclared" not in public


@needs_tracing
def test_a_study_refuses_an_output_of_another_whose_input_changed(
    tmp_path: Path, analysis_problem: Path, private: Path
) -> None:
    _optimize(analysis_problem, tmp_path / "first", 1, seed=1)
    private.write_text('{"scale": 2}\n')
    _optimize(analysis_problem, tmp_path / "second", 1, seed=2, reuse=[tmp_path / "first"])
    assert _reused(tmp_path / "second", 0) is None
    stage = summary(tmp_path / "second", 0)["samples"]["gamma"]["stages"]["simulation"]
    assert f"{private} changed" in stage["not_reused"]


@needs_tracing
def test_a_study_refuses_an_output_made_with_what_a_link_led_to_before(
    tmp_path: Path, analysis_problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the simulation resolves the link itself, and opens the file only by the file's own name
    link = tmp_path / "data" / "current"
    link.parent.mkdir()
    for name in ("v1", "v2"):
        (link.parent / name).write_text(name)
    link.symlink_to("v1")
    stack.install(monkeypatch, **{"*": {"resolve": [str(link)]}})
    _optimize(analysis_problem, tmp_path / "first", 1, seed=1)
    _optimize(analysis_problem, tmp_path / "same", 1, seed=2, reuse=[tmp_path / "first"])
    assert _reused(tmp_path / "same", 0) is not None
    link.unlink()
    link.symlink_to("v2")
    _optimize(analysis_problem, tmp_path / "second", 1, seed=2, reuse=[tmp_path / "first"])
    assert _reused(tmp_path / "second", 0) is None
    stage = summary(tmp_path / "second", 0)["samples"]["gamma"]["stages"]["simulation"]
    assert f"{link} leads elsewhere" in stage["not_reused"]
    with pytest.raises(K4OptError, match=f"{link}: was a link to v1, is not now"):
        _optimize(analysis_problem, tmp_path / "first", 1, seed=1, resume=True)


@needs_tracing
def test_a_study_watches_what_its_stages_read_while_it_runs(
    tmp_path: Path, analysis_problem: Path, private: Path
) -> None:
    # the first trial made the simulation; before the next, the file it read changes
    def changed(trial: Any) -> None:
        private.write_text('{"scale": 2}\n')

    with pytest.raises(OptimizationError, match=str(private)):
        _optimize(analysis_problem, tmp_path / "s", 3, seed=1, progress=changed)


@needs_tracing
def test_a_study_whose_input_changed_is_not_resumed(
    tmp_path: Path, analysis_problem: Path, private: Path
) -> None:
    output = tmp_path / "s"
    _optimize(analysis_problem, output, 1, seed=1)
    resumed = _optimize(analysis_problem, output, 1, resume=True)  # the same inputs: it goes on
    assert len(resumed.trials) == 2
    private.write_text('{"scale": 2}\n')
    with pytest.raises(K4OptError, match=f"{private}, read by the study's trials, changed"):
        _optimize(analysis_problem, output, 1, resume=True)
    assert len(load_results(output).trials) == 2  # nothing added


@needs_tracing
@pytest.mark.parametrize(
    ("statistics", "reused"),
    [
        ({}, True),  # the same statistics, another strategy seed: the same physics
        ({"events": 3}, False),  # other events: another simulation
        ({"evaluation_seed": 43}, False),  # another evaluation seed: other events
    ],
    ids=["same", "events", "seed"],
)
def test_a_study_reuses_another_s_stages_only_with_the_same_statistics(
    tmp_path: Path,
    analysis_problem: Path,
    monkeypatch: pytest.MonkeyPatch,
    statistics: dict[str, Any],
    reused: bool,
) -> None:
    # what a stage is made with is in its signature: another study's output stands for it
    # exactly when it ran with the same events and seed, whatever the strategy proposed
    fake = simulation.install(monkeypatch)
    _optimize(analysis_problem, tmp_path / "first", 1, seed=1)
    _optimize(
        analysis_problem, tmp_path / "second", 1, seed=2, reuse=[tmp_path / "first"], **statistics
    )
    assert len(fake.calls) == (1 if reused else 2)
    assert (_reused(tmp_path / "second", 0) is not None) == reused
    first, second = (
        summary(tmp_path / name, 0)["samples"]["gamma"]["stages"]["simulation"]["definition"]
        for name in ("first", "second")
    )
    assert (first == second) == reused
