"""The files a sample's events are read from: what a problem may write, which files that is, and
which events of them."""

from __future__ import annotations

import hashlib
import json
import os
import signal
import time
from pathlib import Path

import pytest

from k4opt import event_files, hashing, xrootd
from k4opt.event_files import EventFile, EventFilesError, copy_events, find, listed, parts
from k4opt.execution.stages import executors
from k4opt.program import ProgramError
from tests.support import stack

COMPACT = "/cvmfs/somewhere/ALLEGRO_o1_v03.xml"


@pytest.mark.parametrize(
    ("files", "message"),
    [
        (None, "simulation.files: must be a path, a pattern such as"),
        ([], "simulation.files: must be a path, a pattern such as"),
        ("", "simulation.files: must be a path, got ''"),
        (["a.root", 3], r"simulation.files\[1\]: must be a path, got 3"),
        ("events", "is no EDM4hep file .*; for the files of a directory, write events/"),
        ("events/zbb_*", r"is no EDM4hep file .*; write events/zbb_\*\.root$"),
        ("events/*.txt", r"is no EDM4hep file \(\.root or \.sio\)$"),
        ("zh.hepmc", "is no EDM4hep file .*; a generator file is the generation's"),
        ("$DATA/a.root", "variables are not replaced here"),
        ("a/**/b.root", "a pattern stands for files of one directory"),
        ("a/*/b.root", "a pattern stands for files of one directory"),
        ("https://cern.ch/a.root", "must be a path or a root:// URL"),
        ("root://eospublic.cern.ch/eos/a.root", "must be root://SERVER//PATH, with two slashes"),
        ("root://me:word@eospublic.cern.ch//eos/a.root", "takes no user name; log in"),
        ("root://eospublic.cern.ch//eos/a_?.root", r"takes no space, \? or #"),
        ("root://eospublic.cern.ch#x//eos/a.root", r"takes no space, \? or #"),
        ("root://eospublic.cern.ch//eos/a\0.root", r"takes no space, \? or #"),
        ("root://-l//eos/a.root", "must be root://SERVER//PATH"),  # xrdfs would take an option
        ("root://eospublic.cern.ch//eos/a.sio", "podio reads only .root files from a server"),
        ("root://eospublic.cern.ch//eos/*/a.root", "a pattern stands for files of one directory"),
        ("root://eospublic.cern.ch//eos/a", "is no EDM4hep file"),
    ],
)
def test_what_names_no_files_is_refused(files: object, message: str) -> None:
    check = executors("simulation")["files"].options
    with pytest.raises(ProgramError, match=message):
        check({} if files is None else {"files": files}, ())  # type: ignore[dict-item]


@pytest.mark.parametrize(
    "url",
    [
        "root://there?authz=SECRET//eos/a.root",
        "root://there?authz=SECRET",
        "root://there//eos/a.root?authz=SECRET",
        "root://there//eos/$A.root?authz=SECRET",
        "root://there#SECRET//eos/a.root",
        "root://me:SECRET@there//eos/a.root",
        "root:///me:SECRET@there//eos/a.root",
        "https://there/a.root?authz=SECRET",
        "https://there/$A.root?authz=SECRET",
    ],
)
def test_a_url_that_may_hold_a_secret_is_refused_without_quoting_it(url: str) -> None:
    with pytest.raises(ProgramError) as refused:
        executors("simulation")["files"].options({"files": url}, ())
    assert "SECRET" not in str(refused.value)
    for read in (xrootd.version, xrootd.sha256):
        with pytest.raises(FileNotFoundError) as unread:
            read(url)
        assert "SECRET" not in str(unread.value)


def test_a_stage_read_from_files_takes_nothing_else() -> None:
    for stage in ("simulation", "reconstruction"):
        executor = executors(stage)["files"]
        executor.options({"files": ["a.root", "b_*.sio"]}, ())
        with pytest.raises(ProgramError, match=f"{stage}: .* so it takes no physics.list"):
            executor.options({"files": "a.root", "physics.list": "FTFP_BERT"}, ())
        with pytest.raises(ProgramError, match="the same for every candidate"):
            executor.settable("files")


def test_a_pattern_stands_for_its_files_in_the_order_of_their_names(tmp_path: Path) -> None:
    for name in ("b_2.root", "b_1.root", "b_10.root", ".b_0.root", "b_1.txt", "a.root"):
        (tmp_path / name).touch()
    found = listed(["b_*.root", "a.root", "b_1.root"], lambda text: tmp_path / text)
    assert [path.name for path in found] == ["b_1.root", "b_10.root", "b_2.root", "a.root"]
    for wrong, message in (("c_*.root", "no file matches"), ("c.root", "No such file")):
        with pytest.raises(EventFilesError, match=message):
            listed([wrong], lambda text: tmp_path / text)


def test_the_events_of_a_dataset_are_read_from_the_first_one_asked_for() -> None:
    # three files of 40,000 events, 30,000 at a time from where each slice starts
    files = [EventFile(Path(f"zbb_{i}.root"), 40_000) for i in range(3)]
    assert parts(files, 0, 30_000) == [(0, 0, 30_000)]
    assert parts(files, 30_000, 30_000) == [(0, 30_000, 40_000), (1, 0, 20_000)]
    assert parts(files, 60_000, 30_000) == [(1, 20_000, 40_000), (2, 0, 10_000)]
    assert parts(files, 0, 120_000) == [(0, 0, 40_000), (1, 0, 40_000), (2, 0, 40_000)]
    small = [EventFile(Path(str(i)), n) for i, n in enumerate((2, 0, 1, 5))]
    assert parts(small, 1, 3) == [(0, 1, 2), (2, 0, 1), (3, 0, 1)]


def written(path: Path, *cells: list[int], **more: object) -> Path:
    """The file ``path`` of the fake podio: an event for each of ``cells``."""
    path.write_text(json.dumps({"events": list(cells), **more}))
    return path


@pytest.fixture
def podio(monkeypatch: pytest.MonkeyPatch) -> None:
    stack.install(monkeypatch)


@pytest.mark.usefixtures("podio")
def test_only_as_many_files_are_opened_as_are_needed(tmp_path: Path) -> None:
    files = [written(tmp_path / f"{i}.root", [i], [i], compact=COMPACT) for i in range(3)]
    files += [tmp_path / f"{i}.root" for i in range(3, 1000)]  # not there: opening one fails
    found = find(files, 5)
    assert [(file.path, file.events) for file in found] == [(path, 2) for path in files[:3]]
    assert {file.compacts for file in found} == {(COMPACT,)}
    assert find([written(tmp_path / "b.root", [1])], 5) == [EventFile(tmp_path / "b.root", 1)]


@pytest.mark.usefixtures("podio")
@pytest.mark.parametrize("wrong", ["text", "crash", "gone"])
def test_a_file_that_cannot_be_read_is_named(tmp_path: Path, wrong: str) -> None:
    good, bad = written(tmp_path / "good.root", [1]), tmp_path / "bad.root"
    if wrong == "text":
        bad.write_text("hello")
    elif wrong == "crash":  # as podio does with some files: the process that opens it dies
        written(bad, [1], crash=True)
    with pytest.raises(EventFilesError, match=r"bad\.root cannot be read") as refused:
        find([good, bad], 2)
    assert ("SIGSEGV" in str(refused.value)) is (wrong == "crash")
    assert find([good, bad], 1) == [EventFile(good, 1)]  # it is not needed: not opened


@pytest.mark.usefixtures("podio")
def test_a_copy_that_fails_names_the_file(tmp_path: Path) -> None:
    good, bad = written(tmp_path / "good.root", [1], [2]), written(tmp_path / "bad.root", [3])
    copy_events([(good, 1, 2), (bad, 0, 1)], tmp_path / "copy.root")
    assert json.loads((tmp_path / "copy.root").read_text())["events"] == [[2], [3]]
    written(bad, [3], crash=True)
    with pytest.raises(EventFilesError, match=r"bad\.root to .* failed: .* SIGSEGV \(the file"):
        copy_events([(good, 1, 2), (bad, 0, 1)], tmp_path / "again.root")
    full = written(tmp_path / "full.root", [1], compact="full")
    with pytest.raises(EventFilesError, match=r"^writing .*last\.root failed: .*No space left"):
        copy_events([(full, 0, 1)], tmp_path / "last.root")


@pytest.mark.usefixtures("podio")
def test_a_process_that_crashes_as_it_ends_is_no_success(tmp_path: Path) -> None:
    file = written(tmp_path / "a.root", [1], [2], crash_late=True)
    with pytest.raises(EventFilesError, match=r"after .*a\.root was read, podio .*SIGSEGV"):
        find([file], 2)
    with pytest.raises(EventFilesError, match=r"writing .*copy\.root failed: podio .*SIGSEGV"):
        copy_events([(file, 0, 2)], tmp_path / "copy.root")


@pytest.mark.usefixtures("podio")
def test_files_of_other_collections_are_refused(tmp_path: Path) -> None:
    # podio writes the events of one file with the same collections
    file, other = written(tmp_path / "a.root", [1]), written(tmp_path / "b.root", [2], others=["X"])
    with pytest.raises(EventFilesError, match=r"b\.root and .*a\.root do not .* only .* has X$"):
        find([file, other], 2)
    empty = written(tmp_path / "c.root")
    with pytest.raises(EventFilesError, match=r"c\.root holds no events"):
        find([file, empty], 2)


@pytest.mark.usefixtures("podio")
def test_a_pattern_of_a_server_stands_for_its_files(tmp_path: Path) -> None:
    files = [written(tmp_path / f"b_{i}.root", [i]) for i in (2, 1)]
    at = f"root://there/{tmp_path}"
    found = listed([f"{at}/b_*.root"], lambda text: pytest.fail("no path of this machine"))
    assert found == [f"{at}/b_1.root", f"{at}/b_2.root"]
    assert find(found, 2) == [EventFile(url, 1) for url in found]
    for url, message in (
        (f"{at}/c.root", "c.root: No such file or directory"),
        (f"{at}/c_*.root", "no file matches root://there//"),
        ("root://there//none/*.root", "root://there//none/: No such file or directory"),
        (f"root://gone/{tmp_path}/b_1.root", r"b_1.root: \[FATAL\] Connection error"),
    ):
        with pytest.raises(EventFilesError, match=message):
            listed([url], Path)
    assert hashing.file_identity(found[1]) == hashing.file_identity(files[0])


@pytest.mark.usefixtures("podio")
def test_a_server_s_file_replaced_by_one_of_the_same_size_and_time_is_another(
    tmp_path: Path,
) -> None:
    (tmp_path / "a.root").write_text("one")
    url, before = f"root://there/{tmp_path}/a.root", (tmp_path / "a.root").stat()
    first = hashing.file_identity(url)
    (tmp_path / "b.root").write_text("two")
    os.utime(tmp_path / "b.root", ns=(before.st_atime_ns, before.st_mtime_ns))
    (tmp_path / "b.root").replace(tmp_path / "a.root")  # as rsync and cp -p do
    assert hashing.file_identity(url) != first


def test_a_program_that_says_much_on_its_way_is_read_to_the_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # as xrdcp does with XRD_LOGLEVEL=Dump, more than a pipe holds
    (tmp_path / "xrdcp").write_text("#!/bin/bash\nhead -c 300000 /dev/zero >&2\necho -n abc\n")
    (tmp_path / "xrdcp").chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)
    assert xrootd.sha256("root://there//a.root") == hashlib.sha256(b"abc").hexdigest()


def test_a_server_that_does_not_answer_does_not_keep_k4opt_from_stopping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "xrdcp").write_text("#!/bin/bash\necho begun\nexec sleep 60\n")
    (tmp_path / "xrdcp").chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)

    def stop(*_: object) -> None:
        raise KeyboardInterrupt

    before = signal.signal(signal.SIGALRM, stop)
    signal.setitimer(signal.ITIMER_REAL, 0.5)
    begun = time.monotonic()
    try:
        with pytest.raises(KeyboardInterrupt):
            xrootd.sha256("root://there//a.root")
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)
    assert time.monotonic() - begun < 20


def test_what_a_server_says_unlike_others_is_no_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    program = tmp_path / "xrdfs"
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)
    program.write_text("#!/bin/bash\nprintf '/d/a.root\\n/d/\\xff.txt\\n'\n")
    program.chmod(0o755)
    assert listed(["root://there//d/*.root"], Path) == ["root://there//d/a.root"]
    for said in ("", "Size: many\nMTime: 2026-01-01 00:00:00", "Size: 1\nMTime: today"):
        program.write_text(f"#!/bin/bash\necho '{said}'\n")
        with pytest.raises(EventFilesError, match=r"a\.root: xrdfs did not say its size and time"):
            listed(["root://there//d/a.root"], Path)


def test_a_stack_without_xrootd_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "/nonexistent")
    with pytest.raises(OSError, match=r"xrdfs cannot be started .* environment set up"):
        xrootd.version("root://there//a.root")


def test_the_detector_is_found_in_what_ddsim_writes() -> None:
    said = "['/cvmfs/a b/k4geo/FCCee/CLD/compact/CLD_o2_v07/CLD_o2_v07.xml']"
    match = event_files._COMPACT.search(said)
    assert match is not None and match[0] == said[2:-2]
