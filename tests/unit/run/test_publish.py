"""Publishing studies where k4Opt Studio shows them."""

from __future__ import annotations

import hashlib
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

import k4opt
import k4opt.run.publish
from k4opt.revision import code_identity
from k4opt.run.candidates import Confirmations
from k4opt.run.private import (
    KEYED,
    PATHS_READ,
    WITHHELD,
    SecretError,
    cleaned,
    private_paths,
    without_paths,
)
from k4opt.run.publish import (
    MOST_DOTS,
    PLOT_LARGEST,
    PublicationError,
    _apart,
    _commands,
    _content,
    _write_once,
    entry_of,
    preview,
)
from k4opt.run.running import Running
from k4opt.run.sheet import FilesError, Offered, _detector, _in_home, checked, public_name
from k4opt.software.keep import Store
from tests.support.geometry import MINI_COMPACT
from tests.unit.run.conftest import HITS, ONE, SAMPLE, SCAN, command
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
        written = {k: v for k, v in written.items() if k != "commands"}
        assert json.loads(held.read_text()) == cleaned(written, "results", print)
        assert held.name in out
    scan, search = entries["scan"], entries["search"]
    assert (scan["trials"], scan["levels"][0]["strategy"]) == (8, "scan")
    # no objectives: the first value measured, of each candidate with one, for both radii varied
    plot = scan["preview"]
    assert (plot["kind"], plot["front"], plot["axes"][0]["direction"]) == ("dots", 0, None)
    assert plot["axes"][0]["title"].startswith("hits.") and plot["points"][0]["feasible"]
    assert scan["outcomes"]["complete"] == 2 and scan["measurements"][0]["class"] == "Hits"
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


def test_publish_says_what_it_published(root: Path, run: Run, tmp_path: Path) -> None:
    run(SCAN + ABOUT, name="scan")
    to = tmp_path / "p"
    code, out, err = command("publish", root / "runs/scan", "--to", to, "--json")
    assert code == 0, err
    [said] = json.loads(out)["published"]
    [entry] = json.loads((to / "catalog.json").read_text())["studies"]
    sheet = f"studies/{entry['id']}/software/{entry['software']['sha256'][:16]}.json"
    assert said["sheet"] == sheet and (to / sheet).is_file() and said["new"]
    assert said["outcomes"] == {"complete": 2, "inconclusive": 2, "invalid": 2, "failed": 2}
    assert said["files"] == [] and said["commands"] and said["withheld"] == []
    assert "the study file" in said["missing"]
    code, out, _ = command("publish", root / "runs/scan", "--to", to, "--files")
    lines = out.splitlines()
    assert lines[0] == f"published {root / 'runs/scan'}: A study"
    assert lines[1] == "  candidates: 2 complete, 2 inconclusive, 2 invalid, 2 failed"
    assert lines[2] == f"  snapshot:   {said['snapshot']}, unchanged"  # the same results
    assert lines[4].startswith("  files:      scan.yaml, m.py, ") and lines[4].endswith(" more")
    assert lines[5] == "  commands:   to run each candidate again"
    assert lines[-1] == f"  Studio:     in the catalog of {to}, as ?study={entry['id']}"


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
    (tmp_path / "other").mkdir()
    (tmp_path / "other/study.json").write_text('{"id": "x", "format": "k4opt.study/0"}')
    code, _, err = command("publish", tmp_path / "other", "--to", tmp_path / "p")
    said = f"{tmp_path / 'other'} was not run by this k4opt: start it again with another --output"
    assert code == 1 and err == f"k4opt: error: {said}\n"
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
        ('{"format": "k4opt.catalog/1", "studies": [1]}', "is damaged"),
        ("{", "catalog.json cannot be read: Expecting property name"),
        ("[]", "is no catalog of k4opt"),
    ):
        (tmp_path / "q" / "catalog.json").write_text(text)
        code, _, err = command("publish", root / "runs/scan", "--to", tmp_path / "q")
        [error] = [line for line in err.splitlines() if line.startswith("k4opt: error: ")]
        assert code == 1 and said in error and err.endswith(error + "\n"), err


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
    problem = f"k4opt: 1\ngeometry: {MINI_COMPACT}\nevents_per_point: 3\ninclude: ./base.yaml\n"
    (root / "problem.yaml").write_text(problem)
    run("k4opt: 1\nproblem: ./problem.yaml\nseed: 1\n" + ABOUT, name="shared")
    # each file by its path from the workspace, as the Hub names it
    written = json.loads((root / "runs/shared/results.json").read_text())
    names = {each["name"] for each in written["study"]["sources"]}
    assert {"problem.yaml", "base.yaml"} <= names and not any(n.startswith("./") for n in names)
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
    lock = to / ".lock"
    said = f"another k4opt publish writes to {to}: {lock} names an unknown process (the file"
    assert said in err and f"; once none does, remove {lock}" in err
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
    assert code == 1 and f"{study} is locked: {lock} names process {held['pid']}" in err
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
    said = f"warning: {root / 'runs/s'} has not ended: 2 candidates run; k4opt run on it"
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
    assert 0 < sum(map(len, points.values())) <= PLOT_LARGEST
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


PLOTTED = """

class Plotted(Measurement):
    c = Collection("SimTrackerHit", default="InnerTrackerBarrelCollection")
    events = Events("simulation", c)
    count = Metric("1", "hits per event")
    plot = Artifact("the hits")
    log = Artifact("what it did")
    how: str = Setting(default="plain")

    def measure(self):
        (self.workdir / "plot.txt").write_text(f"hits of {len(self.events)} events")
        (self.workdir / "log.txt").write_text("logged in with ghp_" + "a" * 36)
        if self.how == "secret" and self.events.at("energy", "GeV") == 2:
            self.inconclusive("the server said token=ghp_" + "b" * 36)
        return {"count": Value.mean([len(e.c) for e in self.events]), "plot": "plot.txt",
                "log": "log.txt"}
"""


def plotted(root: Path, how: str = "plain") -> str:
    with (root / "m.py").open("a") as file:
        file.write(PLOTTED)
    return ONE.replace(
        "'m.py:Hits', with: {events: g}", f"'m.py:Plotted', with: {{events: g, how: {how}}}"
    )


def published(to: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """The only entry of the catalog in ``to``, and its software sheet."""
    [entry] = json.loads((to / "catalog.json").read_text())["studies"]
    sheet = to / "studies" / entry["id"] / "software" / f"{entry['software']['sha256'][:16]}.json"
    return entry, json.loads(sheet.read_text())


def everything(to: Path) -> str:
    return "".join(p.read_text(errors="replace") for p in sorted(to.rglob("*")) if p.is_file())


def test_the_software_sheet_says_what_the_study_ran_on(
    root: Path, run: Run, tmp_path: Path
) -> None:
    run(SCAN + ABOUT, name="scan")
    to = tmp_path / "p"
    code, _, err = command("publish", root / "runs/scan", "--to", to)
    assert code == 0, err
    entry, sheet = published(to)
    assert sheet["format"] == "k4opt.software/1" and sheet["study"] == entry["id"]
    assert sheet["snapshot"] == entry["snapshot"]["sha256"]
    # the commit of k4opt's checkout, none where git does not know it (not its owner, no git)
    git = code_identity()["git"]
    assert isinstance(git, dict) or git is None
    commit, changed = (git["commit"], git["dirty"]) if git else (None, None)
    assert sheet["k4opt"] == {"version": k4opt.__version__, "commit": commit, "changed": changed}
    assert {"kind", "release", "date", "platform", "label"} <= set(sheet["key4hep"])
    assert entry["key4hep"] == {k: v for k, v in sheet["key4hep"].items() if k != "release"}
    assert all(set(each) == {"name", "version"} for each in sheet["packages"])
    assert set(sheet["system"]) == {"os", "architecture", "glibc"}
    assert sheet["files"] == [] and sheet["withheld"] == []
    rerun = sheet["rerun"]
    assert not rerun["ready"] and "the measurement classes of the study" in rerun["missing"]
    assert "the study file" in rerun["missing"]  # published without --files
    assert "the detector files" in rerun["missing"]  # the test's detector is none of Key4hep's
    text = everything(to)
    assert str(tmp_path) not in text and str(Path.home()) + "/" not in text


def test_classes_of_one_file_name_in_two_folders_are_each_published(
    root: Path, run: Run, tmp_path: Path
) -> None:
    for folder in ("a", "b"):
        (root / folder).mkdir()
        (root / folder / "m.py").write_text((root / "m.py").read_text() + f"# {folder}\n")
    two = "".join(
        f"  hits_{each}: {{use: '{each}/m.py:Hits', with: {{events: g}}}}\n" for each in "ab"
    )
    run(ONE.replace(HITS, f"measurements:\n{two}") + ABOUT, name="two")
    to = tmp_path / "p"
    code, _, err = command("publish", root / "runs/two", "--to", to, "--files")
    assert code == 0, err
    entry, sheet = published(to)
    for folder in ("a", "b"):
        [each] = [f for f in sheet["files"] if f["name"] == f"{folder}/m.py"]
        data = (to / "studies" / entry["id"] / "files" / each["sha256"][:16]).read_text()
        assert data.endswith(f"# {folder}\n")


def test_approved_files_are_published_by_their_checksums(
    root: Path, run: Run, tmp_path: Path
) -> None:
    run(plotted(root) + ABOUT, name="one")
    to = tmp_path / "p"
    code, _, err = command(
        "publish", root / "runs/one", "--to", to, "--files", "--artifact", "hits.plot"
    )
    assert code == 0, err
    entry, sheet = published(to)
    files = {(each["role"], each["name"]): each for each in sheet["files"]}
    assert {("study", "one.yaml"), ("class", "m.py"), ("artifact", "plot.txt")} <= set(files)
    assert any(role == "detector" and name.endswith(".xml") for role, name in files)
    for each in sheet["files"]:
        data = (to / "studies" / entry["id"] / "files" / each["sha256"][:16]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == each["sha256"] and len(data) == each["bytes"]
    plots = [each for each in sheet["files"] if each["role"] == "artifact"]
    assert [(p["candidate"], p["measurement"]) for p in plots] == [([1], "hits.plot")] * 2
    assert (root / "one.yaml").read_bytes() in {
        p.read_bytes() for p in (to / "studies" / entry["id"] / "files").iterdir()
    }
    assert "the measurement classes of the study" not in sheet["rerun"]["missing"]
    assert "the study file" not in sheet["rerun"]["missing"]
    assert "the detector files" not in sheet["rerun"]["missing"]
    # an artifact that does not exist, or a measurement the study does not have
    code, _, err = command("publish", root / "runs/one", "--to", to, "--artifact", "x")
    assert code == 1 and "has no measurement x" in err
    code, _, err = command("publish", root / "runs/one", "--to", to, "--artifact", "hits.none")
    assert code == 0 and "no candidate wrote such a file" in err


def test_a_file_outside_the_study_is_published_only_if_named(
    root: Path, run: Run, tmp_path: Path
) -> None:
    run(plotted(root) + ABOUT, name="one")
    outside = root.parent / "outside.txt"
    outside.write_text("a file of the machine, not of the study")
    for plot in (root / "runs/one/candidates").rglob("plot.txt"):  # as if moved there
        plot.unlink()
        plot.symlink_to(outside)
    to = tmp_path / "p"
    code, _, err = command("publish", root / "runs/one", "--to", to, "--artifact", "hits.plot")
    assert code == 0 and "lies outside the study; name it with --file" in err
    assert published(to)[1]["files"] == []
    code, _, err = command("publish", root / "runs/one", "--to", to, "--file", outside)
    assert code == 0, err
    entry, sheet = published(to)
    [file] = sheet["files"]
    assert (file["name"], file["role"], file["candidate"]) == ("outside.txt", "file", None)
    assert (to / "studies" / entry["id"] / "files" / file["sha256"][:16]).read_bytes() == (
        outside.read_bytes()
    )
    code, _, err = command("publish", root / "runs/one", "--to", to, "--file", root / "none")
    assert code == 1 and "is no file" in err


def test_files_beyond_the_limit_are_refused_unless_allowed(
    root: Path, run: Run, tmp_path: Path
) -> None:
    run(SCAN + ABOUT, name="scan")
    large = tmp_path / "large.bin"
    large.write_bytes(b"0" * 10_000_001)
    to = tmp_path / "p"
    code, _, err = command("publish", root / "runs/scan", "--to", to, "--file", large)
    assert code == 1 and "more than 10 MB" in err and "--include-large" in err
    assert not to.exists()
    code, _, err = command(
        "publish", root / "runs/scan", "--to", to, "--file", large, "--include-large"
    )
    assert code == 0, err
    assert published(to)[1]["files"][0]["bytes"] == 10_000_001


def test_a_secret_is_withheld_and_said(root: Path, run: Run, tmp_path: Path) -> None:
    run(plotted(root, "secret") + ABOUT, name="one")
    to = tmp_path / "p"
    code, out, err = command("publish", root / "runs/one", "--to", to, "--artifact", "hits")
    assert code == 0, err
    entry, sheet = published(to)
    assert (
        "  withheld:   results.candidates[0].why looks like it holds a GitHub token: published as "
        "a note saying so\n"
    ) in out
    assert "  withheld:   log.txt is not published: it looks like it holds a GitHub token\n" in out
    assert "ghp_" not in everything(to)
    snapshot = (
        to / "studies" / entry["id"] / "snapshots" / f"{entry['snapshot']['sha256'][:16]}.json"
    )
    [candidate] = json.loads(snapshot.read_text())["candidates"]
    assert candidate["why"] == WITHHELD.format(what="a GitHub token")
    assert "results.candidates[0].why" in sheet["withheld"] and "log.txt" in sheet["withheld"]
    assert [each["name"] for each in sheet["files"]] == ["plot.txt"]  # of the 1 GeV point


def test_what_cannot_be_withheld_stops_the_publication() -> None:
    told: list[str] = []
    data = {"candidates": [{"why": "key AKIAABCDEFGHIJKLMNOP"}], "title": "AKIAABCDEFGHIJKLMNOP"}
    with pytest.raises(SecretError, match=r"results\.title looks like it holds an AWS access key"):
        cleaned(data, "results", told.append)
    assert told == ["results.candidates[0].why looks like it holds an AWS access key"]
    # a value under a key that names a credential, which no text of it says alone
    told.clear()
    setting = {"measurements": {"n": {"settings": {"password": "hunter2", "token": "${HF_TOKEN}"}}}}
    with pytest.raises(SecretError, match=r"results\.measurements\.n\.settings\.password looks"):
        cleaned(setting, "results", told.append)
    assert told == []
    said = {"candidates": [{"why": {"api_key": "hunter2", "events": 3}}]}
    assert cleaned(said, "results", told.append) == {
        "candidates": [{"why": {"api_key": WITHHELD.format(what=KEYED), "events": 3}}]
    }
    assert told == [f"results.candidates[0].why.api_key looks like it holds {KEYED}"]
    kept = {"settings": {"token": "", "password_file": "secret.txt", "tokenizer": "bpe"}}
    assert cleaned(kept, "results", told.append) == kept


def test_an_approved_file_with_a_credential_under_its_key_is_withheld() -> None:
    told: list[str] = []
    files = [
        Offered("study.yaml", "study", b"settings: {password: hunter2}\n"),
        Offered("notes.txt", "study", b"password: hunter2\n"),  # no YAML: read as text
        Offered("ok.yaml", "study", b"settings: {token: ${HF_TOKEN}}\n"),
        Offered("tabs.json", "study", b'{\n\t"password": "hunter2"\n}'),  # JSON, not YAML
    ]
    kept, withheld = checked(files, None, told.append)
    assert withheld == ["study.yaml", "tabs.json"]
    assert [each.name for each in kept] == ["notes.txt", "ok.yaml"]
    assert told == [
        f"{name} is not published: it looks like it holds {KEYED}"
        for name in ("study.yaml", "tabs.json")
    ]


def test_files_beyond_the_limit_are_refused_before_any_is_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    large = tmp_path / "hits.root"
    large.write_bytes(b"0" * 11)
    monkeypatch.setattr(Path, "read_bytes", lambda self: pytest.fail(f"{self} was read"))
    with pytest.raises(FilesError, match=r"the files of the study come to 0\.0 MB, more than"):
        checked([Offered("hits.root", "artifact", large)] * 2, 10, print)


def test_values_told_apart_only_by_their_folders_are_refused(tmp_path: Path) -> None:
    maps = ["/eos/user/j/me/v1/map.txt", "/eos/user/j/me/v2/map.txt"]
    written = [{"name": "field", "values": maps}]
    shown = cleaned(written, "results", print)
    assert isinstance(shown, list)
    with pytest.raises(PublicationError, match=r"both published as …/map\.txt: give the files"):
        _apart(tmp_path, written, shown)
    apart = [{"name": "field", "values": ["/eos/user/j/me/a.txt", "/eos/user/j/me/b.txt", 3]}]
    _apart(tmp_path, apart, cleaned(apart, "results", print))  # type: ignore[arg-type]
    runs = [{"name": "output", "values": ["/scratch/run1", "/scratch/run2"]}]  # no homes
    _apart(tmp_path, runs, cleaned(runs, "results", print))  # type: ignore[arg-type]


def test_paths_of_the_machine_are_cut_to_their_last_part() -> None:
    assert without_paths("ValueError (/home/someone/space/m.py:16)") == "ValueError (…/m.py:16)"
    assert without_paths("from /eos/user/s/someone/x.root, 1/mm") == "from …/x.root, 1/mm"
    kept = "/cvmfs/sw.hsf.org/key4hep/setup.sh, http://cern.ch/a/b, GeV/c"
    assert without_paths(kept) == kept
    for written, shown in (
        ("[/afs/cern.ch/user/s/someone/a.root]", "[…/a.root]"),
        ("file:/eos/user/s/someone/x.root", "file:…/x.root"),
        ("a.root,/eos/user/s/someone/b.root", "a.root,…/b.root"),
        ("-I/afs/cern.ch/user/s/someone/inc", "-I…/inc"),
        ("{/home/someone/x}", "{…/x}"),
        ("root://eosuser.cern.ch//eos/user/s/someone/x.root", "root://eosuser.cern.ch/…/x.root"),
        ("-I/opt/myinc", "-I…/myinc"),
        ("-I/global/homes/s/someone/inc", "-I…/inc"),
        ("root://dcache.example.org//pnfs/a/b.root", "root://dcache.example.org/…/b.root"),
        ("<file>/srv/a/b</file>", "<file>…/b</file>"),
        ("file:///home/someone/x", "file://…/x"),
        ("see `/eos/user/s/someone/x.root`", "see `…/x.root`"),
        ("cd x;/afs/cern.ch/u/y", "cd x;…/y"),
        ("root://eosuser.cern.ch/eos/user/s/x.root", "root://eosuser.cern.ch/…/x.root"),
        ("/afs/cern.ch/user/s/someone", "…/home"),  # not the name of the account
    ):
        assert without_paths(written) == shown
    for kept in (
        "../data/muons.slcio",
        "samples/data/x",
        "https://gitlab.cern.ch/key4hep/data/raw/x.xml",
        "resolution [%/sqrt(GeV)]",
        "10 /cm",
        "${K4GEO}/FCCee/x.xml",
    ):
        assert without_paths(kept) == kept


@pytest.fixture
def account(monkeypatch: pytest.MonkeyPatch) -> str:
    """The account of this machine, ``ownname``, whose home is not under a usual name."""
    for name in ("LOGNAME", "USER", "LNAME", "USERNAME"):
        monkeypatch.setenv(name, "ownname")
    monkeypatch.setenv("HOME", "/srv/people/ownname")
    return "ownname"


def test_a_home_directory_never_shows_its_account(account: str) -> None:
    for written, shown in (
        ("cd /afs/cern.ch/user/j/someone: no such file", "cd …/home: no such file"),
        ("in /home/someone.", "in …/home."),
        ("in /home/someone!", "in …/home!"),
        ("at /home/someone:16", "at …/home:16"),
        ("/eos/home-j/someone", "…/home"),
        ("/eos/user/j/someone/", "…/home"),
        ("/Users/someone", "…/home"),
        ("/global/homes/j/someone", "…/home"),
        ("root://eosuser.cern.ch//eos/user/j/someone", "root://eosuser.cern.ch/…/home"),
        ("PATH=/opt/x/bin:/home/someone/bin:/usr/lib", "PATH=…/bin:…/bin:…/lib"),
        ("/srv/people/ownname", "…/home"),  # the account of this machine, wherever its home is
        ("/srv/people/ownname/x.root", "…/x.root"),
        ("written by ownname/x and ~ownname/y", "written by home/x and ~home/y"),
        ("/home/someone/x.root:3", "…/x.root:3"),
        ("https://eosuser.cern.ch//eos/user/o/ownname/x.root", "https://eosuser.cern.ch/…/x.root"),
        ("davs://eosuser.cern.ch:443/eos/user/o/ownname/x", "davs://eosuser.cern.ch:443/…/x"),
        ("root://eospublic.cern.ch//eos/user/o/ownname/x", "root://eospublic.cern.ch/…/x"),
        (
            "root://eospublic.cern.ch//eos/experiment/../user/o/ownname/x",
            "root://eospublic.cern.ch/…/x",
        ),
        ("/eos/experiment/../user/o/ownname/x.root", "…/x.root"),
        ("/cvmfs/../home/ownname/x", "…/x"),
        ("Auth failed for ownname@CERN.CH", "Auth failed for home@CERN.CH"),
        ("root://ownname@eosuser.cern.ch//eos/user/o/ownname/x", "root://eosuser.cern.ch/…/x"),
        ("https://someone@eosuser.cern.ch/eos/user/s/x.root", "https://eosuser.cern.ch/…/x.root"),
        ("/afs/cern.ch/work/o/ownname", "…/home"),
        ("/home/s/someone", "…/home"),  # /home/N/NAME, as on lxplus
        ("/home/s/someone/x.root", "…/x.root"),
        ("/home/s", "…/s"),  # no home
    ):
        assert without_paths(written) == shown, written
        assert "someone" not in without_paths(written) and account not in without_paths(written)
    for kept in (
        "../data/x",
        "https://gitlab.cern.ch/ownname/data/raw/x.xml",
        "1/mm",
        "resolution [%/sqrt(GeV)]",
        "${K4GEO}/x",
        "/cvmfs/sw.hsf.org/ownname/setup.sh",
        "ownnames/x and x.ownname/y",
    ):
        assert without_paths(kept) == kept
    for path in ("/afs/cern.ch/user/j/someone", "/eos/home-j/someone/", "/srv/people/ownname"):
        assert public_name(path) == "home"
    assert public_name("/opt/mycode") == "mycode"
    # other places of one's own files are no homes: cut to their last part like any path
    for written, shown in (
        ("/scratch/run1", "…/run1"),
        ("/data/run1/x", "…/x"),
        ("/afs/cern.ch/work/j/someone", "…/someone"),
        ("/pscratch/sd/j/someone", "…/someone"),
    ):
        assert without_paths(written) == shown, written


def test_what_the_author_wrote_keeps_email_addresses(account: str) -> None:
    about = {
        "authors": ["O. Wnname (ownname@cern.ch)"],
        "description": "Ask ownname@cern.ch; the maps are in /srv/people/ownname/maps.",
        "why": "ownname@cern.ch",
    }
    assert cleaned(about, "results", print) == {
        "authors": ["O. Wnname (ownname@cern.ch)"],
        "description": "Ask ownname@cern.ch; the maps are in …/maps.",
        "why": "home@cern.ch",
    }


def test_only_the_quoted_parts_of_xpaths_are_cut() -> None:
    xpath = "/lccdd/define/constant[@name='ECal_thickness']/@value"
    included = "//include[@ref='/afs/cern.ch/user/j/someone/x.xml']/@ref"
    data = {
        "files": [{"name": "/home/someone/field/map.root", "role": "detector"}],
        "runs": {"g": {"files": {"a.xml": {"values": [{"name": xpath, "old": "1", "new": "2"}]}}}},
        "edit": {"xpath": xpath},
        "sets": {"file": "a.xml", "xpath": included},
    }
    found = cleaned(data, "x", print, xpaths=True)
    assert found == {
        "files": [{"name": "…/map.root", "role": "detector"}],
        "runs": data["runs"],
        "edit": {"xpath": xpath},
        "sets": {"file": "a.xml", "xpath": "//include[@ref='…/x.xml']/@ref"},
    }
    # but for commands, the values of a parameter called name are no XPaths
    values = {"candidates": [{"values": {"name": "/home/someone/x.root"}}]}
    assert cleaned(values, "results", print) == {"candidates": [{"values": {"name": "…/x.root"}}]}


def test_a_changed_file_withheld_from_the_commands_is_said() -> None:
    said: list[str] = []
    runs = {"s": {"1": {"g": {"files": {"geometry/a.xml": {"text": None, "check": "withheld"}}}}}}
    _commands({"runs": runs, "files": {}}, print, said.append)
    assert said == [
        "geometry/a.xml, as k4opt changed it, is not in the commands: it names a path of this "
        "machine or looks like it holds a secret"
    ]


def test_detector_files_outside_the_stack_are_published_by_their_last_part(
    root: Path, run: Run, tmp_path: Path, account: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    run(SCAN + ABOUT, name="scan")
    study = root / "runs/scan"
    [kept] = (study / "software").glob("software-*.json")
    data = json.loads(kept.read_text())
    field = tmp_path / "people" / "someone" / "field.root"
    field.parent.mkdir(parents=True)
    field.write_bytes(b"a field map")
    monkeypatch.setenv("HOME", str(field.parent))
    sha256 = Store(study / "software").put_file(field)
    on_stack = {"sha256": sha256, "kept": sha256}
    data["geometry"] = {
        **data["geometry"],
        "stack": True,  # the detector is Key4hep's, but reads a field map of the home
        "files": {
            "compact/det.xml": on_stack,
            "/cvmfs/sw.hsf.org/field.root": on_stack,
            str(field): {"sha256": sha256, "kept": sha256},
            str(tmp_path / "work/maps/other.root"): {"sha256": sha256, "kept": sha256},
        },
    }
    kept.write_text(json.dumps(data))
    to = tmp_path / "p"
    code, _, err = command("publish", study, "--to", to, "--file", root / "scan.yaml")
    assert code == 0, err
    _, sheet = published(to)
    assert "the detector files" in sheet["rerun"]["missing"]
    assert "the study file" in sheet["rerun"]["missing"]  # a file named so is not the study's
    code, _, err = command("publish", study, "--to", to, "--files")
    assert code == 0, err
    _, sheet = published(to)
    detector = [each["name"] for each in sheet["files"] if each["role"] == "detector"]
    assert detector == ["field.root", "other.root"]
    assert sheet["rerun"]["notes"][-2:] == [
        "The detector reads files of the home: put field.root at ~/field.root.",
        "The detector reads files from where they were when it ran: put other.root at "
        "…/other.root.",
    ]
    assert "the detector files" not in sheet["rerun"]["missing"]
    assert str(tmp_path) not in everything(to)
    data["geometry"]["files"][str(field)]["kept"] = None  # could not be kept
    kept.write_text(json.dumps(data))
    code, _, err = command("publish", study, "--to", to, "--files")
    assert code == 0 and "field.root is not published" in err
    assert "the detector files" in published(to)[1]["rerun"]["missing"]


def test_only_files_in_a_home_directory_are_placed_in_the_home(
    account: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for path, placed in (
        ("/home/someone/maps/f.root", "~/maps/f.root"),
        ("/afs/cern.ch/user/s/someone/maps/f.root", "~/maps/f.root"),
        ("/srv/people/ownname/maps/f.root", "~/maps/f.root"),  # the home of this machine
        ("/afs/cern.ch/work/s/someone/maps/f.root", None),
        ("/afs/cern.ch/work/o/ownname/maps/f.root", None),
        ("/eos/user/s/someone/maps/f.root", None),
        ("/data/someone/f.root", None),
        ("/scratch/run1/f.root", None),
        ("/home/s/someone/maps/f.root", "~/maps/f.root"),  # /home/N/NAME, as on lxplus
    ):
        assert _in_home(path) == placed, path
    monkeypatch.setenv("HOME", "/home/o/ownname")
    assert _in_home("/home/o/ownname/maps/f.root") == "~/maps/f.root"
    assert _in_home("/home/o/other/maps/f.root") == "~/maps/f.root"
    monkeypatch.setenv("HOME", "/home/users/ownname")  # not /home/users
    assert _in_home("/home/users/ownname/maps/f.root") == "~/maps/f.root"


def test_an_approved_file_is_read_again_to_be_published_and_must_not_change(
    tmp_path: Path,
) -> None:
    events = tmp_path / "sim.events"
    events.write_bytes(b"events")
    [kept], _ = checked([Offered("sim.events", "artifact", events)], None, print)
    assert kept.data == events and kept.size == 6  # its bytes are not kept
    assert kept.sha256 == hashlib.sha256(b"events").hexdigest()
    target = tmp_path / "p" / "file"
    target.parent.mkdir()
    _write_once(target, _content(kept))
    assert target.read_bytes() == b"events"
    events.write_bytes(b"others")
    with pytest.raises(PublicationError, match=r"sim\.events changed while it was published"):
        _write_once(tmp_path / "p" / "again", _content(kept))
    events.unlink()
    with pytest.raises(PublicationError, match=r"sim\.events cannot be read: No such file"):
        _write_once(tmp_path / "p" / "again", _content(kept))
    assert [each.name for each in target.parent.iterdir()] == ["file"]


def test_paths_in_approved_files_are_named() -> None:
    said: list[str] = []
    files = [Offered("a.yaml", "study", b"files: /eos/user/s/someone/x.root\n")]
    kept, _ = checked(files, None, said.append)
    assert [each.name for each in kept] == ["a.yaml"]
    assert said == [
        "a.yaml is published as it is, with paths of this machine: /eos/user/s/someone/x.root"
    ]


def test_paths_are_looked_for_in_the_first_bytes_of_a_file() -> None:
    path = b"/eos/user/s/someone/x.root"
    cut = b"x" * (PATHS_READ - len(path) - 2) + "é".encode()  # its second byte is beyond
    assert private_paths(path + b" " + cut + b" " + path.replace(b"x", b"y")) == [path.decode()]


def test_a_title_edited_after_the_run_is_published(root: Path, run: Run, tmp_path: Path) -> None:
    run(SCAN + ABOUT, name="scan")
    about = "title: Hits on the barrel\ndescription: What it asks.\nauthors: [A. Physicist]\n"
    run(about + SCAN, name="scan")
    to = tmp_path / "p"
    code, _, err = command("publish", root / "runs/scan", "--to", to, "--files")
    assert code == 0, err
    entry, sheet = published(to)
    assert (entry["title"], entry["authors"]) == ("Hits on the barrel", ["A. Physicist"])
    [own] = [f for f in sheet["files"] if f["role"] == "study"]
    data = (to / "studies" / entry["id"] / "files" / own["sha256"][:16]).read_text()
    assert data.startswith("title: Hits on the barrel")


def test_detector_files_outside_the_stack_of_the_same_name_are_told_apart() -> None:
    files = {
        "/home/someone/a/map.root": {"kept": "1"},
        "/home/someone/b/map.root": {"kept": "2"},
        "/home/someone/c/field.root": {"kept": "3"},
    }
    found = _detector({"geometry": {"stack": True, "files": files}})
    assert found == {"a/map.root": "1", "b/map.root": "2", "field.root": "3"}


def test_files_of_the_public_eos_are_published_as_they_are() -> None:
    for kept in (
        "root://eospublic.cern.ch//eos/experiment/fcc/ee/x.root",
        "root://eospublic.cern.ch//eos/opendata/x.root",
        "root://other.cern.ch//eos/experiment/fcc/ee/x.root",
        "https://eospublic.cern.ch//eos/opendata/x.root",
        "/eos/experiment/fcc/ee/x.root",
        "/eos/opendata/x.root",
    ):
        assert without_paths(f"--Overlay={kept}") == f"--Overlay={kept}"
    assert without_paths("root://eosuser.cern.ch//eos/user/s/someone/x.root") == (
        "root://eosuser.cern.ch/…/x.root"
    )
    assert without_paths("/eos/home-s/someone/x.root") == "…/x.root"
