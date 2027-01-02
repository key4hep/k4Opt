"""What ``k4opt run`` makes of a study, and what it does when it is started again."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import signal
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from k4opt.run.progress import Progress
from k4opt.run.running import again, elsewhere
from k4opt.study import load
from k4opt.workspace import copied
from tests.support import stack
from tests.support.geometry import MINI_COMPACT, MINI_GEO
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
    edit,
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
    assert message.endswith(
        "takes over what is still the same: "
        "k4opt run space/a.yaml --output space/runs/a-2 --reuse space/runs/a"
    )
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
    assert refused(root, ONE) == (
        "helper.py changed since the study was started. Measure the results of its classes "
        "again: k4opt run space/a.yaml --repeat-failed; or start a new study that takes over "
        "what is still the same: k4opt run space/a.yaml --output space/runs/a-2 --reuse "
        "space/runs/a"
    )


def test_the_commands_given_keep_the_output_the_profile_and_the_limits(
    root: Path, run: Run
) -> None:
    where = ("--output", root / "elsewhere", "--on", "local", "--max-events", "1000")
    run(ONE, *where, "--delete-events")
    classes = root / "m.py"
    edit(classes, classes.read_text().replace("len(event.c)", "2 * len(event.c)"))
    kept = "--on local --max-events 1000 --delete-events"
    assert refused(root, ONE, *where, "--delete-events").endswith(
        f"again: k4opt run space/a.yaml --output space/elsewhere {kept} --repeat-failed; or "
        "start a new study that takes over what is still the same: k4opt run space/a.yaml "
        f"--output space/elsewhere-2 {kept} --reuse space/elsewhere"
    )


def test_the_commands_given_are_of_the_workspace_in_a_copy_of_it(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy = root.parent / "copy"
    (copy / "runs").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(root.parent))
    copied(copy, root)
    monkeypatch.chdir(copy)
    (copy / "a.yaml").write_text(ONE)
    document = load(copy / "a.yaml")
    assert again(document, root / "runs" / "a") == "k4opt run a.yaml --repeat-failed"
    monkeypatch.chdir(root.parent / "marks")
    assert elsewhere(document, root / "runs" / "a") == (
        "k4opt run ~/space/a.yaml --output ~/space/runs/a-2 --reuse ~/space/runs/a"
    )


def test_a_class_that_was_fixed_measures_again(root: Path, run: Run) -> None:
    lines = run(SCAN)
    classes = root / "m.py"
    fixed = classes.read_text().replace(
        'return {"count": Value.mean([len(event.c) for event in self.events])}',
        'return {"count": Value.mean([2 * len(event.c) for event in self.events])}',
    )
    edit(classes, fixed.replace('raise ValueError("cannot do this")', "pass"))
    message = refused(root, SCAN)
    assert (
        message.startswith("m.py changed since the study was started")
        and "--repeat-failed" in message
    )
    again = run(SCAN, "--repeat-failed")
    assert outcomes(again) == ["complete", "inconclusive", "invalid", "invalid"] * 2
    for before, after in zip(lines, again, strict=True):
        if before["outcome"] == after["outcome"] == "complete":
            then, now = (line["measured"]["hits.1"] for line in (before, after))
            assert (
                now["metrics"]["count"]["values"][0]["value"]
                == 2 * then["metrics"]["count"]["values"][0]["value"]
            )
            assert {part for part in now["key"] if now["key"][part] != then["key"][part]} == {
                "measurement"
            }
    assert simulated(root) == 4  # what was simulated serves again
    study = json.loads((root / "runs" / "a" / "study.json").read_text())
    digest = hashlib.sha256(classes.read_bytes()).hexdigest()
    assert study["code"]["hits"]["sha256"] == study["contents"]["m.py"] == digest
    assert run(SCAN) == again  # it goes on with the fixed class, which measures nothing again
    exported = json.loads((root / "runs" / "a" / "results.json").read_text())
    assert [each["outcome"] for each in exported["candidates"]] == outcomes(again)


def test_a_class_measures_again_what_was_left_with_the_old_one(
    root: Path, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    run(SCAN)
    classes = root / "m.py"
    first = classes.read_text()
    edit(classes, first.replace("if self.threshold > 5:", "if True:"))
    message = refused(root, SCAN, "--repeat-failed")  # it stops after five that failed
    assert message.startswith("5 candidates in a row failed")
    directory = root / "runs" / "a"  # some of its results are of the class before
    assert json.loads((directory / "study.json").read_text())["measuring_again"] is True
    assert json.loads((directory / "results.json").read_text())["study"]["measuring_again"]
    assert "results of a class before its fix" in command("show", directory)[1]
    code, _, err = command("publish", directory, "--to", root.parent / "publication")
    assert code == 1 and "its k4opt run command and --repeat-failed first" in err
    message = refused(root, SCAN)
    assert message == (
        "space/runs/a is being measured again with a fixed class: finish it with "
        "k4opt run space/a.yaml --repeat-failed"
    )
    totals: list[int] = []
    ends = Progress.__exit__

    def counted(self: Progress, *stopped: Any) -> None:
        totals.append(self.candidates)
        ends(self, *stopped)

    monkeypatch.setattr(Progress, "__exit__", counted)
    refused(root, SCAN, "--repeat-failed")
    assert totals == [8]  # all: five failed, and three were measured with the old class
    edit(classes, first.replace("len(event.c)", "3 * len(event.c)"))
    again = run(SCAN, "--repeat-failed")
    assert outcomes(again) == ["complete", "inconclusive", "invalid", "failed"] * 2
    assert again[0]["measured"]["hits.1"]["metrics"]["count"]["values"][0]["value"] == 3
    assert "measuring_again" not in json.loads((directory / "study.json").read_text())
    assert not json.loads((directory / "results.json").read_text())["study"]["measuring_again"]


def test_a_fixed_class_keeps_the_events_that_it_measures(root: Path, run: Run) -> None:
    run(SCAN)
    classes = root / "m.py"
    edit(classes, classes.read_text().replace("len(event.c)", "2 * len(event.c)"))
    run(SCAN, "--repeat-failed", "--delete-events")
    assert simulated(root) == 4  # none deleted before it is measured again


def test_what_a_fixed_class_does_not_explain_is_refused(root: Path, run: Run) -> None:
    run(ONE)
    (root / "runs" / "a" / "results.jsonl").unlink()  # stopped before a candidate ended
    file = root / "runs" / "a" / "study.json"
    file.write_text(json.dumps(json.loads(file.read_text()) | {"definition": "another detector"}))
    classes = root / "m.py"
    edit(classes, classes.read_text().replace("len(event.c)", "2 * len(event.c)"))
    message = refused(root, ONE, "--repeat-failed")
    assert message.startswith("the study changed since it was started: what its files or its")


def test_a_change_of_the_software_is_named(
    root: Path, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    run(ONE)
    monkeypatch.setenv("K4OPT_TEST_SETTING", "1")
    assert refused(root, ONE) == (
        "the software changed since hits was measured for candidate 1 (the environment differs "
        "in K4OPT_TEST_SETTING). Undo the change, or start a new study: "
        "k4opt run space/a.yaml --output space/runs/a-2"
    )
    (root / "runs" / "a-2").mkdir(parents=True)
    assert refused(root, ONE, "--repeat-failed").endswith("--output space/runs/a-3")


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
    assert "the software changed" in message and "DD4HEP_TEST_OPTION" in message
    assert "--reuse" not in message  # nothing is taken over on other software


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
    # the measurement that hosts the class reads the file of ddsim, joining what the list names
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


@pytest.mark.parametrize("name", ["tracker.xml", "../common/common_extra.xml"])
def test_a_detector_file_the_compact_includes_that_changed_is_named(
    tmp_path: Path, root: Path, run: Run, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    geometry = tmp_path / "geo"
    shutil.copytree(MINI_GEO, geometry)
    monkeypatch.setenv("K4GEO", str(geometry))
    run(ONE)
    edited = (geometry / MINI_COMPACT).parent / name
    edited.write_text(edited.read_text() + "<!-- edited -->\n")
    named = os.path.normpath(Path(MINI_COMPACT).parent / name)  # from $K4GEO, as studies name it
    assert refused(root, ONE) == (
        f"the study changed since it was started: {named}, a file of the detector, was edited. A "
        "study is one set of results: start the changed one as a new study, which takes over "
        "what is still the same: "
        "k4opt run space/a.yaml --output space/runs/a-2 --reuse space/runs/a"
    )


def test_a_scan_of_a_simulation_option(root: Path, run: Run) -> None:
    text = f"{ONE}parameters: {{c: {{sets: simulation.physics.rangecut}}}}\n"
    lines = run(text + "scan: {c: [0.5 mm, 1 mm]}\n")
    assert outcomes(lines) == ["complete", "complete"]
    assert simulated(root) == 4
    commands = [path.read_text() for path in (root / "runs" / "a").rglob("ddsim.json")]
    assert sum("--physics.rangecut=0.5*mm" in each for each in commands) == 2


def test_an_angle_of_the_detector_written_with_pi(
    tmp_path: Path, root: Path, run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    geometry = tmp_path / "geo"
    shutil.copytree(MINI_GEO, geometry)
    compact = geometry / MINI_COMPACT
    text = compact.read_text().replace(
        '<constant name="world_side"',
        '<constant name="tilt" value="45*deg"/><constant name="world_side"',
    )
    compact.write_text(text)
    monkeypatch.setenv("K4GEO", str(geometry))
    [line] = run(f"{ONE}parameters:\n  t: {{sets: geometry.tilt, value: pi/4}}\n")
    assert line["outcome"] == "complete", line["why"]
