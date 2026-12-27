"""The commands to run a study's trials again in a publication: a file of their own, whose copies of
changed files the author approves."""

from __future__ import annotations

import hashlib
import io
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from k4opt.cli import main
from k4opt.optimization import StudyResults
from k4opt.optimization.commands import changed_files, without_changed_files
from k4opt.publication import Catalog, PublicationError, cli, publish, write
from k4opt.publication.catalog import CATALOG_NAME

FIXTURES = Path(__file__).resolve().parents[3] / "studio" / "tests"
COMMANDS: dict[str, Any] = json.loads((FIXTURES / "commands.json").read_text())


@pytest.fixture
def results() -> StudyResults:
    return StudyResults.from_dict(json.loads((FIXTURES / "fixtures" / "grid.json").read_text()))


def test_the_commands_are_a_file_the_catalog_names(tmp_path: Path, results: StudyResults) -> None:
    entry = publish(results, tmp_path, commands=COMMANDS)
    assert entry.commands is not None
    data = (tmp_path / entry.commands.path).read_bytes()
    assert entry.commands.sha256 == hashlib.sha256(data).hexdigest()
    assert entry.commands.path == f"studies/{results.id}/commands/{entry.commands.sha256[:16]}.json"
    held = json.loads(data)
    assert held == {
        "format": "k4opt.commands/1",
        "snapshot": entry.snapshot.sha256,
        **COMMANDS,
    }
    assert Catalog.from_json((tmp_path / CATALOG_NAME).read_bytes()).studies == (entry,)


def test_those_published_stay_for_the_same_results_alone(
    tmp_path: Path, results: StudyResults
) -> None:
    earlier = replace(results, exhausted=False)
    first = publish(earlier, tmp_path, commands=COMMANDS)
    assert publish(earlier, tmp_path) == first
    left = publish(earlier, tmp_path, commands=without_changed_files(COMMANDS))
    assert left.commands not in (None, first.commands)
    assert left.snapshot == first.snapshot
    assert results.exhausted  # a later state, whose commands these are not
    assert publish(results, tmp_path).commands is None


def test_commands_with_a_secret_are_refused_before_anything_is_written(
    tmp_path: Path, results: StudyResults
) -> None:
    held = json.loads(json.dumps(COMMANDS))
    held["commands"][0].append("--url=https://ada:" + "hunter2hunter2@example.org/x")
    with pytest.raises(PublicationError, match=r"the commands' .*looks like it holds"):
        publish(results, tmp_path, commands=held)
    assert not (tmp_path / "studies").exists()


def test_commands_too_large_are_refused_before_anything_is_written(
    tmp_path: Path, results: StudyResults, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(write, "MAX_COMMANDS_BYTES", 1000)
    with pytest.raises(PublicationError, match="more than the 1000"):
        publish(results, tmp_path, commands=COMMANDS)
    assert not (tmp_path / "studies").exists()


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.mark.parametrize(
    ("answer", "more", "holds"),
    [
        ("y\n", [], True),
        ("n\n", [], False),
        ("", [], False),
        (None, [], False),  # no one to ask
        (None, ["--include-changed"], True),
    ],
)
def test_the_changed_files_are_published_only_if_approved(
    tmp_path: Path,
    results: StudyResults,
    monkeypatch: pytest.MonkeyPatch,
    answer: str | None,
    more: list[str],
    holds: bool,
) -> None:
    monkeypatch.setattr(cli, "load_results", lambda path: results)
    monkeypatch.setattr(cli, "fitting", lambda *args: COMMANDS)
    monkeypatch.setattr(sys, "stdin", io.StringIO() if answer is None else Terminal(answer))
    out, err = io.StringIO(), io.StringIO()
    args = ["publish", "study", "--output", str(tmp_path), "--no-effects", "--yes", *more]
    assert main(args, stdout=out, stderr=err) == 0, err.getvalue()
    (path,) = tmp_path.glob("studies/*/commands/*.json")
    held = json.loads(path.read_text())
    assert bool(changed_files(held)) == holds
    assert "ECalBarrel_o2_v01_03.xml   3 versions" in out.getvalue()
    assert ("--include-changed to publish" in out.getvalue()) == (answer is None and not more)
    assert ("files k4opt changed? " in out.getvalue()) == (answer is not None)
