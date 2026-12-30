"""Publishing studies where k4Opt Studio shows them."""

from __future__ import annotations

import itertools
import json
import shutil
import socket
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import k4opt.run.publish
from k4opt.run.candidates import Confirmations
from k4opt.run.publish import LARGEST, MOST_DOTS, entry_of, preview
from k4opt.run.running import Running
from tests.support.geometry import MINI_COMPACT
from tests.unit.run.conftest import HITS, SAMPLE, SCAN, command
from tests.unit.run.test_confirm import NOISY, study

type Run = Callable[..., list[dict[str, Any]]]
ABOUT = "title: A study\ndescription: What it asks.\n"


def test_a_scan_and_a_search_are_published(root: Path, run: Run, tmp_path: Path) -> None:
    with (root / "m.py").open("a") as file:
        file.write(NOISY)
    run(SCAN + ABOUT, name="scan")
    run(study("constraints: [{metric: n.size, max: 3}]") + ABOUT, name="search")
    to = tmp_path / "publication"
    code, out, err = command("publish", root / "runs/scan", root / "runs/search", "--to", to)
    assert code == 0 and "warning" not in err, err
    catalog = json.loads((to / "catalog.json").read_text())
    assert catalog["format"] == "k4opt.catalog/1"
    entries = {entry["name"]: entry for entry in catalog["studies"]}
    assert set(entries) == {"scan", "search"}
    for name, entry in entries.items():
        snapshot = entry["snapshot"]["sha256"][:16]
        held = to / "studies" / entry["id"] / "snapshots" / f"{snapshot}.json"
        written = json.loads((root / "runs" / name / "results.json").read_text())
        assert json.loads(held.read_text()) == {k: v for k, v in written.items() if k != "commands"}
        assert held.name in out
    scan, search = entries["scan"], entries["search"]
    assert (scan["trials"], scan["levels"][0]["strategy"]) == (8, "scan")
    # no objectives: the first value measured, of each candidate with one, for both radii varied
    plot = scan["preview"]
    assert (plot["kind"], plot["front"], plot["axes"][0]["direction"]) == ("dots", 0, None)
    assert plot["axes"][0]["title"].startswith("hits.") and plot["points"][0]["feasible"]
    assert scan["outcomes"]["complete"] == 2 and scan["evaluators"][0]["class"] == "Hits"
    assert (scan["title"], scan["description"], scan["files"]) == ("A study", "What it asks.", [])
    assert search["objectives"] == [
        {
            "label": "n.noise",
            "title": "n.noise",
            "metric": "n.noise",
            "direction": "minimize",
            "level": 0,
        }
    ]
    assert search["constraints"][0]["max"] == 3.0 and search["preview"]["kind"] == "parameter"
    assert search["samples"] == [{"name": "g", "title": "g", "particle": "gamma"}]
    # published again, the same content is the same snapshot, and the entry is replaced
    code, _, _ = command("publish", root / "runs/search", "--to", to)
    again = json.loads((to / "catalog.json").read_text())["studies"]
    assert code == 0 and len(again) == 2
    assert len(list((to / "studies" / search["id"] / "snapshots").iterdir())) == 1
    assert {e["id"]: e["published"] for e in again}[search["id"]] == search["published"]


def test_a_study_is_only_read_and_a_place_that_cannot_be_written_is_said(
    root: Path, run: Run, tmp_path: Path
) -> None:
    run(SCAN.replace("particle: gamma", "particle: [gamma, e-]") + ABOUT, name="scan")
    study = root / "runs/scan"
    (study / "results.json").unlink()
    for each in (study, *study.rglob("*")):
        each.chmod(each.stat().st_mode & ~0o222)
    try:
        code, _, err = command("publish", study, "--to", tmp_path / "p")
        assert code == 0, err
        assert not (study / "results.json").exists()
        [entry] = json.loads((tmp_path / "p/catalog.json").read_text())["studies"]
        assert entry["samples"][0]["particle"] == "gamma, e-"
        (tmp_path / "q").write_text("")  # no folder can be made in a file, not even by root
        code, _, err = command("publish", study, "--to", tmp_path / "q/p")
        assert code == 1 and f"{tmp_path / 'q'}" in err and "Traceback" not in err
        assert not (tmp_path / "p/.lock").exists()
    finally:
        for each in (study, *study.rglob("*")):
            each.chmod(each.stat().st_mode | 0o200)


def test_what_is_no_study_or_no_catalog_is_refused(root: Path, run: Run, tmp_path: Path) -> None:
    code, _, err = command("publish", root, "--to", tmp_path / "p")
    assert code == 1 and "holds no study" in err and not (tmp_path / "p").exists()
    run(SCAN + ABOUT, name="scan")
    run(SCAN, name="bare")
    code, _, err = command(
        "publish", root / "runs/scan", root / "runs/bare", "--to", tmp_path / "p"
    )
    assert code == 1 and not (tmp_path / "p").exists()
    assert f"{root / 'runs/bare'}: give the study a title and a description to publish it" in err
    (tmp_path / "old").mkdir()
    (tmp_path / "old/study.json").write_text('{"id": "x", "format": "k4opt.study/0"}')
    code, _, err = command("publish", tmp_path / "old", "--to", tmp_path / "p")
    assert code == 1 and "was not run by this k4opt: run it again" in err and "Traceback" not in err
    (tmp_path / "q").mkdir()
    for text, said in (
        ('{"format": "other"}', "is no catalog of k4opt"),
        ('{"format": "k4opt.catalog/1"}', "is damaged"),
        *(
            (json.dumps({"format": "k4opt.catalog/1", "studies": [entry]}), "is damaged")
            for entry in (
                {"id": "a", "published": None, "snapshot": {"sha256": "0"}},
                {"id": 1, "published": "2027", "snapshot": {"sha256": "0"}},
                {"id": "a", "published": "2027", "snapshot": {}},
            )
        ),
    ):
        (tmp_path / "q" / "catalog.json").write_text(text)
        code, _, err = command("publish", root / "runs/scan", "--to", tmp_path / "q")
        assert code == 1 and said in err and "Traceback" not in err


def test_every_study_is_checked_before_the_effects_of_one_are_made(
    root: Path, run: Run, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run(SCAN + ABOUT, name="scan")
    run(SCAN + "title: A study\n", name="bare")

    def exported(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("made before every study was checked")

    monkeypatch.setattr(k4opt.run.publish, "exported", exported)
    code, _, err = command(
        "publish", root / "runs/scan", root / "runs/bare", "--to", tmp_path / "p"
    )
    assert code == 1 and "give the study a title and a description" in err, err


def test_the_publication_is_checked_before_the_effects_of_one_are_made(
    root: Path, run: Run, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run(SCAN + ABOUT, name="scan")

    def exported(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("made before the publication was checked")

    monkeypatch.setattr(k4opt.run.publish, "exported", exported)
    to = tmp_path / "p"
    to.mkdir()
    (to / "catalog.json").write_text('{"format": "other"}')
    code, _, err = command("publish", root / "runs/scan", "--to", to)
    assert code == 1 and "is no catalog of k4opt" in err, err
    assert not (to / ".lock").exists()
    (to / "catalog.json").unlink()
    (to / ".lock").write_text("{}")
    code, _, err = command("publish", root / "runs/scan", "--to", to)
    assert code == 1 and "another k4opt publish writes to" in err, err


def test_a_study_shares_the_files_it_includes_but_not_its_own_or_its_problem(
    root: Path, run: Run, tmp_path: Path
) -> None:
    (root / "base.yaml").write_text("k4opt: 1\n" + SAMPLE + HITS)
    problem = f"k4opt: 1\ngeometry: {MINI_COMPACT}\nevents_per_point: 3\ninclude: base.yaml\n"
    (root / "problem.yaml").write_text(problem)
    run("k4opt: 1\nproblem: problem.yaml\nseed: 1\n" + ABOUT, name="shared")
    code, _, err = command("publish", root / "runs/shared", "--to", tmp_path / "p")
    assert code == 0, err
    [entry] = json.loads((tmp_path / "p/catalog.json").read_text())["studies"]
    assert (entry["problem"], entry["files"]) == ("problem.yaml", ["base.yaml"])
    # one evaluation: named so, and one candidate is no plot
    assert (entry["levels"][0]["strategy"], entry["preview"]) == ("evaluation", None)


def test_a_publication_is_changed_by_one_publish_and_only_once_all_is_read(
    root: Path, run: Run, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run(SCAN + ABOUT, name="scan")
    to, study = tmp_path / "p", root / "runs/scan"
    to.mkdir()
    (to / ".lock").write_text("{}")
    code, _, err = command("publish", study, "--to", to)
    assert code == 1 and "study is in use" not in err
    assert f"another k4opt publish writes to {to}; once none does, remove {to / '.lock'}" in err
    assert [each.name for each in to.iterdir()] == [".lock"]
    (to / ".lock").unlink()
    damaged = root / "runs/damaged"
    shutil.copytree(study, damaged)
    recorded = json.loads((damaged / "study.json").read_text())
    (damaged / "study.json").write_text(json.dumps(recorded | {"document": None}))
    code, _, err = command("publish", study, damaged, "--to", to)
    assert code == 1 and f"{damaged} was not run by this k4opt" in err and "Traceback" not in err
    assert not list(to.iterdir())

    # a mistake of k4opt itself is not told as one of the study
    def failing(data: Any) -> Any:
        return data["no such key"]

    monkeypatch.setattr(k4opt.run.publish, "preview", failing)
    with pytest.raises(KeyError, match="no such key"):
        k4opt.run.publish.publish([study], to)
    assert not list(to.iterdir())


def test_a_study_whose_lock_is_there_is_refused_with_whose_it_is(
    root: Path, run: Run, tmp_path: Path
) -> None:
    run(SCAN + ABOUT, name="scan")
    study = root / "runs/scan"
    lock = study / ".lock"
    ended = subprocess.run(  # a process that ran and ended
        [sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, check=True
    )
    held = {"host": socket.gethostname(), "pid": int(ended.stdout), "started": "2027-01-01"}
    lock.write_text(json.dumps(held))
    code, _, err = command("publish", study, "--to", tmp_path / "p")
    assert code == 1 and f"k4opt run works on {study}: {lock} names process {held['pid']}" in err
    assert f", which no longer runs; publish it once that ends, or remove {lock} if" in err
    assert not (tmp_path / "p").exists()


def _stopped(root: Path, text: str, where: Callable[[Any], bool]) -> None:
    """Run ``text`` and stop it, as Ctrl-C does, before it records the candidate for which
    ``where``."""
    evaluated = Running._evaluated

    def stopping(self: Running, asked: Any, *more: Any) -> None:
        if where(asked):
            raise KeyboardInterrupt
        evaluated(self, asked, *more)

    (root / "s.yaml").write_text(text)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Running, "_evaluated", stopping)
        assert command("run", root / "s.yaml", "--workers", "inline")[0] == 1


def test_a_study_is_told_if_it_has_not_ended(root: Path, run: Run, tmp_path: Path) -> None:
    def published() -> str:
        code, _, err = command("publish", root / "runs/s", "--to", tmp_path / "p")
        assert code == 0, err
        return err

    with (root / "m.py").open("a") as file:
        file.write(NOISY)
    run(study("trials: 10", xs="1, 2, 3") + ABOUT, name="s")  # ends after its grid of 3
    assert "warning" not in published()
    shutil.rmtree(root / "runs/s")
    measured = itertools.count(1)
    _stopped(root, study(xs="1, 2, 3, 4") + ABOUT, lambda asked: next(measured) > 2)
    said = f"warning: {root / 'runs/s'} has not ended: 2 candidates measured; k4opt run on it"
    assert said in published()
    shutil.rmtree(root / "runs/s")
    confirming = study(xs="1, 2") + ABOUT
    _stopped(root, confirming, lambda asked: isinstance(asked.candidates, Confirmations))
    assert f"{root / 'runs/s'} has not ended: 2 candidates" in published()
    run(confirming, name="s")
    assert "warning" not in published()


def test_two_directories_of_one_study_are_refused(root: Path, run: Run, tmp_path: Path) -> None:
    run(SCAN + ABOUT, name="scan")
    study, copy = root / "runs/scan", root / "runs/copy"
    shutil.copytree(study, copy)
    code, _, err = command("publish", study, copy, "--to", tmp_path / "p")
    assert code == 1 and f"{study} and {copy} are the same study: publish one of them" in err
    assert not (tmp_path / "p").exists()


# --- the small plot, of results made by hand ------------------------------------------------------

ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


def marks(written: str, axes: int = 1) -> list[tuple[int, ...]]:
    """The places :func:`preview` wrote, from 0 to 4095 on each of the ``axes``."""
    pairs = zip(written[::2], written[1::2], strict=True)
    steps = [64 * ALPHABET.index(high) + ALPHABET.index(low) for high, low in pairs]
    return [tuple(steps[i : i + axes]) for i in range(0, len(steps), axes)]


def candidate(number: int, *values: float, outcome: str = "complete", **more: Any) -> Any:
    objectives = [{"value": value, "unit": "mm"} for value in values]
    return {"number": number, "outcome": outcome, "best": False, "same_as": None} | {
        "values": {"x": number},
        "objectives": objectives,
        **more,
    }


def results(candidates: list[Any], *goals: str, searched: int = 2, strategy: str = "grid") -> Any:
    return {
        "study": {"strategy": strategy},
        "objectives": [{"name": f"o{i}", "goal": goal} for i, goal in enumerate(goals)],
        "parameters": [
            {"name": name, "role": "searched", "kind": "float", "unit": None}
            for name in ("x", "y")[:searched]
        ],
        "candidates": candidates,
    }


def test_two_objectives_are_plotted_against_each_other() -> None:
    plot = preview(
        results(
            [
                candidate(0, 1, 3, best=True),
                candidate(1, 2, 2, best=True),
                candidate(2, 3, 3),
                candidate(3, 5, 1, outcome="invalid"),  # beyond what the complete ones reached
                candidate(4, 1, 3, same_as=0),
                candidate(5),  # measured nothing
            ],
            "minimize",
            "minimize",
        )
    )
    assert plot is not None and (plot["kind"], plot["front"], plot["outside"]) == ("front", 2, 1)
    assert [axis["ends"] for axis in plot["axes"]] == [[1, 3], [2, 3]]
    [points] = plot["points"]
    assert [marks(points[of], 2) for of in ("front", "feasible", "infeasible")] == [
        [(0, 4095), (2048, 0)],
        [(4095, 4095)],
        [],
    ]
    assert preview(results([candidate(0)], "minimize")) is None


def test_more_objectives_are_each_a_strip_and_the_dots_of_many_are_strips() -> None:
    plot = preview(results([candidate(n, *range(n, n + 6)) for n in range(3)], *6 * ["maximize"]))
    assert plot is not None and (plot["kind"], len(plot["axes"]), len(plot["points"])) == (
        "strips",
        5,
        5,
    )
    assert [marks(each["feasible"]) for each in plot["points"]] == 5 * [[(0,), (2048,), (4095,)]]
    for many, kind in ((MOST_DOTS, "dots"), (MOST_DOTS + 1, "strips")):
        plot = preview(results([candidate(n, n) for n in range(many)], "minimize"))
        assert plot is not None and plot["kind"] == kind


def test_a_parameter_of_choices_has_a_column_for_each() -> None:
    data = results([candidate(n, n, values={"x": "ab"[n % 2]}) for n in range(3)], "minimize")
    data["parameters"] = [
        {"name": "x", "role": "searched", "kind": "categorical", "unit": None, "values": ["a", "b"]}
    ]
    plot = preview(data)
    assert plot is not None and plot["kind"] == "parameter"
    assert [(axis["choices"], axis["ends"]) for axis in plot["axes"]] == [
        (["a", "b"], None),
        (None, [0, 2]),
    ]
    assert marks(plot["points"][0]["feasible"], 2) == [(1024, 0), (3071, 2048), (1024, 4095)]


def test_optuna_s_progress_has_a_line_of_the_best_so_far() -> None:
    values = [5, 3, 4, 1, 2]
    plot = preview(
        results([candidate(n, v) for n, v in enumerate(values)], "minimize", strategy="optuna")
    )
    assert plot is not None and plot["kind"] == "progress"
    assert [axis["title"] for axis in plot["axes"]] == ["Trial", "o0"]
    assert marks(plot["line"], 2) == [(0, 4095), (1024, 2048), (3071, 0)]


def test_a_plot_of_many_marks_is_thinned_to_its_size() -> None:
    plot = preview(
        results([candidate(n, n, -n, best=True) for n in range(3000)], "minimize", "maximize")
    )
    assert plot is not None and plot["front"] == 3000
    [points] = plot["points"]
    assert 0 < sum(map(len, points.values())) <= LARGEST
    front = marks(points["front"], 2)
    assert 100 < len(front) < 3000 and front[0] == (0, 4095) and len(set(front)) == len(front)


def test_a_nested_search_of_one_s_own_strategy_has_a_level_for_each(tmp_path: Path) -> None:
    about = {"id": "0" * 32, "name": "s", "title": "T", "description": "D", "started": "2027"}
    data = results([candidate(0, 1.0)], "minimize") | {
        "study": about | {"strategy": "mine.py:Mine"},
        "outcomes": {"complete": 1},
        "constraints": [],
    }
    inner = {"strategy": "grid", "trials": 3, "objectives": [{"name": "i", "goal": "maximize"}]}
    search = {"strategy": "mine.py:Mine", "trials": 4, "inner": inner}
    study = {
        "study": "s.yaml",
        "sources": {"s.yaml": "problem: p.yaml\n", "p.yaml": "", "shared.yaml": ""},
        "document": {},
        "search": search | {"objectives": [{"name": "o0", "goal": "minimize"}]},
    }
    entry = entry_of(data, study, tmp_path, "0" * 64, 1)
    assert entry["levels"] == [
        {"strategy": "own", "class": "Mine", "trials": 4},
        {"strategy": "grid", "class": None, "trials": 3},
    ]
    assert [(o["metric"], o["direction"], o["level"]) for o in entry["objectives"]] == [
        ("o0", "minimize", 0),
        ("i", "maximize", 1),
    ]
    assert (entry["problem"], entry["files"], entry["published"]) == (
        "p.yaml",
        ["shared.yaml"],
        None,
    )
