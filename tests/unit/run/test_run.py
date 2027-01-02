"""What ``k4opt run`` makes of a study, and what it does when it is started again."""

from __future__ import annotations

import csv
import json
import os
import signal
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.support import stack
from tests.support.in_place import K4OPT
from tests.support.stack import alive, eventually
from tests.unit.run.conftest import (
    HEAD,
    HITS,
    ONE,
    RADIUS,
    SAMPLE,
    SCAN,
    TRACKER,
    command,
    results,
    simulated,
    workspace,
)

REPO = Path(__file__).parents[3]

type Run = Callable[..., list[dict[str, Any]]]


def outcomes(lines: list[dict[str, Any]]) -> list[str]:
    return [line["outcome"] for line in lines]


def refused(root: Path, text: str, *options: object, name: str = "a") -> str:
    """What is said of the study ``text``, which does not run."""
    (root / f"{name}.yaml").write_text(text)
    code, out, _ = command("run", root / f"{name}.yaml", "--workers", "inline", "--json", *options)
    assert code == 1
    message: str = json.loads(out)["error"]["message"]
    return message


def test_a_scan(root: Path, run: Run) -> None:
    lines = run(SCAN)
    assert [line["values"] for line in lines[:2]] == [
        {"r": "390 mm", "t": "70 keV"},
        {"r": "390 mm", "t": "1 GeV"},
    ]
    assert outcomes(lines) == ["complete", "inconclusive", "invalid", "failed"] * 2
    assert lines[0]["why"] == ""
    assert lines[1]["why"] == "hits at energy 1 GeV: too few hits (and 1 more)"
    assert lines[2]["why"] == "hits at energy 1 GeV: no such threshold (and 1 more)"
    assert lines[3]["why"].startswith("hits at energy 1 GeV: ValueError: cannot do this (")
    # two energies for each radius: what the threshold does not change is simulated once
    assert simulated(root) == 4
    with (root / "runs" / "a" / "results.csv").open() as file:
        rows = list(csv.DictReader(line for line in file if not line.startswith("#")))
    assert len(rows) >= 8 and {row["outcome"] for row in rows} == set(outcomes(lines))
    # in a unit the study wrote: 70 keV, 1 GeV, 3 GeV, 6 GeV read best in GeV
    by_candidate = {row["candidate"]: row["t [GeV]"] for row in rows}
    assert [by_candidate[str(n)] for n in range(1, 5)] == ["7e-05", "1", "3", "6"]
    assert all(float(row["seconds"]) >= 0 for row in rows)
    assert "best" not in rows[0]  # a scan has no best and no constraints


def test_running_again_makes_nothing_again(root: Path, run: Run) -> None:
    first = run(SCAN)
    table = (root / "runs" / "a" / "results.csv").read_bytes()
    assert run(SCAN) == first
    assert simulated(root) == 4
    assert (root / "runs" / "a" / "results.csv").read_bytes() == table


def test_what_failed_is_measured_again_when_asked(root: Path, run: Run) -> None:
    classes = root / "m.py"
    classes.write_text(classes.read_text().replace('"cannot do this"', 'open("no").read()'))
    lines = run(SCAN)
    assert outcomes(lines)[3] == "failed"
    (root / "no").write_text("still none")
    again = run(SCAN, "--repeat-failed")
    assert outcomes(again) == outcomes(lines)
    assert again[0] == lines[0] and again[3]["directory"] != lines[3]["directory"]
    assert simulated(root) == 4  # the events were there


def test_a_scan_that_was_cut_goes_on(root: Path, run: Run) -> None:
    lines = run(SCAN)
    file = root / "runs" / "a" / "results.jsonl"
    kept = file.read_text().splitlines(keepends=True)
    file.write_text("".join(kept[:3]) + kept[3][:20])  # stopped amid a line
    again = run(SCAN)
    assert outcomes(again) == outcomes(lines) and again[:3] == lines[:3]
    assert simulated(root) == 4


@pytest.mark.parametrize(
    ("old", "new", "said"),
    [
        ("theta: 90 deg", "theta: 80 deg", "samples.g.theta was 90 deg, and is 80 deg"),
        ("events_per_point: 3", "events_per_point: 4", "events_per_point was 3, and is 4"),
        ("{events: g}", "{events: g, threshold: 1 MeV}", "threshold was not given, and is 1 MeV"),
        ("{events: g}", "{events: g, table: a}", "table was not given, and is a"),
    ],
)
def test_a_study_that_changed_is_not_mixed_with_the_old(
    root: Path, run: Run, old: str, new: str, said: str
) -> None:
    run(ONE)
    message = refused(root, ONE.replace(old, new))
    assert message.startswith("the study changed since it was started: ") and said in message
    assert "another --output" in message
    run(ONE.replace("k4opt: 1\n", "k4opt: 1\ntitle: Another title\n"))
    run(ONE.replace(old, new), "--output", root / "elsewhere")


def test_another_order_of_a_scan(root: Path, run: Run) -> None:
    parameters = (
        "parameters: {t: {sets: measurements.hits.threshold}, "
        f"r: {{sets: geometry.{RADIUS}}}}}\n"
    )
    first, then = "t: [1 keV]", "r: [390 mm, 400 mm]"
    lines = run(f"{ONE}{parameters}scan: {{{first}, {then}}}\n")
    assert all(list(line["events"]) for line in lines)
    message = refused(root, f"{ONE}{parameters}scan: {{{then}, {first}}}\n")
    assert "since it was started: the order of what is varied" in message


def test_candidates_that_share_events_name_them(root: Path, run: Run) -> None:
    parameters = "parameters: {energy: {sets: measurements.hits.threshold}}\n"
    lines = run(f"{ONE}{parameters}scan: {{energy: [1 keV, 2 keV]}}\n")
    assert simulated(root) == 2  # its two energies
    first, second = (line["events"] for line in lines)
    assert first == second and first
    assert all((root / "runs" / "a" / path).is_file() for path in first.values())
    with (root / "runs" / "a" / "results.csv").open() as file:
        row = next(csv.DictReader(file))
    assert row["energy [keV]"] == row["at energy [GeV]"] == "1"


def test_a_measurement_may_have_the_name_of_a_step(run: Run) -> None:
    [line] = run(ONE.replace("  hits: {use:", "  geometry: {use:"))
    assert line["outcome"] == "complete", line["why"]
    assert {run_["measurement"] for run_ in line["measured"].values()} == {"geometry"}


def test_a_class_that_changed_is_not_mixed_with_the_old(root: Path, run: Run) -> None:
    classes = root / "m.py"
    classes.write_text(f"import helper\n{classes.read_text()}")
    (root / "helper.py").write_text("x = 1\n")
    run(ONE)
    (root / "helper.py").write_text("x = 2\n")
    assert "since it was started: helper.py was edited" in refused(root, ONE)


def test_a_file_that_changed_is_not_mixed_with_the_old(root: Path, run: Run) -> None:
    (root / "cuts.txt").write_text("1")
    study = ONE.replace("{events: g}", "{events: g, table: {file: cuts.txt}}")
    run(study)
    (root / "cuts.txt").write_text("7")
    assert "since it was started: cuts.txt was edited" in refused(root, study)


def test_events_of_a_simulation_that_was_stopped_are_deleted(root: Path, run: Run) -> None:
    run(ONE)
    [first, *_] = (root / "runs").rglob("*.root")
    (root / "runs" / "a" / "results.jsonl").unlink()
    left = first.parent.with_name("0123456789abcdef") / first.name
    left.parent.mkdir()
    left.write_text("half")
    run(ONE, "--delete-events")
    assert not list((root / "runs").rglob("*.root"))


@pytest.mark.parametrize("options", [[], ["--delete-events"]])
def test_events_are_deleted_once_nothing_needs_them(
    root: Path, run: Run, options: list[str]
) -> None:
    first = run(SCAN, *options)
    events = list((root / "runs").rglob("*.root"))
    assert (len(events) == 0) is bool(options)
    assert run(SCAN, *options) == first and simulated(root) == 4


def test_a_study_beyond_a_limit_does_not_start(root: Path, run: Run) -> None:
    assert refused(root, SCAN, "--max-events", 11) == (
        "a.yaml simulates 12 events, more than the 11 of --max-events"
    )
    assert "8 candidates" in refused(root, SCAN, "--max-points", 7)
    assert not (root / "runs").exists()
    run(SCAN, "--max-events", 12)


def test_a_directory_with_something_else_is_left_alone(root: Path) -> None:
    (root / "mine").mkdir()
    (root / "mine" / "thesis.tex").touch()
    assert "holds no study" in refused(root, ONE, "--output", root / "mine")
    assert [each.name for each in (root / "mine").iterdir()] == ["thesis.tex"]


def test_five_failures_in_a_row_stop_a_study(root: Path) -> None:
    text = SCAN.replace("[70 keV, 1 GeV, 3 GeV, 6 GeV]", "[6 GeV, 7 GeV, 8 GeV, 9 GeV]")
    message = refused(root, text)
    assert message.startswith("5 candidates in a row failed") and "--repeat-failed" in message
    lines = (root / "runs" / "a" / "results.jsonl").read_text().splitlines()
    assert len(lines) == 5


def test_an_invalid_detector_is_no_failure(root: Path, run: Run) -> None:
    classes = root / "m.py"
    broken = classes.read_text().replace(
        """        if self.threshold > 2:
""",
        """        if self.threshold > 2 and self.events.at("energy", "GeV") > 1.5:
            raise ValueError("no such energy")
        if self.threshold > 2:
""",
    )
    classes.write_text(broken)
    lines = run(SCAN.replace("[70 keV, 1 GeV, 3 GeV, 6 GeV]", "[3 GeV, 3.1 GeV, 3.2 GeV]"))
    assert outcomes(lines) == ["invalid"] * 6  # not stopped after five
    assert lines[0]["why"] == "hits at energy 1 GeV: no such threshold"


def test_a_simulation_that_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = workspace(tmp_path, monkeypatch, exit=3, once=str(tmp_path / "failed"))
    [line] = results(root, ONE)
    assert line["outcome"] == "failed"
    assert line["why"].startswith("the simulation of g at energy 1 GeV failed: ")
    [line] = results(root, ONE)  # what failed is not tried again unasked
    assert line["outcome"] == "failed"
    [line] = results(root, ONE, "--repeat-failed")
    assert line["outcome"] == "complete"


def test_a_simulation_that_is_killed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = workspace(tmp_path, monkeypatch, kill="self", once=str(tmp_path / "killed"))
    message = refused(root, ONE)  # nothing is wrong with the candidate, so the study stops
    assert message.startswith("the simulation of g at energy 1 GeV: its program was killed by")
    [line] = results(root, ONE)
    assert line["outcome"] == "complete"


@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM])
def test_a_study_that_is_stopped_leaves_nothing_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, signum: signal.Signals
) -> None:
    once = str(tmp_path / "slept")
    root, marks = workspace(tmp_path, monkeypatch, sleep=600, once=once), tmp_path / "marks"
    (root / "a.yaml").write_text(ONE)
    path = [str(stack.FAKE_STACK / "python"), str(REPO), os.environ.get("PYTHONPATH", "")]
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(path))
    process = subprocess.Popen(
        [*K4OPT, "run", str(root / "a.yaml"), "--workers", "2"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert eventually(lambda: len(stack.started(marks)) == 2)
        running = [*stack.workers(process.pid), *stack.started(marks).values()]
        process.send_signal(signum)
        _, err = process.communicate(timeout=30)
    finally:
        process.kill()
        process.wait()
    assert "stopped; the same command goes on with the study" in err
    assert eventually(lambda: not any(alive(pid) for pid in running))
    assert not list((root / "runs").rglob("summary.json"))


def test_what_a_study_is_known_by(root: Path, run: Run) -> None:
    run(ONE)
    study = json.loads((root / "runs" / "a" / "study.json").read_text())
    assert study["study"] == "a.yaml" and study["sources"] == {"a.yaml": ONE}
    assert study["origin"] is None  # no checkout tracks the workspace
    assert study["code"]["hits"]["class"] == "m.py:Hits"


def test_a_study_that_goes_on_takes_the_commit_of_its_files(root: Path, run: Run) -> None:
    run(ONE)
    git = ["git", "-C", str(root), "-c", "user.name=A", "-c", "user.email=a@example.org"]
    for each in (["init", "-q"], ["add", "a.yaml", "m.py"], ["commit", "-qm", "a"]):
        subprocess.run([*git, *each], check=True)
    run(ONE)
    study = json.loads((root / "runs" / "a" / "study.json").read_text())
    head = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True)
    assert study["origin"]["commit"] == head.stdout.strip()


def test_a_study_of_the_same_name_elsewhere_is_not_mixed_with_the_old(root: Path, run: Run) -> None:
    run(ONE)
    (root / "other").mkdir()
    (root / "other/a.yaml").write_text(ONE)
    code, out, _ = command("run", root / "other/a.yaml", "--workers", "inline", "--json")
    message = json.loads(out)["error"]["message"]
    assert code == 1
    assert (
        message
        == "these results are of a.yaml, not of other/a.yaml: give other/a.yaml another --output"
    )


def test_a_file_a_class_makes_is_kept_also_through_a_link(root: Path, run: Run) -> None:
    with (root / "m.py").open("a") as file:
        file.write(
            "\n\nclass Note(Measurement):\n"
            "    channels = Metric('1')\n    note = Artifact()\n\n"
            "    def measure(self):\n"
            "        (self.workdir / 'note.txt').write_text('made')\n"
            "        return {'channels': 1, 'note': 'note.txt'}\n"
        )
    (root / "real").mkdir()
    (root / "link").symlink_to(root / "real")
    note = "measurements:\n  note: {use: 'm.py:Note'}\n"
    [line] = run(ONE.replace(HITS, note), "--output", root / "link/out")
    assert line["outcome"] == "complete", line["why"]
    [made] = line["measured"]["note"]["files"].values()
    assert (root / "link/out" / made).read_text() == "made"


def test_a_measurement_without_events(root: Path, run: Run) -> None:
    channels = f"  c: {{use: 'm.py:Channels', with: {{radius: {{geometry: {RADIUS}}}}}}}\n"
    [line] = run(ONE.replace(HITS, f"measurements:\n{channels}"))
    values = line["measured"]["c"]["metrics"]["channels"]["values"]
    assert values[0]["value"] == 80 and simulated(root) == 0


def test_what_a_person_sees(root: Path) -> None:
    (root / "a.yaml").write_text(SCAN)
    code, out, err = command("run", root / "a.yaml", "--workers", "inline")
    assert code == 0
    assert "candidates: 2 complete, 2 inconclusive, 2 invalid, 2 failed" in out
    head = "candidate  r       t       outcome       hits.count[energy=1 GeV]  "
    head += "hits.count[energy=2 GeV]"
    row = "1          390 mm  70 keV  complete      1  "
    assert f"values:     {head}\n            {row}" in out
    assert "results:    space/runs/a/results.csv" in out
    assert "Traceback" not in out + err
    (root / "one.yaml").write_text(ONE)
    code, out, _ = command("run", root / "one.yaml", "--workers", "inline")
    assert code == 0 and "values:" not in out


def test_a_study_whose_software_changed_does_not_go_on(
    root: Path, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    run(ONE)
    monkeypatch.setenv("DD4HEP_TEST_OPTION", "1")  # compared: part of the software
    message = refused(root, ONE)
    assert "the software changed" in message and "another --output" in message


def test_the_table_says_which_candidates_meet_the_constraints_and_are_the_best() -> None:
    from k4opt.run.results import table

    def line(number: int, outcome: str, threshold: str) -> dict[str, Any]:
        found = {"candidate": number, "values": {"t": threshold}, "outcome": outcome, "why": ""}
        metrics = {"count": {"unit": "1", "values": [{"value": 1.0}]}}
        measured = {"m": {"measurement": "m", "metrics": metrics}} if number < 3 else {}
        return found | {"measured": measured, "objectives": [], "seconds": 2.5}

    lines = [
        line(1, "complete", "50 keV"),
        line(2, "infeasible", "2 MeV"),
        line(3, "failed", "6 GeV"),
    ]
    head, *rows = table(lines, best=[1], constrained=True)
    assert head[:6] == ["candidate", "t [MeV]", "outcome", "meets constraints", "best", "seconds"]
    assert [row[:6] for row in rows] == [
        [1, 0.05, "complete", True, True, 2.5],
        [2, 2, "infeasible", False, False, 2.5],
        [3, 6000, "failed", None, False, 2.5],
    ]
    head, *rows = table(lines, best=[1])  # a search without constraints
    assert head[:5] == ["candidate", "t [MeV]", "outcome", "best", "seconds"]
    assert rows[0][:5] == [1, 0.05, "complete", True, 2.5]


def test_a_collection_given_as_a_list_joins_the_collections_of_the_file(root: Path) -> None:
    # the evaluator that hosts the class reads the file of ddsim, joining what the list names
    (root / "m.py").write_text(
        "from k4opt import Collection, Events, Measurement, Metric, Value\n\n\n"
        "class Count(Measurement):\n"
        '    hits = Collection("SimTrackerHit")\n'
        '    events = Events("simulation", hits)\n'
        '    count = Metric("1")\n\n'
        "    def measure(self):\n"
        '        return {"count": Value.mean(len(event.hits) for event in self.events)}\n'
    )
    given = f"{{events: g, hits: [{TRACKER}, {TRACKER}]}}"
    [line] = results(
        root, f"{HEAD}{SAMPLE}measurements:\n  n: {{use: 'm.py:Count', with: {given}}}\n"
    )
    assert line["outcome"] == "complete", line["why"]
    counts = [run["metrics"]["count"]["values"][0]["value"] for run in line["measured"].values()]
    assert counts == [2.0, 2.0]  # one hit in each event of the file, read twice


def test_a_curve_is_keyed_by_the_samples_the_class_holds(root: Path) -> None:
    # the class reads each sample with its collections: the engine still finds them in the curve
    (root / "m.py").write_text(
        "from k4opt import Collection, Events, Measurement, Metric, Value\n\n\n"
        "class Curve(Measurement):\n"
        f'    c = Collection("SimTrackerHit", default="{TRACKER}")\n'
        '    showers = Events("simulation", c, along="energy")\n'
        '    count = Metric("1", along="energy")\n\n'
        "    def measure(self):\n"
        '        return {"count": {s: Value.mean(len(e.c) for e in s) for s in self.showers}}\n'
    )
    sample = "samples:\n  g: {particle: gamma, energy: [1 GeV, 2 GeV, 3 GeV], theta: 90 deg}\n"
    measurement = "measurements:\n  n: {use: 'm.py:Curve', with: {showers: g}}\n"
    [line] = results(root, HEAD + sample + measurement)
    assert line["outcome"] == "complete", line["why"]
    [run] = line["measured"].values()
    found = run["metrics"]["count"]["values"]
    assert [(each["at"]["energy"], each["value"]) for each in found] == [
        ("1 GeV", 1.0),
        ("2 GeV", 1.0),
        ("3 GeV", 1.0),
    ]
