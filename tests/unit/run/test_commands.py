"""What the commands for studies print, for a person and for a program."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from k4opt.cli import build_parser
from k4opt.execution.cli import argv_of
from k4opt.run.study import KEYS
from tests.unit.run.conftest import HEAD, RADIUS, SAMPLE, SCAN, command


@pytest.fixture(autouse=True)
def inside(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(root)
    Path("a.yaml").write_text(SCAN)
    Path("bad.yaml").write_text(SCAN.replace("events: g", "event: g"))


def test_explain() -> None:
    code, out, _ = command("explain", "a.yaml")
    assert code == 0
    assert out.startswith("a.yaml: scan of 8 candidates\n")
    assert "4 simulations (12 events)" in out
    told = json.loads(command("explain", "a.yaml", "--json")[1])
    assert told["study"] == "a.yaml"


def test_check() -> None:
    code, out, _ = command("check", "a.yaml")
    assert code == 0 and out.endswith("a.yaml can run\n")
    code, out, err = command("check", "bad.yaml")
    assert (code, out) == (1, "")
    assert "bad.yaml:8:35: hits takes no event\n    did you mean events?" in err


def test_a_mistake_as_data() -> None:
    code, out, err = command("check", "bad.yaml", "--json")
    assert (code, err) == (1, "")
    assert json.loads(out)["error"] == {
        "code": "key-unknown",
        "message": "hits takes no event",
        "hint": "did you mean events?",
        "file": "bad.yaml",
        "line": 8,
        "column": 35,
    }


@pytest.mark.parametrize("name", ["explain", "check", "run"])
def test_a_study_that_is_not_there(name: str) -> None:
    code, _, err = command(name, "none.yaml")
    assert code == 1 and "none.yaml does not exist" in err


def test_describe_a_class() -> None:
    code, out, _ = command("describe", "m.py:Hits")
    assert code == 0
    assert "threshold  float in GeV, default 70 keV, min 0" in out
    assert "count  [1]  hits per event" in out
    told = json.loads(command("describe", "m.py:Hits", "--json")[1])
    assert told["settings"]["threshold"]["unit"] == "GeV"


def test_describe_a_file_that_studies_include() -> None:
    title = f"parameters:\n  r: {{sets: geometry.{RADIUS}, title: Radius}}\n"
    cut = "  cut: {sets: {reconstruction.file: P/S.xml, xpath: //Cut}, title: Cut}\n"
    Path("base.yaml").write_text(HEAD + SAMPLE + title + cut)
    code, out, _ = command("describe", "base.yaml")
    assert code == 0 and f"r    Radius  sets: geometry.{RADIUS}" in out
    assert "cut  Cut     sets: {reconstruction.file: P/S.xml, xpath: //Cut}" in out
    assert "g    particle: gamma" in out


def test_a_number_of_workers_is_above_0(root: Path) -> None:
    for wrong in ("0", "-1", "two"):
        with pytest.raises(SystemExit):
            command("run", "a.yaml", "--workers", wrong)
    assert not (root / "runs").exists()


def test_the_schema() -> None:
    code, out, _ = command("schema")
    assert code == 0 and "samples" in json.loads(out)["properties"]


def test_what_a_class_prints_is_no_data() -> None:
    Path("n.py").write_text(f"print('a class says')\n{Path('m.py').read_text()}")
    _, out, err = command("describe", "n.py:Hits", "--json")
    assert json.loads(out)["name"] == "Hits" and "a class says" in err


def test_a_shell_without_key4hep(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    code, _, err = command("run", "a.yaml", "--workers", "inline")
    assert code == 1 and "ddsim is not found here: set up Key4hep first" in err
    assert not (root / "runs").exists()


@pytest.mark.parametrize(
    "given",
    [
        ["s.yaml"],
        ["--json", "--delete-events", "--max-points", "7", "s.yaml", "--workers", "auto"],
        ["s.yaml", "--output=-o", "--repeat-failed", "--on", "el9", "--max-events", "10"],
        ["s.yaml", "--jobs", "4", "--runtime", "2h", "--memory", "4GB"],
    ],
)
def test_a_command_starts_again_as_it_was_given(given: list[str]) -> None:
    parser = build_parser()
    args = parser.parse_args(["run", *given])
    again = parser.parse_args(argv_of(args))
    assert vars(again) == vars(args)


NO_JSON = {
    "{": "Expecting property name enclosed in double quotes: line 1 column 2 (char 1)",
    "": "Expecting value: line 1 column 1 (char 0)",
    "\xff": "'utf-8' codec can't decode byte 0xff in position 0: invalid start byte",
}


OTHER_K4OPT = ['{"schema": 3}', '{"schema": "k4opt.study/1"}']  # a wrong schema, keys missing
OTHER_K4OPT += ["no study"]  # the file k4opt wrote, without its key "study"


@pytest.mark.parametrize("damage", [*NO_JSON, "[]", *OTHER_K4OPT])
@pytest.mark.parametrize("name", ["run", "publish"])
def test_a_damaged_study_json_is_said_in_a_line(damage: str, name: str) -> None:
    assert command("run", "a.yaml", "--workers", "inline")[0] == 0
    path = Path("runs/a/study.json")
    study = json.loads(path.read_text())
    assert set(study) - {"map", "ended"} == set(KEYS)  # every key _new writes is needed
    del study["study"]
    text = json.dumps(study) if damage == "no study" else damage
    path.write_bytes(text.encode("latin-1"))  # "\xff" is no UTF-8
    given = ["a.yaml", "--workers", "inline"] if name == "run" else ["runs/a", "--to", "p"]
    code, out, err = command(name, *given)
    assert code == 1 and "Traceback" not in out + err, err
    # the run names the study by its whole path
    where = Path("runs/a").absolute() if name == "run" else Path("runs/a")
    said = {damage: f"{where}/study.json is damaged: {why}" for damage, why in NO_JSON.items()}
    said["[]"] = f"{where}/study.json is damaged"
    for other in OTHER_K4OPT:
        said[other] = f"{where} was not run by this k4opt: start it again with another --output"
    assert err == f"k4opt: error: {said[damage]}\n"
