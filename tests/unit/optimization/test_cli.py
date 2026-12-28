"""``k4opt optimize`` and ``k4opt study``: what they print, their exit codes, and k4opt without
Optuna."""

from __future__ import annotations

import io
import json
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from k4opt.cli import main
from tests.support import simulation
from tests.support.common import tree_digest
from tests.support.evaluators import TRADE_OFF
from tests.support.in_place import IN_PLACE
from tests.support.studies import after_outline, optimize_problem, write_study
from tests.support.tracing import needs_tracing
from tests.unit.optimization.conftest import RADIUS, evaluator_from, left_running

REPOSITORY = Path(__file__).resolve().parents[3]


GIVEN = f"test.trade_off={TRADE_OFF}"
"""``--evaluator`` for the binding ``test.trade_off`` of the problems here."""


def optimize(study: Path, *argv: str) -> tuple[int, str, str]:
    """``k4opt optimize`` of the study file ``study``, measured by ``test.trade_off``."""
    out, err = io.StringIO(), io.StringIO()
    code = main(["optimize", str(study), "--evaluator", GIVEN, *argv], stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


def seeded(problem: Path) -> Path:
    """The study of the one-document study ``problem``, run by Optuna seeded with 1."""
    return write_study(problem, strategy="optuna", seed=1)


@needs_tracing
def test_the_command_prints_each_trial_and_the_study(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    pytest.importorskip("optuna")
    constraints = [{"metric": "a", "max": 400, "unit": "mm"}]
    problem, output = seeded(write_problem(constraints=constraints)), tmp_path / "s"
    code, out, err = optimize(problem, "--trials", "3", "--output", str(output))
    assert code == 0
    # a warning only if this checkout has uncommitted changes
    assert all("has uncommitted changes" in line for line in err.splitlines())
    lines = after_outline(out.splitlines())
    assert [line.split()[:2] for line in lines[:3]] == [
        ["trial", "0:"],
        ["trial", "1:"],
        ["trial", "2:"],
    ]
    assert all("radius=" in line for line in lines[:3])
    assert all("test.trade_off/a=" in line and "test.trade_off/b=" in line for line in lines[:3])
    assert lines[3].startswith("study:    trade-") and lines[3].endswith(f"{output}/study.json")
    assert "2 objective(s), 1 limit(s)" in lines[3]
    assert lines[4].startswith("trials:   3: 3 valid (")
    assert lines[5].startswith("pareto:   ")
    code, out, _ = optimize(problem, "--trials", "4", "--resume", "--output", str(output))
    assert code == 0 and out.splitlines()[0].startswith("trial 3:")


def test_a_study_without_a_valid_trial_is_reported_and_the_command_fails(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    pytest.importorskip("optuna")
    settings = {"failed_below": 700}
    problem = write_problem(
        evaluators=[{"name": "test.trade_off", "version": "1", "settings": settings}]
    )
    code, out, err = optimize(seeded(problem), "--trials", "2", "--output", str(tmp_path / "s"))
    assert code == 1 and err.endswith("the study has no valid trial, so it has no result\n")
    first, _, *summary = after_outline(out.splitlines())
    assert first.startswith("trial 0:   failed   test.trade_off failed: x = ")
    assert first.endswith("trial-000000/summary.json")
    assert summary[1] == "trials:   2: 0 valid (0 feasible, 0 infeasible), 2 failed"
    assert summary[2] == "pareto:   none feasible yet"


def test_a_resume_prints_the_trials_it_recovers_first(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    study_file = write_study(problem, grid={RADIUS: [200.0, 300.0, 400.0]})
    code, _, _ = optimize(study_file, "--trials", "1", "--output", str(output))
    assert code == 0
    # as a session killed just after the grid proposed its second point leaves it
    left_running(output, problem, values={RADIUS: 300.0}, note={"point": 1})
    code, out, _ = optimize(study_file, "--trials", "3", "--resume", "--output", str(output))
    assert code == 0
    recovered, new, *_ = out.splitlines()
    # the trial the killed session left is evaluated again, under its number
    assert recovered.startswith("trial 1:   valid ") and recovered.endswith("(recovered)")
    assert new.startswith("trial 2:   valid ") and not new.endswith("(recovered)")


def test_a_grid_is_previewed_run_in_order_and_ends_when_exhausted(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    grid = write_study(problem, grid={RADIUS: [200, 300.5, 400]})
    code, out, err = optimize(grid, "--trials", "5", "--output", str(output))
    assert code == 0, err
    lines = out.splitlines()
    said = [" ".join(line.split()) for line in lines]  # the outline says the grid's every value
    assert any(line.startswith(f"{RADIUS} 200 · 300.5 · 400") for line in said)
    assert "search " + RADIUS + " (grid of 3 points)" in said
    for line, value in zip(after_outline(lines)[:3], ("200", "300.5", "400"), strict=True):
        assert line.startswith("trial ") and f"{RADIUS}={value} " in line
    assert lines[-1] == "strategy: exhausted: it has nothing more to propose"
    code, out, err = optimize(grid, "--trials", "6", "--resume", "--output", str(output))
    assert code == 0 and not out.startswith("trial ")  # nothing is left to propose
    other = write_study(problem, strategy="optuna", seed=1)
    code, out, err = optimize(other, "--trials", "6", "--resume", "--output", str(output))
    assert code == 1 and "it was made with the strategy grid, not optuna" in err
    continuous = write_study(problem, strategy="grid")
    code, out, err = optimize(continuous, "--trials", "1", "--output", str(tmp_path / "t"))
    assert code == 1 and f"{RADIUS}: this level is searched by a grid" in err
    assert not (tmp_path / "t").exists()


@needs_tracing
def test_a_study_that_cannot_start_or_go_on_exits_1(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem, output = seeded(write_problem()), tmp_path / "s"
    code, out, err = optimize(problem, "--trials", "1", "--resume", "--output", str(output))
    assert (code, out) == (1, "")
    assert err.startswith("k4opt: error: ") and "no study to resume" in err


def test_a_dry_run_checks_what_a_start_checks_and_creates_nothing(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("optuna")
    fake = simulation.install(monkeypatch)
    study = seeded(write_problem())
    before = tree_digest(tmp_path)
    code, out, err = optimize(study, "--trials", "2", "--dry-run")
    assert code == 0, err
    assert out.endswith("\nThe study can start here. Nothing was run.\n")
    assert not fake.calls and tree_digest(tmp_path) == before


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (
            {"evaluators": [{"name": "test.trade_off", "settings": {"failed_bellow": 1}}]},
            "failed_bellow",
        ),
        ({"constraints": [{"metric": "c", "max": 1}]}, "does not measure c"),
    ],
)
def test_a_dry_run_refuses_what_a_start_refuses(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    change: dict[str, object],
    said: str,
) -> None:
    pytest.importorskip("optuna")
    simulation.install(monkeypatch)
    study = seeded(write_problem(**change))
    code, _, dry = optimize(study, "--trials", "1", "--dry-run")
    assert code == 1 and said in dry
    code, _, start = optimize(study, "--trials", "1", "--output", str(tmp_path / "s"))
    assert code == 1 and start == dry
    assert not (tmp_path / "s").exists()


@pytest.mark.parametrize(
    ("argv", "said"),
    [
        ([], "give exactly one of --output DIR and --dry-run"),
        (["--dry-run", "--output", "x"], "give exactly one of --output DIR and --dry-run"),
        (["--dry-run", "--workers", "2"], "--workers says how a study runs"),
        (["--dry-run", "--resume"], "leave --resume out"),
    ],
)
def test_a_dry_run_takes_nothing_about_running(argv: list[str], said: str) -> None:
    code, out, err = optimize(Path("no-study.yaml"), *argv)
    assert (code, out) == (2, "") and said in err


def test_a_binding_given_twice_is_refused_before_anything_runs(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    study, output = seeded(write_problem()), tmp_path / "s"
    code, out, err = optimize(study, "--evaluator", GIVEN, "--output", str(output))
    assert (code, out) == (1, "")
    assert "--evaluator: 'test.trade_off' is given twice" in err
    assert not output.exists()


def test_workers_run_trials_at_once_and_are_no_part_of_the_study(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    pytest.importorskip("optuna")
    problem, output = seeded(write_problem()), tmp_path / "s"
    code, out, err = optimize(problem, "--trials", "3", "--workers", "2", "--output", str(output))
    assert code == 0, err
    assert [line.split()[2] for line in after_outline(out.splitlines())[:3]] == ["valid"] * 3
    code, _, err = optimize(
        problem, "--trials", "4", "--workers", "1", "--resume", "--output", str(output)
    )
    assert code == 0, err
    code, out, err = optimize(problem, "--trials", "1", "--workers", "0", "--output", str(output))
    assert code == 1
    assert "workers must be a positive integer, 'auto' or 'inline', got 0" in err


@pytest.mark.parametrize(
    ("flags", "execution"),
    [
        (
            (),
            {"backend": "process", "workers": 1},
        ),  # one worker: a crash fails only its trial
        (("--workers", "inline"), {"backend": "inline"}),
    ],
)
def test_the_command_runs_each_trial_in_a_worker_unless_told_inline(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    flags: tuple[str, ...],
    execution: dict[str, object],
) -> None:
    pytest.importorskip("optuna")
    problem, output = seeded(write_problem()), tmp_path / "s"
    code, _, err = optimize(problem, "--trials", "1", *flags, "--output", str(output))
    assert code == 0, err
    summary = json.loads((output / "trial-000000" / "summary.json").read_text())
    assert summary["environment"]["observed"]["execution"] == execution


def test_the_command_observes_as_it_is_told(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("optuna")
    simulation.install(monkeypatch)
    problem, output = seeded(write_problem()), tmp_path / "s"
    flags = ("--trials", "1", "--workers", "inline", "--observe", "none")
    code, _, err = optimize(problem, *flags, "--output", str(output))
    assert code == 0, err
    summary = json.loads((output / "trial-000000" / "summary.json").read_text())
    stages = [stage for part in summary["samples"].values() for stage in part["stages"].values()]
    assert all(stage["observed"]["level"] == "none" for stage in stages if "argv" in stage)


def test_a_study_without_a_budget_needs_one_on_the_command_line(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    code, out, err = optimize(seeded(write_problem()), "--output", str(tmp_path / "s"))
    assert (code, out) == (1, "") and "trials" in err
    assert not (tmp_path / "s").exists()
    # a problem is no study to optimize: it has no search domains or objectives
    problem = write_problem().with_name("problem.problem.yaml")
    code, out, err = optimize(problem, "--trials", "1", "--output", str(tmp_path / "s"))
    assert (code, out) == (1, "") and "this is a problem, not a study" in err


def _python(code: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", code], cwd=REPOSITORY, capture_output=True, text=True, check=False
    )


def test_the_command_line_does_not_import_optuna() -> None:
    run = _python("import sys, k4opt.cli; print('optuna' in sys.modules)")
    assert (run.returncode, run.stdout.strip()) == (0, "False"), run.stderr


def test_without_optuna_only_its_strategy_needs_it(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem = write_problem()
    blocked = f"import sys; sys.modules['optuna'] = None; {IN_PLACE}from k4opt.cli import main; "
    flags = f"'--evaluator', '{GIVEN}', '--trials', '2'"
    command = f"'optimize', '{seeded(problem)}', {flags}"
    run = _python(blocked + f"sys.exit(main([{command}, '--output', '{tmp_path / 's'}']))")
    assert run.returncode == 1
    assert "the strategy optuna needs Optuna, which is not installed: pip install" in run.stderr
    assert "a grid (strategy: {name: grid}) needs no Optuna" in run.stderr
    assert not (tmp_path / "s").exists()
    grid = write_study(problem, grid={RADIUS: [200.0, 300.0]})
    command = f"'optimize', '{grid}', {flags}"
    run = _python(blocked + f"sys.exit(main([{command}, '--output', '{tmp_path / 'g'}']))")
    assert run.returncode == 0, run.stderr
    for action in ("'show', ", "'trial', ", "'export', '--format', 'json', "):
        run = _python(blocked + f"sys.exit(main(['study', {action}'{tmp_path / 'g'}', '1']))")
        if "trial" in action:  # the number
            assert run.returncode == 0, run.stderr
    run = _python(blocked + f"sys.exit(main(['study', 'show', '{tmp_path / 'g'}']))")
    assert run.returncode == 0 and "strategy:   grid of 2 points" in run.stdout, run.stderr
    for argv in (
        ["--help"],
        ["evaluate", "--help"],
        ["optimize", "--help"],
        ["study", "--help"],
        ["study", "export", "--help"],
    ):
        run = _python(blocked + f"sys.exit(main({argv!r}))")
        assert run.returncode == 0, run.stderr


# --- k4opt study -----------------------------------------------------------------------------


def study(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(["study", *argv], stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


ODD = """
    from k4opt.evaluation import Evaluator

    class Probe(Evaluator):
        name, version = "test.trade_off", "1"
        settings = {"x": float}  # the candidate's value, which it sets
        metrics = {"a": "mm", "b": "1/mm"}

        def evaluate(self, request):
            x = request.settings["x"]
            if x < 300:
                self.invalid("\\x1b[31mred\\x1b[0m from a log")
            return {"a": x, "b": 1 / x}
"""


def test_study_show_trial_and_export_read_a_study_and_change_nothing(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    constraints = [{"metric": "a", "max": 400, "unit": "mm"}]
    problem, output = write_problem(constraints=constraints), tmp_path / "s"
    odd = evaluator_from(tmp_path / "evaluators", "odd", ODD)
    optimize_problem(
        problem,
        [odd],
        output,
        trials=6,
        strategy="grid",
        grid={RADIUS: [150.0, 250.0, 350.0, 450.0, 500.0, 600.0]},
    )
    # a session at work on the study, elsewhere: reading needs no lock and takes none
    (output / ".lock").write_text('{"host": "elsewhere", "pid": 1, "started": "now"}\n')
    before = tree_digest(output)

    code, out, err = study("show", str(output))
    assert (code, err) == (0, "")
    lines = out.splitlines()
    assert lines[0].startswith("study:      trade-")
    assert lines[1].startswith("id:         ")
    assert lines[2] == f"directory:  {output}"
    assert lines[3] == "strategy:   grid of 6 points, exhausted: it has nothing more to propose"
    assert lines[4] == (
        f"parameters: {RADIUS}  continuous {{150.0, 250.0, 350.0, 450.0, 500.0, 600.0}}  "
        "(geometry constants.Study_radius, evaluator test.trade_off: x)"
    )
    assert lines[5:7] == [
        "objectives: test.trade_off/a  minimize  (mm)",
        "            test.trade_off/b  minimize  (1/mm)",
    ]
    assert lines[7] == "limits:     test.trade_off/a:max  <= 400 mm"
    assert lines[8].startswith("trials:     6: ") and "invalid" in lines[8]
    assert lines[9].startswith("pareto:     ")
    rerun = next(i for i, line in enumerate(lines) if line.startswith("rerun:"))
    assert all(line.startswith("            trial ") for line in lines[10:rerun])
    # what a rerun needs, checked just now: the test stack's build, k4opt, the evaluator; counted
    # by kind, as the shared libraries a stage opened are hundreds
    assert lines[rerun].startswith("rerun:      Not rerun · ")
    assert lines[rerun + 1].startswith("needs:      ") and "1 base" in lines[rerun + 1]
    assert lines[rerun + 1].endswith(" (each listed with --needs)")
    assert "Key4hep LCG devkey-head" not in out
    assert "\x1b" not in out  # not a terminal: no color

    code, every, err = study("show", str(output), "--needs")
    assert (code, err) == (0, "")
    # the same, but for when availability was checked: each command checks it anew
    checked = re.compile(r"\(checked [^)]*\)")
    assert checked.sub("", every).startswith(checked.sub("", out[: out.index("needs:")]))
    needs = every[every.index("needs:") :]
    assert "base        Key4hep LCG devkey-head" in needs and "evaluator   test.trade_off" in needs

    code, out, err = study("trial", str(output), "0")
    assert (code, err) == (0, "")
    assert out.startswith("trial:      0: ")
    assert f"candidate:  {RADIUS} = " in out and "record:     " in out
    invalid = next(n for n in range(6) if '"status": "invalid"' in _record(output, n))
    code, out, _ = study("trial", str(output), str(invalid))
    assert "message:    test.trade_off invalid: \\x1b[31mred\\x1b[0m from a log" in out
    assert "\x1b" not in out  # a record's escape sequence is shown, not run

    code, out, err = study("export", str(output), "--format", "csv")
    assert (code, err) == (0, "")
    assert (
        len(out.splitlines()) == 7 and out.startswith("study,trial,status,") and "\x1b" not in out
    )
    code, out, err = study(
        "export", str(output), "--format", "json", "--output", str(tmp_path / "s.json")
    )
    assert (code, out, err) == (0, "", "")
    assert (tmp_path / "s.json").read_text().startswith('{\n  "format": "k4opt.study-results/1"')
    assert tree_digest(output) == before


def _record(output: Path, number: int) -> str:
    return (output / f"trial-{number:06d}" / "summary.json").read_text()


def test_a_warning_shows_what_the_study_holds_escaped(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    pytest.importorskip("optuna")
    output = tmp_path / "s"
    code, _, _ = optimize(seeded(write_problem()), "--trials", "1", "--output", str(output))
    assert code == 0
    moved = tmp_path / "study\x1b[2J"  # a directory name that would clear the screen
    output.rename(moved)
    (moved / "trial-000099").mkdir()  # warned about, with the study's path
    code, _, err = study("show", str(moved))
    assert code == 0 and err.startswith("k4opt: warning: trial-000099 in ")
    assert "\x1b" not in err and "study\\x1b[2J" in err


def test_study_commands_say_what_they_cannot_read(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    pytest.importorskip("optuna")
    output = tmp_path / "s"
    code, _, _ = optimize(seeded(write_problem()), "--trials", "2", "--output", str(output))
    assert code == 0
    code, out, err = study("trial", str(output), "7")
    assert (code, out) == (1, "")
    assert err == "k4opt: error: the study has no trial 7: it has trials 0 to 1\n"
    code, out, err = study("show", str(tmp_path / "nothing"))
    assert (code, out) == (1, "") and "is not a study directory" in err
    code, out, err = study(
        "export", str(output), "--format", "csv", "--output", str(output / "x.csv")
    )
    assert (code, out) == (1, "") and "is in the study directory" in err
    (output / "trial-000099").mkdir()
    code, out, err = study("show", str(output))
    assert code == 0 and err.startswith("k4opt: warning: trial-000099 in ")
    with pytest.raises(SystemExit) as info:
        study("export", str(output))  # no --format
    assert info.value.code == 2
