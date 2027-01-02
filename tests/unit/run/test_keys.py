"""What a change of a study changes in the keys of its results: no more and no less."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from k4opt.run.compare import _study, compared
from tests.support.geometry import MINI_COMPACT
from tests.unit.run.conftest import HEAD, RADIUS, command, results, workspace
from tests.unit.run.test_files import EVENTS as HITS_OF
from tests.unit.run.test_files import FILES, from_copies

type Run = Callable[..., list[dict[str, Any]]]

STUDY = (
    HEAD
    + f"""title: One
simulation: {{with: {{physics.pdgfile: {{file: table.txt}}}}}}
samples:
  g: {{particle: gamma, energy: [1 GeV, 2 GeV, 3 GeV], theta: 90 deg}}
  zh: {{generated: zh.hepmc, properties: {{cross_section: 2 pb}}}}
  zz: {{generated: zz.hepmc, properties: {{cross_section: 7 pb}}}}
  ww: {{generated: ww.hepmc, properties: {{cross_section: 9 pb}}}}
measurements:
  hits: {{use: 'm.py:Hits', with: {{events: g, threshold: 70 keV, table: {{file: cuts.txt}}}}}}
  yield: {{use: 'm.py:Yield', with: {{signal: zh, backgrounds: [zz, ww]}}}}
  largest: {{use: 'm.py:Largest', with: {{values: hits.count}}}}
  channels: {{use: 'm.py:Channels', with: {{radius: {{geometry: {RADIUS}}}}}}}
"""
)


def keys(line: dict[str, Any]) -> dict[str, dict[str, str]]:
    """The key of each run of a measurement, by its name and where it was."""
    return {name: run["key"] for name, run in line["measured"].items()}


def changes(then: dict[str, Any], now: dict[str, Any]) -> dict[str, set[str]]:
    """The parts that differ, by measurement, as ``k4opt compare`` finds them."""
    found: dict[str, set[str]] = {}
    for each in compared(then, now).both.values():
        if each.different:
            found.setdefault(each.measurement, set()).update(each.different)
    return found


def _files(root: Path) -> None:
    (root / "table.txt").write_text("22 gamma\n")
    (root / "cuts.txt").write_text("1\n")
    for sample in ("zh", "zz", "ww"):
        events = "".join(f"E {i} 0 0\n" for i in range(4))
        (root / f"{sample}.hepmc").write_text(f"HepMC::Version 3 {sample}\n{events}")


@pytest.fixture(scope="module")
def first(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """The study as it is, run in another workspace: where that is changes no key."""
    with pytest.MonkeyPatch.context() as monkeypatch:
        elsewhere = workspace(tmp_path_factory.mktemp("first"), monkeypatch)
        _files(elsewhere)
        [line] = results(elsewhere, STUDY)
    assert line["outcome"] == "complete", line
    return line


@pytest.fixture(autouse=True)
def files(root: Path) -> None:
    _files(root)


EVENTS = {"events"}
ALL = dict.fromkeys(("hits", "yield"), EVENTS) | {"largest": {"results"}}


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("cross_section: 2 pb", "cross_section: 3 pb", {"yield": {"measurement"}}),
        ("cross_section: 2 pb", "cross_section: 2000 fb", {}),
        (
            "{signal: zh, backgrounds: [zz, ww]}",
            "{signal: zz, backgrounds: [zh, ww]}",
            {"yield": {"events", "measurement"}},
        ),
        ("backgrounds: [zz, ww]", "backgrounds: [ww, zz]", {}),
        (
            "threshold: 70 keV",
            "threshold: 80 keV",
            {"hits": {"measurement"}, "largest": {"results"}},
        ),
        ("threshold: 70 keV", "threshold: 0.07 MeV", {}),
        ("threshold: 70 keV, ", "", {}),  # its default
        ("theta: 90 deg}\n  zh", "theta: 90 deg, phi: {min: 0 deg, max: 360 deg}}\n  zh", {}),
        ("title: One", "title: Two", {}),
        ("seed: 1", "seed: 2", ALL),
        ("events_per_point: 3", "events_per_point: 4", ALL),
        ("[1 GeV, 2 GeV, 3 GeV]", "[1 GeV, 2 GeV]", {"largest": {"measurement", "results"}}),
    ],
)
def test_what_a_change_of_the_study_changes(
    first: dict[str, Any], run: Run, old: str, new: str, expected: dict[str, set[str]]
) -> None:
    assert STUDY.count(old) == 1
    [line] = run(STUDY.replace(old, new), name="second")
    assert changes(first, line) == expected


def test_a_name_is_in_no_key(first: dict[str, Any], run: Run) -> None:
    text = STUDY.replace("zh:", "higgs:").replace("signal: zh", "signal: higgs")
    [line] = run(text.replace("hits", "seen"), name="second")
    then, now = keys(first), keys(line)
    assert then["yield"] == now["yield"] and then["largest"] == now["largest"]
    assert [then[f"hits.{i}"] for i in (1, 2, 3)] == [now[f"seen.{i}"] for i in (1, 2, 3)]


def test_the_content_of_a_file_counts_and_not_its_name(
    root: Path, first: dict[str, Any], run: Run
) -> None:
    (root / "table.txt").write_text("22 photon\n")
    [line] = run(STUDY, name="option")
    simulated = {"hits": {"processing"}, "yield": {"processing"}, "largest": {"results"}}
    assert changes(first, line) == simulated
    (root / "table.txt").write_text("22 gamma\n")
    (root / "cuts.txt").write_text("2\n")
    [line] = run(STUDY, name="setting")
    assert changes(first, line) == {"hits": {"measurement"}, "largest": {"results"}}
    (root / "other.txt").write_text("1\n")
    [line] = run(STUDY.replace("cuts.txt", "other.txt"), name="name")
    assert changes(first, line) == {}


def test_a_constant_of_the_detector(first: dict[str, Any], run: Run) -> None:
    at = STUDY.index("geometry: ") + len("geometry: ")
    end = STUDY.index("\n", at)

    def with_(change: str) -> str:
        return f"{STUDY[:at]}{{use: {STUDY[at:end]}, with: {{{change}}}}}{STUDY[end:]}"

    [line] = run(with_(f"{RADIUS}: 410 mm"), name="radius")
    detector = {"hits": {"detector"}, "yield": {"detector"}, "largest": {"results"}}
    assert changes(first, line) == detector | {"channels": {"measurement"}}
    [line] = run(with_("world_side: 7 m"), name="world")
    assert changes(first, line) == detector
    [line] = run(with_(f"{RADIUS}: 40 cm"), name="same")  # as it is anyway
    assert changes(first, line) == {}
    # what follows from the constant that is changed, held where it was
    [all_] = run(with_(f"{RADIUS}: 410 mm"), name="all")
    held = f"{RADIUS}: 410 mm, 'InnerTrackerBarrel.layer[id=1].rphi_layout.rc': 400 mm"
    [line] = run(with_(held), name="held")
    assert changes(all_, line) == detector


def test_the_code_of_a_class(root: Path, first: dict[str, Any], run: Run) -> None:
    (root / "m2.py").write_text((root / "m.py").read_text().replace("radius / 5", "radius / 4"))
    [line] = run(STUDY.replace("m.py:Channels", "m2.py:Channels"), name="second")
    assert changes(first, line) == {"channels": {"measurement"}}


def test_a_module_that_a_class_imports(root: Path, run: Run) -> None:
    (root / "divisor.py").write_text("DIVISOR = 5\n")
    text = (root / "m.py").read_text().replace("radius / 5", "radius / divisor.DIVISOR")
    (root / "m3.py").write_text("import divisor\n" + text)
    study = (
        f"{HEAD}measurements:\n  channels: {{use: 'm3.py:Channels', "
        f"with: {{radius: {{geometry: {RADIUS}}}}}}}\n  same: {{use: 'm.py:Channels', "
        f"with: {{radius: {{geometry: {RADIUS}}}}}}}\n"
    )
    run(study, name="before")
    (root / "divisor.py").write_text("DIVISOR = 5  # the same, written otherwise\n")
    ran = from_copies(root, study)  # in a new process, which imports it anew
    assert ran.returncode == 0, ran.stderr
    code, out, err = command("compare", root / "runs/before", root / "runs/a", "--json")
    assert code == 0, err
    found = json.loads(out)["results"]  # the software of the tests differs between processes
    assert "measurement" in found["channels"]["different"]
    assert "measurement" in found["same"]["same"]
    code, out, _ = command("compare", root / "runs/before", root / "runs/a")
    assert "  class:    divisor.py, which channels imports, differs\n" in out


def test_what_compare_says(root: Path, run: Run) -> None:
    run(STUDY, name="one")
    run(STUDY.replace("threshold: 70 keV", "threshold: 80 keV"), name="two")
    one, two = root / "runs/one", root / "runs/two"
    code, out, _ = command("compare", f"{one}:1", two)
    assert code == 0
    assert "  study:    measurements.hits.with.threshold: 70 keV | 80 keV\n" in out
    assert "  hits at energy 2 GeV  differs in the class or its settings\n    count  1 | 1\n" in out
    assert "  channels              the same\n    channels  80 | 80\n" in out
    assert f"{one}:1 and {two}\n" in out
    assert "  largest" in out and "differs in a result that is read" in out
    assert "  yield" in out and "the same" in out
    _, out, _ = command("compare", one, two, "--json")
    found = json.loads(out)["results"]
    assert found["hits.2"]["different"] == ["measurement"] and found["yield"]["different"] == []
    assert found["yield"]["values"] == [{"metric": "ratio", "first": "0.125", "second": "0.125"}]
    assert found["hits.2"]["at"]["energy"] == "2 GeV"
    run(STUDY.replace("[1 GeV, 2 GeV, 3 GeV]", "[3 GeV, 2 GeV]"), name="three")
    _, out, _ = command("compare", one, root / "runs/three")
    assert "  hits at energy 1 GeV  only in" in out
    assert (
        "  hits at energy 2 GeV  the same\n" in out and "  hits at energy 3 GeV  the same\n" in out
    )
    _, out, _ = command("compare", one, root / "runs/three", "--json")
    [only] = json.loads(out)["only_first"]
    assert only["binding"] == "hits.1" and only["at"]["energy"] == "1 GeV"
    run(STUDY.replace("[1 GeV, 2 GeV, 3 GeV]", "[4 GeV, 5 GeV]"), name="four")
    _, out, _ = command("compare", one, root / "runs/four")
    hits = [line for line in out.splitlines() if line.startswith("  hits at")]
    assert len(hits) == 5 and all("only in" in line for line in hits)
    [first] = (one / "results.jsonl").read_text().splitlines()
    line = json.loads(first)
    again = {**line, "candidate": 2, "same_as": 1, "measured": {}}
    beyond = {**line, "candidate": 3, "outcome": "invalid", "why": "beyond", "measured": {}}
    (root / "made").mkdir()
    (root / "made/results.jsonl").write_text(
        "\n".join([first, *(json.dumps(each) for each in (again, beyond))]) + "\n"
    )
    code, out, _ = command("compare", f"{root / 'made'}:2", f"{one}:1")
    assert code == 0 and "only in" not in out  # the first, proposed again
    code, _, err = command("compare", f"{root / 'made'}:3", one)
    assert code == 1 and "candidate 3 of" in err and "measured nothing (invalid: beyond)" in err
    code, _, err = command("compare", f"{one}:7", two)
    assert code == 1 and "has no candidate 7" in err
    code, _, err = command("compare", root, two)
    assert code == 1 and "holds no results of a study" in err


def test_compare_puts_the_values_of_one_point_side_by_side() -> None:
    def line(*energies: int) -> dict[str, Any]:
        values = [{"at": {"energy": f"{e} GeV", "theta": "90 deg"}, "value": e} for e in energies]
        res = {"measurement": "res", "key": {}, "metrics": {"res": {"unit": "%", "values": values}}}
        return {"measured": {"res": res}}

    [each] = compared(line(1, 10), line(10, 100)).both.values()
    assert each.metrics == (
        ("res[energy=1 GeV]", "1 %", "-"),
        ("res[energy=10 GeV]", "10 %", "10 %"),
        ("res[energy=100 GeV]", "-", "100 %"),
    )


def test_results_inside_a_study_named_from_where_they_are_find_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "inner/000003").mkdir(parents=True)
    (tmp_path / "study.json").write_text("{}")
    monkeypatch.chdir(tmp_path / "inner")
    assert _study(Path("000003")) == tmp_path.resolve()


def made_here(directory: Path) -> dict[str, list[str]]:
    """What a study simulated or reconstructed itself, by sample, and did not take over."""
    found: dict[str, list[str]] = {}
    for summary in directory.rglob("summary.json"):
        for name, sample in json.loads(summary.read_text())["samples"].items():
            for stage, part in sample["stages"].items():
                if stage != "generation" and not part.get("reused"):
                    found.setdefault(name, []).append(stage)
    return found


EVERY = {name: ["simulation"] for name in ("g_1", "g_2", "g_3", "zh", "zz", "ww")}
GUN = {name: ["simulation"] for name in ("g_1", "g_2", "g_3")}


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("cross_section: 2 pb", "cross_section: 3 pb", {}),
        ("{signal: zh, backgrounds: [zz, ww]}", "{signal: zz, backgrounds: [zh, ww]}", {}),
        ("threshold: 70 keV", "threshold: 80 keV", {}),
        ("title: One", "title: Two", {}),
        ("seed: 1", "seed: 2", EVERY),
        ("events_per_point: 3", "events_per_point: 4", EVERY),
        ("[1 GeV, 2 GeV, 3 GeV]", "[1 GeV, 2 GeV]", {}),
        ("theta: 90 deg}\n  zh", "theta: 90 deg, phi: {min: 0 deg, max: 360 deg}}\n  zh", {}),
        ("zh: {generated", "higgs: {generated", {}),
        ("energy: [1 GeV, 2 GeV, 3 GeV]", "energy: [1000 MeV, 2 GeV, 3 GeV]", {}),
        (
            f"geometry: {MINI_COMPACT}\n",
            f"geometry: {{use: {MINI_COMPACT}, with: {{world_side: 7 m}}}}\n",
            EVERY,
        ),
    ],
)
def test_another_study_serves_where_everything_is_the_same(
    root: Path, run: Run, old: str, new: str, expected: dict[str, list[str]]
) -> None:
    run(STUDY, name="first")
    assert STUDY.count(old) == 1
    text = STUDY.replace(old, new).replace(
        "signal: zh", "signal: higgs" if "higgs" in new else "signal: zh"
    )
    [line] = run(text, "--reuse", root / "runs/first", name="second")
    assert line["outcome"] == "complete", line["why"]
    assert made_here(root / "runs/second") == expected


@pytest.mark.parametrize(
    ("text", "name", "sample", "old", "new", "measurement"),
    [
        (STUDY, "zh.hepmc", "zh", "E 1 0 0", "E 1 2 0", "yield"),
        (FILES, "a.root", "g", "[3]", "[3, 4]", "hits"),
    ],
)
def test_an_edited_file_of_events_changes_their_key_and_the_study_does_not_go_on(
    root: Path, run: Run, text: str, name: str, sample: str, old: str, new: str, measurement: str
) -> None:
    if name == "a.root":
        (root / name).write_text(HITS_OF)
    [then] = run(text)
    (root / name).write_text((root / name).read_text().replace(old, new))
    [now] = run(text, name="second")
    assert changes(then, now) == {measurement: {"events"}}
    (root / "a.yaml").write_text(text)
    code, out, _ = command("run", root / "a.yaml", "--workers", "inline", "--json")
    message = json.loads(out)["error"]["message"]
    assert (
        code == 1
        and message.startswith(
            f"the study changed since it was started: {name}, a file of {sample}, was edited. "
        )
        and message.endswith("--reuse space/runs/a")
    )


def test_the_content_of_a_file_of_the_simulation_counts_for_reuse(root: Path, run: Run) -> None:
    run(STUDY, name="first")
    (root / "table.txt").write_text("22 photon\n")
    run(STUDY, "--reuse", root / "runs/first", name="second")
    assert made_here(root / "runs/second") == EVERY


def test_a_run_says_how_much_it_took_over(root: Path, run: Run) -> None:
    run(STUDY, name="first")
    (root / "b.yaml").write_text(STUDY.replace("threshold: 70 keV", "threshold: 80 keV"))
    code, out, err = command(
        "run", root / "b.yaml", "--workers", "inline", "--reuse", root / "runs/first"
    )
    assert code == 0, err
    assert "reused:     6 simulations of the other studies" in out
    # candidates that take over the same simulations count them once
    scan = "parameters: {t: {sets: measurements.hits.threshold}}\nscan: {t: [80 keV, 90 keV]}\n"
    (root / "c.yaml").write_text(STUDY + scan)
    code, out, err = command(
        "run", root / "c.yaml", "--workers", "inline", "--reuse", root / "runs/first"
    )
    assert code == 0, err
    assert "reused:     6 simulations of the other studies" in out


def test_deleting_events_leaves_those_of_the_other_study(root: Path, run: Run) -> None:
    run(STUDY, name="first")
    events = sorted((root / "runs/first").rglob("events.edm4hep.root"))
    text = STUDY.replace("threshold: 70 keV", "threshold: 80 keV")
    run(text, "--reuse", root / "runs/first", "--delete-events", name="second")
    assert events and sorted((root / "runs/first").rglob("events.edm4hep.root")) == events


def test_a_study_whose_events_were_deleted_serves_nothing_and_says_so(root: Path, run: Run) -> None:
    run(STUDY, "--delete-events", name="first")
    (root / "a.yaml").write_text(STUDY)
    code, _, err = command(
        "run", root / "a.yaml", "--workers", "inline", "--reuse", root / "runs/first"
    )
    assert code == 0 and "its events were deleted (--delete-events)" in err


def test_what_is_no_other_study_is_refused(root: Path, run: Run) -> None:
    run(STUDY, name="first")
    (root / "a.yaml").write_text(STUDY)
    for other, said in ((root, "holds no study"), (root / "runs/first", "is this study itself")):
        code, _, err = command(
            "run",
            root / "a.yaml",
            "--workers",
            "inline",
            "--output",
            root / "runs/first",
            "--reuse",
            other,
        )
        assert code == 1 and said in err
