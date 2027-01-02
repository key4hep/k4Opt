"""results.json: everything of a study in one file, as k4Opt Studio reads it."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from k4opt.run.commands import commands_of
from k4opt.run.export import _measured, _parameters, _places
from tests.unit.run.conftest import CLASSES, ONE, SCAN, command, results, workspace
from tests.unit.run.test_confirm import NOISY, study
from tests.unit.run.test_inner import CUT, nested
from tests.unit.run.test_publish import published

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
    assert {each["kind"] for each in first["tasks"]} == {"stage", "measurement"}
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


STUDIO = Path(__file__).parents[3] / "studio" / "tests"
RECORDS = {
    "results": ("", "study", "parameters[]", "objectives[]", "constraints[]", "candidates[]"),
    "software": ("", "k4opt", "key4hep", "system", "rerun", "packages[]"),
    "commands": ("", "commands[]"),
    "catalog": ("", "studies[]", "studies[].outcomes", "studies[].snapshot", "studies[].samples[]"),
}
"""The records of each file Studio reads whose keys are compared, by where they are."""
CANDIDATE_RECORDS = ("candidates[].measured[]", "candidates[].tasks[]", "candidates[].objectives[]")
"""The records of each candidate of a results.json whose keys are compared too."""


def records(data: Any, at: str) -> list[dict[str, Any]]:
    """The records at ``at`` in ``data``: ``a.b[]`` stands for each element of the list a.b."""
    found = [data]
    for part in filter(None, at.split(".")):
        name = part.removesuffix("[]")
        found = [each.get(name) for each in found if isinstance(each, dict)]
        if part.endswith("[]"):
            found = [x for each in found for x in each or ()]
    return [each for each in found if isinstance(each, dict)]


def kind(value: Any) -> str:
    return (
        "number"
        if isinstance(value, int | float) and not isinstance(value, bool)
        else (type(value).__name__)
    )


@pytest.fixture(scope="module")
def written(tmp_path_factory: pytest.TempPathFactory) -> dict[str, list[Any]]:
    """What k4opt writes of a scan, a search with its confirmation and a search inside each
    candidate: each results.json, a software sheet and the commands."""
    with pytest.MonkeyPatch.context() as monkeypatch:
        root = workspace(tmp_path_factory.mktemp("written"), monkeypatch)
        (root / "m.py").write_text(CLASSES + NOISY + CUT)
        titled = "title: A scan\ndescription: Of two\ntopics: [tracking]\n" + SCAN.replace(
            "r: {sets:", "r: {title: Radius, sets:"
        )
        search = study(
            "constraints: [{metric: n.size, max: 3}]",
            objectives="[{minimize: n.noise, title: Noise}]",
        )
        for name, text in (("scan", titled), ("search", search), ("nested", nested())):
            results(root, text, name=name)
        to = root.parent / "published"
        assert command("publish", root / "runs/scan", "--to", to)[0] == 0
        exports = [
            json.loads((root / "runs" / n / "results.json").read_text())
            for n in ("scan", "search", "nested")
        ]
        return {
            "results": exports,
            "software": [published(to)[1]],
            "catalog": [json.loads((to / "catalog.json").read_text())],
            "commands": [commands_of(root / "runs/scan")],
        }


@pytest.mark.parametrize(
    ("name", "kind_of"),
    [
        *(
            (f"fixtures/{n}.json", "results")
            for n in ("grid", "synthetic", "quickstart", "nested", "confirmed")
        ),
        ("software.json", "software"),
        ("commands.json", "commands"),
        ("catalog.json", "catalog"),
    ],
)
def test_the_files_studio_is_tested_with_are_as_k4opt_writes_them(
    written: dict[str, list[Any]], name: str, kind_of: str
) -> None:
    fixture = json.loads((STUDIO / name).read_text())
    problems = set()
    for where in RECORDS[kind_of] + (CANDIDATE_RECORDS if kind_of == "results" else ()):
        real = [each for data in written[kind_of] for each in records(data, where)]
        kinds: dict[str, set[str]] = {}
        for each in real:
            for key, value in each.items():
                kinds.setdefault(key, set()).add(kind(value))
        always = set.intersection(*(set(each) for each in real)) if real else set()
        for each in records(fixture, where):
            problems |= {f"{where}.{key}: not written" for key in set(each) - set(kinds)}
            problems |= {f"{where}.{key}: missing" for key in always - set(each)}
            problems |= {
                f"{where}.{key}: a {kind(value)}"
                for key, value in each.items()
                if value is not None
                and key in kinds
                and kinds[key] - {"NoneType"}
                and kind(value) not in kinds[key]
            }
    assert not problems, "\n".join(sorted(problems))
