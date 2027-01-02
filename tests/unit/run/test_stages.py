"""Studies of files that exist already, and studies that reconstruct their events."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from k4opt.run.results import ResultsError, ResultsFile, read_results
from tests.support import stack
from tests.unit.run.conftest import HEAD, HITS, ONE, SAMPLE, TRACKER, command, simulated

type Run = Callable[..., list[dict[str, Any]]]

RECONSTRUCTED = """
class Seen(Measurement):
    c = Collection("SimTrackerHit", default="InnerTrackerBarrelCollection")
    events = Events("reconstruction", c)
    count = Metric("1")

    def measure(self):
        return {"count": Value.mean([len(event.c) for event in self.events])}
"""


def test_events_of_files_are_measured_whatever_detector_they_name(root: Path, run: Run) -> None:
    events = {"events": [[1, 2], [3]], "compact": "/k4geo/CLD_o2_v09.xml", "others": [TRACKER]}
    (root / "a.root").write_text(json.dumps(events))
    text = f"k4opt: 1\nseed: 1\nsamples: {{g: {{simulated: a.root}}}}\n{HITS}"
    for name, study in (("bare", text), ("named", text + HEAD.splitlines()[1])):
        [line] = run(study, name=name)
        assert line["outcome"] == "complete", line["why"]
    assert simulated(root) == 0


@pytest.fixture
def reconstructing(root: Path) -> str:
    with (root / "m.py").open("a") as file:
        file.write(RECONSTRUCTED)
    (root / "reco.py").touch()
    return (
        f"{HEAD}{SAMPLE.replace(', 2 GeV', '')}"
        "reconstruction: {use: reco.py, input_option: inputFiles, geometry_option: compactFile}\n"
        "measurements:\n  seen: {use: 'm.py:Seen', with: {events: g}}\n"
        "parameters: {cut: {sets: reconstruction.Digi.Cut}}\nscan: {cut: [1, 2]}\n"
    )


def test_a_scan_of_the_reconstruction_simulates_once(
    root: Path, run: Run, reconstructing: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    stack.install_k4run(monkeypatch)
    lines = run(reconstructing)
    assert [line["outcome"] for line in lines] == ["complete", "complete"]
    assert simulated(root) == 1
    first, second = (line["measured"]["seen"]["key"] for line in lines)
    assert {part for part in first if first[part] != second[part]} == {"processing"}


def test_a_scan_of_the_reconstruction_of_some_points(
    root: Path, run: Run, reconstructing: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    stack.install_k4run(monkeypatch)
    text = reconstructing.replace(
        "with: {events: g}}", "with: {events: {sample: g, at: {energy: 2 GeV}}}}"
    )
    text = text.replace(SAMPLE.replace(", 2 GeV", ""), SAMPLE)
    lines = run(text.replace("measurements:\n", HITS))
    assert [(line["outcome"], line["why"]) for line in lines] == [("complete", "")] * 2
    assert simulated(root) == 2


def test_an_option_that_the_reconstruction_does_not_know_is_no_wrong_detector(
    root: Path, run: Run, reconstructing: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    stack.install_k4run(monkeypatch, refuse_args={"--Digi.Cut=2": "no property Cut"})
    lines = run(reconstructing)
    assert [line["outcome"] for line in lines] == ["complete", "failed"]
    assert "no property Cut" in lines[1]["why"]


def test_what_a_class_raises_is_in_the_log(root: Path, run: Run) -> None:
    [line] = run(
        ONE.replace(", 2 GeV", "").replace("events: g", "events: g, threshold: 6 GeV"),
        "--workers",
        1,
    )
    assert line["outcome"] == "failed"
    [log] = (root / "runs" / "a" / line["directory"]).rglob("measurement.log")
    assert "Traceback" in log.read_text() and "cannot do this" in log.read_text()


def test_results_that_cannot_be_written(tmp_path: Path) -> None:
    results = ResultsFile(tmp_path)
    results._file.close()
    results._file = open("/dev/full", "ab+")  # noqa: SIM115
    with pytest.raises(ResultsError, match="No space left"):
        results.add({"candidate": 1})
    results.close()  # raises nothing that would hide it


def test_a_damaged_line_is_named(tmp_path: Path) -> None:
    (tmp_path / "results.jsonl").write_text('{"candidate": 1}\n')
    with pytest.raises(ResultsError, match=r"results\.jsonl:1 is damaged"):
        read_results(tmp_path)


def test_new_files_are_told_when_a_study_goes_on(root: Path, run: Run) -> None:
    data = json.dumps({"events": [[1]], "others": [TRACKER]})
    (root / "a1.root").write_text(data)
    text = f"k4opt: 1\nseed: 1\nsamples: {{g: {{simulated: a*.root}}}}\n{HITS}"
    lines = run(text)
    (root / "a2.root").write_text(data)
    code, _, err = command("run", root / "a.yaml", "--workers", "inline")
    assert code == 0 and "g has 1 new files, which are not used" in err
    assert run(text) == lines


PANDORA = "<pandora>\n  <algorithm type='A'>\n    <Cut>1.5</Cut>\n  </algorithm>\n</pandora>\n"
SETTINGS = "Settings/Pandora.xml"


def test_a_value_in_a_file_of_the_job(
    root: Path, run: Run, reconstructing: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    (root / "job" / "Settings").mkdir(parents=True)
    (root / "job" / "reco.py").touch()
    (root / "job" / SETTINGS).write_text(PANDORA)
    stack.install_k4run(monkeypatch, read=[SETTINGS])
    text = reconstructing.replace("{use: reco.py,", "{use: reco.py, directory: job,").replace(
        "sets: reconstruction.Digi.Cut",
        f"sets: {{reconstruction.file: {SETTINGS}, xpath: \"//algorithm[@type='A']/Cut\"}}",
    )
    lines = run(text)
    assert [line["outcome"] for line in lines] == ["complete", "complete"]
    assert simulated(root) == 1
    first, second = (line["measured"]["seen"]["key"] for line in lines)
    assert {part for part in first if first[part] != second[part]} == {"processing"}
    told = command("explain", root / "a.yaml")[1]
    assert f"cut  1; 2  reconstruction.file {SETTINGS} at //algorithm[@type='A']/Cut" in told
    made = {line["events"]["g/reconstruction"] for line in lines}
    assert len(made) == 2  # two values, two reconstructions
    for line, cut in zip(lines, ("1", "2"), strict=True):
        job = (root / "runs" / "a" / line["events"]["g/reconstruction"]).parent
        assert f"<Cut>{cut}</Cut>" in (job / "job" / SETTINGS).read_text()
        assert f"<Cut>{cut}</Cut>" in (job / "k4run.stdout.log").read_text()
    assert (root / "job" / SETTINGS).read_text() == PANDORA


def test_events_of_files_are_read_over_xrootd(root: Path, run: Run) -> None:
    events = {"events": [[1, 2], [3]], "compact": "/k4geo/CLD_o2_v09.xml", "others": [TRACKER]}
    (root / "a.root").write_text(json.dumps(events))
    text = f"k4opt: 1\nseed: 1\nsamples: {{g: {{simulated: 'root://there/{root}/a.root'}}}}\n"
    [line] = run(text + HITS)
    assert line["outcome"] == "complete", line["why"]
    assert simulated(root) == 0


def test_generated_events_are_simulated(root: Path, run: Run) -> None:
    listing = "".join(f"E {i} 1 2\n" for i in range(3))
    (root / "zh.hepmc").write_text(
        "HepMC::Version 3.02.05\nHepMC::Asciiv3-START_EVENT_LISTING\n"
        f"{listing}HepMC::Asciiv3-END_EVENT_LISTING\n"
    )
    [line] = run(f"{HEAD}samples:\n  g: {{generated: zh.hepmc}}\n{HITS}")
    assert line["outcome"] == "complete", line["why"]
    assert simulated(root) == 1
