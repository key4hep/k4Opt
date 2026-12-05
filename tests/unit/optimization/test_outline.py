"""What a study says it will do before it runs, and ``k4opt explain``, which says only that: the
levels as loops, what picks and what judges, and at most what runs."""

from __future__ import annotations

import io
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.cli import main
from k4opt.optimization import StudySpec, load_study
from k4opt.optimization._outline import outline, render_outline
from k4opt.problem import read_problem
from k4opt.problem.candidate import replicate_seed
from tests.support.evaluators import EXAMPLES, TRADE_OFF
from tests.support.geometry import MINI_GEO
from tests.support.studies import study_beside, write_study
from tests.unit.optimization.conftest import problem_document

WORKSPACE = EXAMPLES / "workspace"
PROBLEM = WORKSPACE / "problems" / "cld-pi0.yaml"
NESTED = EXAMPLE = WORKSPACE / "studies" / "cld-pi0-nested.yaml"
ORDINARY = WORKSPACE / "studies" / "cld-ecal-pi0-reco.yaml"
GIVEN = f"test.trade_off={TRADE_OFF}"

type Change = Callable[[dict[str, Any]], None]


@pytest.fixture
def example(tmp_path: Path) -> Callable[..., StudySpec]:
    """The nested example study, its problem (``change``) and its optimization (``levels``)
    changed as a test says; with ``fixed``, the study holds those values."""

    def made(
        change: Change | None = None,
        levels: Change | None = None,
        fixed: dict[str, Any] | None = None,
    ) -> StudySpec:
        problem = read_problem(PROBLEM).to_dict()
        optimization = yaml.safe_load(NESTED.read_text())["optimization"]
        if change is not None:
            change(problem)
        if levels is not None:
            levels(optimization)
        extra = {} if fixed is None else {"fixed": fixed}
        return study_beside(tmp_path / "study", problem, optimization, **extra)

    return made


def test_the_levels_read_as_loops_with_what_picks_and_what_judges(example: Any) -> None:
    lines, warnings = outline(example(), 8)
    assert lines == [
        "For each ECAL cell size (8 trials of optuna, seed 42):",
        "  tune Pandora ECAL hit threshold: grid of 5 points maximizing π⁰ photons resolved",
        f"  evaluate the best again on new events (seed 42 → {replicate_seed(42, 1)})",
        "compare them by π⁰ photons resolved (maximize) and Readout channels (minimize)",
        "at most, if every stage succeeds: simulation 16 · reconstruction 48 · pi0 48 · readout 8",
    ]
    assert warnings == []


def test_a_reconstruction_of_a_nested_problem_without_a_seed_is_warned_of(example: Any) -> None:
    def unseeded(document: dict[str, Any]) -> None:
        del document["samples"]["pi0_50gev"]["reconstruction"]["seed"]

    _, warnings = outline(example(change=unseeded), 8)
    assert warnings == [
        "the reconstruction of 50 GeV π⁰ has no seed: on the new events it draws the random "
        "numbers of the old, event by event (smearing, overlay); give it one "
        "(samples.pi0_50gev.reconstruction.seed)"
    ]
    assert outline(load_study(ORDINARY), 8)[1] == []  # no new events: nothing to warn of

    def seeded(document: dict[str, Any]) -> None:
        document["samples"]["pi0_50gev"]["reconstruction"]["seed"] = 7

    lines, warnings = outline(example(change=seeded), 8)
    assert warnings == []
    derived = f"seeds 42 → {replicate_seed(42, 1)}, 7 → {replicate_seed(7, 1)}"
    assert lines[2] == f"  evaluate the best again on new events ({derived})"


def test_each_level_below_is_a_loop_inside_the_one_above_with_events_of_its_own(
    example: Any,
) -> None:
    def hcal(document: dict[str, Any]) -> None:
        document["parameters"]["hcal_mip_threshold"] = {
            "title": "HCAL hit threshold",
            "type": "continuous",
            "targets": {"reconstruction": "Pandora.Parameters[HCalMipThreshold]"},
        }

    def three_levels(document: dict[str, Any]) -> None:
        level = document["inner"]
        level["trials"] = 2  # a grid limited to its first points
        level["inner"] = {  # a strategy of its own, not the grid above it
            "parameters": {"hcal_mip_threshold": {"range": [0.1, 1.0]}},
            "trials": 3,
            "objective": "pi0.resolved",
            "strategy": {"name": "optuna"},
        }

    lines, _ = outline(example(change=hcal, levels=three_levels), 4)
    assert lines[:6] == [
        "For each ECAL cell size (4 trials of optuna, seed 42):",
        "  for each Pandora ECAL hit threshold (2 of a grid of 5 points maximizing π⁰ photons "
        "resolved):",
        "    tune HCAL hit threshold: 3 trials of optuna, seed drawn at start maximizing π⁰ "
        "photons resolved",
        f"    evaluate the best again on new events (seed 42 → {replicate_seed(42, 1)})",
        f"  evaluate the best again on new events (seed 42 → {replicate_seed(42, 2)})",
        "compare them by π⁰ photons resolved (maximize) and Readout channels (minimize)",
    ]


def test_an_inner_objective_is_called_by_its_own_title(example: Any) -> None:
    top = yaml.safe_load(NESTED.read_text())["optimization"]["objectives"][0]

    def titled(document: dict[str, Any]) -> None:
        keys = ("evaluator", "stage", "metric", "direction")
        objective = {key: top[key] for key in keys} | {"title": "Tuned π⁰ photons"}
        document["inner"]["objective"] = objective

    lines, _ = outline(example(levels=titled), 8)
    assert lines[1].endswith("grid of 5 points maximizing Tuned π⁰ photons")
    assert lines[3].startswith("compare them by π⁰ photons resolved (maximize)")


def test_an_ordinary_study_is_one_line_and_the_cost_of_its_trials() -> None:
    lines, _ = outline(load_study(ORDINARY), 1)
    assert lines == [
        "Search ECAL cell size (1 trial of optuna, seed 42) by π⁰ photons resolved (maximize) and "
        "Readout channels (minimize)",
        "at most, if every stage succeeds: simulation 1 · reconstruction 1 · pfo.pi0 1 · readout 1",
    ]


def test_a_fixed_parameter_is_said_and_not_counted(example: Any) -> None:
    def tuned(document: dict[str, Any]) -> None:
        document["parameters"] = document.pop("inner")["parameters"]  # the threshold alone

    lines, _ = outline(example(levels=tuned, fixed={"ecal_cell_size": 5.1}), 6)
    assert lines == [
        "Search Pandora ECAL hit threshold, with ECAL cell size = 5.1 (6 trials of optuna, seed "
        "42) by π⁰ photons resolved (maximize) and Readout channels (minimize)",
        "at most, if every stage succeeds: simulation 1 · reconstruction 6 · pi0 6 · readout 6",
    ]


def test_limits_are_said(example: Any) -> None:
    def limited(document: dict[str, Any]) -> None:  # the study's
        document["constraints"] = [
            {
                "evaluator": "readout",
                "stage": "geometry",
                "metric": "ecal_barrel.channels",
                "title": "Channels",
                "max": 1e8,
                "unit": "1",
                "scale": 1e6,
            }
        ]

    lines, _ = outline(example(levels=limited), 2)
    assert lines[3].endswith("(minimize), within the limits on Channels")


def test_an_inner_level_that_reaches_the_simulation_is_warned_of(example: Any) -> None:
    def swapped(document: dict[str, Any]) -> None:
        top, inner = document["parameters"], document["inner"]["parameters"]
        document["parameters"], document["inner"]["parameters"] = inner, top
        document["inner"]["strategy"] = {"name": "optuna"}  # a range, which no grid searches
        document["inner"]["trials"] = 4

    _, warnings = outline(example(levels=swapped), 2)
    assert warnings == [
        "ECAL cell size of an inner level reach the simulation: each of its trials simulates "
        "anew instead of sharing one"
    ]


def test_what_a_problem_says_is_escaped(example: Any) -> None:
    def hostile(document: dict[str, Any]) -> None:
        document["parameters"]["ecal_cell_size"]["title"] = "cell"

    def costly(document: dict[str, Any]) -> None:
        document["objectives"][1]["title"] = "cost\x1b[2J"

    out = io.StringIO()
    render_outline(example(change=hostile, levels=costly), 2, out)
    assert "\x1b" not in out.getvalue() and "cost\\x1b[2J" in out.getvalue()


def command(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(list(argv), stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def problem(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """The study file of :func:`problem_document`'s problem, seeded, its problem beside it."""
    monkeypatch.setenv("K4GEO", str(MINI_GEO))
    path = tmp_path / "problem.yaml"
    path.write_text(yaml.safe_dump(problem_document()), encoding="utf-8")
    return str(write_study(path, seed=1))


def held(tmp_path: Path, fixed: dict[str, Any], searched: dict[str, Any]) -> str:
    """A study of the example problem, named by its absolute path from another directory (so of
    its own workspace), that holds ``fixed`` and searches ``searched``, by its objectives."""
    objectives = yaml.safe_load(NESTED.read_text())["optimization"]["objectives"]
    document = {
        "schema_version": "k4opt.study/v1alpha1",
        "problem": str(PROBLEM),
        "fixed": fixed,
        "optimization": {"parameters": searched, "objectives": objectives},
    }
    path = tmp_path / "held.yaml"
    path.write_text(yaml.safe_dump(document, allow_unicode=True), encoding="utf-8")
    return str(path)


def test_explain_needs_the_problem_and_the_budget_and_makes_nothing(
    tmp_path: Path, problem: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "optuna", None)  # it does not need the optimizer
    monkeypatch.chdir(tmp_path)
    code, out, err = command("explain", problem, "--trials", "3")
    assert (code, err) == (0, "")
    assert out.startswith("Search ") and "3 trials" in out and "at most, " in out
    made = sorted(path.name for path in tmp_path.iterdir())
    assert made == ["problem.problem.yaml", "problem.study.yaml", "problem.yaml"]  # the test's


def test_explain_needs_no_key4hep_and_reads_from_anywhere(
    tmp_path: Path, problem: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("K4GEO")
    monkeypatch.chdir(tmp_path)  # the study's paths are its workspace's, whatever the cwd
    code, out, err = command("explain", str(EXAMPLE))
    assert (code, err) == (0, "")
    # the grid of the level below, then the loops
    assert out.splitlines()[:2] == [
        "grid of level 1: 5 points: ecal_mip_threshold 0.1, 0.5, 1.0, 2.0, 4.0",
        "For each ECAL cell size (8 trials of optuna, seed 42):",
    ]
    code, again, err = command("explain", str(EXAMPLE), "--trials", "3")
    assert (code, err) == (0, "")
    assert again.splitlines()[1] == "For each ECAL cell size (3 trials of optuna, seed 42):"


def test_explain_says_what_a_study_with_fixed_parameters_does(tmp_path: Path) -> None:
    threshold = {"ecal_mip_threshold": {"range": [0.1, 4.0]}}
    study = held(tmp_path, {"ecal_cell_size": 5.1}, threshold)
    code, out, err = command("explain", study, "--trials", "6")
    assert (code, err) == (0, "")
    assert "with ECAL cell size = 5.1 (6 trials" in out and "simulation 1 " in out


@pytest.mark.parametrize(
    ("fixed", "searched", "says"),
    [
        (
            {"ecal_cell_size": 5.1, "ecal_mip_threshold": 1.0},
            {},
            "must name at least one parameter to search",
        ),
        ({"ecal_cell_size": "big"}, {"ecal_mip_threshold": {}}, "ecal_cell_size"),
        ({"nothing": 1}, {"ecal_cell_size": {"range": [2.5, 10.0]}}, "nothing"),
    ],
)
def test_explain_refuses_what_a_study_would(
    tmp_path: Path, fixed: dict[str, Any], searched: dict[str, Any], says: str
) -> None:
    code, out, err = command("explain", held(tmp_path, fixed, searched), "--trials", "6")
    assert (code, out) == (1, "")
    assert says in err


def test_explain_takes_no_strategy_flags() -> None:
    # a study says how it is optimized: its strategy, seed and held values are in its file
    for flag in ("--seed=1", "--fix=ecal_cell_size=5.1", "--strategy=grid"):
        with pytest.raises(SystemExit) as info:
            command("explain", str(NESTED), flag)
        assert info.value.code == 2


def test_explain_of_a_problem_says_what_one_candidate_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("K4GEO", raising=False)  # it reads the files alone
    monkeypatch.chdir(tmp_path)
    code, out, err = command("explain", str(PROBLEM))
    assert (code, err) == (0, "")
    lines = out.splitlines()
    assert lines[0] == "Evaluate a candidate of cld-pi0:"
    assert "  ECAL cell size: continuous mm, default: the geometry's value" in lines
    assert any(
        line.startswith("  runs ") and "varies with ECAL cell size" in line for line in lines
    )
    code, out, err = command("explain", str(PROBLEM), "--trials", "3")
    assert (code, out) == (1, "") and "--trials is a study's" in err


@pytest.mark.parametrize("trials", ["0", "-1"])
def test_a_budget_no_study_takes_is_refused(problem: str, trials: str) -> None:
    code, out, err = command("explain", problem, f"--trials={trials}")
    assert (code, out) == (1, "")
    assert "must be a positive integer" in err


def test_a_problem_that_does_not_load_exits_1(tmp_path: Path) -> None:
    code, out, err = command("explain", str(tmp_path / "no.yaml"), "--trials", "3")
    assert (code, out) == (1, "")
    assert "no.yaml: problem file not found" in err


def test_a_new_study_prints_its_outline_and_a_resume_does_not(tmp_path: Path, problem: str) -> None:
    pytest.importorskip("optuna")
    output = str(tmp_path / "s")
    run = ("optimize", problem, "--evaluator", GIVEN, "--output", output)
    code, first, err = command(*run, "--workers", "inline", "--trials", "1")
    assert code == 0, err
    assert first.startswith("Search ")
    code, resumed, err = command(*run, "--workers", "inline", "--trials", "2", "--resume")
    assert code == 0, err
    assert "Search " not in resumed


@pytest.mark.parametrize(
    ("change", "says"),
    [
        ({}, "trials must be a positive"),
        ({"fixed": {"radius": 300.0}}, "must name at least one parameter to search"),
    ],
)
def test_a_study_it_would_refuse_is_refused_before_it_says_anything(
    tmp_path: Path, problem: str, change: dict[str, Any], says: str
) -> None:
    pytest.importorskip("optuna")
    study = yaml.safe_load(Path(problem).read_text())
    trials = "--trials=0" if not change else "--trials=1"
    if change:
        study |= change
        study["optimization"]["parameters"] = {}
        Path(problem).write_text(yaml.safe_dump(study))
    run = ("optimize", problem, "--evaluator", GIVEN, "--output", str(tmp_path / "s"))
    code, out, err = command(*run, trials)
    assert (code, out) == (1, "")
    assert says in err
    assert not (tmp_path / "s").exists()
