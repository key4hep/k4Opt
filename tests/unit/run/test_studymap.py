"""The map of a study in results.json: its tasks named as the records of the candidates name them.

``K4OPT_STUDIO_FIXTURES=1 python -m pytest tests/unit/run/test_studymap.py`` writes the results.json
of both studies into studio/tests/fixtures (mapped-scan.json, mapped-nested.json), which Studio's
tests read.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tests.unit.run.conftest import RADIUS, SCAN
from tests.unit.run.test_files import EVENTS, FILES
from tests.unit.run.test_inner import CUT, nested

type Run = Callable[..., list[dict[str, Any]]]

FIXTURES = Path(__file__).parents[3] / "studio" / "tests" / "fixtures"


def exported(root: Path, fixture: str) -> dict[str, Any]:
    """The results.json of the study ``a``, kept as the fixture ``fixture`` of Studio if asked."""
    text = (root / "runs" / "a" / "results.json").read_text()
    if fixture and os.environ.get("K4OPT_STUDIO_FIXTURES"):
        (FIXTURES / fixture).write_text(text.replace(str(root), "/space"))
    found: dict[str, Any] = json.loads(text)
    return found


def by_id(found: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {node["id"]: node for node in found["map"]["nodes"]}


def edges(found: dict[str, Any], kind: str) -> set[tuple[str, str]]:
    return {(e["source"], e["target"]) for e in found["map"]["edges"] if e["kind"] == kind}


def test_a_scan(root: Path, run: Run) -> None:
    run(SCAN)
    found = exported(root, "mapped-scan.json")
    study = found["map"]
    assert study["levels"] == [{"level": 0, "searches": ["r", "t"], "trials": 8}]
    nodes = by_id(found)
    assert set(nodes) == {
        "parameter:r",
        "parameter:t",
        "0/geometry",
        *(f"0/g_{i}/{stage}" for i in (1, 2) for stage in ("generation", "simulation")),
        "0/hits.1",
        "0/hits.2",
    }
    assert nodes["0/g_1/generation"]["inside"] == "0/g_1/simulation"
    assert nodes["0/g_1/simulation"] | {"seed": 0} == {
        "id": "0/g_1/simulation",
        "kind": "stage",
        "level": 0,
        "sample": "g_1",
        "name": "simulation",
        "fresh": 0,  # the radius changes the detector it simulates
        "events": 3,
        "seed": 0,
    }
    assert nodes["0/hits.1"]["name"] == "hits" and nodes["0/hits.1"]["sample"] == "g_1"
    assert edges(found, "sets") == {
        ("parameter:r", "0/geometry"),
        ("parameter:t", "0/hits.1"),
        ("parameter:t", "0/hits.2"),
    }
    assert ("0/g_1/simulation", "0/hits.1") in edges(found, "reads")
    assert study["alike"] == [["g_1", "g_2"]]
    assert study["samples"]["g_2"]["of"] == "g"
    assert study["samples"]["g_2"]["generation"]["particle"] == "gamma"
    assert study["geometry"]["file"].endswith(".xml")
    [metric] = study["measurements"]["hits"]["metrics"]
    assert metric == {"metric": "count", "unit": "1", "about": "hits per event"}
    assert study["measurements"]["hits"]["class"] == "Hits"
    for candidate in found["candidates"]:
        assert {f"0/{task['label']}" for task in candidate["tasks"]} <= set(nodes)


def test_the_record_of_each_candidate(root: Path, run: Run) -> None:
    lines = run(SCAN)
    found = exported(root, "")
    for line, candidate in zip(lines, found["candidates"], strict=True):
        summary = root / "runs" / "a" / "candidates" / f"{line['candidate']:06}" / "summary.json"
        assert candidate["record"] == {
            "id": json.loads(summary.read_text())["id"],
            "sha256": hashlib.sha256(summary.read_bytes()).hexdigest(),
        }


def test_a_search_inside_each_candidate(root: Path, run: Run) -> None:
    with (root / "m.py").open("a") as file:
        file.write(CUT)
    run(nested())
    found = exported(root, "mapped-nested.json")
    study = found["map"]
    assert study["levels"] == [
        {"level": 0, "searches": ["r"], "trials": 2},
        {"level": 1, "searches": ["t"], "trials": 3},
    ]
    nodes = by_id(found)
    assert nodes["parameter:t"]["level"] == 1
    assert nodes["1/choice:t"] == {
        "id": "1/choice:t",
        "kind": "choice",
        "level": 1,
        "name": "it.miss",
        "measurement": "it",
        "metric": "miss",
        "unit": "GeV",
        "direction": "minimize",
        "within": [],
        "chooses": ["t"],
    }
    assert nodes["0/objective:it.miss"]["sample"] == "g"
    # the cut is chosen inside for the candidate above; the events of the search inside are made
    # once for each candidate above, whatever the cut
    assert ("1/choice:t", "0/it") in edges(found, "sets")
    assert ("parameter:t", "1/it") in edges(found, "sets")
    assert ("parameter:r", "1/geometry") in edges(found, "sets")
    assert nodes["1/g/simulation"]["fresh"] == 0 and nodes["1/it"]["fresh"] == 1
    assert edges(found, "measures") == {("0/it", "0/objective:it.miss"), ("1/it", "1/choice:t")}
    [what] = [e["what"] for e in study["edges"] if e["source"] == "parameter:r"][:1]
    assert what == RADIUS
    for candidate in found["candidates"]:
        assert {f"0/{task['label']}" for task in candidate["tasks"]} <= set(nodes)
        for inner in candidate["inner"]["candidates"]:
            labels = {task["label"] for task in inner["tasks"]}
            assert labels and {f"1/{label}" for label in labels} <= set(nodes)
    second = found["candidates"][1]["inner"]["candidates"][1]
    assert {task["label"]: task["reused"] for task in second["tasks"]}["g/simulation"]


def test_a_study_of_files_holds_no_path_of_where_it_ran(root: Path, run: Run) -> None:
    (root / "a.root").write_text(EVENTS)
    with (root / "m.py").open("a") as file:
        file.write("\n\nclass Bare(Hits):\n    pass\n")  # no text of its own
    [line] = run(FILES.replace("m.py:Hits", "m.py:Bare"))
    assert line["outcome"] == "complete", line["why"]
    found = exported(root, "")
    assert found["map"]["geometry"] == {"file": "no detector"}
    assert str(root) not in json.dumps(found["map"])
    assert found["map"]["measurements"]["hits"]["about"] is None
