"""The evaluators of a problem document: sample properties and the roles of combined
evaluators (no Key4hep)."""

from __future__ import annotations

import copy
import re
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest

from k4opt.problem import ProblemConfigError, Reference, parse_problem
from k4opt.problem.config import objectives_of
from k4opt.problem.plan import Kind, evaluator_task, judged_plan, varied
from tests.support.problems import two_samples

Write = Callable[..., Path]
EXAMPLE = (
    Path(__file__).resolve().parents[3]
    / "examples"
    / "workspace"
    / "problems"
    / "cld-ecal-granularity.yaml"
)


@pytest.fixture
def write(tmp_path: Path) -> Write:
    """Write text/bytes to a file under ``tmp_path`` and return its path."""

    def _write(content: bytes | str, name: str = "problem.yaml") -> Path:
        path = tmp_path / name
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
        return path

    return _write


def reject(data: object, message: str) -> None:
    """Assert that ``data`` is refused with ``message`` (a literal fragment)."""
    with pytest.raises(ProblemConfigError, match=re.escape(message)):
        parse_problem(data)


# --- sample properties and combined evaluators ----------------------------------------------


def test_a_sample_keeps_its_properties_as_given(doc: dict[str, Any]) -> None:
    properties = {"process": "e+e- -> ZH", "cross_section": {"value": 200, "unit": "fb"}}
    doc["samples"]["gamma"] = {"properties": properties, **doc["samples"]["gamma"]}
    problem = parse_problem(doc)
    assert problem.samples["gamma"].properties == properties
    assert list(problem.samples["gamma"].stages) == ["generation", "simulation"]
    assert problem.to_dict()["samples"]["gamma"]["properties"] == properties  # type: ignore[index]
    assert parse_problem(problem.to_dict()) == problem
    without = copy.deepcopy(doc)
    del without["samples"]["gamma"]["properties"]
    assert "properties" not in parse_problem(without).to_dict()["samples"]["gamma"]  # type: ignore[index]


@pytest.mark.parametrize(
    ("properties", "message"),
    [
        ("ZH", "samples.gamma.properties: must be a mapping, got str"),
        ({"x": float("nan")}, "samples.gamma.properties.x"),
    ],
)
def test_properties_are_json_mappings(
    doc: dict[str, Any], properties: object, message: str
) -> None:
    doc["samples"]["gamma"]["properties"] = properties
    reject(doc, message)


def test_properties_alone_are_no_sample(doc: dict[str, Any]) -> None:
    doc["samples"]["gamma"] = {"properties": {"process": "ZH"}}
    reject(doc, "samples.gamma: must define its stages")


def combined(doc: dict[str, Any], roles: object, **entry: Any) -> dict[str, Any]:
    """``doc`` with two samples, ``gamma`` and ``pion``, and a combined evaluator ``sep`` with
    ``roles`` (and the keys ``entry``)."""
    doc = two_samples(doc)
    doc["evaluators"]["sep"] = {"implementation": "evaluators/separation.py:Separation"} | entry
    doc["evaluators"]["sep"]["inputs"] = roles
    return doc


SHOWER = "calo.single_particle_shower"


def test_a_role_reads_evaluations_and_stages_of_samples(doc: dict[str, Any]) -> None:
    doc = combined(
        doc,
        {
            "signal": {"sample": "gamma", "evaluator": SHOWER},
            # one item per sample, and a list of references
            "backgrounds": [
                {"samples": ["pion"], "evaluator": SHOWER},
                {"sample": "pion", "stage": "simulation"},
            ],
            "all": {"samples": ["gamma", "pion"], "evaluator": SHOWER},  # gamma in two roles
        },
    )
    problem = parse_problem(doc)
    (sep,) = [e for e in problem.evaluators if e.binding == "sep"]
    assert (sep.stage, sep.samples) == (None, ())
    assert {role: [i.label for i in items] for role, items in sep.roles.items()} == {
        "signal": [f"gamma/{SHOWER}"],
        "backgrounds": [f"pion/{SHOWER}", "pion/simulation"],
        "all": [f"gamma/{SHOWER}", f"pion/{SHOWER}"],
    }
    assert sep.roles["backgrounds"][1] == Reference("pion", stage="simulation")
    assert [i.label for i in sep.reads] == [f"gamma/{SHOWER}", f"pion/{SHOWER}", "pion/simulation"]
    # normalized: every item on its own
    assert problem.to_dict()["evaluators"]["sep"]["inputs"]["signal"] == [  # type: ignore[index]
        {"sample": "gamma", "evaluator": SHOWER}
    ]
    assert parse_problem(problem.to_dict()) == problem
    raw = [{"evaluator": "sep", "metric": "rejection", "direction": "maximize"}]
    assert objectives_of(problem, raw)[0].label == "sep/rejection"


def test_a_sample_only_a_role_reads_is_used(doc: dict[str, Any]) -> None:
    doc = combined(doc, {"events": {"sample": "pion", "stage": "simulation"}})
    doc["evaluators"][SHOWER]["samples"] = ["gamma"]
    problem = parse_problem(doc)
    assert [e.samples for e in problem.evaluators] == [("gamma",), ()]


@pytest.mark.parametrize(
    ("roles", "entry", "message"),
    [
        ({}, {}, "evaluators.sep.inputs: must name at least one input"),
        ([], {}, "evaluators.sep.inputs: must be a mapping, got list"),
        ({"signal": []}, {}, "evaluators.sep.inputs.signal: must reference at least one"),
        (
            {"signal": {"sample": "gamma"}},
            {},
            "evaluators.sep.inputs.signal: needs exactly one of 'evaluator' (its evaluation) and "
            "'stage' (its file)",
        ),
        (
            {"signal": {"evaluator": SHOWER}},
            {},
            f"evaluators.sep.inputs.signal: evaluator {SHOWER!r} measures gamma, pion; name one "
            "with sample:, or several with samples:",
        ),
        (
            {"signal": {"stage": "simulation"}},
            {},
            "evaluators.sep.inputs.signal: needs exactly one of 'sample' and 'samples'",
        ),
        (
            {"signal": {"sample": "gamma", "samples": ["pion"], "evaluator": SHOWER}},
            {},
            "evaluators.sep.inputs.signal: needs exactly one of 'sample' and 'samples'",
        ),
        (
            {"signal": {"sample": "gamma", "evaluator": SHOWER, "unit": "1"}},
            {},
            "evaluators.sep.inputs.signal: unknown key(s) ['unit']",
        ),
        (
            {"signal": {"samples": [], "evaluator": SHOWER}},
            {},
            "evaluators.sep.inputs.signal.samples: must list at least one sample",
        ),
        (
            {"signal": [{"sample": "gamma", "evaluator": SHOWER}, "gamma"]},
            {},
            "evaluators.sep.inputs.signal[1]: must be a mapping, got str",
        ),
        (
            {"signal": {"samples": ["gamma", "gamma"], "evaluator": SHOWER}},
            {},
            f"evaluators.sep.inputs.signal: gamma/{SHOWER} is given twice to this input, so the "
            "evaluator would read it twice; give it once",
        ),
        (
            {"signal": {"sample": "neutron", "evaluator": SHOWER}},
            {},
            "evaluators.sep.inputs.signal: the problem has no sample 'neutron'; its samples are "
            "gamma, pion",
        ),
        (
            {"signal": {"sample": "gamma", "evaluator": "calo.other"}},
            {},
            "evaluators.sep.inputs.signal: the problem has no evaluator 'calo.other'",
        ),
        (
            {"signal": {"sample": "gamma", "evaluator": "sep"}},
            {},
            "evaluators.sep.inputs.signal: evaluator 'sep' measures the candidate, not a sample; "
            "remove sample: or samples:",
        ),
        (
            {"signal": {"evaluator": "sep"}},
            {},
            "evaluators: evaluators read each other in a circle: sep -> sep",
        ),
        (
            {"signal": {"sample": "gamma", "stage": "analysis"}},
            {},
            "evaluators.sep.inputs.signal.stage: must be one of ['generation', 'simulation', "
            "'reconstruction']",
        ),
        (
            {"signal": {"sample": "gamma", "stage": "generation"}},
            {},
            "evaluators.sep.inputs.signal: gamma/generation is fired inside "
            "samples.gamma.simulation and makes no file of its own; read "
            "samples.gamma.simulation instead",
        ),
        (
            {"signal": {"sample": "gamma", "evaluator": SHOWER}},
            {"stage": "simulation"},
            "evaluators.sep: an evaluator with inputs: measures the candidate, so it takes no "
            "stage; its inputs name what it reads",
        ),
        (
            {"signal": {"sample": "gamma", "evaluator": SHOWER}},
            {"samples": ["gamma"]},
            "so it takes no samples",
        ),
        (
            {"signal": {"sample": "gamma", "evaluator": SHOWER}},
            {"collections": {"hits": "X"}},
            "evaluators.sep.collections: collections are read from the file of the stage the "
            "evaluator, or an input of it, reads",
        ),
    ],
)
def test_role_errors(doc: dict[str, Any], roles: object, entry: Any, message: str) -> None:
    reject(combined(doc, roles, **entry), message)


def chained(doc: dict[str, Any]) -> dict[str, Any]:
    """``doc`` with ``score``, which reads ``merit``, which reads ``sep``, in that order."""
    doc = combined(doc, {"signal": {"sample": "gamma", "evaluator": SHOWER}})
    sep = doc["evaluators"].pop("sep")
    for name, reads in (("score", "merit"), ("merit", "sep")):
        doc["evaluators"][name] = {"inputs": {"of": {"evaluator": reads}}}
    doc["evaluators"]["sep"] = sep
    return doc


def test_a_role_reads_evaluations_of_the_candidate_to_any_depth(doc: dict[str, Any]) -> None:
    doc = chained(doc)
    doc["parameters"]["efficiency"] = {
        "type": "continuous",
        "targets": {"evaluators": {"sep": "efficiency"}},
    }
    problem = parse_problem(doc)
    assert parse_problem(problem.to_dict()) == problem
    planned = [
        task.id.label for task in judged_plan(problem).of(Kind.EVALUATOR) if task.id.sample is None
    ]
    assert planned == ["sep", "merit", "score"]  # each after what it reads
    reach = varied(problem.samples, problem.evaluators, problem.parameters)
    assert all("efficiency" in reach[evaluator_task(name)] for name in planned)
    assert "efficiency" not in reach[evaluator_task(SHOWER, "gamma")]


def test_a_reference_to_a_stage_names_its_sample() -> None:
    assert Reference(evaluator="sep").label == "sep"
    with pytest.raises(ProblemConfigError, match="the stage simulation names its sample"):
        Reference(stage="simulation")


def test_evaluators_that_read_each_other_are_refused_with_the_circle(doc: dict[str, Any]) -> None:
    doc = chained(doc)
    doc["evaluators"]["sep"]["inputs"]["back"] = {"evaluator": "score"}
    with pytest.raises(ProblemConfigError, match="read each other in a circle") as refused:
        parse_problem(doc)
    circle = str(refused.value).rpartition(": ")[2].split(" -> ")
    reads = {("score", "merit"), ("merit", "sep"), ("sep", "score")}
    assert set(pairwise(circle)) == reads


def test_a_role_reads_an_evaluation_of_a_sample_its_evaluator_measures(
    doc: dict[str, Any],
) -> None:
    doc = combined(doc, {"signal": {"sample": "pion", "evaluator": SHOWER}})
    doc["evaluators"][SHOWER]["samples"] = ["gamma"]
    doc["evaluators"]["calo.other"] = {"stage": "simulation", "samples": ["pion"]}
    reject(
        doc,
        f"evaluators.sep.inputs.signal: evaluator {SHOWER!r} does not measure 'pion'; it measures "
        "gamma",
    )


def test_a_role_reads_a_stage_its_sample_defines(doc: dict[str, Any]) -> None:
    doc = combined(doc, {"events": {"sample": "pion", "stage": "generation"}})
    doc["samples"]["pion"]["generation"] = {"file": "pion.root"}
    assert parse_problem(doc)  # a file: it is read
    doc["evaluators"][SHOWER]["samples"] = ["gamma"]
    del doc["samples"]["pion"]["simulation"]
    doc["evaluators"]["sep"]["inputs"] = {"events": {"sample": "pion", "stage": "simulation"}}
    reject(
        doc,
        "evaluators.sep.inputs.events: sample pion defines no simulation stage; add "
        "samples.pion.simulation",
    )
