"""Atomic result publication: a partial or competing write never replaces a result."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from k4opt import jsonio


def test_success_is_complete_json(tmp_path: Path) -> None:
    path = tmp_path / "result.json"
    jsonio.write_json(path, {"result": [1, 2]})
    assert json.loads(path.read_text()) == {"result": [1, 2]}
    assert list(tmp_path.iterdir()) == [path]


def test_the_file_is_staged_beside_its_destination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # AFS and EOS refuse a hard link from another directory
    link = jsonio.os.link
    staged: list[Path] = []

    def recording(source: Path, destination: Path) -> None:
        staged.append(Path(source))
        link(source, destination)

    monkeypatch.setattr(jsonio.os, "link", recording)
    jsonio.write_json(tmp_path / "result.json", {})
    assert [path.parent for path in staged] == [tmp_path]


def test_the_content_is_on_disk_before_it_is_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    fsync, link = jsonio.os.fsync, jsonio.os.link

    def syncing(descriptor: int) -> None:
        events.append("fsync")
        fsync(descriptor)

    def linking(source: Path, destination: Path) -> None:
        # what EOS shows a reader of a hard link to unsynced bytes: nothing, for a moment
        events.append(f"link {Path(source).read_text().count('value')}")
        link(source, destination)

    monkeypatch.setattr(jsonio.os, "fsync", syncing)
    monkeypatch.setattr(jsonio.os, "link", linking)
    jsonio.write_json(tmp_path / "summary.json", {"value": 1})
    assert events == ["fsync", "link 1"]
    assert json.loads((tmp_path / "summary.json").read_text()) == {"value": 1}


def test_the_file_has_the_permissions_of_an_ordinary_file(tmp_path: Path) -> None:
    ordinary = tmp_path / "ordinary"
    ordinary.write_text("")
    jsonio.write_json(tmp_path / "result.json", {})
    assert (tmp_path / "result.json").stat().st_mode == ordinary.stat().st_mode


def test_failed_serialization_leaves_no_partial_file(tmp_path: Path) -> None:
    with pytest.raises(TypeError):
        jsonio.write_json(tmp_path / "result.json", {"partial": 1, "bad": object()})
    assert list(tmp_path.iterdir()) == []


def test_failed_publication_cleans_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def denied(*args: Any, **kwargs: Any) -> None:
        raise PermissionError("denied")

    monkeypatch.setattr(jsonio.os, "link", denied)
    with pytest.raises(PermissionError):
        jsonio.write_json(tmp_path / "result.json", {"complete": True})
    assert list(tmp_path.iterdir()) == []


def test_a_concurrently_created_destination_is_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "result.json"
    link = jsonio.os.link

    def competing(staged: Path, destination: Path) -> None:
        path.write_text("someone else's result")
        link(staged, destination)

    monkeypatch.setattr(jsonio.os, "link", competing)
    with pytest.raises(FileExistsError):
        jsonio.write_json(path, {"ours": True})
    assert path.read_text() == "someone else's result"
    assert list(tmp_path.iterdir()) == [path]


def test_a_replacement_is_whole_on_disk_before_it_takes_the_place_of_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "catalog.json"
    jsonio.replace(path, "old\n")  # also where there is none yet
    events: list[str] = []
    fsync, rename = jsonio.os.fsync, jsonio.os.replace

    def syncing(descriptor: int) -> None:
        events.append("fsync")
        fsync(descriptor)

    def renaming(source: Path, destination: Path) -> None:
        events.append(f"replace {Path(source).parent == tmp_path} {path.read_text().strip()}")
        rename(source, destination)

    monkeypatch.setattr(jsonio.os, "fsync", syncing)
    monkeypatch.setattr(jsonio.os, "replace", renaming)
    jsonio.replace(path, "new\n")
    assert events == ["fsync", "replace True old"]  # staged beside it, the old one until then
    assert path.read_text() == "new\n"
    assert list(tmp_path.iterdir()) == [path]


def test_a_failed_replacement_leaves_the_file_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "catalog.json"
    jsonio.replace(path, "old\n")

    def failing(descriptor: int) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(jsonio.os, "fsync", failing)
    with pytest.raises(OSError, match="disk full"):
        jsonio.replace(path, "new\n")
    assert path.read_text() == "old\n"
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize(
    ("code", "raised"),
    [("EINVAL", False), ("ENOTSUP", False), ("ENOSYS", False), ("EIO", True), ("ENOSPC", True)],
)
def test_a_directory_sync_fails_only_for_what_may_not_be_durable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: str, raised: bool
) -> None:
    """A filesystem that cannot sync a directory at all loses nothing by it; an I/O error or a
    full disk may have lost the entries, and is said."""
    import errno

    from k4opt import jsonio

    def refused(descriptor: int) -> None:
        raise OSError(getattr(errno, code), code)

    monkeypatch.setattr(jsonio.os, "fsync", refused)
    if raised:
        with pytest.raises(OSError, match=code):
            jsonio.sync_directory(tmp_path)
    else:
        jsonio.sync_directory(tmp_path)
    with pytest.raises(FileNotFoundError):  # a directory that cannot be opened is no sync
        jsonio.sync_directory(tmp_path / "missing")


def test_a_link_that_answers_eio_is_decided_by_what_is_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # EOS may answer the link that loses a race with EIO instead of EEXIST (measured on CERN's
    # batch nodes), and might answer one that made it the same way: what is there decides
    import errno
    import os

    link = os.link

    def made_then_eio(source: Any, destination: Any) -> None:
        link(source, destination)
        raise OSError(errno.EIO, "Input/output error")

    def eio(source: Any, destination: Any) -> None:
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(os, "link", made_then_eio)
    jsonio.publish(tmp_path / "ours", "mine\n")  # it made it: published
    assert (tmp_path / "ours").read_text() == "mine\n"
    (tmp_path / "theirs").write_text("another's\n")
    monkeypatch.setattr(os, "link", eio)
    with pytest.raises(FileExistsError):  # another's is there: the link lost
        jsonio.publish(tmp_path / "theirs", "mine\n")
    assert (tmp_path / "theirs").read_text() == "another's\n"
    with pytest.raises(OSError, match="Input/output error") as raised:  # nothing is there
        jsonio.publish(tmp_path / "none", "mine\n")
    assert raised.value.errno == errno.EIO and not isinstance(raised.value, FileExistsError)
    assert sorted(path.name for path in tmp_path.iterdir()) == ["ours", "theirs"]


def test_equal_bytes_of_another_writer_are_no_link_that_made_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # two writers of the same bytes: the one whose link answered EIO did not publish, whatever
    # the file holds. It used to be told it had
    import errno
    import os

    def eio(source: Any, destination: Any) -> None:
        raise OSError(errno.EIO, "Input/output error")

    (tmp_path / "claim").write_text("same\n")
    monkeypatch.setattr(os, "link", eio)
    with pytest.raises(FileExistsError):
        jsonio.publish(tmp_path / "claim", "same\n")


def test_a_staged_file_that_cannot_be_removed_fails_nothing_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the link made it: the file is published, and a lock or a claim held, whatever becomes of
    # the hidden file it was staged in
    import errno

    def stale(self: Path, missing_ok: bool = False) -> None:
        raise OSError(errno.ESTALE, "Stale file handle")

    monkeypatch.setattr(Path, "unlink", stale)
    jsonio.publish(tmp_path / "lock", "held\n")
    jsonio.replace(tmp_path / "state", "new\n")
    monkeypatch.undo()
    assert (tmp_path / "lock").read_text() == "held\n"
    assert (tmp_path / "state").read_text() == "new\n"


def test_a_link_to_the_staged_file_is_no_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the destination is a symbolic link to the staged file: looked at through the link it
    # would be "the same file", and be gone with the staged one
    import errno
    import os

    def linked_elsewhere(source: Any, destination: Any) -> None:
        os.symlink(source, destination)
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(os, "link", linked_elsewhere)
    with pytest.raises(FileExistsError):
        jsonio.publish(tmp_path / "claim", "mine\n")
