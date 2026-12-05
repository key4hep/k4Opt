"""The reconstruction stage of a problem: a k4run job on the simulation, parsed and checked
(no Key4hep)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.problem import ProblemConfigError, parse_problem
from k4opt.problem.candidate import configure, validate_candidate
from k4opt.problem.domains import check_domains, domain_of
from k4opt.problem.models import Stage, StageDestination
from k4opt.problem.plan import Kind, judged_plan, rejecting
from k4opt.problem.statistics import stage_seed
from tests.support.problems import statistics, two_samples

EXAMPLES = Path(__file__).resolve().parents[3] / "examples" / "workspace" / "problems"
CLD = {
    "executor": "k4run",
    "directory": "$CLDCONFIG/share/CLDConfig",
    "options": "CLDReconstruction.py",
    "geometry": "compactFile",
    "truthTracking": True,
}


@pytest.fixture
def reco(doc: dict[str, Any]) -> dict[str, Any]:
    """``doc`` whose evaluator reads a reconstruction of the simulation."""
    doc["samples"]["gamma"]["reconstruction"] = {**CLD, "cms": 91}
    doc["evaluators"]["calo.single_particle_shower"]["stage"] = "reconstruction"
    return doc


def reject(data: object, message: str) -> None:
    with pytest.raises(ProblemConfigError, match=re.escape(message)):
        parse_problem(data)


def test_a_reconstruction_reads_the_simulation_and_keeps_its_options(reco: dict[str, Any]) -> None:
    problem = parse_problem(reco)
    stage = problem.samples["gamma"].stages["reconstruction"]
    assert (stage.executor, stage.events, stage.seed) == ("k4run", None, None)
    assert dict(stage.options) == {**{k: v for k, v in CLD.items() if k != "executor"}, "cms": 91}
    plan = judged_plan(problem)
    assert [task.id.label for task in plan.of(Kind.STAGE)] == [
        "gamma/generation",
        "gamma/simulation",
        "gamma/reconstruction",
    ]
    assert parse_problem(problem.to_dict()) == problem


def test_a_reconstruction_is_seeded_from_the_study_and_a_replicate_derives_another(
    reco: dict[str, Any],
) -> None:
    problem = parse_problem(reco)
    assert problem.samples["gamma"].stages["reconstruction"].seed is None  # a study's
    reco["samples"]["gamma"]["reconstruction"]["seed"] = 7
    reject(reco, "samples.gamma.reconstruction.seed: the seed of the random numbers is a study's")
    values, _ = validate_candidate(problem, {"ecal_cell_size": 5.0})
    given = statistics(problem, seed=42)
    stages = configure(problem, values, given).samples["gamma"].stages
    # each stage its own seed of the study's, in its definition and so its signature
    assert stages["reconstruction"].seed == stage_seed(42, "gamma", "reconstruction")
    assert stages["simulation"].seed == stage_seed(42, "gamma", "simulation")
    assert stages["reconstruction"].to_dict()["seed"] == stages["reconstruction"].seed
    assert stages["reconstruction"].seed != stages["simulation"].seed
    again = configure(problem, values, given, 1).samples["gamma"].stages  # new random numbers too
    assert again["reconstruction"].seed == stage_seed(42, "gamma", "reconstruction", 1)
    assert again["simulation"].seed == stage_seed(42, "gamma", "simulation", 1)
    assert again["reconstruction"].seed != stages["reconstruction"].seed


def test_a_parameter_cannot_set_the_seed_the_reconstruction_has(reco: dict[str, Any]) -> None:
    reco["parameters"]["random_input"] = {
        "type": "integer",
        "targets": {"reconstruction": "seed"},
    }
    reject(reco, "'seed' is a study's (seed: in the study), how a candidate is evaluated")
    # nor can a stage be made whose options hide its own seed: its definition would say 7, the
    # job take 42
    with pytest.raises(ProblemConfigError, match="seed is a key of the stage itself"):
        Stage("reconstruction", executor="k4run", seed=42, options={"seed": 7})


def test_the_samples_complete_a_shared_reconstruction(reco: dict[str, Any]) -> None:
    doc = two_samples(reco)
    del doc["samples"]["gamma"]["reconstruction"]
    del doc["samples"]["pion"]["reconstruction"]
    doc["stages"] = {"reconstruction": CLD}
    doc["samples"]["gamma"]["reconstruction"] = {"cms": 91}
    doc["samples"]["pion"]["reconstruction"] = {"cms": 240}
    problem = parse_problem(doc)
    assert problem.samples["gamma"].stages["reconstruction"].options["cms"] == 91
    assert problem.samples["pion"].stages["reconstruction"].options["cms"] == 240


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        (
            lambda s: s["reconstruction"].update(events=10),
            "samples.gamma.reconstruction.events: how many events a candidate is evaluated on is "
            "a study's",
        ),
        (
            lambda s: s["reconstruction"].update(seed=1),
            "samples.gamma.reconstruction.seed: the seed of the random numbers is a study's",
        ),
        (
            lambda s: s["reconstruction"].update({"UniqueIDGenSvc.Seed": 5}),
            "samples.gamma.reconstruction.UniqueIDGenSvc.Seed: k4opt sets this argument itself: "
            "k4opt gives the job the stage's seed, derived from the study's seed",
        ),
        (
            lambda s: s["reconstruction"].update({"Seeds.RndmGenSvc.Engine": [5]}),
            "samples.gamma.reconstruction.Seeds.RndmGenSvc.Engine: k4opt sets this argument "
            "itself: k4opt gives the job the stage's seed, derived from the study's seed",
        ),
        (
            lambda s: s["reconstruction"].pop("options"),
            "samples.gamma.reconstruction: missing required key 'options'",
        ),
        (
            lambda s: s["reconstruction"].update({"GeoSvc.detectors": "/my.xml"}),
            "samples.gamma.reconstruction.GeoSvc.detectors: k4opt sets this argument itself: the "
            "geometry is the candidate's",
        ),
        (
            lambda s: s["reconstruction"].update(options=["a.py", "../b.py"]),
            "samples.gamma.reconstruction.options[1]: '../b.py': with directory:",
        ),
        (
            lambda s: s["reconstruction"].update(executor="marlin"),
            "samples.gamma.reconstruction.executor: must be one of ['k4run']",
        ),
        (
            lambda s: s.pop("simulation"),
            "samples.gamma.reconstruction: reconstruction reads simulation: add "
            "samples.gamma.simulation with executor: ddsim",
        ),
    ],
)
def test_reconstruction_errors(reco: dict[str, Any], edit: Any, message: str) -> None:
    edit(reco["samples"]["gamma"])
    reject(reco, message)


def test_a_reconstruction_no_evaluator_reads_is_unused(doc: dict[str, Any]) -> None:
    doc["samples"]["gamma"]["reconstruction"] = CLD
    reject(doc, "samples.gamma.reconstruction: is not used")


def test_a_parameter_sets_an_argument_of_the_job(reco: dict[str, Any]) -> None:
    del reco["samples"]["gamma"]["reconstruction"]["cms"]
    reco["parameters"]["cms"] = {
        "type": "categorical",
        "choices": [91, 240],
        "targets": {"reconstruction": "cms"},
    }
    problem = parse_problem(reco)
    assert problem.parameters[1].targets == (StageDestination("reconstruction", "cms", ("gamma",)),)
    assert problem.pending("gamma") == {"reconstruction": frozenset({"cms"})}
    values, _ = validate_candidate(problem, {"ecal_cell_size": 5.0, "cms": 240})
    options = (
        configure(problem, values, statistics(problem))
        .samples["gamma"]
        .stages["reconstruction"]
        .options
    )
    assert options["cms"] == 240  # the value itself: the job decides its unit


@pytest.mark.parametrize(
    ("target", "unit", "message"),
    [
        ("cms", "GeV", "option 'cms' takes a bare value, whose unit the job decides"),
        ("options", None, "k4run option 'options': a parameter cannot set it"),
        ("IOSvc.Input", None, "k4run option 'IOSvc.Input': k4opt sets this argument itself"),
    ],
)
def test_what_a_parameter_cannot_set_in_a_reconstruction(
    reco: dict[str, Any], target: str, unit: str | None, message: str
) -> None:
    del reco["samples"]["gamma"]["reconstruction"]["cms"]
    reco["parameters"]["x"] = {
        "type": "continuous",
        "targets": {"reconstruction": target},
        **({"unit": unit} if unit else {}),
    }
    reject(reco, message)


def test_a_parameter_sets_a_key_of_a_map_of_the_job(reco: dict[str, Any]) -> None:
    key = "MyDDMarlinPandora_10ns.Parameters[ECalMipThreshold]"
    reco["parameters"]["mip_threshold"] = {
        "type": "continuous",
        "targets": {"reconstruction": key},
    }
    problem = parse_problem(reco)
    assert problem.parameters[1].targets == (StageDestination("reconstruction", key, ("gamma",)),)


def test_the_reconstruction_example_parses() -> None:
    path = EXAMPLES / "cld-ecal-pi0-reco.yaml"
    problem = parse_problem(yaml.safe_load(path.read_text()), source=path)
    stage = problem.samples["pi0_50gev"].stages["reconstruction"]
    assert stage.options["geometry"] == "compactFile"
    assert [e.stage for e in problem.evaluators] == ["reconstruction", None]


def test_a_flag_cannot_be_switched_off_so_a_boolean_parameter_is_refused_at_false(
    reco: dict[str, Any],
) -> None:
    del reco["samples"]["gamma"]["reconstruction"]["truthTracking"]
    reco["parameters"]["truth"] = {
        "type": "categorical",
        "choices": [True, False],
        "targets": {"reconstruction": "truthTracking"},
    }
    problem = parse_problem(reco)  # a value that exists: whether a study may search it is checked
    (truth,) = (p for p in problem.parameters if p.name == "truth")
    with pytest.raises(
        ProblemConfigError,
        match=re.escape(
            "parameters.truth: at its value False, samples.gamma.reconstruction.truthTracking: "
            "false cannot be passed"
        ),
    ):
        check_domains(problem, {"truth": domain_of(truth, {}, "optimization.parameters.truth")})
    check_domains(problem, {"truth": domain_of(truth, {"values": [True]}, "truth")})


def test_a_reconstruction_rejects_candidates_only_where_a_parameter_sets_its_arguments(
    reco: dict[str, Any],
) -> None:
    problem = parse_problem(reco)
    plan = judged_plan(problem)
    labels = [task.label for task in rejecting(plan, problem.samples, problem.parameters)]
    assert labels == ["gamma/calo.single_particle_shower"]
    del reco["samples"]["gamma"]["reconstruction"]["cms"]
    reco["parameters"]["cms"] = {
        "type": "categorical",
        "choices": [91, 240],
        "targets": {"reconstruction": "cms"},
    }
    problem = parse_problem(reco)
    plan = judged_plan(problem)
    labels = [task.label for task in rejecting(plan, problem.samples, problem.parameters)]
    assert labels == ["gamma/reconstruction", "gamma/calo.single_particle_shower"]
