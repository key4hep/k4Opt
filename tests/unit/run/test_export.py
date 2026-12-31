"""results.json: everything of a study in one file, as k4Opt Studio reads it."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from k4opt.run.export import _measured, _parameters, _places
from tests.unit.run.conftest import ONE, SCAN
from tests.unit.run.test_confirm import NOISY, study
from tests.unit.run.test_inner import CUT, nested

type Run = Callable[..., list[dict[str, Any]]]


def exported(root: Path, name: str = "a") -> dict[str, Any]:
    found: dict[str, Any] = json.loads((root / "runs" / name / "results.json").read_text())
    return found


def test_a_scan(root: Path, run: Run) -> None:
    lines = run(SCAN)
    found = exported(root)
    assert found["format"] == "k4opt.results/1"
    assert found["study"]["kind"] == "scan" and found["study"]["events"] == {"g": 3}
    parameters = {each["name"]: each for each in found["parameters"]}
    assert parameters["r"] | {"title": None} == {
        "name": "r",
        "title": None,
        "unit": "mm",
        "role": "searched",
        "level": 0,
        "kind": "number",
        "values": [390.0, 410.0],
        "range": None,
        "step": None,
        "value": None,
    }
    assert parameters["t"]["unit"] == "keV" and parameters["t"]["values"][1] == 1000000.0
    assert [c["number"] for c in found["candidates"]] == [line["candidate"] for line in lines]
    first = found["candidates"][0]
    assert first["values"] == {"r": 390.0, "t": 70.0}
    names = [each["name"] for each in first["measured"]]
    assert names == ["hits.count at energy: 1 GeV", "hits.count at energy: 2 GeV"]
    assert {each["kind"] for each in first["tasks"]} == {"stage", "evaluation"}
    assert found["outcomes"] == {"complete": 2, "inconclusive": 2, "invalid": 2, "failed": 2}


def test_a_search_with_its_confirmation(root: Path, run: Run) -> None:
    with (root / "m.py").open("a") as file:
        file.write(NOISY)
    run(study("constraints: [{metric: n.size, max: 3}]"))
    found = exported(root)
    assert found["objectives"] == [
        {"name": "n.noise", "title": None, "unit": "1", "goal": "minimize"}
    ]
    assert found["constraints"] == [{"name": "n.size", "unit": "1", "min": None, "max": 3.0}]
    [best] = [c for c in found["candidates"] if c["best"]]
    assert best["confirmed"]["round"] == 1 and best["confirmed"]["limits"][0]["goal"] == "max 3"
    assert best["limits"][0]["value"] == best["values"]["x"]


def test_a_search_inside_each_candidate(root: Path, run: Run) -> None:
    with (root / "m.py").open("a") as file:
        file.write(CUT)
    run(nested())
    found = exported(root)
    roles = {p["name"]: (p["role"], p["level"]) for p in found["parameters"]}
    assert roles == {"r": ("searched", 0), "t": ("tuned", 1)}
    second = found["candidates"][1]
    assert second["selected"] == 3 and len(second["inner"]["candidates"]) == 3
    assert second["inner"]["objectives"][0]["goal"] == "minimize"
    assert all(each["tasks"] for each in second["inner"]["candidates"])  # what ran for each


def test_a_value_has_the_same_name_in_every_candidate() -> None:
    def line(*energies: str) -> dict[str, Any]:
        values = [{"at": {"energy": energy}, "value": 1.0} for energy in energies]
        metrics = {"count": {"unit": "1", "values": values}}
        return {
            "measured": {"hits": {"measurement": "hits", "outcome": "valid", "metrics": metrics}}
        }

    lines = [line("1 GeV", "2 GeV"), line("1 GeV")]  # the second could not measure at 2 GeV
    [found] = _measured(lines[1], _places(lines))
    assert found["name"] == "hits.count at energy: 1 GeV"


def test_a_formula_has_the_unit_of_its_values() -> None:
    document = {"parameters": {"r": {}, "gap": {"formula": "405 mm - r"}}}
    levels = [{"r": ["390 mm", "400 mm"]}]
    found = {each["name"]: each for each in _parameters(document, levels, {"gap": "15 mm"})}
    assert (found["gap"]["unit"], found["gap"]["kind"], found["gap"]["role"]) == (
        "mm",
        "number",
        "formula",
    )


def test_a_range_with_steps_has_its_step() -> None:
    document = {"parameters": {"r": {}}}
    levels = [{"r": {"min": "39 cm", "max": "41 cm", "step": "10 mm"}}]
    [r] = _parameters(document, levels, {})
    assert (r["unit"], r["range"], r["step"]) == ("cm", [39.0, 41.0], 1.0)


def test_the_files_a_study_names_are_among_its_sources(root: Path, run: Run) -> None:
    """With their SHA-256, as the study kept them; the code of its classes is in the map."""
    (root / "cuts.txt").write_bytes(b"1\r\n")
    run(ONE.replace("{events: g}", "{events: g, table: {file: cuts.txt}}"))
    sources = {each["name"]: each["sha256"] for each in exported(root)["study"]["sources"]}
    assert sources == {
        "a.yaml": hashlib.sha256((root / "a.yaml").read_text().encode()).hexdigest(),
        "cuts.txt": hashlib.sha256(b"1\r\n").hexdigest(),
    }
