"""What a change of a study changes in the keys of its results: no more and no less."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.unit.run.conftest import HEAD, RADIUS, results, workspace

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
    """The parts that differ, by measurement; a run that only one of them has is ``added``."""
    before, after = keys(then), keys(now)
    found: dict[str, set[str]] = {}
    for binding in before.keys() & after.keys():
        parts = before[binding].keys() | after[binding].keys()
        differ = {p for p in parts if before[binding].get(p) != after[binding].get(p)}
        if differ:
            found.setdefault(binding.partition(".")[0], set()).update(differ)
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
