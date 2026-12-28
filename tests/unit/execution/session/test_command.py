"""``k4opt evaluate``, and the stage files it takes with ``--input``."""

from __future__ import annotations

import hashlib
import io
import json
import time
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.cli import main
from k4opt.errors import K4OptError
from k4opt.evaluation import (
    EvaluationContractError,
    Evaluator,
    Events,
    Setting,
)
from k4opt.execution import RunError
from k4opt.execution.errors import UnfencedLossError
from k4opt.geometry import GeometrySource
from k4opt.optimization import load_study
from k4opt.optimization._evaluate import preview
from k4opt.optimization._report import render_preview
from k4opt.problem import load_problem
from k4opt.problem.candidate import parse_candidate
from k4opt.problem.statistics import stage_seed
from k4opt.record import SUMMARY_NAME
from tests.support import simulation
from tests.support.evaluators import (
    cell_count,
    fresh,
)
from tests.support.problems import EVENTS, GAMMA, SEED, add_targets
from tests.support.simulation import events_with
from tests.support.studies import evaluation_study
from tests.unit.execution.session.conftest import (
    RADIUS,
    UNEXPECTED,
    Spy,
    evaluate,
    run_candidate,
    two_samples,
)

# --- the command ---------------------------------------------------------------------------


def test_command_prints_the_result_and_exits_zero(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    code, out, err = evaluate(
        str(problem_file), "--param", f"{RADIUS}=450", "--output", str(tmp_path / "a")
    )
    assert code == 0, err
    assert out.startswith(
        f"candidate:   {RADIUS} = 450 mm\nstatistics:  evaluation seed 42, replicate 0\n"
        "status:      valid\n"
    )
    assert "evaluator:   test.cell_count on gamma: valid" in out
    assert "ecal_barrel.mean_hit_cells = 3 ± 0.57735 [1]" in out
    assert "feasible:" not in out and "limit:" not in out  # judged by no criteria
    assert "events:      gamma: 3 of 3" in out
    assert "geometry:    " in out
    assert f"summary:     {tmp_path / 'a' / SUMMARY_NAME}" in out
    assert "ddsim.stderr.log" in out
    assert err.startswith(f"k4opt: warning: {UNEXPECTED}")  # printed before anything ran


def test_the_command_tells_diagnostics_from_metrics(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    source = tmp_path / "layers.py"
    source.write_text(
        "from k4opt.evaluation import Evaluator, Events, Result, Value\n\n\n"
        "class Layers(Evaluator):\n"
        '    name = "test.cell_count"\n'
        '    events = Events("simulation", hits="SimCalorimeterHit")\n'
        '    metrics = {"ecal_barrel.mean_hit_cells": "1"}\n\n'
        "    def evaluate(self):\n"
        '        layers = {"layer_1": Value(2, 0.5, unit="GeV")}\n'
        '        return Result({"ecal_barrel.mean_hit_cells": 3}, diagnostics=layers)\n'
    )
    argv = ["evaluate", str(evaluation_study(problem_file)), "--param", f"{RADIUS}=450"]
    argv += ["--evaluator", f"test.cell_count={source}:Layers", "--output", str(tmp_path / "a")]
    out, err = io.StringIO(), io.StringIO()
    assert main(argv, stdout=out, stderr=err) == 0, err.getvalue()
    assert (
        "metric:      ecal_barrel.mean_hit_cells = 3 [1]\ndiagnostic:  layer_1 = 2 ± 0.5 [GeV]\n"
    ) in out.getvalue()


def test_a_dry_run_shows_what_the_candidate_sets_and_runs_nothing(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = yaml.safe_load(problem_file.read_text())
    add_targets(doc["parameters"][RADIUS], simulation="physics.rangecut")
    problem_file.write_text(yaml.safe_dump(doc))
    code, out, err = evaluate(str(problem_file), "--param", f"{RADIUS}=450", "--dry-run")
    assert code == 0, err
    assert out.splitlines() == [
        "Candidate",
        "",
        f"{RADIUS} = 450 mm",  # as written: an integer
        "  geometry: constants.InnerTracker_Barrel_radius_1 (compact/det_v1/tracker.xml)",
        "    400*mm -> 450*mm",
        "  simulation: physics.rangecut",
        "    gamma: 450*mm",
        "",
        "Statistics",
        "",
        "evaluation seed 42, replicate 0",
        f"  gamma/simulation: 3 events, seed {stage_seed(SEED, GAMMA, 'simulation')}",
        "",
        "Configuration validated: the candidate's values, the arguments of every stage it runs, "
        "and every evaluator's settings and check(). ddsim checks the names and values of its own "
        "options when it starts.",
        "No simulation executed; no evaluation output created.",
    ]
    assert fake.calls == [] and sorted(p.name for p in tmp_path.iterdir()) == [
        "problem.study.yaml",
        "problem.yaml",
    ]
    # a value the parameter does not take is refused as an evaluation refuses it
    code, _, err = evaluate(str(problem_file), "--param", f"{RADIUS}=inf", "--dry-run")
    assert code == 1 and "expected a number, got 'inf'" in err


@pytest.mark.parametrize(
    ("given", "radius", "inner"),
    [
        ((), 400.0, 127.0),  # every parameter at its default
        ((f"{RADIUS}=450",), 450, 127.0),  # the one given, the other at its default
        ((f"{RADIUS}=450", "inner=130.0"), 450, 130.0),  # every default overridden
    ],
    ids=["none", "partial", "all"],
)
def test_a_parameter_left_out_takes_its_default_in_a_dry_run_and_an_evaluation(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    given: tuple[str, ...],
    radius: float,
    inner: float,
) -> None:
    doc = yaml.safe_load(problem_file.read_text())
    doc["parameters"][RADIUS]["default"] = "geometry"  # 400*mm in the mini geometry
    doc["parameters"]["inner"] = {
        "targets": {"geometry": "InnerTracker_Barrel_radius_0"},
        "type": "continuous",
        "unit": "mm",
        "default": 127.0,
    }
    problem_file.write_text(yaml.safe_dump(doc))
    params = [item for assignment in given for item in ("--param", assignment)]
    code, out, err = evaluate(str(problem_file), *params, "--dry-run")
    assert code == 0, err
    lines = out.splitlines()
    assert f"{RADIUS} = {radius} mm" in lines and f"inner = {inner} mm" in lines
    assert f"    400*mm -> {radius}*mm" in lines and f"    127*mm -> {inner}*mm" in lines
    assert fake.calls == []
    # what the dry run showed is what runs, and what the record says
    code, out, err = evaluate(str(problem_file), *params, "--output", str(tmp_path / "a"))
    assert code == 0, err
    summary = json.loads((tmp_path / "a" / SUMMARY_NAME).read_text())
    found = summary["candidate"]
    assert [(type(v), v) for v in (found["inner"], found[RADIUS])] == [
        (type(inner), inner),
        (type(radius), radius),
    ]


def test_a_default_the_geometry_cannot_give_is_needed_only_by_a_candidate_without_a_value(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = yaml.safe_load(problem_file.read_text())
    doc["parameters"][RADIUS]["default"] = "geometry"
    doc["parameters"][RADIUS]["unit"] = "cm"  # the geometry holds 400*mm: not converted
    problem_file.write_text(yaml.safe_dump(doc))
    code, _, err = evaluate(str(problem_file), "--dry-run")
    assert code == 1
    assert f"{RADIUS}: given no value, and its default is not known: " in err
    assert "which is no number in cm; give the default as a number" in err
    code, out, err = evaluate(str(problem_file), "--param", f"{RADIUS}=45", "--dry-run")
    assert code == 0, err
    assert f"{RADIUS} = 45 cm" in out.splitlines()


def test_a_dry_run_checks_a_problem_whose_evaluations_have_time_limits(
    tmp_path: Path, problem_file: Path
) -> None:
    # a dry run evaluates nothing, so it needs no worker to keep the limits
    doc = yaml.safe_load(problem_file.read_text())
    doc["timeout"] = 600
    doc["evaluators"]["test.cell_count"]["timeout"] = 60
    problem_file.write_text(yaml.safe_dump(doc))
    code, out, err = evaluate(str(problem_file), "--param", f"{RADIUS}=450", "--dry-run")
    assert code == 0, err
    assert "Configuration validated" in out
    code, _, err = evaluate(
        str(problem_file), "--param", f"{RADIUS}=450", "--output", str(tmp_path / "a")
    )
    assert code == 1 and "cannot be stopped when its time runs out" in err
    assert not (tmp_path / "a").exists()


def test_a_dry_run_refuses_the_options_of_a_run(problem_file: Path) -> None:
    code, out, err = evaluate(
        str(problem_file), "--param", f"{RADIUS}=450", "--dry-run", "--workers", "2"
    )
    assert (code, out) == (2, "")
    assert "k4opt evaluate: --workers says how a candidate runs, and --dry-run runs none" in err


def test_a_dry_run_shows_a_setting_with_the_samples_it_is_of(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = two_samples(problem_file)
    doc["parameters"]["threshold"] = {
        "type": "continuous",
        "unit": "keV",
        "targets": {"evaluators": {"test.cell_count": "threshold"}},
    }
    problem_file.write_text(yaml.safe_dump(doc, sort_keys=False))

    class Thresholded(cell_count()):  # type: ignore[misc]
        threshold: float = Setting(unit="GeV")

    study = load_study(evaluation_study(problem_file))
    values = parse_candidate(study.problem, [f"{RADIUS}=450", "threshold=70"])
    shown = preview(study, values, implementations={"test.cell_count": Thresholded})
    out = io.StringIO()
    render_preview(shown, out)
    lines = out.getvalue().splitlines()
    at = lines.index("threshold = 70 keV")
    assert lines[at + 1 : at + 4] == [
        "  evaluator test.cell_count: threshold",
        "    gamma, pion: 70 keV",
        "",
    ]


@pytest.mark.parametrize("flags", [[], ["--dry-run", "--output", "x"]])
def test_evaluate_needs_an_output_or_a_dry_run(problem_file: Path, flags: list[str]) -> None:
    code, _, err = evaluate(str(problem_file), "--param", f"{RADIUS}=450", *flags)
    assert code == 2 and "give exactly one of --output DIR and --dry-run" in err


def test_a_setting_a_parameter_cannot_set_names_that_parameter(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = yaml.safe_load(problem_file.read_text())
    add_targets(doc["parameters"][RADIUS], evaluators={"test.cell_count": "threshold"})
    problem_file.write_text(yaml.safe_dump(doc))

    class Thresholded(cell_count()):  # type: ignore[misc]
        threshold: float = Setting(unit="GeV")

    with pytest.raises(EvaluationContractError) as info:
        run_candidate(
            problem_file,
            [f"{RADIUS}=450"],
            tmp_path / "a",
            evaluators={"test.cell_count": Thresholded},
        )
    assert str(info.value) == (
        f"parameters.{RADIUS}.targets.evaluators.test.cell_count: 'threshold' needs a unit of "
        "energy (eV, keV, MeV, GeV, TeV), but the parameter's values are numbers in mm"
    )
    assert not (tmp_path / "a").exists()


def test_command_exits_nonzero_for_a_failed_run(
    tmp_path: Path, problem_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch, returncode=1, stderr="boom")
    code, out, err = evaluate(
        str(problem_file), "--param", f"{RADIUS}=450", "--output", str(tmp_path / "a")
    )
    assert code == 1
    assert "status:      failed" in out
    assert "feasible:" not in out
    assert "events:" not in out  # ddsim wrote no file, so no events were counted
    assert "k4opt: evaluation failed: gamma/simulation failed: ddsim exited with status 1" in err
    assert "evaluator:   test.cell_count on gamma: blocked" in out


def test_command_exits_nonzero_for_an_invalid_run(
    tmp_path: Path, problem_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch, events_with([], [], []))
    code, out, err = evaluate(
        str(problem_file), "--param", f"{RADIUS}=450", "--output", str(tmp_path / "a")
    )
    assert code == 1
    assert "status:      invalid" in out
    assert "metric:" not in out
    assert "no hits" in err


def test_command_reports_a_bad_candidate_without_creating_anything(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    code, out, err = evaluate(
        str(problem_file), "--param", f"{RADIUS}=inf", "--output", str(tmp_path / "a")
    )
    assert code == 1
    assert out == ""
    assert err.startswith("k4opt: error: ")
    assert "expected a number, got 'inf'" in err
    assert not (tmp_path / "a").exists()


def test_a_generation_file_is_simulated_and_its_hash_recorded(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    hepmc = tmp_path / "zh.hepmc"
    hepmc.write_bytes(b"HepMC::Version 3\n")
    doc = yaml.safe_load(problem_file.read_text(encoding="utf-8"))
    doc["samples"]["gamma"]["generation"] = {"file": "zh.hepmc"}  # next to the problem file
    problem_file.write_text(yaml.safe_dump(doc), encoding="utf-8")

    outcome = run_candidate(problem_file, [f"{RADIUS}=450.0"], tmp_path / "runs" / "s")

    ((argv, _),) = fake.calls
    assert f"--inputFiles={hepmc}" in argv and not any(a.startswith("--gun") for a in argv)
    generation = outcome.summary["samples"]["gamma"]["stages"]["generation"]  # type: ignore[index]
    assert generation["file"] == str(hepmc)
    assert generation["sha256"] == hashlib.sha256(hepmc.read_bytes()).hexdigest()
    assert outcome.candidate.status == "valid" and outcome.candidate.represents_candidate


def test_a_missing_generation_file_is_a_clean_error_before_any_side_effect(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc = yaml.safe_load(problem_file.read_text(encoding="utf-8"))
    doc["samples"]["gamma"]["generation"] = {"file": "gone.hepmc"}
    problem_file.write_text(yaml.safe_dump(doc), encoding="utf-8")
    output = tmp_path / "runs" / "s"
    with pytest.raises(EvaluationContractError, match=r"samples\.gamma\.generation\.file"):
        run_candidate(problem_file, [f"{RADIUS}=450.0"], output)
    assert not output.exists() and fake.calls == []


# --- stage files supplied on the command line ----------------------------------------------


def test_a_supplied_simulation_is_evaluated_but_never_counts_as_the_candidate(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    events_file = tmp_path / "earlier.edm4hep.root"
    events_file.write_bytes(b"fake")
    code, out, err = evaluate(
        str(problem_file),
        "--param",
        f"{RADIUS}=450",
        "--input",
        f"gamma/simulation={events_file}",
        "--output",
        str(tmp_path / "a"),
    )
    assert code == 0, err
    assert fake.calls == []  # nothing was simulated
    assert f"supplied:    gamma/simulation from {events_file}" in out
    assert "this is no evaluation of the candidate" in out
    assert "feasible:" not in out  # judged by nothing
    summary = json.loads((tmp_path / "a" / SUMMARY_NAME).read_text())
    supplied = (False, ["gamma/simulation"])
    assert (summary["represents_candidate"], summary["supplied"]) == supplied
    assert summary["samples"]["gamma"]["stages"] == {
        "simulation": {
            "status": "done",
            "message": None,
            # what it stands for, as the problem defines it for the candidate
            # with the events the file must hold, and no seed: not made from one k4opt knows
            "definition": {"executor": "ddsim", "events": 3, "physics.list": "FTFP_BERT"},
            "provided": str(events_file),
            "bytes": 4,
            "sha256": hashlib.sha256(b"fake").hexdigest(),
            "events_read": 3,
            # it ran nowhere and made nothing: the file is the caller's, by its path
            "directory": None,
            "outputs": {},
            "logs": {},
            "reads": [],  # it is given, so it reads nothing
            "blocked_by": [],
            "varies": [RADIUS],  # what the stage it stands for depends on
            "elapsed_seconds": summary["samples"]["gamma"]["stages"]["simulation"][
                "elapsed_seconds"
            ],
            # what k4opt held while it read the file; no program ran
            "peak_memory_bytes": {
                "process": summary["samples"]["gamma"]["stages"]["simulation"]["peak_memory_bytes"][
                    "process"
                ],
                "program": None,
            },
        }
    }
    (measured,) = summary["samples"]["gamma"]["evaluations"]["test.cell_count"]["measurements"]
    assert measured["value"] == 3.0


@pytest.mark.parametrize(
    ("given", "message"),
    [
        ("gamma/simulation", "expected SAMPLE/STAGE=FILE"),
        ("gamma/analysis={file}", "unknown stage; use generation, simulation, reconstruction"),
        ("gamma/simulation={missing}", "is not a file"),
        ("gamma/generation={file}", "no evaluator of the problem reads that stage of gamma"),
        # a stage of which sample: the problem says, even with only one
        (
            "simulation={file}",
            "input 'simulation': name the sample too, as SAMPLE/simulation; the problem's "
            "samples are gamma",
        ),
        ("pion/simulation={file}", "unknown sample 'pion'; the samples are gamma"),
    ],
)
def test_unusable_inputs_are_rejected_before_any_side_effect(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    guard: list[str],
    given: str,
    message: str,
) -> None:
    supplied = tmp_path / "mine.root"
    supplied.write_bytes(b"fake")
    argument = given.format(file=supplied, missing=tmp_path / "gone.root")
    if message.startswith("no evaluator"):
        # the evaluator reads the simulation, which the caller supplies too: generation is unused
        argument = [argument, f"gamma/simulation={supplied}"]
    output = tmp_path / "a"
    with pytest.raises(K4OptError, match=message):  # read by the command, or by the session
        run_candidate(
            problem_file,
            [f"{RADIUS}=450"],
            output,
            inputs=argument if isinstance(argument, list) else [argument],
        )
    assert not output.exists() and fake.calls == [] and "materialize" not in guard


def test_an_input_given_twice_is_rejected(tmp_path: Path, problem_file: Path) -> None:
    supplied = tmp_path / "mine.root"
    supplied.write_bytes(b"fake")
    with pytest.raises(K4OptError, match="given more than once"):
        run_candidate(
            problem_file,
            [f"{RADIUS}=450"],
            tmp_path / "a",
            inputs=[f"gamma/simulation={supplied}", f"gamma/simulation={supplied}"],
        )


def test_the_command_needs_an_evaluator_the_problem_does_not_name(
    problem_file: Path, tmp_path: Path
) -> None:
    out, err = io.StringIO(), io.StringIO()
    argv = ["evaluate", str(evaluation_study(problem_file)), "--output", str(tmp_path / "o")]
    assert main(argv, stdout=out, stderr=err) == 1
    assert "no evaluator given for 'test.cell_count'" in err.getvalue()
    assert not (tmp_path / "o").exists()


def test_the_command_reports_an_unloadable_evaluator_without_creating_anything(
    problem_file: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = [
        "evaluate",
        str(evaluation_study(problem_file)),
        "--evaluator",
        "test.cell_count=gone.py:Nope",
    ]
    # loaded once the command runs (where a batch profile's software is), not as its arguments
    # are read: an error of the command, with nothing created
    err = io.StringIO()
    assert main([*argv, "--output", str(tmp_path / "o")], stdout=io.StringIO(), stderr=err) == 1
    assert "gone.py does not exist" in err.getvalue()
    assert not (tmp_path / "o").exists()
    with pytest.raises(SystemExit) as exited:  # what is no BINDING=FILE:Class is a usage error
        main([*argv[:-1], "gone.py:Nope", "--dry-run"], stdout=io.StringIO(), stderr=io.StringIO())
    assert exited.value.code == 2 and "expected BINDING=FILE.py:Class" in capsys.readouterr().err


def test_the_preflight_request_has_the_conditions_the_evaluation_gets(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    spy = fresh(Spy)
    run_candidate(
        problem_file,
        [f"{RADIUS}=450.0"],
        tmp_path / "runs" / "a",
        evaluators={"test.cell_count": spy},
    )
    (evaluated,) = spy.evaluated
    # The validated request is reused after materialization; check() runs exactly once.
    assert len(spy.checked) == 1
    for checked in spy.checked:
        # those of the simulation it reads: the study's events, its seed of the study's
        assert (checked.events, checked.seed) == (EVENTS, stage_seed(SEED, GAMMA, "simulation"))
        for field in ("settings", "events", "seed"):
            assert getattr(checked, field) == getattr(evaluated, field)


@pytest.mark.parametrize("invalid", ["settings", "collections"])
def test_a_plain_evaluator_is_validated_before_materialization(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, invalid: str
) -> None:
    class Plain(Evaluator):
        name = "test.cell_count"
        events = Events("simulation", hits="SimCalorimeterHit")
        metrics = cell_count().metrics
        threshold: float = Setting(1, unit="GeV")

        def evaluate(self) -> Any:
            pytest.fail("invalid requests must be rejected before execution")

    doc = yaml.safe_load(problem_file.read_text())
    if invalid == "settings":
        doc["evaluators"]["test.cell_count"]["settings"] = {
            "threshold": {"value": 1, "unit": "bananas"}
        }
    else:
        doc["evaluators"]["test.cell_count"]["collections"] = {}
    problem_file.write_text(yaml.safe_dump(doc))
    supplied = tmp_path / "events.root"
    supplied.write_bytes(b"fake")
    with pytest.raises(EvaluationContractError, match=invalid):
        run_candidate(
            problem_file,
            [f"{RADIUS}=450"],
            tmp_path / "a",
            evaluators={"test.cell_count": Plain},
            inputs=[f"gamma/simulation={supplied}"],
        )
    assert not (tmp_path / "a").exists() and fake.calls == []


def test_summary_preserves_the_definition_loaded_before_execution(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    definition = load_problem(problem_file).to_dict()

    class Editing(Spy):
        def evaluate(self) -> Any:
            problem_file.write_text("replaced while evaluating")
            return super().evaluate()

    outcome = run_candidate(
        problem_file, [f"{RADIUS}=450"], tmp_path / "a", evaluators={"test.cell_count": Editing}
    )
    assert outcome.summary["problem"]["definition"] == definition
    assert json.loads(outcome.summary_path.read_text())["problem"]["definition"] == definition


def test_summary_write_failure_is_a_controlled_error(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from k4opt.execution import _publish

    def denied(*args: Any, **kwargs: Any) -> None:
        raise PermissionError("summary is not writable")

    monkeypatch.setattr(_publish, "write_json", denied)
    with pytest.raises(RunError, match="cannot write summary"):
        run_candidate(problem_file, [f"{RADIUS}=450"], tmp_path / "a")
    assert len(fake.calls) == 1
    assert not (tmp_path / "a" / SUMMARY_NAME).exists()


def test_the_candidate_time_counts_the_checks_and_every_task_the_geometry_too(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from k4opt.execution import _drive, _session, _work

    class Clock:
        now = 0.0

        def perf_counter(self) -> float:
            return self.now

        def time_ns(self) -> int:  # the files of the tests are stamped with the real one
            return time.time_ns()

    clock = Clock()
    for module in (_drive, _session, _work):
        monkeypatch.setattr(module, "time", clock)
    materialize = GeometrySource.materialize

    def slow_materialize(self: GeometrySource, *args: Any, **kwargs: Any) -> Any:
        clock.now += 100.0
        return materialize(self, *args, **kwargs)

    class Checking(Spy):
        def check(self) -> None:
            clock.now += 0.5

    monkeypatch.setattr(GeometrySource, "materialize", slow_materialize)
    outcome = run_candidate(
        problem_file,
        [f"{RADIUS}=450"],
        tmp_path / "a",
        evaluators={"test.cell_count": fresh(Checking)},
    )
    assert outcome.summary["elapsed_seconds"] == 100.5
    assert outcome.summary["geometry"]["elapsed_seconds"] == 100.0  # type: ignore[index]


def test_an_unwritable_evaluator_directory_is_no_failure_of_the_candidate(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mkdir = Path.mkdir

    def denied(self: Path, *args: Any, **kwargs: Any) -> None:
        # the evaluator's own directory: that of the attempt it runs as
        if self.parent.name == "attempts" and self.parent.parent.name == "test.cell_count":
            raise PermissionError("evaluator directory is not writable")
        mkdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", denied)
    # the evaluator was never called: where it was to write cannot be written, which is the run
    # directory's failure. No record says the candidate failed
    with pytest.raises(UnfencedLossError, match="cannot create evaluator directory"):
        run_candidate(problem_file, [f"{RADIUS}=450"], tmp_path / "a")
    assert not (tmp_path / "a" / "summary.json").exists()


def test_the_command_observes_as_it_is_told(
    tmp_path: Path, problem_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    arguments = [str(problem_file), "--param", f"{RADIUS}=450", "--observe", "none"]
    code, _, err = evaluate(*arguments, "--output", str(tmp_path / "a"))
    assert code == 0, err
    record = json.loads((tmp_path / "a" / SUMMARY_NAME).read_text())
    assert record["samples"]["gamma"]["stages"]["simulation"]["observed"]["level"] == "none"


def test_the_command_refuses_an_unknown_level(tmp_path: Path, problem_file: Path) -> None:
    with pytest.raises(SystemExit):
        evaluate(str(problem_file), "--observe", "everything", "--output", str(tmp_path / "a"))


def test_a_dry_run_observes_nothing_and_says_so(problem_file: Path) -> None:
    code, _, err = evaluate(
        str(problem_file), "--param", f"{RADIUS}=450", "--dry-run", "--observe", "none"
    )
    assert code == 2
    assert "--observe says how a candidate runs, and --dry-run runs none" in err
