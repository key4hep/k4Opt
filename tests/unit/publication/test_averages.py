"""The averages of a study's parameters in a publication: a file of their own, which never changes
and never keeps a study from being published."""

from __future__ import annotations

import hashlib
import io
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from k4opt.cli import main
from k4opt.optimization import StudyResults, effects
from k4opt.publication import Catalog, PublicationError, publish, write
from k4opt.publication.averages import averaged, effects_file
from k4opt.publication.catalog import CATALOG_NAME

GRID = Path(__file__).resolve().parents[3] / "studio" / "tests" / "fixtures" / "grid.json"


@pytest.fixture
def results() -> StudyResults:
    return StudyResults.from_dict(json.loads(GRID.read_text()))


def made(results: StudyResults, root: Path) -> dict[str, object] | None:
    snapshot = hashlib.sha256(results.to_json().encode()).hexdigest()
    return averaged(results, root, snapshot, io.StringIO())


def test_the_averages_are_a_file_the_catalog_names(tmp_path: Path, results: StudyResults) -> None:
    entry = publish(results, tmp_path, effects=made(results, tmp_path))
    assert entry.effects is not None
    data = (tmp_path / entry.effects.path).read_bytes()
    assert entry.effects.sha256 == hashlib.sha256(data).hexdigest()
    assert entry.effects.path == f"studies/{results.id}/effects/{entry.effects.sha256[:16]}.json"
    held = json.loads(data)
    assert (held["format"], held["snapshot"]) == ("k4opt.effects/1", entry.snapshot.sha256)
    assert held["studies"][0]["objectives"][0]["status"] == "exact"
    # the snapshot is the study alone, whatever is made of it
    assert (tmp_path / entry.snapshot.path).read_text() == results.to_json()
    assert Catalog.from_json((tmp_path / CATALOG_NAME).read_bytes()).studies == (entry,)


def test_publishing_again_makes_nothing_new(tmp_path: Path, results: StudyResults) -> None:
    first = publish(results, tmp_path, effects=made(results, tmp_path))
    assert made(results, tmp_path) is None
    assert publish(results, tmp_path) == first  # those published stay


def test_other_settings_add_a_version_and_keep_the_one_before(
    tmp_path: Path, results: StudyResults, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = publish(results, tmp_path, effects=made(results, tmp_path))
    assert first.effects is not None
    before = (tmp_path / first.effects.path).read_bytes()
    monkeypatch.setattr(effects, "WELL", 5)
    second = publish(results, tmp_path, effects=made(results, tmp_path))
    assert second.effects is not None and second.effects != first.effects
    assert second.snapshot == first.snapshot
    assert (tmp_path / first.effects.path).read_bytes() == before


def test_averages_that_cannot_be_written_do_not_stop_the_study(
    tmp_path: Path, results: StudyResults, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt import jsonio

    original = jsonio.publish

    def refused(path: Path, *args: Any, **kwargs: Any) -> None:
        if "effects" in path.parts:
            raise PermissionError(13, "Permission denied")
        original(path, *args, **kwargs)

    found = made(results, tmp_path)
    monkeypatch.setattr(jsonio, "publish", refused)
    said: list[str] = []
    entry = publish(results, tmp_path, effects=found, warn=said.append)
    assert entry.effects is None and (tmp_path / entry.snapshot.path).is_file()
    assert any("averages were not published" in message for message in said)


@pytest.mark.parametrize("wrong", [{"studies": [{"objectives": [{}]}]}, {"studies": [{1, 2}]}])
@pytest.mark.parametrize("is_first", [True, False])
def test_averages_of_another_form_are_told_and_the_study_is_published(
    tmp_path: Path, results: StudyResults, wrong: dict[str, object], is_first: bool
) -> None:
    before = publish(results, tmp_path, effects=None if is_first else made(results, tmp_path))
    said: list[str] = []
    assert publish(results, tmp_path, effects=wrong, warn=said.append) == before
    assert (before.effects is None) == is_first
    assert any("averages were not published" in message for message in said)


def test_a_state_published_already_is_not_read_again_to_refuse_an_earlier_one(
    tmp_path: Path, results: StudyResults, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = publish(results, tmp_path)
    monkeypatch.setattr(write, "_refuse_earlier", lambda *a: pytest.fail("read"))
    write.check_target(results, tmp_path, entry.snapshot.sha256)


def test_a_catalog_from_before_the_averages_is_read(tmp_path: Path, results: StudyResults) -> None:
    entry = publish(results, tmp_path)
    data = json.loads((tmp_path / CATALOG_NAME).read_text())
    assert data["studies"][0].pop("effects") is None
    assert Catalog.from_json(json.dumps(data)).studies == (entry,)


@pytest.mark.parametrize(
    "changed",
    [{"path": "studies/../x.json"}, {"sha256": "0"}, {"bytes": 2**40}, {"more": 1}],
)
def test_an_entry_names_no_other_file(
    tmp_path: Path, results: StudyResults, changed: dict[str, Any]
) -> None:
    publish(results, tmp_path, effects=made(results, tmp_path))
    data = json.loads((tmp_path / CATALOG_NAME).read_text())
    data["studies"][0]["effects"] |= changed
    with pytest.raises(PublicationError, match="effects"):
        Catalog.from_json(json.dumps(data))


def test_averages_that_failed_are_made_again(
    tmp_path: Path, results: StudyResults, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What failed may have been short of memory once; what a study cannot say stays said."""
    surrogate = pytest.importorskip("k4opt.optimization._surrogate")
    last = results.trials[-1].number
    front = tuple(number for number in results.pareto if number != last)
    results = replace(results, trials=results.trials[:-1], pareto=front)

    def broken(*args: Any) -> None:
        raise MemoryError("no room")

    def reasons(root: Path) -> list[str | None]:
        entry = Catalog.from_json((root / CATALOG_NAME).read_bytes()).study(results.id)
        assert entry is not None and entry.effects is not None
        held = json.loads((root / entry.effects.path).read_bytes())
        return [each["reason"] for each in held["studies"][0]["objectives"]]

    with monkeypatch.context() as patched:
        patched.setattr(surrogate, "predicted", broken)
        publish(results, tmp_path, effects=made(results, tmp_path))
    assert reasons(tmp_path) == ["failed", "failed"]
    with monkeypatch.context() as patched:  # installed, and broken
        patched.setattr(effects, "_surrogate", lambda: None)
        publish(results, tmp_path, effects=made(results, tmp_path))
    assert reasons(tmp_path) == ["unavailable", "unavailable"]
    publish(results, tmp_path, effects=made(results, tmp_path))
    assert not {"failed", "unavailable"} & set(reasons(tmp_path))
    assert made(results, tmp_path) is None


def test_averages_never_replace_better_ones_also_not_those_published_meanwhile(
    tmp_path: Path, results: StudyResults
) -> None:
    better = made(results, tmp_path)  # both are begun before either is published
    assert better is not None
    fewer = json.loads(json.dumps(better))
    for each in fewer["studies"][0]["objectives"]:
        each.update(status="measured", reason="unavailable", one=[], two=[])
    before = publish(results, tmp_path, effects=better)
    said: list[str] = []
    after = publish(results, tmp_path, effects=fewer, warn=said.append)
    assert after == before and before.effects is not None
    assert said[-1] == "the averages published before stay: those made now would be fewer"
    later = publish(results, tmp_path, effects={**better, "made_with": {}})  # as many: these
    assert later.effects not in (None, before.effects)


def test_software_that_cannot_be_read_stops_no_publication(
    tmp_path: Path, results: StudyResults, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unreadable() -> dict[str, object]:
        raise OSError("disk")

    before = publish(results, tmp_path, effects=made(results, tmp_path))
    monkeypatch.setattr("k4opt.publication.averages.made_with", unreadable)
    monkeypatch.setattr("k4opt.publication.cli.load_results", lambda path: results)
    err = io.StringIO()
    command = ["publish", "s", "--output", str(tmp_path), "--yes"]
    assert main(command, stdout=io.StringIO(), stderr=err) == 0
    assert "no new averages: OSError: disk" in err.getvalue()
    entry = Catalog.from_json((tmp_path / CATALOG_NAME).read_bytes()).study(results.id)
    assert entry is not None and entry.effects == before.effects is not None


def test_averages_say_of_which_snapshot_they_are_whatever_they_hold(results: StudyResults) -> None:
    held = {"format": "another", "snapshot": "0" * 64, "studies": []}
    data = json.loads(effects_file(results.id, "a" * 64, held)[1])
    assert (data["format"], data["snapshot"]) == ("k4opt.effects/1", "a" * 64)


def test_a_catalog_that_is_refused_is_refused_before_anything_is_computed(
    tmp_path: Path, results: StudyResults, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("k4opt.publication.cli.load_results", lambda path: results)
    monkeypatch.setattr("k4opt.publication.cli.averaged", lambda *a: pytest.fail("computed"))
    command = ["publish", "s", "--output", str(tmp_path), "--yes"]
    publish(replace(results, exhausted=True), tmp_path)
    earlier = replace(results, exhausted=False)
    monkeypatch.setattr("k4opt.publication.cli.load_results", lambda path: earlier)
    err = io.StringIO()
    assert main(command, stdout=io.StringIO(), stderr=err) == 1
    assert "holds a later state" in err.getvalue()
    (tmp_path / CATALOG_NAME).write_text("{")
    err = io.StringIO()
    assert main(command, stdout=io.StringIO(), stderr=err) == 1
    assert "is left as it is" in err.getvalue()
