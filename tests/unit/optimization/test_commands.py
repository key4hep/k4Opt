"""The commands to run a trial again by hand: each path k4opt chose named as in the folder a person
prepares, the files it changed as they ran, and nothing private in either."""

from __future__ import annotations

import hashlib
import io
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.optimization import StudyResults, load_results
from k4opt.optimization import commands as made
from k4opt.optimization._export import export
from k4opt.optimization.commands import (
    REASONS,
    changed_files,
    commands,
    fitting,
    without_changed_files,
)
from tests.support import simulation, stack
from tests.support.common import accepted
from tests.support.geometry import MINI_COMPACT
from tests.support.stack import install_k4run
from tests.unit.optimization.conftest import RADIUS, summary
from tests.unit.optimization.test_file_targets import SETTINGS, XML, problem, run

DETECTOR = f"geometry/{MINI_COMPACT}"


@pytest.fixture
def study(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Four trials of two detectors, whose simulations two trials share each. Its stand-in for
    Key4hep passes as a public one, and its job directory as a release's."""
    simulation.install(monkeypatch)
    install_k4run(monkeypatch, read=[SETTINGS])
    monkeypatch.setattr(made, "_SETUP", re.compile(".+"))
    monkeypatch.setenv("CLDCONFIG", str(tmp_path))
    path = problem(tmp_path)
    path.write_text(path.read_text().replace(f"{tmp_path}/CLDConfig", "$CLDCONFIG/CLDConfig"))
    grid = {RADIUS: [450.0, 300.0], "cut": [1.0, 2.0]}
    run(path, tmp_path / "study", grid, observe="none")
    return tmp_path / "study"


def found(study: Path) -> dict[str, Any]:
    held = commands(load_results(study))
    assert held is not None
    return held


def sample(held: dict[str, Any], number: int) -> dict[str, Any]:
    ((_, trials),) = held["runs"].items()
    entry: dict[str, Any] = trials[str(number)]["gamma"]
    return entry


def change(path: Path, edit: Callable[[str], str]) -> None:
    path.write_text(edit(path.read_text()))


def job(study: Path, number: int) -> Path:
    return accepted(study / f"trial-{number:06d}", "samples/gamma/reconstruction")


def test_a_command_names_what_k4opt_chose_as_in_the_folder_and_the_rest_as_it_ran(
    study: Path,
) -> None:
    held = found(study)
    simulate, reconstruct = (held["commands"][s["command"]] for s in sample(held, 0)["steps"])
    ran = summary(study, 0)["samples"]["gamma"]["stages"]
    assert simulate[:3] == [
        "ddsim",
        f"--compactFile={DETECTOR}",
        "--outputFile=simulation.edm4hep.root",
    ]
    assert simulate[3:] == ran["simulation"]["argv"][3:]
    assert reconstruct[:3] == ["k4run", "CLDReconstruction.py", "k4opt.opts.py"]
    assert f"--GeoSvc.detectors={DETECTOR}" in reconstruct or DETECTOR in reconstruct
    assert "simulation.edm4hep.root" in reconstruct
    assert "--IOSvc.Output=reconstruction.edm4hep.root" in reconstruct
    assert len(reconstruct) == len(ran["reconstruction"]["argv"])
    assert str(study.parent) not in json.dumps(held).replace(
        json.dumps(held["folders"][0]["setup"]), ""
    )


def test_trials_share_each_command_and_name_the_run_they_reused(study: Path) -> None:
    held = found(study)
    (whose,) = held["runs"]
    reused = {
        number: step["reused"]
        for number in range(4)
        for step in sample(held, number)["steps"]
        if "reused" in step
    }
    assert len(reused) == 2
    for number, of in reused.items():
        assert of["study"] == whose
        radius = [summary(study, n)["candidate"][RADIUS] for n in (number, of["trial"])]
        assert radius[0] == radius[1]
    assert len(held["commands"]) == 2  # only values in files differ


def test_the_files_are_those_that_ran_with_their_changed_values(study: Path) -> None:
    held = found(study)
    files = sample(held, 0)["files"]
    changed = next(file for path, file in files.items() if path.startswith("geometry/"))
    assert changed["check"] == "verified"
    assert [value["name"] for value in changed["values"]] == ["Study_radius"]
    settings = files[SETTINGS]
    assert (settings["check"], settings["values"][0]["old"]) == ("verified", "1.5")
    assert held["files"][settings["text"]] == (job(study, 0) / "job" / SETTINGS).read_text()
    options = files["k4opt.opts.py"]
    assert options["check"] == "verified"  # the record holds its checksum
    ran = (job(study, 0) / "k4opt.opts.py").read_text().splitlines()
    text = held["files"][options["text"]].splitlines()
    differ = [(a, b) for a, b in zip(ran, text, strict=True) if a != b]
    assert [b for _, b in differ] == ["JobOptionsSvc().DUMPFILE = 'joboptions.txt'"]
    for sha256, content in held["files"].items():
        assert hashlib.sha256(content.encode()).hexdigest() == sha256


def test_a_file_changed_since_is_never_given_for_the_one_that_ran(study: Path) -> None:
    change(job(study, 0) / "job" / SETTINGS, lambda text: text + "<!-- mine -->")
    change(job(study, 1) / "k4opt.opts.py", lambda text: text + "# mine\n")
    held = found(study)
    settings = sample(held, 0)["files"][SETTINGS]
    assert (settings["text"], settings["check"]) == (None, "modified")
    assert settings["values"]  # which a person can set
    steps = {s["stage"]: s for s in sample(held, 1)["steps"]}
    assert steps["reconstruction"] == {"stage": "reconstruction", "none": "options"}
    assert "command" in steps["simulation"]
    assert not {SETTINGS, "k4opt.opts.py"} & sample(held, 1)["files"].keys()


def test_older_records_leave_the_options_file_unverified(
    study: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    read = made._Record.stages

    def older(self: Any, name: str) -> dict[str, Any]:
        stages = read(self, name)
        stages.get("reconstruction", {}).pop("options_file", None)
        return stages

    monkeypatch.setattr(made._Record, "stages", older)
    assert sample(found(study), 0)["files"]["k4opt.opts.py"]["check"] == "unverified"


def test_a_private_job_directory_a_setup_and_a_detector_of_one_s_own_give_no_command(
    study: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patched:
        patched.setattr(made, "_SETUP", re.compile("/cvmfs/x"))
        assert sample(found(study), 0) == {"none": "setup"}
    manifest = study / "trial-000000" / summary(study, 0)["geometry"]["manifest"]
    change(manifest, lambda text: text.replace('"K4GEO": "', '"K4GEO": "/elsewhere'))
    assert sample(found(study), 0) == {"none": "detector"}


@pytest.mark.parametrize(
    ("argument", "reason"),
    [
        ("--inputFiles=/eos/user/a/ada/events.hepmc", "path"),
        ("/home/ada/steering.py", "path"),
        ("--x=file:/home/ada/a", "path"),
        ("--x=file:///home/ada/a", "path"),
        ("-I/home/ada/include", "path"),
        ("--x=/cvmfs/sw.hsf.org/a:/data/ada/a", "path"),
        ("--x=/cvmfs/../data/a", "path"),
        ("--x=~/a", "path"),
        ("--x=~ada/a", "path"),
        ("--x=../a", "path"),
        ("--x=a/../../b", "path"),
        ("--x={'a': '/home/ada/a'}", "path"),
        ("--x=a:/home/ada/a", "path"),
        ("--x=https://ada:hunter22hunter@host/a", "secret"),
        ("--x=/cvmfs/sw.hsf.org/a.root", None),
        ("--x=root://host.cern.ch//eos/experiment/a.root", None),
        ("--x=https://host/a/b", None),
        ("--gun.energy=10*GeV/2", None),
        ("--x=a/b/c", None),
        ("--x=1/mm", None),
        ("--x=a..b", None),
    ],
)
def test_a_private_path_or_a_secret_gives_no_command(
    study: Path, monkeypatch: pytest.MonkeyPatch, argument: str, reason: str | None
) -> None:
    read = made._Record.stages

    def with_argument(self: Any, name: str) -> dict[str, Any]:
        stages = json.loads(json.dumps(read(self, name)))
        if "argv" in stages["simulation"]:
            stages["simulation"]["argv"].append(argument)
        return dict(stages)

    monkeypatch.setattr(made._Record, "stages", with_argument)
    held = found(study)
    simulate, reconstruct = sample(held, 0)["steps"]
    if reason is None:
        assert held["commands"][simulate["command"]][-1] == argument
    else:
        assert simulate["none"] == reason
        assert reconstruct["none"] == "events"  # which that simulation would make
        assert argument not in json.dumps(held)


def test_arguments_that_do_not_name_each_path_once_give_no_command(
    study: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    read = made._Record.stages

    def twice(self: Any, name: str) -> dict[str, Any]:
        stages = json.loads(json.dumps(read(self, name)))
        if "argv" in stages["simulation"]:
            stages["simulation"]["argv"].append(stages["simulation"]["argv"][1])
        return dict(stages)

    monkeypatch.setattr(made._Record, "stages", twice)
    assert sample(found(study), 0)["steps"][0]["none"] == "arguments"


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("<a>/home/ada/x</a>", False),
        ("<!-- from /home/ada/x -->", False),
        ('<a b="~/x"/>', False),
        ('<a b="/cvmfs/sw.hsf.org/../../home/ada/x"/>', False),
        ('<a b="../x"/></lccdd>', True),  # a detector includes its neighbors so
        ('<a b="(x+1)/y/z"/> <!-- a / b, and/or/not -->', True),
        ('<a b="${K4GEO}/FCCee/x.xml"/>', True),
        ('<argument value="/InnerTrackerEndcap/"/>', True),  # as CLD names a detector
        ('<argument value="/data/x"/>', False),
        ('<argument value="/home/"/>', False),
        ("<a>https://www.w3.org/2001/XMLSchema</a>", True),
    ],
)
def test_a_changed_file_with_a_private_path_is_withheld_alone(
    study: Path, monkeypatch: pytest.MonkeyPatch, text: str, shown: bool
) -> None:
    path = job(study, 0) / "job" / SETTINGS
    path.write_text(XML + text)
    sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
    read = made._Record.stages

    def so_recorded(self: Any, name: str) -> dict[str, Any]:
        stages = read(self, name)
        if self.trial == 0:
            stages["reconstruction"]["edited"][SETTINGS]["prepared"]["sha256"] = sha256
        return stages

    monkeypatch.setattr(made._Record, "stages", so_recorded)
    entry = sample(found(study), 0)
    assert entry["files"][SETTINGS]["check"] == ("verified" if shown else "withheld")
    assert (entry["files"][SETTINGS]["text"] is not None) == shown
    assert all("command" in step for step in entry["steps"])


def test_the_name_of_an_account_is_private_but_not_in_cvmfs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", "/root")  # as in a container
    made._refuse_private('<a b="/cvmfs/sw.hsf.org/root/x.xml"/>')
    monkeypatch.setenv("HOME", "/afs/cern.ch/user/a/ada")
    with pytest.raises(made._Withheld):
        made._refuse_private("root://eosuser.cern.ch//eos/user/a/ada/x.root")


@pytest.mark.parametrize("state", ["whole", "missing", "modified"])
@pytest.mark.parametrize("part", ["name", "old", "new"])
def test_a_private_changed_value_is_withheld_whatever_became_of_the_file(
    study: Path, monkeypatch: pytest.MonkeyPatch, part: str, state: str
) -> None:
    private = "/home/someone/map.xml"
    read = made._value

    def with_private(name: str, entry: Any) -> dict[str, Any]:
        value = read(name, entry)
        if part == "name":
            return value | {"name": f"/a/b[@file='{private}']"}
        return value | {part: private}

    monkeypatch.setattr(made, "_value", with_private)
    path = job(study, 0) / "job" / SETTINGS
    if state == "missing":
        path.unlink()
    elif state == "modified":
        change(path, lambda text: text + "\n")
    held = found(study)
    assert sample(held, 0)["files"][SETTINGS] == {"text": None, "check": "withheld"}
    for given in (held, without_changed_files(held)):  # as either is published
        assert private not in json.dumps(given)


def test_where_a_value_is_in_its_file_is_no_private_path() -> None:
    made._refuse_private_location("/pandora/algorithm[@type='ECal/Clustering']/Cut")


def test_without_the_changed_files_their_values_are_left(study: Path) -> None:
    held = found(study)
    assert changed_files(held)[SETTINGS] == 2
    left = without_changed_files(held)
    assert changed_files(left) == {}
    files = sample(left, 0)["files"]
    assert files[SETTINGS]["check"] == "left_out" and files[SETTINGS]["values"]
    assert set(left["files"]) == {
        sample(held, number)["files"]["k4opt.opts.py"]["text"] for number in range(4)
    }
    assert sample(held, 0)["files"][SETTINGS]["text"]  # what was given stays as it was


def test_what_does_not_fit_leaves_the_changed_files_out_first(study: Path) -> None:
    results = load_results(study)
    whole = len(json.dumps(found(study), separators=(",", ":"), ensure_ascii=False).encode())
    said: list[str] = []
    assert fitting(results, whole + 100, said.append) == found(study) and not said
    assert fitting(results, whole - 100, said.append) == without_changed_files(found(study))
    assert fitting(results, 100, said.append) is None
    assert ["changed" in said[0], "too large" in said[-1]] == [True, True]


def test_an_export_holds_the_commands_and_reads_back_without_them(study: Path) -> None:
    results, out = load_results(study), io.StringIO()
    export(results, "json", out, None, None, commands(results))
    data = json.loads(out.getvalue())
    assert data["commands"] == commands(results)
    back = StudyResults.from_dict(data)
    assert back.to_json() == results.to_json()
    assert commands(back) is None  # it has no directory to read them from


def test_a_reconstruction_of_events_that_exist_already_has_no_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # no program made its simulation, and whoever reads the study does not have the files
    stack.install(monkeypatch)
    install_k4run(monkeypatch, read=[SETTINGS])
    monkeypatch.setattr(made, "_SETUP", re.compile(".+"))
    monkeypatch.setenv("CLDCONFIG", str(tmp_path))
    held = {"events": [[1, 2]] * 5, "compact": MINI_COMPACT}
    (tmp_path / "private.root").write_text(json.dumps(held))
    path = problem(tmp_path)
    text = path.read_text().replace(f"{tmp_path}/CLDConfig", "$CLDCONFIG/CLDConfig")
    document = yaml.safe_load(text)
    del document["parameters"][RADIUS], document["samples"]["gamma"]["generation"]
    document["samples"]["gamma"]["simulation"] = {"files": "private.root"}
    path.write_text(yaml.safe_dump(document))
    run(path, tmp_path / "study", {"cut": [1.0, 2.0]}, observe="none")
    assert [t.status for t in load_results(tmp_path / "study").trials] == ["valid"] * 2
    commands_of = found(tmp_path / "study")
    for number in range(2):
        (step,) = sample(commands_of, number)["steps"]
        assert step == {"stage": "reconstruction", "none": "events"}
    assert "private" not in json.dumps(commands_of)


def test_every_reason_is_said_in_studio() -> None:
    root = Path(__file__).resolve().parents[3]
    source = (root / "studio" / "src" / "results" / "commands.ts").read_text()
    listed = source.partition("const REASONS")[2].partition("};")[0]
    assert set(re.findall(r"^  (\w+):", listed, re.MULTILINE)) == set(REASONS)
