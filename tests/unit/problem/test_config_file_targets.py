"""Values in files of a stage that parameters set (``targets.<stage>: {file, xpath}``), parsed,
configured and planned (no Key4hep, no files: where a value lies is the session's to find)."""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from k4opt.optimization._outline import level_costs
from k4opt.problem import Domain, ProblemConfigError, parse_problem
from k4opt.problem.candidate import configure, validate_candidate
from k4opt.problem.domains import check_domains
from k4opt.problem.models import FileDestination, StageDestination
from k4opt.problem.plan import Kind, judged_plan, rejecting
from k4opt.xmlio import Edit
from tests.support.problems import statistics, two_samples
from tests.support.studies import study_beside

CLD = {
    "executor": "k4run",
    "directory": "$CLDCONFIG/share/CLDConfig",
    "options": "CLDReconstruction.py",
    "geometry": "compactFile",
}
FILE = "PandoraSettingsCLD/PandoraSettingsDefault.xml"
CONE = "//algorithm[@description='PhotonClusterFormation']/ConeApproachMaxSeparation"


@pytest.fixture
def reco(doc: dict[str, Any]) -> dict[str, Any]:
    """``doc`` whose evaluator reads a reconstruction, and a parameter ``cone`` that sets a value
    in its Pandora settings."""
    doc["samples"]["gamma"]["reconstruction"] = dict(CLD)
    doc["evaluators"]["calo.single_particle_shower"]["stage"] = "reconstruction"
    doc["parameters"]["cone"] = {
        "type": "continuous",
        "targets": {"reconstruction": {"file": FILE, "xpath": CONE}},
    }
    return doc


def reject(data: object, message: str) -> None:
    with pytest.raises(ProblemConfigError, match=re.escape(message)):
        parse_problem(data)


def test_a_value_in_a_file_is_a_destination_of_the_stage_and_round_trips(
    reco: dict[str, Any],
) -> None:
    problem = parse_problem(reco)
    (cone,) = problem.parameters[1].targets
    assert cone == FileDestination("reconstruction", FILE, CONE, ("gamma",))
    assert problem.parameters[1].to_dict()["targets"] == {
        "reconstruction": {"file": FILE, "xpath": CONE, "samples": ["gamma"]}
    }
    assert parse_problem(problem.to_dict()) == problem
    assert problem.file_targets("gamma") == {"reconstruction": ((problem.parameters[1], cone),)}
    assert "edits" not in problem.samples["gamma"].stages["reconstruction"].to_dict()


def test_a_candidate_writes_its_values_as_edits_of_the_stage(reco: dict[str, Any]) -> None:
    reco["parameters"]["cone"]["targets"]["reconstruction"] = [
        {"file": FILE, "xpath": CONE},
        {"file": FILE, "xpath": "/pandora/Clustering/@distance"},
        "cms",
    ]
    problem = parse_problem(reco)
    values, _ = validate_candidate(problem, {"ecal_cell_size": 5.0, "cone": 250.0})
    stage = (
        configure(problem, values, statistics(problem)).samples["gamma"].stages["reconstruction"]
    )
    assert stage.edits == (
        Edit(FILE, CONE, "250.0"),
        Edit(FILE, "/pandora/Clustering/@distance", "250.0"),
    )
    assert stage.options["cms"] == 250.0
    assert stage.to_dict()["edits"] == [
        {"file": FILE, "xpath": CONE, "text": "250.0"},
        {"file": FILE, "xpath": "/pandora/Clustering/@distance", "text": "250.0"},
    ]
    # the simulation has its events and seed, and nothing else of the candidate
    simulation = (
        configure(problem, values, statistics(problem)).samples["gamma"].stages["simulation"]
    )
    assert (
        replace(simulation, events=None, seed=None) == problem.samples["gamma"].stages["simulation"]
    )


@pytest.mark.parametrize(
    ("domain", "value", "text"),
    [
        ({"type": "integer"}, 3, "3"),
        ({"type": "categorical", "choices": [True, False]}, True, "true"),
        ({"type": "categorical", "choices": ["fast", "<slow & safe>"]}, "<slow & safe>", None),
        ({"type": "categorical", "choices": [0.5, 2]}, 2, "2"),
        ({"type": "continuous"}, 0.1, "0.1"),
    ],
)
def test_each_kind_of_value_is_written_as_its_text(
    reco: dict[str, Any], domain: dict[str, Any], value: Any, text: str | None
) -> None:
    reco["parameters"]["cone"] = {**domain, "targets": reco["parameters"]["cone"]["targets"]}
    problem = parse_problem(reco)
    values, _ = validate_candidate(problem, {"ecal_cell_size": 5.0, "cone": value})
    (edit,) = (
        configure(problem, values, statistics(problem))
        .samples["gamma"]
        .stages["reconstruction"]
        .edits
    )
    assert edit.text == (value if text is None else text)


def test_only_the_reconstruction_and_what_reads_it_vary_with_a_value_in_its_files(
    reco: dict[str, Any],
) -> None:
    problem = parse_problem(reco)
    varies = {task.id.label: task.varies for task in judged_plan(problem).tasks}
    assert varies["gamma/generation"] == ()
    assert varies["gamma/simulation"] == ("ecal_cell_size",)
    assert varies["gamma/reconstruction"] == ("ecal_cell_size", "cone")
    assert varies["gamma/calo.single_particle_shower"] == ("ecal_cell_size", "cone")
    # a value in a file is no argument the job's dry run is asked about for each candidate
    found = rejecting(judged_plan(problem), problem.samples, problem.parameters)
    assert [task.label for task in found if task.kind is Kind.STAGE] == []


def test_a_value_in_a_file_of_one_sample_reaches_that_sample_alone(reco: dict[str, Any]) -> None:
    doc = two_samples(reco)
    doc["samples"]["pion"]["reconstruction"] = dict(CLD)
    doc["parameters"]["cone"]["targets"]["reconstruction"]["samples"] = ["pion"]
    problem = parse_problem(doc)
    varies = {task.id.label: task.varies for task in judged_plan(problem).tasks}
    assert varies["gamma/reconstruction"] == ("ecal_cell_size",)
    assert varies["pion/reconstruction"] == ("ecal_cell_size", "cone")
    values, _ = validate_candidate(problem, {"ecal_cell_size": 5.0, "cone": 200.0})
    samples = configure(problem, values, statistics(problem)).samples
    assert samples["gamma"].stages["reconstruction"].edits == ()
    assert samples["pion"].stages["reconstruction"].edits == (Edit(FILE, CONE, "200.0"),)


def test_one_parameter_sets_the_geometry_an_option_and_a_file(reco: dict[str, Any]) -> None:
    reco["parameters"]["cone"] = {
        "type": "continuous",
        "targets": {
            "geometry": "ECal_cell_size",
            "reconstruction": ["cms", {"file": FILE, "xpath": CONE}],
        },
    }
    del reco["parameters"]["ecal_cell_size"]
    problem = parse_problem(reco)
    kinds = [type(target) for target in problem.parameters[0].targets]
    assert kinds[1:] == [StageDestination, FileDestination]
    assert parse_problem(problem.to_dict()) == problem


@pytest.mark.parametrize(
    ("target", "message"),
    [
        ({"file": FILE}, "missing required key 'xpath'"),
        ({"xpath": CONE}, "missing required key 'file'"),
        ({"option": "cms", "file": FILE, "xpath": CONE}, "names an option of the stage"),
        ({"file": "../up.xml", "xpath": CONE}, "targets.reconstruction.file: '../up.xml'"),
        ({"file": "/abs.xml", "xpath": CONE}, "relative to the directory"),
        ({"file": FILE, "xpath": "/a["}, "targets.reconstruction.xpath: '/a[' is no XPath"),
        ({"file": FILE, "xpath": CONE, "samples": ["zz"]}, "the problem has no sample 'zz'"),
        (
            [{"file": FILE, "xpath": CONE}, {"file": FILE, "xpath": CONE}],
            f"{CONE} in {FILE} of samples.gamma.reconstruction is set by this parameter already",
        ),
    ],
)
def test_a_target_in_a_file_is_written_plainly(
    reco: dict[str, Any], target: object, message: str
) -> None:
    reco["parameters"]["cone"]["targets"]["reconstruction"] = target
    reject(reco, message)


def test_a_value_in_a_file_has_no_unit(reco: dict[str, Any]) -> None:
    reco["parameters"]["cone"]["unit"] = "mm"
    reject(reco, "a value in a file is written as the number alone")


def test_a_string_xml_cannot_hold_is_refused(reco: dict[str, Any]) -> None:
    reco["parameters"]["cone"] = {
        "type": "categorical",
        "choices": ["a\u0001b"],
        "targets": reco["parameters"]["cone"]["targets"],
    }
    reject(reco, "not valid in XML")


def test_a_stage_whose_executor_copies_no_directory_has_no_files_to_set(
    reco: dict[str, Any],
) -> None:
    del reco["samples"]["gamma"]["reconstruction"]["directory"]
    reco["samples"]["gamma"]["reconstruction"]["options"] = "/abs/CLDReconstruction.py"
    reject(reco, "name that directory with directory:")
    reco["parameters"]["cone"]["targets"] = {"simulation": {"file": FILE, "xpath": CONE}}
    reco["samples"]["gamma"]["reconstruction"]["directory"] = "/cld"
    reco["samples"]["gamma"]["reconstruction"]["options"] = "CLDReconstruction.py"
    reject(reco, "ddsim runs from no copy of a directory")


def test_a_problem_does_not_write_edits_itself(reco: dict[str, Any]) -> None:
    reco["samples"]["gamma"]["reconstruction"]["edits"] = [{"file": FILE, "xpath": CONE}]
    reject(reco, "samples.gamma.reconstruction.edits: is what parameters write")


def test_an_inner_level_that_tunes_values_in_files_does_not_simulate_again(
    reco: dict[str, Any],
    tmp_path: Path,
) -> None:
    optimization = {
        "parameters": {"ecal_cell_size": {"range": [4.0, 8.0]}},
        "objectives": [{"stage": "reconstruction", "metric": "a.rms", "direction": "minimize"}],
        "inner": {"parameters": {"cone": {"range": [100.0, 500.0]}}, "trials": 5},
    }
    study = study_beside(tmp_path, reco, optimization)
    costs = {task.label: count for task, count in level_costs(study, trials=4).items()}
    # 4 outer trials: each simulates once for its inner study and once on its own events
    assert costs["gamma/simulation"] == 8
    assert costs["gamma/reconstruction"] == 4 * 5 + 4  # each inner trial reconstructs


def test_a_value_in_a_file_is_written_exactly_whatever_its_size(reco: dict[str, Any]) -> None:
    """No double is assumed of what reads the file: an integer beyond 2**53 is its digits."""
    reco["parameters"]["cone"] = {
        "type": "integer",
        "targets": reco["parameters"]["cone"]["targets"],
    }
    problem = parse_problem(reco)
    values, _ = validate_candidate(problem, {"ecal_cell_size": 5.0, "cone": 2**60 - 1})
    (edit,) = (
        configure(problem, values, statistics(problem))
        .samples["gamma"]
        .stages["reconstruction"]
        .edits
    )
    assert edit.text == str(2**60 - 1)
    # a destination that reads a double still refuses such a domain
    reco["parameters"]["cone"]["targets"]["reconstruction"] = [
        reco["parameters"]["cone"]["targets"]["reconstruction"],
        "cms",
    ]
    problem = parse_problem(reco)
    with pytest.raises(ProblemConfigError, match=re.escape("cannot hold every integer beyond")):
        check_domains(problem, {"cone": Domain(range=(0, 2**60))})
