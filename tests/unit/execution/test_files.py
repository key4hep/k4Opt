"""The files a task made, watched for changes until its candidate ends (no Key4hep)."""

from __future__ import annotations

import errno
import os
from dataclasses import replace
from pathlib import Path

import pytest

from k4opt import hashing
from k4opt.execution import _files
from k4opt.execution._files import Made, Observed, Tree, file_looks, snapshot
from k4opt.execution._reuse import Reuse, Source, reused
from k4opt.execution.tasks import GEOMETRY, Task, evaluator_task, stage_task
from k4opt.hashing import file_identity, stat_of

SIMULATION = stage_task("simulation", "gamma")


# --- the files a task made, and whether they are still what its record says ---


def test_a_made_file_is_named_by_its_task_and_hashed_only_if_asked(tmp_path: Path) -> None:
    path = tmp_path / "events.root"
    path.write_bytes(b"events")
    unhashed = Made.file(SIMULATION, "events", path, hashed=False)
    assert unhashed.artifact.ref == "gamma/simulation#events"
    assert (unhashed.artifact.path, unhashed.artifact.bytes) == (path, 6)
    assert unhashed.artifact.sha256 is None
    hashed = Made.file(evaluator_task("plot", "gamma"), "histogram", path, hashed=True)
    assert hashed.artifact.ref == "gamma/plot#histogram"
    assert hashed.artifact.sha256 is not None and len(hashed.artifact.sha256) == 64
    with pytest.raises(OSError, match="is no file"):
        Made.file(SIMULATION, "events", tmp_path, hashed=False)


def test_a_file_replaced_while_it_is_hashed_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.execution import _files

    path = tmp_path / "histogram.json"
    path.write_bytes(b"old")
    sha256_of = _files.sha256_of

    def replaced(file: Path, stat: object = None) -> str:
        file.write_bytes(b"new, and longer")  # between the stat and the hash
        return sha256_of(file)

    monkeypatch.setattr(_files, "sha256_of", replaced)
    # the size of one version with the hash of another, which changed() would then trust
    with pytest.raises(OSError, match="changed while it was hashed"):
        Made.file(evaluator_task("plot", "gamma"), "histogram", path, hashed=True)


@pytest.mark.parametrize("hashed", [False, True])
def test_a_made_file_is_changed_once_its_stat_or_its_bytes_are(
    tmp_path: Path, hashed: bool
) -> None:
    path = tmp_path / "events.root"
    path.write_bytes(b"events")
    made = Made.file(SIMULATION, "events", path, hashed=hashed)
    assert not made.changed()
    os.utime(path, ns=(1, 1))  # another stat, the same bytes: only a hash tells them apart
    assert made.changed() is not hashed
    # other bytes, of another size: a rewrite of the same size within one tick of the kernel's
    # clock keeps every stat (the limit _sha256 documents)
    path.write_bytes(b"other events")
    assert made.changed()
    path.unlink()
    assert made.changed()


def test_the_changed_files_are_those_of_the_tasks_observed(tmp_path: Path) -> None:
    kept, rewritten = tmp_path / "kept.root", tmp_path / "rewritten.root"
    for path in (kept, rewritten):
        path.write_bytes(b"events")
    pion = stage_task("simulation", "pion")
    observed = {
        SIMULATION: Observed({"events": Made.file(SIMULATION, "events", kept, hashed=False)}),
        GEOMETRY: Observed(),
        pion: Observed({"events": Made.file(pion, "events", rewritten, hashed=False)}),
    }
    rewritten.write_bytes(b"more events")
    assert list(file_looks(observed)) == ["pion/simulation#events"]


def test_a_file_that_is_not_there_is_looked_at_again_and_never_taken_for_one_that_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # where the record is written is not always where the file was made: one not seen there yet
    # is not one with other bytes, and is looked at again before it is said to be gone
    (tmp_path / "geometry").mkdir()
    xml, events = tmp_path / "geometry" / "a.xml", tmp_path / "events.root"
    xml.write_text("<a/>")
    events.write_bytes(b"events")
    observed = {
        GEOMETRY: Observed(tree=Tree.of(tmp_path / "geometry")),
        SIMULATION: Observed({"events": Made.file(SIMULATION, "events", events, hashed=True)}),
    }
    looks: list[float] = []
    late = [True]

    def seen_late(pause: float) -> None:
        looks.append(pause)
        if len(looks) == 3 and late:
            late.clear()
            xml.write_text("<a/>")
            events.write_bytes(b"events")

    monkeypatch.setattr(_files.time, "sleep", seen_late)
    xml.unlink()
    events.unlink()
    assert _files.file_looks(observed) == {
        "geometry/a.xml": "gone",
        "gamma/simulation#events": "gone",
    }
    assert _files.settled_looks(observed) == {} and looks == list(_files.GONE_LOOKS[:3])
    events.unlink()
    looks.clear()
    assert _files.settled_looks(observed) == {"gamma/simulation#events": "gone"}
    assert looks == list(_files.GONE_LOOKS)
    xml.write_text("<a>edited</a>")  # changed, wherever it is looked at: not waited for
    looks.clear()
    assert _files.settled_looks(observed) == {
        "geometry/a.xml": "changed",
        "gamma/simulation#events": "gone",
    }
    assert looks == [0.0]


def test_a_tree_is_changed_by_any_file_in_it_that_changes_goes_or_is_added(
    tmp_path: Path,
) -> None:
    (tmp_path / "compact").mkdir()
    (tmp_path / "compact" / "a.xml").write_text("<a/>")
    (tmp_path / "b.xml").write_text("<b/>")
    tree = Tree.of(tmp_path)
    assert list(tree.stats) == ["b.xml", "compact/a.xml"] and tree.changed() == []
    (tmp_path / "compact" / "a.xml").write_text("<a>edited</a>")
    (tmp_path / "b.xml").unlink()
    (tmp_path / "c.xml").write_text("<c/>")
    assert tree.changed() == ["b.xml", "compact/a.xml", "c.xml"]
    observed = {GEOMETRY: Observed(tree=tree)}
    assert list(file_looks(observed)) == [
        "geometry/b.xml",
        "geometry/compact/a.xml",
        "geometry/c.xml",
    ]


def test_a_tree_whose_stats_are_others_is_unchanged_if_its_bytes_are_the_same(
    tmp_path: Path,
) -> None:
    # stats hold only where they were taken: a machine that sees the directory with other times
    # or inodes reads the same tree, by the hash of each file, as an artifact is told by its own
    (tmp_path / "compact").mkdir()
    a, b = tmp_path / "compact" / "a.xml", tmp_path / "b.xml"
    a.write_text("<a/>")
    b.write_text("<b/>")
    tree = Tree.of(tmp_path)
    assert tree.hashes is not None and set(tree.hashes) == set(tree.stats)
    os.utime(a, ns=(1, 1))  # another stat, the same bytes
    b.write_text("<b/>")  # rewritten with what it held
    os.utime(b, ns=(2, 2))  # (within one tick of the kernel's clock its times would stay)
    assert tree.changed() == []
    assert Tree(tree.root, tree.stats).changed() == ["b.xml", "compact/a.xml"]  # not hashed
    a.write_text("<A/>")  # the same size, other bytes
    os.utime(a, ns=(3, 3))  # a stat of its own, whatever the clock's tick
    assert tree.changed() == ["compact/a.xml"]


def test_a_filesystem_that_cannot_say_is_no_change_of_a_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a file that went changed; one the filesystem cannot look at, or read, did not: whoever
    # asks is told that the filesystem failed, and decides nothing about the file
    (tmp_path / "geometry").mkdir()
    path, xml = tmp_path / "events.root", tmp_path / "geometry" / "a.xml"
    path.write_bytes(b"events")
    xml.write_text("<a/>")
    made = Made.file(SIMULATION, "events", path, hashed=True)
    tree = Tree.of(tmp_path / "geometry")
    stat = os.stat

    def failing(file: object, *args: object, **more: object) -> os.stat_result:
        if str(file) in (str(path), str(xml)):
            raise OSError(errno.EIO, "Input/output error", str(file))
        return stat(file, *args, **more)  # type: ignore[arg-type]

    with monkeypatch.context() as patched:
        patched.setattr(os, "stat", failing)
        with pytest.raises(OSError, match="Input/output error"):
            made.changed()
        with pytest.raises(OSError, match="Input/output error"):
            tree.changed()
        with pytest.raises(OSError, match="Input/output error"):
            file_looks({SIMULATION: Observed({"events": made})})
        with pytest.raises(OSError, match="Input/output error"):
            Made.file(SIMULATION, "events", path, hashed=True)
    os.utime(path, ns=(1, 1))  # hashed again: read, which fails
    os.utime(xml, ns=(1, 1))
    with monkeypatch.context() as patched:
        patched.setattr(hashing, "_read", _eio)
        with pytest.raises(OSError, match="Input/output error"):
            made.changed()
        with pytest.raises(OSError, match="Input/output error"):
            tree.changed()
    assert not made.changed() and tree.changed() == []
    path.unlink()
    xml.unlink()
    assert made.changed() and tree.changed() == ["a.xml"]  # gone: that is a change
    with pytest.raises(FileNotFoundError):
        Made.file(SIMULATION, "events", path, hashed=True)


def _eio(name: str) -> str:
    raise OSError(errno.EIO, "Input/output error", name)


def test_a_snapshot_is_the_hash_of_the_file_at_its_stat(tmp_path: Path) -> None:
    path = tmp_path / "events.root"
    path.write_bytes(b"events")
    stat, identity = snapshot(path)
    assert stat == stat_of(path) and identity == file_identity(path)
    with pytest.raises(OSError, match="is no file"):
        snapshot(tmp_path / "missing")


@pytest.mark.parametrize(
    ("observed", "why"),
    [
        ({"level": "libraries", "complete": True}, "not observed at the files level"),
        ({"level": "files", "complete": False}, "not observed at the files level"),
        ({"level": "files", "complete": True, "network": True}, "used the network"),
        ({"level": "files", "complete": True}, "its footprint is missing"),
    ],
)
def test_an_output_of_another_study_needs_to_be_known_whole(
    tmp_path: Path, observed: dict[str, object], why: str
) -> None:
    made = Source(tmp_path / "e", 1, "0" * 64, "r", "gamma/simulation", tmp_path)
    other = replace(made, recorded=True, across=True, observed=observed)
    assert why in (other.refused() or "")


def test_a_reused_output_replaced_after_it_was_checked_is_seen_changed(tmp_path: Path) -> None:
    path = tmp_path / "events.root"
    path.write_bytes(b"events")
    identity = file_identity(path)
    reuse = Reuse()
    size, sha256 = identity["bytes"], identity["sha256"]
    assert isinstance(size, int) and isinstance(sha256, str)
    reuse.add("signature", Source(path, size, sha256, "record", "gamma/simulation", tmp_path))
    found = reuse.find("signature")
    assert found is not None
    source, stat = found
    path.write_bytes(b"other events")  # between the check and the watch
    _, observed = reused(
        Task(SIMULATION, (GEOMETRY,), "samples/gamma/simulation"), source, stat, tmp_path
    )
    # watched from the stat at which its hash was checked, so the other bytes are seen
    assert list(file_looks({SIMULATION: observed})) == ["gamma/simulation#events"]


def test_one_look_tells_a_file_that_is_gone_from_one_that_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # where a task runs on another machine, a file that machine does not see says nothing of
    # the file; one that goes while it is hashed again is gone too, never "changed" (two looks,
    # one for each question, took a file that went between them for one that changed)
    from k4opt.execution import _files

    path = tmp_path / "events.root"
    path.write_bytes(b"events")
    made = Made.file(stage_task("simulation", "gamma"), "events", path, hashed=True)
    assert made.look() == "same"
    os.utime(path, ns=(1, 1))  # another stat, the same bytes
    assert made.look() == "same"

    def went(file: Path, stat: object) -> str:
        raise FileNotFoundError(2, "No such file or directory", str(file))

    with monkeypatch.context() as patched:
        patched.setattr(_files, "sha256_of", went)
        assert made.look() == "gone" and made.changed()
    path.write_bytes(b"other bytes, of another size")
    assert made.look() == "changed"
    path.unlink()
    assert made.look() == "gone"

    (tmp_path / "geo").mkdir()
    (tmp_path / "geo" / "a.xml").write_text("a")
    (tmp_path / "geo" / "b.xml").write_text("b")
    tree = Tree.of(tmp_path / "geo")
    (tmp_path / "geo" / "a.xml").unlink()
    (tmp_path / "geo" / "b.xml").write_text("other")
    (tmp_path / "geo" / "c.xml").write_text("added")
    assert tree.looks() == {"a.xml": "gone", "b.xml": "changed", "c.xml": "changed"}
    assert tree.changed() == ["a.xml", "b.xml", "c.xml"]
