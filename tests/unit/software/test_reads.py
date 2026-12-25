"""Which of the files Python code opens are inputs of it (:mod:`k4opt.software.reads`)."""

from __future__ import annotations

import hashlib
import importlib
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from k4opt.software.reads import below, inputs, reading, united

NO_ROOT = pytest.mark.skipif(os.geteuid() == 0, reason="root may write everywhere")


@pytest.fixture
def data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A directory of files made a while ago, the current one, and a home of its own beside it."""
    directory = tmp_path / "data"
    (tmp_path / "home" / ".cache").mkdir(parents=True)
    (directory / "__pycache__").mkdir(parents=True)
    named = ("data/calib.json", "data/code.py", "data/__pycache__/mine.nbi", "home/.cache/fonts")
    for path in (tmp_path / name for name in named):
        path.write_text("{}")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.chdir(directory)
    return directory


def test_what_code_opens_to_read_is_an_input_whoever_opens_it_and_however(data: Path) -> None:
    calib = data / "calib.json"

    def by_descriptor() -> None:
        os.close(os.open(calib, os.O_RDONLY))

    ways = (
        calib.read_text,
        Path("calib.json").read_bytes,  # by where the code is
        by_descriptor,
        lambda: (thread := threading.Thread(target=calib.read_text)).start() or thread.join(),
    )
    for way in ways:
        with reading() as opened:
            way()
        found = inputs(opened)
        assert list(found) == [str(calib)] and found[str(calib)].startswith("sha256:")
    calib.read_text()  # nobody asks
    assert list(opened.read) == [str(calib)]


@pytest.mark.parametrize("change", ["rewritten", "replaced", "removed"])
def test_an_input_that_changes_after_it_was_read_is_not_known(data: Path, change: str) -> None:
    calib = data / "calib.json"
    with reading() as opened:
        calib.read_text()
        if change == "removed":
            subprocess.run(["rm", str(calib)], check=True)
        elif change == "rewritten":
            subprocess.run(["sh", "-c", f"echo 2 > {calib}"], check=True)
        else:
            subprocess.run(["sh", "-c", f"echo 2 > new && mv new {calib}"], check=True)
            calib.read_text()  # another time, as it is now
    assert inputs(opened) == {str(calib): None}


@pytest.mark.parametrize("ahead", [-3600, 0, 3600])
def test_how_new_a_file_is_says_nothing_of_who_made_it(data: Path, ahead: int) -> None:
    """A clock of a filesystem that is ahead or behind, or a file copied into place just now."""
    calib = data / "calib.json"
    with reading() as opened:
        subprocess.run(["sh", "-c", f"echo 2 > {calib}"], check=True)  # as someone else would
        os.utime(calib, (time.time() + ahead,) * 2)
        calib.read_text()
    assert inputs(opened) == {
        str(calib): f"sha256:{hashlib.sha256(calib.read_bytes()).hexdigest()}"
    }


@pytest.mark.parametrize("mode", ["r+", "a+"])
def test_a_file_opened_to_read_and_write_is_an_input_if_it_was_there(data: Path, mode: str) -> None:
    calib = data / "calib.json"
    with reading() as opened, calib.open(mode) as handle:
        handle.seek(0)
        assert handle.read() == "{}"
    assert list(inputs(opened)) == [str(calib)] and None not in inputs(opened).values()
    with reading() as opened, (data / "new.json").open("a+") as handle:  # it was not there
        handle.write("{}")
    assert inputs(opened) == {}


def test_a_file_that_differs_between_those_who_read_it_is_not_known() -> None:
    one, other, unknown = {"/a": "1", "/b": "1"}, {"/a": "2"}, {"/b": None}
    assert united([one, one]) == one and united([]) == {}
    assert united([one, other, one]) == {"/a": None, "/b": "1"}
    assert united([one, unknown]) == united([unknown, one]) == {"/a": "1", "/b": None}


def test_a_file_code_writes_anew_before_it_reads_it_is_no_input(data: Path) -> None:
    calib = data / "calib.json"
    with reading() as opened:
        calib.write_text("a table of its own")
        calib.read_text()
    assert inputs(opened) == {}
    with reading() as opened:
        (data / "new").write_text("another table")
        (data / "new").replace(calib)
        calib.read_text()
    assert inputs(opened) == {}


@pytest.mark.parametrize("whose", ["its own", "another's"])
@pytest.mark.parametrize("how", ["r", "r+", "a+", "after a failed rename"])
def test_a_file_that_was_read_and_changed_is_not_known_whoever_changed_it(
    data: Path, how: str, whose: str
) -> None:
    calib = data / "calib.json"
    with reading() as opened:
        if how == "after a failed rename":
            with pytest.raises(FileNotFoundError):
                _replaced_by_nothing(calib)
            calib.read_text()
        else:
            with calib.open(how) as handle:
                handle.seek(0)
                handle.read()
        if whose == "its own":
            calib.write_text("another table")
        else:
            subprocess.run(["sh", "-c", f"echo 200 > {calib}"], check=True)
    assert inputs(opened) == {str(calib): None}


def test_what_code_makes_itself_and_what_is_known_otherwise_is_no_input(data: Path) -> None:
    with reading() as opened:
        (data / "made.txt").write_text("made")
        (data / "made.txt").read_text()
        with tempfile.TemporaryDirectory(dir=data) as made:  # what a program writes there too
            subprocess.run(["sh", "-c", f"mkdir {made}/sub; echo 1 > {made}/sub/out"], check=True)
            Path(made, "sub", "out").read_text()
        with pytest.raises(FileNotFoundError):
            (data / "absent.json").read_text()
        (data / "__pycache__" / "mine.nbi").read_text()  # as numba keeps what it compiled
        (data / "old").mkdir(exist_ok=True)
        shutil.rmtree(data / "old")  # opens it
        (Path.home() / ".cache" / "fonts").read_text()  # settings and caches
        Path("/etc/hostname").exists() and Path("/etc/passwd").read_text()
        Path("/proc/self/stat").read_text()
        next(Path(os.__file__).parent.glob("*.txt")).read_text()  # of Python's own library
    assert inputs(opened) == {}
    (data / "old").mkdir()
    with reading() as opened:
        shutil.rmtree(data / "old")
    assert inputs(opened) == {}


@pytest.mark.parametrize("cached", [False, True])
def test_a_module_python_imports_is_an_input_by_its_source(
    data: Path, monkeypatch: pytest.MonkeyPatch, cached: bool
) -> None:
    monkeypatch.setattr(sys, "path", [str(data), *sys.path])
    name = f"imported_{cached}"
    module = data / f"{name}.py"
    module.write_text("SCALE = 1\n")
    if cached:
        py_compile.compile(str(module))
    with reading() as opened:
        importlib.import_module(name)
    assert inputs(opened) == {
        str(module): f"sha256:{hashlib.sha256(module.read_bytes()).hexdigest()}"
    }


def _made_anew(calib: Path) -> None:
    with calib.open("x"):
        pass


def _replaced_by_nothing(calib: Path) -> None:
    Path("absent").replace(calib)


def _replaced_by_a_directory(calib: Path) -> None:
    Path("directory").mkdir()
    Path("directory").replace(calib)


@pytest.mark.parametrize("fails", [_made_anew, _replaced_by_nothing, _replaced_by_a_directory])
@pytest.mark.parametrize("read_before", [True, False])
def test_a_file_that_code_failed_to_write_is_an_input(
    data: Path, fails: Callable[[Path], None], read_before: bool
) -> None:
    calib = data / "calib.json"
    with reading() as opened:
        if read_before:
            calib.read_text()
        with pytest.raises(OSError, match=r"calib\.json"):
            fails(calib)
        calib.read_text()
    assert list(inputs(opened)) == [str(calib)] and None not in inputs(opened).values()


def _emptied(calib: Path) -> None:
    calib.chmod(0o400)
    try:
        calib.write_text("")
    finally:
        calib.chmod(0o600)


def _updated(calib: Path) -> None:
    calib.unlink()  # made by someone else in the end
    with calib.open("r+"):
        pass


def _replaced_where_nothing_may_be(calib: Path) -> None:
    Path("new").write_text("{}")
    calib.parent.chmod(0o500)
    try:
        Path("new").replace(calib)
    finally:
        calib.parent.chmod(0o700)


@pytest.mark.parametrize(
    "fails",
    [
        _made_anew,
        _replaced_by_nothing,
        _replaced_by_a_directory,
        _updated,
        pytest.param(_emptied, marks=NO_ROOT),
        pytest.param(_replaced_where_nothing_may_be, marks=NO_ROOT),
    ],
)
def test_a_file_someone_else_changes_after_code_failed_to_write_it_is_an_input(
    data: Path, fails: Callable[[Path], None]
) -> None:
    calib = data / "calib.json"
    with reading() as opened:
        with pytest.raises(OSError, match=r"calib\.json"):
            fails(calib)
        subprocess.run(["sh", "-c", f"echo 200 > new.json; mv new.json {calib}"], check=True)
        calib.read_text()
    assert inputs(opened) == {str(calib): f"sha256:{hashlib.sha256(b'200\n').hexdigest()}"}


@NO_ROOT
def test_what_is_in_a_directory_that_code_failed_to_make_is_an_input(data: Path) -> None:
    calib = data / "sub" / "calib.json"
    with reading() as opened:
        data.chmod(0o500)
        with pytest.raises(PermissionError):
            calib.parent.mkdir()
        data.chmod(0o700)
        subprocess.run(["sh", "-c", f"mkdir sub; echo 200 > {calib}"], check=True)
        calib.read_text()
    assert list(inputs(opened)) == [str(calib)]


def test_a_file_code_only_adds_to_is_no_input_unless_it_reads_it(data: Path) -> None:
    log = data / "calib.json"
    with reading() as opened, log.open("a") as handle:
        handle.write("a line")
    assert inputs(opened) == {}
    with reading() as opened:
        with log.open("a") as handle:
            handle.write("another")
        log.read_text()  # also what others wrote before
    assert list(inputs(opened)) == [str(log)]


def test_a_file_that_could_not_be_made_and_changed_after_it_was_read_is_not_known(
    data: Path,
) -> None:
    calib = data / "calib.json"
    with reading() as opened:
        with pytest.raises(FileExistsError):
            _made_anew(calib)
        calib.read_text()
        subprocess.run(["sh", "-c", f"echo 200 > {calib}"], check=True)  # as someone else would
    assert inputs(opened) == {str(calib): None}


def test_a_file_code_made_and_removed_is_no_input(data: Path) -> None:
    with reading() as opened:
        (data / "made.txt").write_text("made")
        (data / "made.txt").read_text()
        (data / "made.txt").unlink()
    assert inputs(opened) == {}


def test_a_directory_that_was_there_is_not_the_codes_and_a_link_it_makes_is_read_through(
    data: Path,
) -> None:
    with reading() as opened:
        data.mkdir(exist_ok=True)
        (data / "calib.json").read_text()
        (data / "link").symlink_to(data / "calib.json")
        (data / "link").read_text()
        with tempfile.TemporaryFile(dir=data) as handle:  # may open the directory to write
            handle.write(b"1")
    assert list(inputs(opened)) == [str(data / "calib.json"), str(data / "link")]


def test_a_path_is_below_a_directory_never_beside_one_whose_name_it_begins_with() -> None:
    assert below("/a/b", ["/a"]) and below("/a", ["/a"]) and below("/a/b", ["/a/"])
    assert not below("/ab", ["/a"])
