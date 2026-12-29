"""What a study says it will do before it runs, and ``k4opt explain``, which says only that: its
parameters and what they set, the levels as loops, what picks and what judges, what each candidate
runs and at most how often."""

from __future__ import annotations

import copy
import io
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.cli import main
from k4opt.optimization import StudySpec, load_study
from k4opt.optimization._outline import render_outline, render_problem, statistics_line
from k4opt.problem import Statistics, names, parse_problem, read_problem
from tests.support.evaluators import EXAMPLES, TRADE_OFF
from tests.support.geometry import MINI_GEO
from tests.support.problems import ABOUT, document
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
        written = yaml.safe_load(NESTED.read_text())
        optimization = written["optimization"]
        if change is not None:
            change(problem)
        if levels is not None:
            levels(optimization)
        # the example's statistics: what every candidate is evaluated with
        extra: dict[str, Any] = {"seed": written["seed"], "events": written["events"]}
        if fixed is not None:
            extra["fixed"] = fixed
        return study_beside(tmp_path / "study", problem, optimization, **extra)

    return made


def pictured(study: StudySpec, trials: int) -> list[str]:
    """The lines ``k4opt explain`` prints of a run of ``study``, piped (100 columns, no color),
    each with its runs of spaces made one: what the columns say, not how wide they are."""
    out = io.StringIO()
    render_outline(study, trials, out, title="study")
    return [" ".join(line.split()) for line in out.getvalue().splitlines()]


def test_the_levels_read_as_loops_with_what_picks_and_what_judges(example: Any) -> None:
    lines = pictured(example(), 8)
    search = lines.index("Search")
    assert lines[search + 1 : search + 5] == [
        "for each ECAL cell size (8 trials of optuna, seed 42)",
        "├── optimize Pandora ECAL hit threshold (grid of 5 points)",
        "│ └── keep the best by ▲ π⁰ photons resolved, then evaluate it on independent events",
        "└── compare by ▲ π⁰ photons resolved and ▼ Readout channels",
    ]
    assert not any(line.startswith("warning:") for line in lines)


def test_each_parameter_says_what_it_takes_and_what_it_sets(example: Any) -> None:
    lines = pictured(example(), 8)
    assert (
        "ECAL cell size 2.5 – 10 mm → geometry ECal_cell_size, readout cell_size" in lines
    )  # a range of optuna's
    # the values of a grid, and the key of the Gaudi option it sets
    assert "Pandora ECAL hit threshold 0.1 · 0.5 · 1 · 2 · 4 → reconstruction ECalMipThreshold" in (
        lines
    )


def test_each_candidate_is_its_tasks_by_sample_with_how_often_and_what_changes_them(
    example: Any,
) -> None:
    lines = pictured(example(), 8)
    start = lines.index("Each candidate · evaluation seed 42")
    assert lines[start + 1 : start + 12] == [
        "runs changes with",
        "geometry CLD_o2_v09.xml ECAL cell size",
        "50 GeV π⁰ · 200 events",
        "├── generation gun, run by ddsim",
        # the simulation is shared by the thresholds of one cell size, the rest is not
        "├── simulation ddsim 16× ECAL cell size",
        "├── reconstruction k4run 48× ECAL cell size, Pandora ECAL hit threshold",
        "└── pi0 pfo_pi0.py:PfoPi0 48× ECAL cell size, Pandora ECAL hit threshold",
        "└── ▲ π⁰ photons resolved",
        "readout ecal_channels.py:EcalChannels 8× ECAL cell size",  # measures the candidate
        "└── ▼ Readout channels",
        "",
    ]
    assert lines[-2:] == [
        "At most · if every stage succeeds",
        "simulation 16× (3,200 events) · reconstruction 48× · pi0 48× · readout 8×",
    ]


def test_a_narrow_terminal_says_what_changes_a_task_under_it(example: Any) -> None:
    out = io.StringIO()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("k4opt.optimization._outline.width", lambda stream: 60)
        render_outline(example(), 8, out, title="study")
    lines = [line.rstrip() for line in out.getvalue().splitlines()]
    assert all(len(line) <= 60 for line in lines)
    assert "│     changes with ECAL cell size" in lines


def test_a_nested_study_whose_every_stage_is_seeded_warns_of_no_seed(example: Any) -> None:
    # every reconstruction draws from a seed of the study's: the new events of a level above
    # bring new random numbers too, and nothing is left to warn of
    for study in (example(), load_study(ORDINARY)):
        assert not any(line.startswith("warning:") for line in pictured(study, 8))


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

    lines = pictured(example(change=hcal, levels=three_levels), 4)
    search = lines.index("Search")
    assert lines[search + 1 : search + 7] == [
        "for each ECAL cell size (4 trials of optuna, seed 42)",
        "├── for each Pandora ECAL hit threshold (2 of a grid of 5 points)",
        "│ ├── optimize HCAL hit threshold (3 trials of optuna, seed drawn at start)",
        "│ │ └── keep the best by ▲ π⁰ photons resolved, then evaluate it on independent events",
        "│ └── keep the best by ▲ π⁰ photons resolved, then evaluate it on independent events",
        "└── compare by ▲ π⁰ photons resolved and ▼ Readout channels",
    ]


def test_an_inner_objective_is_called_by_its_own_title(example: Any) -> None:
    top = yaml.safe_load(NESTED.read_text())["optimization"]["objectives"][0]

    def titled(document: dict[str, Any]) -> None:
        keys = ("evaluator", "metric", "direction")
        objective = {key: top[key] for key in keys} | {"title": "Tuned π⁰ photons"}
        document["inner"]["objective"] = objective

    lines = pictured(example(levels=titled), 8)
    assert (
        "│ └── keep the best by ▲ Tuned π⁰ photons, then evaluate it on independent events" in lines
    )
    assert "└── compare by ▲ π⁰ photons resolved and ▼ Readout channels" in lines


def test_an_ordinary_study_is_one_search_and_the_cost_of_its_trials() -> None:
    lines = pictured(load_study(ORDINARY), 1)
    search = lines.index("Search")
    assert lines[search + 1 : search + 3] == [
        "search ECAL cell size (1 trial of optuna, seed 42)",
        "└── compare by ▲ π⁰ photons resolved and ▼ Readout channels",
    ]
    assert lines[-1] == ("simulation 1× (200 events) · reconstruction 1× · pfo.pi0 1× · readout 1×")


def test_a_fixed_parameter_is_said_and_not_counted(example: Any) -> None:
    def tuned(document: dict[str, Any]) -> None:
        document["parameters"] = document.pop("inner")["parameters"]  # the threshold alone

    lines = pictured(example(levels=tuned, fixed={"ecal_cell_size": 5.1}), 6)
    assert lines[3].startswith("ECAL cell size = 5.1 mm (fixed) → geometry ECal_cell_size")
    assert "├── reconstruction k4run 6× Pandora ECAL hit threshold" in lines  # not the cell size
    assert "search Pandora ECAL hit threshold (6 trials of optuna, seed 42)" in lines
    assert lines[-1] == "simulation 1× (200 events) · reconstruction 6× · pi0 6× · readout 6×"


def test_limits_are_said(example: Any) -> None:
    def limited(document: dict[str, Any]) -> None:  # the study's
        document["constraints"] = [
            {
                "evaluator": "readout",
                "metric": "ecal_barrel.channels",
                "title": "Channels",
                "max": 1e8,
                "unit": "1",
                "scale": 1e6,
            }
        ]

    lines = pictured(example(levels=limited), 2)
    assert (
        "└── compare by ▲ π⁰ photons resolved and ▼ Readout channels, within Channels ≤ 1e+08"
        in lines
    )
    assert "└── limit Channels ≤ 1e+08" in lines  # under the evaluation that measures it


def test_an_inner_level_that_reaches_the_simulation_is_warned_of(example: Any) -> None:
    def swapped(document: dict[str, Any]) -> None:
        top, inner = document["parameters"], document["inner"]["parameters"]
        document["parameters"], document["inner"]["parameters"] = inner, top
        document["inner"]["strategy"] = {"name": "optuna"}  # a range, which no grid searches
        document["inner"]["trials"] = 4

    lines = pictured(example(levels=swapped), 2)
    assert lines[-1] == (
        "warning: ECAL cell size of an inner level reaches the simulation: each of its trials "
        "simulates anew instead of sharing one"
    )


def test_what_a_problem_says_is_escaped(example: Any) -> None:
    def hostile(document: dict[str, Any]) -> None:
        document["parameters"]["ecal_cell_size"]["title"] = "cell[bold]"

    def costly(document: dict[str, Any]) -> None:
        document["objectives"][1]["title"] = "cost\x1b[2J"

    out = io.StringIO()
    render_outline(example(change=hostile, levels=costly), 2, out)
    assert "\x1b" not in out.getvalue() and "cost\\x1b[2J" in out.getvalue()
    assert "cell[bold]" in out.getvalue()  # text, never markup


def test_values_apart_are_shown_apart(example: Any) -> None:
    def close(document: dict[str, Any]) -> None:
        document["inner"]["parameters"]["ecal_mip_threshold"]["values"] = [5.123456, 5.123457]

    lines = pictured(example(levels=close), 2)
    assert any(
        line.startswith("Pandora ECAL hit threshold 5.123456 · 5.123457 →") for line in lines
    )


def test_a_long_name_puts_what_a_parameter_takes_under_it(example: Any) -> None:
    def long(document: dict[str, Any]) -> None:
        document["parameters"]["ecal_cell_size"]["title"] = "E" * 59

    out = io.StringIO()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("k4opt.optimization._outline.width", lambda stream: 60)
        render_outline(example(change=long), 8, out, title="study")
    lines = [line.rstrip() for line in out.getvalue().splitlines()]
    at = lines.index("E" * 59)
    assert lines[at + 1 : at + 3] == [
        "  2.5 – 10 mm",
        "  → geometry ECal_cell_size, readout cell_size",
    ]


def bindings(
    tmp_path: Path, optimization: Change | None = None, change: Change | None = None, **study: Any
) -> StudySpec:
    """The example study of two photon samples alike, its optimization changed by
    ``optimization``, its problem by ``change``, its seed and events by ``study`` (``None``: none
    at all)."""
    problem = read_problem(WORKSPACE / "problems" / "cld-ecal-bindings.yaml").to_dict()
    written = yaml.safe_load((WORKSPACE / "studies" / "cld-ecal-bindings.yaml").read_text())
    if optimization is not None:
        optimization(written["optimization"])
    if change is not None:
        change(problem)
    statistics = {"seed": written["seed"], "events": written["events"]} | study
    statistics = {key: value for key, value in statistics.items() if value is not None}
    return study_beside(tmp_path, problem, written["optimization"], **statistics)


def test_samples_alike_run_unevenly_are_each_shown_with_their_counts(tmp_path: Path) -> None:
    def each_level_by_one(document: dict[str, Any]) -> None:
        document["parameters"] = {"ecal_cell_size": {"range": [2.5, 20.0]}}
        document["inner"] = {  # tuned by the 10 GeV photons, the level below by the 50 GeV ones
            "parameters": {"cell_threshold": {"values": [50.0, 100.0]}},
            "objective": dict(document["objectives"][0]),
            "strategy": {"name": "grid"},
            "inner": {
                "parameters": {"range_cut": {"values": [0.5, 0.7, 0.9]}},
                "objective": dict(document["objectives"][1]),
                "strategy": {"name": "grid"},
            },
        }

    lines = pictured(bindings(tmp_path, each_level_by_one), 4)
    start = lines.index("Each candidate · evaluation seed 42")
    changes = "Cell threshold, ECAL cell size, Range cut"
    assert lines[start + 3 : start + 13] == [
        "10 GeV γ · 1,000 events",
        "├── generation gun, run by ddsim",
        "├── simulation ddsim 12× ECAL cell size, Range cut",
        f"└── calo.photon calo_photon.py:CaloPhoton 12× {changes}",
        "└── ▼ Angular residual",
        "50 GeV γ · 1,000 events",
        "├── generation gun, run by ddsim",
        "├── simulation ddsim 28× ECAL cell size, Range cut",
        f"└── calo.photon calo_photon.py:CaloPhoton 28× {changes}",
        "└── ▼ Angular residual",
    ]
    assert "simulation 40× (40,000 events) · calo.photon 40×" in lines  # their sum


def test_samples_whose_objectives_go_opposite_ways_each_say_their_own(tmp_path: Path) -> None:
    def opposite(document: dict[str, Any]) -> None:
        document["objectives"][1]["direction"] = "maximize"

    lines = pictured(bindings(tmp_path, opposite), 4)
    assert "10 GeV γ · 1,000 events" in lines and "50 GeV γ · 1,000 events" in lines
    assert [line for line in lines if "Angular residual" in line][-2:] == [
        "└── ▼ Angular residual",
        "└── ▲ Angular residual",
    ]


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
        **ABOUT,
        "problem": str(PROBLEM),
        "fixed": fixed,
        "seed": 42,
        "events": {"pi0_50gev": 200},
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
    assert "\nSearch\n" in out and "(3 trials of optuna" in out and "\nAt most · " in out
    made = sorted(path.name for path in tmp_path.iterdir())
    assert made == ["problem.problem.yaml", "problem.study.yaml", "problem.yaml"]  # the test's


def test_explain_needs_no_key4hep_and_reads_from_anywhere(
    tmp_path: Path, problem: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("K4GEO")
    monkeypatch.chdir(tmp_path)  # the study's paths are its workspace's, whatever the cwd
    code, out, err = command("explain", str(EXAMPLE))
    assert (code, err) == (0, "")
    assert out.splitlines()[0].startswith("cld-pi0-nested · problem cld-pi0 ─")
    assert "for each ECAL cell size (8 trials of optuna, seed 42)" in out.splitlines()
    code, again, err = command("explain", str(EXAMPLE), "--trials", "3")
    assert (code, err) == (0, "")
    assert "for each ECAL cell size (3 trials of optuna, seed 42)" in again.splitlines()


def test_explain_says_what_a_study_with_fixed_parameters_does(tmp_path: Path) -> None:
    threshold = {"ecal_mip_threshold": {"range": [0.1, 4.0]}}
    study = held(tmp_path, {"ecal_cell_size": 5.1}, threshold)
    code, out, err = command("explain", study, "--trials", "6")
    assert (code, err) == (0, "")
    lines = [" ".join(line.split()) for line in out.splitlines()]
    assert any(line.startswith("ECAL cell size = 5.1 mm (fixed)") for line in lines)
    assert "search Pandora ECAL hit threshold (6 trials of optuna, seed drawn at start)" in lines
    # held at one cell size, every candidate shares one simulation, which nothing changes
    assert "├── simulation ddsim 1×" in lines
    assert lines[-1].startswith("simulation 1× (200 events)")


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
    lines = [" ".join(line.split()) for line in out.splitlines()]
    assert lines[0].startswith("problem cld-pi0 ─")
    assert "ECAL cell size continuous mm, default: the geometry's value" in lines
    assert "Each candidate · how many events, from which seed: a study's" in lines
    assert "├── simulation ddsim ECAL cell size" in lines  # no events, no runs: a study's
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
    assert "\nSearch\n" in first and "\nAt most · " in first
    code, resumed, err = command(*run, "--workers", "inline", "--trials", "2", "--resume")
    assert code == 0, err
    assert "\nSearch\n" not in resumed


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


def test_what_only_a_level_below_needs_is_required_and_its_objective_said(example: Any) -> None:
    top = yaml.safe_load(NESTED.read_text())["optimization"]["objectives"]

    def channels_outside(document: dict[str, Any]) -> None:
        document["objectives"] = [top[1]]  # the cell sizes compared by their channels alone
        document["inner"]["objective"] = top[0]

    lines = pictured(example(levels=channels_outside), 8)
    assert not [line for line in lines if "decides nothing" in line]
    assert "└── ▲ π⁰ photons resolved (keeps the best Pandora ECAL hit threshold)" in lines
    assert "└── compare by ▼ Readout channels" in lines


def test_an_inner_objective_is_said_beside_a_limit_on_its_metric(example: Any) -> None:
    top = yaml.safe_load(NESTED.read_text())["optimization"]["objectives"]

    def limited(document: dict[str, Any]) -> None:
        document["objectives"] = [top[1]]
        document["constraints"] = [{key: top[0][key] for key in ("evaluator", "metric")}]
        document["constraints"][0] |= {"title": "Resolved", "min": 0.5}
        document["inner"]["objective"] = top[0]

    lines = pictured(example(levels=limited), 8)
    at = lines.index("└── pi0 pfo_pi0.py:PfoPi0 48× ECAL cell size, Pandora ECAL hit threshold")
    assert lines[at + 1 : at + 3] == [
        "├── limit Resolved ≥ 0.5",
        "└── ▲ π⁰ photons resolved (keeps the best Pandora ECAL hit threshold)",
    ]


def test_a_long_task_name_puts_how_it_is_made_and_how_often_under_it(example: Any) -> None:
    long = "pi0_photon_pair_reconstruction_efficiency_check"

    def renamed(document: dict[str, Any]) -> None:
        document["evaluators"][long] = document["evaluators"].pop("pi0")

    def measured(document: dict[str, Any]) -> None:
        document["objectives"][0]["evaluator"] = long

    out = io.StringIO()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("k4opt.optimization._outline.width", lambda stream: 60)
        render_outline(example(change=renamed, levels=measured), 8, out, title="study")
    lines = [line.rstrip() for line in out.getvalue().splitlines()]
    assert all(len(line) <= 60 for line in lines)
    at = lines.index("├── simulation")
    assert lines[at + 1 : at + 3] == ["│     ddsim · 16×", "│     changes with ECAL cell size"]
    assert f"└── {long}" in lines
    assert "      pfo_pi0.py:PfoPi0 · 48×" in lines


def test_a_stack_of_samples_of_other_event_counts_says_how_they_are_made(tmp_path: Path) -> None:
    lines = pictured(bindings(tmp_path, events={"gamma_10gev": 1000, "gamma_50gev": 500}), 4)
    assert "10 GeV γ, 50 GeV γ · 1,000 events, 500 events · energy: 10, 50 GeV" in lines
    assert any(line.startswith("├── simulation ddsim 4× each") for line in lines)
    assert "simulation 8× (6,000 events) · calo.photon 8×" in lines


def test_samples_read_from_files_say_so(tmp_path: Path) -> None:
    def simulated_before(document: dict[str, Any]) -> None:
        del document["parameters"]["range_cut"], document["parameters"]["ecal_cell_size"]
        for sample in document["samples"].values():  # the shared stages, as each sample's
            del sample["generation"]
            sample["simulation"] = {"files": "events/sim_*.root"}

    def threshold(document: dict[str, Any]) -> None:
        document["parameters"] = {"cell_threshold": document["parameters"]["cell_threshold"]}

    events = {"gamma_10gev": 1000, "gamma_50gev": 1000}
    lines = pictured(bindings(tmp_path, threshold, simulated_before, seed=None, events=events), 4)
    assert "10 GeV γ, 50 GeV γ · 1,000 events each" in lines
    assert any(line.startswith("├── simulation files sim_*.root 1× each") for line in lines), lines


def test_explain_says_what_changes_in_the_geometry(tmp_path: Path) -> None:
    file = "FCCee/CLD/compact/CLD_o2_v09/CLD_o2_v09.xml"
    document = {
        "schema_version": "k4opt.problem/v1alpha1",
        "parameters": {
            "cell": {"type": "continuous", "unit": "mm", "targets": {"geometry": "Cell"}}
        },
        "evaluators": {"check": {"implementation": "check.py:Check"}},
    }

    def said(geometry: object) -> list[str]:
        out = io.StringIO()
        render_problem(parse_problem(document | {"geometry": geometry}), out)
        lines = [line.removeprefix("  ") for line in out.getvalue().splitlines()]
        start = "Geometry · for every candidate"
        if start not in lines:
            return []
        at = lines.index(start) + 1
        return lines[at : lines.index("", at)]

    change = {"title": "Outer radius", "set": {"ECalBarrel_outer_radius": "2399*mm"}}
    assert said(file) == []
    assert said({"file": file, "set": change["set"]}) == ["geometry.set writes 1 value"]
    explained = {"file": file, "description": "A thicker\nECAL.", "changes": [change]}
    assert said(explained) == ["A thicker ECAL.", "• Outer radius"]


def test_a_scan_is_one_box_that_says_what_it_scans() -> None:
    doc: dict[str, Any] = document()
    photons = doc["samples"].pop("gamma")
    photons["title"] = "Photons"
    photons["generation"]["energy"] = {"values": [1, 45.6, 150], "unit": "GeV"}
    photons["generation"]["direction"]["theta"] = {"values": [[10, 25], [90, 90]]}
    doc["samples"]["photons"] = photons
    out = io.StringIO()
    render_problem(parse_problem(doc), out)
    said = " ".join(out.getvalue().split())
    assert "photons (6 samples)" in said
    assert "energy: 1, 45.6, 150 GeV" in said
    assert "theta: [10, 25], [90, 90]" in said
    # beside a scan of another particle
    pions = copy.deepcopy(photons)
    pions["generation"]["momentum"] = pions["generation"].pop("energy")
    pions["generation"]["particle"] = "pi0"
    doc["samples"]["pions"] = pions
    doc["evaluators"]["calo.single_particle_shower"]["samples"] = ["photons", "pions"]
    out = io.StringIO()
    render_problem(parse_problem(doc), out)
    said = " ".join(out.getvalue().split())
    assert "photons (6 samples)" in said
    assert "pions (6 samples)" in said
    # one sample measured otherwise is a box of its own
    shower = doc["evaluators"]["calo.single_particle_shower"]
    points = list(parse_problem(doc).scans["photons"])
    shower["samples"] = [*points[1:], "pions"]
    doc["evaluators"]["first"] = shower | {"samples": points[:1]}
    out = io.StringIO()
    render_problem(parse_problem(doc), out)
    assert "photons (5 of 6 samples)" in " ".join(out.getvalue().split())


def test_what_tells_samples_apart_is_said_whole() -> None:
    doc: dict[str, Any] = document()
    gamma = doc["samples"].pop("gamma")
    held = {
        "a": {"decay": "H -> bb", "at": [0, 0, 0], "cut": {"value": 1, "unit": "mm"}},
        "b": {"decay": "Z -> bb", "at": [1, 0, 0], "cut": {"value": 2, "unit": "cm"}},
    }
    doc["samples"] = {name: gamma | {"properties": given} for name, given in held.items()}
    doc["evaluators"]["calo.single_particle_shower"]["samples"] = ["a", "b"]
    out = io.StringIO()
    render_problem(parse_problem(doc), out)
    said = " ".join(out.getvalue().split())
    for each in ("decay: H -> bb, Z -> bb", "at: [0, 0, 0], [1, 0, 0]", "cut: 1 mm, 2 cm"):
        assert each in said


def test_as_many_events_of_several_samples_are_said_together() -> None:
    doc = document()
    photons = doc["samples"].pop("gamma")  # type: ignore[attr-defined]
    photons["generation"]["energy"] = {"values": [1, 2, 5, 10, 20], "unit": "GeV"}
    doc["samples"] = {
        "photons": photons,
        "zh": {"title": "ZH", "generation": {"file": "zh.hepmc"}},
    }
    doc["parameters"]["ecal_cell_size"]["targets"] = {
        "simulation": {"option": "x", "samples": ["photons"]}
    }  # type: ignore[index]
    shower = doc["evaluators"]["calo.single_particle_shower"]  # type: ignore[index]
    shower["samples"] = ["photons"]
    doc["evaluators"]["generated"] = {"stage": "generation", "samples": ["zh"]}  # type: ignore[index]
    spec = parse_problem(doc)
    counts = dict.fromkeys(spec.scans["photons"], 2000)
    line = statistics_line(spec, Statistics(1, counts), names(spec))
    assert line == (
        "each candidate evaluated on 2000 events each of 5 samples (photons_1gev, photons_2gev, "
        "photons_5gev, … photons_20gev) and the events of the file of ZH, evaluation seed 1"
    )
    counts["photons_20gev"] = 500
    assert "500 events of photons_20gev and the events" in str(
        statistics_line(spec, Statistics(1, counts), names(spec))
    )
