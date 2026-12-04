"""What the things of a problem are called: titles, names, and more only where alike."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import yaml

from k4opt.problem import Names, names, parse_problem
from k4opt.problem.config import constraints_of, objectives_of

WORKSPACE = Path(__file__).resolve().parents[3] / "examples" / "workspace"
RESIDUAL = "calo.photon/simulation/ecal_barrel.angular_residual"


def bindings() -> dict[str, Any]:
    """The example's problem with its study's objectives (``objectives``, an objective of one
    metric on each of two samples), without the example's titles, which each test gives as it
    needs them."""
    document: dict[str, Any] = yaml.safe_load(
        (WORKSPACE / "problems" / "cld-ecal-bindings.yaml").read_text()
    )
    study = yaml.safe_load((WORKSPACE / "studies" / "cld-ecal-bindings.yaml").read_text())
    document["objectives"] = study["optimization"]["objectives"]
    for item in (
        *document["parameters"].values(),
        *document["samples"].values(),
        *document["objectives"],
    ):
        item.pop("title", None)
    return document


def named(document: dict[str, Any]) -> Names:
    """What the things of the problem of ``document`` are called, with the objectives and
    constraints it holds as a study's."""
    document = dict(document)
    objectives = document.pop("objectives")
    constraints = document.pop("constraints", None)
    spec = parse_problem(document)
    return names(
        spec,
        objectives_of(spec, objectives),
        constraints_of(spec, constraints) if constraints else (),
    )


def test_without_titles_things_are_called_by_their_names_and_alike_metrics_by_sample() -> None:
    called = named(bindings())
    assert called.parameter("ecal_cell_size") == "ecal_cell_size"
    assert called.sample("gamma_10gev") == "gamma_10gev"
    assert (
        called.objective(f"gamma_10gev/{RESIDUAL}") == "ecal_barrel.angular_residual · gamma_10gev"
    )
    assert (
        called.objective(f"gamma_50gev/{RESIDUAL}") == "ecal_barrel.angular_residual · gamma_50gev"
    )


def test_titles_name_them_and_a_sample_is_said_by_its_own_title() -> None:
    document = bindings()
    document["parameters"]["ecal_cell_size"]["title"] = "ECAL cell size"
    document["samples"]["gamma_10gev"]["title"] = "10 GeV γ"
    for objective in document["objectives"]:
        objective["title"] = "Angular residual"
    called = named(document)
    assert called.parameter("ecal_cell_size") == "ECAL cell size"
    assert called.parameter("range_cut") == "range_cut"
    assert called.objective(f"gamma_10gev/{RESIDUAL}") == "Angular residual · 10 GeV γ"
    assert called.objective(f"gamma_50gev/{RESIDUAL}") == "Angular residual · gamma_50gev"


def test_a_metric_alone_of_its_title_is_called_by_its_title_alone() -> None:
    document = bindings()
    document["objectives"][0]["title"] = "Residual at 10 GeV"
    document["objectives"][1]["title"] = "Residual at 50 GeV"
    called = named(document)
    assert called.objective(f"gamma_10gev/{RESIDUAL}") == "Residual at 10 GeV"
    assert called.objective(f"gamma_50gev/{RESIDUAL}") == "Residual at 50 GeV"


def test_metrics_alike_on_one_sample_are_called_by_their_labels() -> None:
    document = bindings()
    fired = "calo.photon/simulation/ecal_barrel.fired_cells"
    document["objectives"].append(
        {"sample": "gamma_10gev", "stage": "simulation", "metric": "ecal_barrel.fired_cells"}
        | {"direction": "minimize"}
    )
    for objective in document["objectives"]:
        objective["title"] = "Resolution"
    called = named(document)
    assert called.objective(f"gamma_10gev/{RESIDUAL}") == f"gamma_10gev/{RESIDUAL}"
    assert called.objective(f"gamma_10gev/{fired}") == f"gamma_10gev/{fired}"
    assert called.objective(f"gamma_50gev/{RESIDUAL}") == "Resolution · gamma_50gev"


def test_parameters_titled_alike_are_each_called_by_the_title_and_their_name() -> None:
    document = bindings()
    document["parameters"]["ecal_cell_size"]["title"] = "Cut"
    document["parameters"]["range_cut"]["title"] = "Cut"
    document["parameters"]["cell_threshold"]["title"] = "Threshold"
    called = named(document)
    assert called.parameter("ecal_cell_size") == "Cut (ecal_cell_size)"
    assert called.parameter("range_cut") == "Cut (range_cut)"
    assert called.parameter("cell_threshold") == "Threshold"


def test_samples_titled_alike_are_each_called_by_the_title_and_their_name() -> None:
    document = bindings()
    for sample in document["samples"].values():
        sample["title"] = "γ"
    called = named(document)
    assert called.sample("gamma_10gev") == "γ (gamma_10gev)"
    assert called.sample("gamma_50gev") == "γ (gamma_50gev)"


def test_an_objective_and_a_constraint_on_one_metric_are_each_called_by_their_own_title() -> None:
    document = bindings()
    document["objectives"][0]["title"] = "Angular residual"
    document["constraints"] = [
        document["objectives"][0]
        | {"title": "Residual limit", "max": 1.0, "unit": "mrad", "direction": None}
    ]
    del document["constraints"][0]["direction"]
    called = named(document)
    assert called.objective(f"gamma_10gev/{RESIDUAL}") == "Angular residual"
    assert called.constraint(f"gamma_10gev/{RESIDUAL}") == "Residual limit"


def test_an_objective_only_an_inner_level_names_is_called_too() -> None:
    """A study's inner objective (:attr:`~k4opt.optimization.StudySpec.inner_objectives`) is
    named with the problem's things when it is given."""
    document = bindings()
    objectives = document.pop("objectives")
    spec = parse_problem(document)
    top = objectives_of(spec, objectives)
    other = replace(top[0], metric="ecal_barrel.other", title="Other")
    assert names(spec, (*top, other)).objective(other.label) == "Other"
    assert names(spec).objective(other.label) == other.label  # a problem alone judges nothing
