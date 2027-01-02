"""What a command settles to run on a batch profile that says nothing: the environment of its
jobs, how long one may run, and a copy of the code where the batch system's machines would not
see it (no Key4hep, no HTCondor)."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib.machinery
import io
import itertools
import json
import os
import pwd
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import k4opt
from k4opt import revision
from k4opt.execution import (
    RunError,
    _entry,
    _environment,
    _placement,
    _restart,
    _reuse,
    _snapshot,
    _where,
    profiles,
)
from k4opt.execution import cli as execution_cli
from k4opt.execution._environment import Frozen
from k4opt.execution.profiles import Profile, ProfileError, profile_named
from k4opt.software.observe import Footprint, identity
from k4opt.software.recipe import Recipe, launcher
from k4opt.terminal import Steps
from k4opt.workspace import find_root
from tests.support.batch import launch_of
from tests.support.shell import write

STUDY = '{\n  "schema": "k4opt.study/1",\n  "id": "1"\n}\n'
CANDIDATE = '{\n  "schema": "k4opt.run/1",\n  "id": "2"\n}\n'


def workspace(root: Path) -> Path:
    """A small workspace: a study, a problem, a measurement, and what is none of it."""
    for name, text in {
        ".k4opt-root": "",
        "studies/scan.yaml": "problem: problems/p.yaml\n",
        "problems/p.yaml": "name: p\n",
        "measurements/measure.py": "class Measure: ...\n",
        "measurements/__pycache__/measure.cpython-314.pyc": "cache",
        "py-venv/pyvenv.cfg": "home = /usr/bin\n",
        "py-venv/lib/site.py": "",
        "runs/scan/study.json": STUDY,
        "runs/scan/trial-000000/summary.json": CANDIDATE,
        "runs/one/summary.json": CANDIDATE,
        "runs/one/geometry/det.xml": "<a/>",
        ".git/HEAD": "ref: refs/heads/main\n",
    }.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


KEPT = [".k4opt-root", "measurements/measure.py", "problems/p.yaml", "studies/scan.yaml"]


# --- the copy


def test_a_workspace_is_copied_without_its_caches_environments_and_outputs(tmp_path: Path) -> None:
    root = workspace(tmp_path / "hub")
    shutil.rmtree(root / ".git")  # no checkout: every file but what is none of the workspace
    files = _snapshot.workspace_files(root)
    assert list(files) == KEPT
    part = _snapshot.make("workspace", files, tmp_path / "shared")
    copy = tmp_path / "shared" / part.name
    assert part.name.startswith("workspace-") and len(part.name) == len("workspace-") + 16
    held = sorted(p.relative_to(copy).as_posix() for p in copy.rglob("*") if p.is_file())
    assert held == sorted([*KEPT, _snapshot.MANIFEST])
    assert (copy / "measurements/measure.py").read_text() == "class Measure: ...\n"
    assert (part.files, set(part.hashes)) == (4, set(KEPT))
    # named by what it holds: the same files are the same part, made once
    stamp = (copy / _snapshot.MANIFEST).stat().st_mtime_ns
    assert _snapshot.make("workspace", files, tmp_path / "shared").name == part.name
    assert (copy / _snapshot.MANIFEST).stat().st_mtime_ns == stamp
    assert [p.name for p in (tmp_path / "shared").iterdir()] == [part.name]  # nothing left aside
    (root / "measurements/measure.py").write_text("class Measure:\n    scale = 2\n")
    other = _snapshot.make("workspace", _snapshot.workspace_files(root), tmp_path / "shared")
    assert other.name != part.name
    assert len(_snapshot.changed(copy, root)) == 1
    (root / "measurements/new.py").write_text("")
    assert len(_snapshot.changed(copy, root)) == 2


@pytest.mark.parametrize("inside", [False, True], ids=["workspace", "submodule"])
def test_a_submodule_that_was_never_fetched_is_no_file_of_the_workspace(
    tmp_path: Path, inside: bool
) -> None:
    root = workspace(tmp_path / "hub")
    shutil.rmtree(root / ".git")
    other = workspace(tmp_path / "other")
    shutil.rmtree(other / ".git")
    committed(other, ".")
    (root / ".gitignore").write_text("py-venv/\nruns/\n__pycache__/\n")
    committed(root, ".")
    git = ("git", "-c", "protocol.file.allow=always", "-c", "user.name=t", "-c", "user.email=t@t")
    subprocess.run([*git, "-C", str(root), "submodule", "add", "-q", str(other), "dep"], check=True)
    subprocess.run([*git, "-C", str(root), "commit", "-qm", "dep"], check=True)
    clone = tmp_path / "clone"
    subprocess.run([*git, "clone", "-q", str(root), str(clone)], check=True)
    if inside:  # git names the directory, not the file, which a study may read
        (clone / "dep" / "own.py").write_text("")
    held = [".gitignore", ".gitmodules", *KEPT, *(["dep/own.py"] if inside else [])]
    assert sorted(_snapshot.workspace_files(clone)) == sorted(held)


def test_the_copy_of_a_copy_is_the_same_part(tmp_path: Path) -> None:
    """A measurement that starts k4opt copies the workspace it runs from: a copy."""
    root = workspace(tmp_path / "hub")
    (root / "snapshot.json").write_text("{}")  # the user's own, copied as any file
    copy = _placement.copied(root, tmp_path / "runs" / "scan", seen(), software=False)
    at = copy.root / copy.workspace
    for _ in range(2):  # made, then found
        again = _placement.copied(at, tmp_path / "inner" / "scan", seen(), software=False)
        assert again.workspace == copy.workspace
    assert (again.root / again.workspace / "snapshot.json").read_text() == "{}"


def test_a_copy_is_a_workspace_of_its_own_wherever_it_lies(tmp_path: Path) -> None:
    """The output may lie in another workspace, whose files are not the study's."""
    root = workspace(tmp_path / "hub")
    (root / ".k4opt-root").unlink()
    (tmp_path / "analysis").mkdir()
    (tmp_path / "analysis" / ".k4opt-root").touch()
    (root / "runs/scan/asked.yaml").write_text("")  # in the output of a study, but named
    copy = _placement.copied(
        root,
        tmp_path / "analysis/scan",
        seen(),
        software=False,
        named=[root / "runs/scan/asked.yaml"],
    )
    at = copy.root / copy.workspace
    assert find_root(at / "problems" / "p.yaml") == Path(os.path.realpath(at))
    assert len(_snapshot.changed(at, root)) == 0  # neither is a change of the workspace
    (root / "runs/scan/asked.yaml").write_text("edited")
    assert len(_snapshot.changed(at, root)) == 1


@pytest.mark.parametrize("git", [False, True], ids=["walked", "git"])
def test_a_file_named_like_credentials_is_left_out_and_said(tmp_path: Path, git: bool) -> None:
    """The copy lies beside the output, which others may read, however private the workspace."""
    root = workspace(tmp_path / "hub")
    shutil.rmtree(root / ".git")
    secret = [".env", ".netrc", "keys/id_rsa", "keys/server.pem"]
    for name in [*secret, ".env.example"]:  # a template is meant to be shared
        (root / name).parent.mkdir(exist_ok=True)
        (root / name).write_text("x")
    if git:
        subprocess.run(["git", "init", "-q", str(root)], check=True)
    left: list[str] = []
    assert list(_snapshot.workspace_files(root, left)) == [".env.example", *KEPT]
    assert left == secret


def test_in_a_checkout_what_git_ignores_is_left_out_and_an_untracked_file_taken(
    tmp_path: Path,
) -> None:
    if shutil.which("git") is None:
        pytest.skip("git is required")
    root = workspace(tmp_path / "hub")
    shutil.rmtree(root / ".git")
    (root / ".gitignore").write_text("py-venv/\nruns/\n__pycache__/\n")
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}
    for command in (
        ["init", "-q"],
        ["add", "studies", "problems", ".gitignore", ".k4opt-root"],
        ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "first"],
    ):
        subprocess.run(["git", "-C", str(root), *command], check=True, env=env)
    # the measurement was never added: a study runs it all the same
    assert list(_snapshot.workspace_files(root)) == [".gitignore", *KEPT]
    # what k4opt wrote there, which git does not ignore: an output inside the workspace, with
    # the copies beside it, is never copied into the next copy (each start would hold the last)
    for name in (
        "runs/new/study.json",
        "runs/new/trial-000000/summary.json",
        ".k4opt/snapshots/workspace-0123456789abcdef/studies/scan.yaml",
        "other-venv/pyvenv.cfg",
        "other-venv/lib/x.py",
    ):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(STUDY if name.endswith("study.json") else CANDIDATE)
    (root / ".gitignore").write_text("__pycache__/\n")  # neither runs/ nor py-venv/ ignored
    assert list(_snapshot.workspace_files(root)) == [".gitignore", *KEPT]


@pytest.mark.parametrize("git", [False, True])
def test_a_file_of_ones_own_named_as_k4opt_s_does_not_hide_its_directory(
    tmp_path: Path, git: bool
) -> None:
    root = workspace(tmp_path / "hub")
    shutil.rmtree(root / ".git")
    own = ["calib/study.json", "calib/summary.json", "calib/table.txt"]
    for name in own:
        (root / name).parent.mkdir(exist_ok=True)
        (root / name).write_text('{"schema": "mine"}')
    if git:
        committed(root, "studies", "problems", "measurements/measure.py", ".k4opt-root", "calib")
    assert list(_snapshot.workspace_files(root)) == sorted([*KEPT, *own])


def committed(root: Path, *add: str) -> str:
    """``root`` as a git repository whose commit has the files ``add``: its commit."""
    git = ("git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t")
    for command in (["init", "-q"], ["add", *add], ["commit", "-qm", "all"]):
        subprocess.run([*git, "-c", "commit.gpgsign=false", *command], check=True)
    done = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True)
    return done.stdout.strip()


@pytest.mark.parametrize("added", [False, True], ids=["clone", "submodule"])
def test_a_repository_inside_the_workspace_is_copied_with_its_commit(
    tmp_path: Path, added: bool
) -> None:
    """git names its directory alone, and without its files another module of the name is run."""
    root = workspace(tmp_path / "hub")
    shutil.rmtree(root / ".git")
    for name, text in {"a.py": "", "data.bin": "", "new.py": "", ".gitignore": "*.bin"}.items():
        (root / "tools").mkdir(exist_ok=True)
        (root / "tools" / name).write_text(text)
    inside = committed(root / "tools", "a.py", ".gitignore")
    (root / ".gitignore").write_text("py-venv/\nruns/\n__pycache__/\n")
    committed(root, "." if added else "studies")
    held = [".gitignore", *KEPT, "tools/.gitignore", "tools/a.py", "tools/new.py"]
    assert sorted(_snapshot.workspace_files(root)) == sorted(held)
    copy = _placement.copied(root, tmp_path / "runs" / "scan", seen(), software=False)
    assert copy.checkouts[f"{copy.workspace}/tools"].git.commit == inside
    assert copy.checkouts[f"{copy.workspace}/tools"].new == ("new.py",)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)  # around the output
    status = ["git", "-C", str(tmp_path), "status", "--porcelain", "-uall", "runs"]
    assert subprocess.run(status, capture_output=True, check=True).stdout == b""


def test_what_git_ignores_is_left_out_of_a_workspace_inside_a_checkout(tmp_path: Path) -> None:
    root = workspace(tmp_path / "analysis" / "hub")
    shutil.rmtree(root / ".git")
    (root / "data").mkdir()
    (root / "data" / "large").write_text("")
    subprocess.run(["git", "init", "-q", str(tmp_path / "analysis")], check=True)
    ignored = tmp_path / "analysis" / ".gitignore"
    ignored.write_text("data/\n")
    assert list(_snapshot.workspace_files(root)) == KEPT
    ignored.write_text("hub/\n")  # all of it: git says nothing of what is in there
    assert list(_snapshot.workspace_files(root)) == sorted([*KEPT, "data/large"])


def test_a_part_names_no_place_and_is_whole_or_not_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = workspace(tmp_path / "hub")
    shutil.rmtree(root / ".git")
    part = _snapshot.make("workspace", _snapshot.workspace_files(root), tmp_path / "shared")
    manifest = (tmp_path / "shared" / part.name / _snapshot.MANIFEST).read_text()
    assert str(tmp_path) not in manifest and json.loads(manifest)["schema"] == "k4opt.snapshot/1"
    # a copy that fails midway leaves nothing under the part's name
    (root / "problems/p.yaml").write_text("name: other\n")
    real = _snapshot._copy

    def failing(source: Path, target: Path, *rest: Any) -> str:
        if str(source).endswith("scan.yaml"):
            raise OSError(28, "No space left on device", str(target))
        return real(source, target, *rest)

    monkeypatch.setattr(_snapshot, "_copy", failing)
    with pytest.raises(RunError, match=r"cannot be copied to .*: No space left on device"):
        _snapshot.make("workspace", _snapshot.workspace_files(root), tmp_path / "shared")
    assert [p.name for p in (tmp_path / "shared").iterdir()] == [part.name]
    with pytest.raises(RunError, match="is not the copy of the code a study was started with"):
        _snapshot.recorded(tmp_path / "shared" / "workspace-0000000000000000")


def test_a_log_of_the_command_in_the_workspace_does_not_stop_the_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # k4opt optimize STUDY > run.log: what it says as it copies changes a file it copies
    root = workspace(tmp_path / "hub")
    shutil.rmtree(root / ".git")
    real, said = _snapshot._copy, threading.Event()

    def after_the_line(source: Path, target: Path, *rest: Any) -> str:
        if source.name == "run.log":
            assert said.wait(30)
        return real(source, target, *rest)

    monkeypatch.setattr(_snapshot, "_copy", after_the_line)
    with (root / "run.log").open("w") as log:
        show = _placement.progress_bar(log, tmp_path / "shared")("the workspace")

        def progress(done: int, total: int) -> None:
            show(done, total)
            said.set()

        files = _snapshot.workspace_files(root)
        part = _snapshot.make("workspace", files, tmp_path / "shared", progress=progress)
    copied = tmp_path / "shared" / part.name
    assert (copied / "run.log").read_text() == (root / "run.log").read_text() != ""
    assert [each.name for each in (tmp_path / "shared").iterdir()] == [part.name]


def test_a_part_is_what_its_manifest_says_or_it_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a file written while it is copied, or a part changed after it was made, would run other
    # code under the name of the files it was made of, in every study that takes it
    root = workspace(tmp_path / "hub")
    shutil.rmtree(root / ".git")
    files = _snapshot.workspace_files(root)
    real = _snapshot._copy

    def written_meanwhile(source: Path, target: Path, *rest: Any) -> str:
        if source.name == "measure.py":
            source.write_text(source.read_text() + "# edited\n")
        return real(source, target, *rest)

    with monkeypatch.context() as patched:
        patched.setattr(_snapshot, "_copy", written_meanwhile)
        with pytest.raises(RunError, match=r"measure\.py changed while it was copied"):
            _snapshot.make("workspace", files, tmp_path / "shared")
    assert list((tmp_path / "shared").iterdir()) == []  # nothing under a name it does not hold
    files = _snapshot.workspace_files(root)
    part = _snapshot.make("workspace", files, tmp_path / "shared")
    copy = tmp_path / "shared" / part.name
    assert _snapshot.verified(copy) == part.hashes
    (copy / "measurements/__pycache__").mkdir()  # what Python writes as it imports: no change
    (copy / "measurements/__pycache__/measure.cpython-314.pyc").write_text("cache")
    assert _snapshot.verified(copy) == part.hashes
    (copy / "measurements/cache.txt").write_text("")  # what a measurement wrote beside its code
    (copy / "measurements/fit_C.so").write_text("")  # and ROOT, beside a macro
    assert _snapshot.verified(copy) == part.hashes
    (copy / "problems/p.yaml").write_text("name: edited\n")  # its manifest as it was
    for refused in (
        lambda: _snapshot.verified(copy),
        lambda: _snapshot.make("workspace", files, tmp_path / "shared"),
    ):
        with pytest.raises(RunError, match=r"was changed since it was made \(problems/p.yaml\)"):
            refused()
    (copy / "problems/p.yaml").write_text("name: p\n")
    compiled_ = f"measure{importlib.machinery.EXTENSION_SUFFIXES[0]}"
    for added in ("added.py", "measure.so", "added.pyc", compiled_):
        (copy / "measurements" / added).write_text("")  # may be imported in place of another
        with pytest.raises(RunError, match=re.escape(f"(measurements/{added})")):
            _snapshot.verified(copy)
        (copy / "measurements" / added).unlink()
    (copy / "studies/scan.yaml").unlink()
    with pytest.raises(RunError, match=r"\(studies/scan.yaml\)"):
        _snapshot.verified(copy)


def test_a_copy_keeps_a_private_file_private_and_a_link_a_link(tmp_path: Path) -> None:
    # no file is written readable by all, and no file a link leads to outside the workspace is
    # written into it, where a configuration file would be taken as the workspace's own
    from k4opt.workspace import WorkspaceError, check_belongs

    root = workspace(tmp_path / "hub")
    shutil.rmtree(root / ".git")
    (root / "problems/p.yaml").chmod(0o600)
    (root / "problems/same.yaml").symlink_to("p.yaml")  # a link within: the same file, there
    outside = tmp_path / "elsewhere" / "q.yaml"
    outside.parent.mkdir()
    outside.write_text("name: q\n")
    (root / "problems/q.yaml").symlink_to(outside)
    files = _snapshot.workspace_files(root)
    assert _snapshot.links_of(files) == {
        "problems/same.yaml": "problems/p.yaml",
        "problems/q.yaml": str(outside),
    }
    part = _snapshot.make("workspace", files, tmp_path / "shared")
    copy = tmp_path / "shared" / part.name
    assert (copy / "problems/p.yaml").stat().st_mode & 0o777 == 0o600
    assert os.readlink(copy / "problems/same.yaml") == "p.yaml"
    assert os.readlink(copy / "problems/q.yaml") == str(outside)
    with pytest.raises(WorkspaceError, match="outside the workspace"):
        check_belongs(copy, copy / "problems/q.yaml", "the problem")
    assert _snapshot.verified(copy) == part.hashes
    # where the jobs would not see what such a link leads to: refused, with what to do
    unreachable = seen(tmp_path / "elsewhere")
    with pytest.raises(RunError, match=r"q.yaml is a link to .*the batch machines do not see"):
        _placement.copied(root, tmp_path / "shared" / "runs" / "s", unreachable, software=False)


def test_a_link_to_a_copied_file_leads_to_the_copy_and_a_link_is_never_a_file(
    tmp_path: Path,
) -> None:
    # a link written as an absolute path to a file of the workspace led, in the copy, to the
    # original: editing it changed what the study read. And a link and a file with the same
    # content, or two links to files with the same content, were one part
    root = tmp_path / "hub"
    (root / "problems").mkdir(parents=True)
    (root / "problems/p.yaml").write_text("name: p\n")
    (root / "problems/alias.yaml").symlink_to(root / "problems/p.yaml")  # absolute
    part = _snapshot.make("workspace", _snapshot.workspace_files(root), tmp_path / "shared")
    copy = tmp_path / "shared" / part.name
    assert os.readlink(copy / "problems/alias.yaml") == "p.yaml"
    (root / "problems/p.yaml").write_text("name: edited\n")
    assert (copy / "problems/alias.yaml").read_text() == "name: p\n"  # the copy's, as it was
    assert _snapshot.verified(copy) == part.hashes

    def named(files: dict[str, Path]) -> str:
        return _snapshot.digest_of(files)[0]

    other = tmp_path / "other"
    other.mkdir()
    (other / "a").write_text("same")
    (other / "b").write_text("same")
    (other / "file").write_text("same")
    (other / "link-a").symlink_to("a")
    (other / "link-b").symlink_to("b")
    plain = {"a": other / "a", "x": other / "file"}
    linked = {"a": other / "a", "x": other / "link-a"}
    assert named(plain) != named(linked)  # a link is no file
    assert named({"a": other / "a", "b": other / "b", "x": other / "link-a"}) != named(
        {"a": other / "a", "b": other / "b", "x": other / "link-b"}
    )  # nor a link to one file a link to another with the same content


@pytest.mark.parametrize("git", [False, True])
def test_a_link_to_a_directory_leads_to_the_copy_of_it(tmp_path: Path, git: bool) -> None:
    root = tmp_path / "hub"
    (root / "compact" / "v2").mkdir(parents=True)
    (root / "compact" / "v2" / "det.xml").write_text("<a/>")
    (root / "compact" / "v1").symlink_to("v2")
    (root / "absolute").symlink_to(root / "compact")
    (root / "compact" / "top").symlink_to("..")
    (root / "outside").symlink_to("/usr/lib")
    if git:
        for command in (["init", "-q"], ["add", "."]):
            subprocess.run(["git", "-C", str(root), *command], check=True)
    files = _snapshot.workspace_files(root)
    assert _snapshot.links_of(files) == {
        "compact/v1": "compact/v2",
        "absolute": "compact",
        "compact/top": ".",
        "outside": os.path.realpath("/usr/lib"),
    }
    part = _snapshot.make("workspace", files, tmp_path / "shared")
    copy = tmp_path / "shared" / part.name
    shutil.rmtree(root)
    assert (copy / "absolute" / "v1" / "det.xml").read_text() == "<a/>"
    assert os.readlink(copy / "compact" / "top") == ".."
    assert _snapshot.verified(copy) == part.hashes
    (copy / "compact" / "v1").unlink()
    (copy / "compact" / "v1").symlink_to("/usr/lib")
    with pytest.raises(RunError):
        _snapshot.verified(copy)


def test_a_workspace_that_holds_data_is_refused_with_where_it_is(tmp_path: Path) -> None:
    root = workspace(tmp_path / "hub")
    shutil.rmtree(root / ".git")
    (root / "data").mkdir()
    (root / "data" / "events.root").write_bytes(b"x" * 4096)
    with pytest.raises(RunError, match=r"more than .* \(the largest: data \(0 MB\)") as raised:
        _snapshot.make("workspace", _snapshot.workspace_files(root), tmp_path / "shared", 2048)
    assert "name it by its absolute path" in str(raised.value)
    assert not (tmp_path / "shared").exists()


# --- what a profile leaves unsaid


def seen(*local: Path) -> Any:
    """What says a path is on a disk of this machine if it lies below one of ``local``."""

    def unreachable(paths: Any) -> list[str]:
        return [
            f"{path} lies on a disk of this machine"
            for path in paths
            if any(Path(path) == each or each in Path(path).parents for each in local)
        ]

    return unreachable


def test_the_environment_is_the_one_frozen_with_a_home_the_jobs_have(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("KEY4HEP_STACK", "/cvmfs/key4hep/2026-12-08/setup.sh")
    bare = Profile("condor", "htcondor", jobs=100)
    # HOME first, also where the jobs have this one: the coordinator and its jobs read the same
    # files from it, whatever HOME their machine gives them
    frozen = Frozen(("export A=1", "export B=2"), (), (), (), (), {}, {})
    made = _placement.settled(bare, unreachable=seen(), frozen=frozen)
    assert made.environment == (f"export HOME={home}", "export A=1", "export B=2")
    assert made.htcondor == {"directory": home / ".cache" / "k4opt" / "htcondor"}
    assert not made.complete  # how long a job may run is asked, never settled
    # what a profile says stands, after the HOME it does not set
    said = Profile(
        "mine", "htcondor", environment=("source x.sh",), settings={"directory": Path("/afs/d")}
    )
    homed = _placement.settled(said, unreachable=seen())
    assert homed.environment == (f"export HOME={home}", "source x.sh")
    assert _placement.settled(homed, unreachable=seen()) == homed  # said once
    monkeypatch.delenv("KEY4HEP_STACK")
    with pytest.raises(ProfileError, match="no Key4hep stack is set up in this shell"):
        _placement.settled(bare, unreachable=seen())


def test_a_home_on_a_disk_of_this_machine_is_replaced_by_one_the_jobs_have(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    local, shared = tmp_path / "home" / "someone", tmp_path / "afs" / "s" / "someone"
    local.mkdir(parents=True)
    shared.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(local))
    monkeypatch.setenv("KEY4HEP_STACK", "/cvmfs/key4hep/setup.sh")
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.setattr(
        _placement.pwd,
        "getpwuid",
        lambda uid: SimpleNamespace(pw_name="someone", pw_dir="/home/someone"),
    )
    monkeypatch.setattr(_placement, "HOMES", (str(tmp_path / "afs" / "{initial}" / "{user}"),))
    made = _placement.settled(Profile("condor", "htcondor"), unreachable=seen(tmp_path / "home"))
    assert made.environment == (f"export HOME={shared}",)
    assert made.htcondor == {"directory": shared / ".cache" / "k4opt" / "htcondor"}
    shared.rmdir()
    with pytest.raises(ProfileError, match="start k4opt with a directory of yours that they see"):
        _placement.settled(Profile("condor", "htcondor"), unreachable=seen(tmp_path / "home"))


def test_a_home_behind_a_link_of_this_machine_is_the_shared_one_it_leads_to(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # /global/homes -> /global/u1 at NERSC: the link is on the root filesystem, the home on GPFS
    from k4opt.execution.batch._mounts import local_paths

    home = tmp_path / "u1" / "j" / "jdoe"
    home.mkdir(parents=True)
    (tmp_path / "homes").symlink_to(tmp_path / "u1")
    mounted = f"1 0 0:1 / / rw - overlay o rw\n2 1 0:2 / {tmp_path}/u1 rw - gpfs g rw\n"

    def unreachable(paths: Any) -> list[str]:
        return local_paths(list(paths), mounted)

    monkeypatch.setenv("HOME", str(tmp_path / "homes" / "j" / "jdoe"))
    monkeypatch.setenv("KEY4HEP_STACK", "/cvmfs/key4hep/setup.sh")
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    made = _placement.settled(Profile("hpc", "slurm"), unreachable=unreachable)
    assert made.environment[0] == f"export HOME={home}"
    assert (made.settings or {})["directory"] == home / ".cache" / "k4opt" / "slurm"
    # one the jobs see as it is written stays as it is, links of their filesystem included
    (home / "link").symlink_to(home)
    assert _placement.seen_as(home / "link", unreachable) == home / "link"
    # a link that leads to a disk of this machine is no way out
    (tmp_path / "here").mkdir()
    (tmp_path / "elsewhere").symlink_to(tmp_path / "here")
    assert _placement.seen_as(tmp_path / "elsewhere", unreachable) == tmp_path / "elsewhere"


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_how_long_a_job_may_run_is_asked_at_a_terminal_and_required_without_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    from k4opt.execution.batch import scheduler_for

    err = Terminal()
    named = scheduler_for("htcondor").named  # HTCondor at CERN names its run times
    assert _placement.asked_runtime(Terminal("4\n"), err, named) == 8 * 3600
    assert err.getvalue() == (
        "\n"
        "  ? How long may one job run?\n"
        "    A simulation or measurement that needs longer is stopped,\n"
        "    and the study with it.\n"
        "\n"
        "      1   20 min   espresso\n"
        "      2   1 h      microcentury\n"
        "      3   2 h      longlunch\n"
        "      4   8 h      workday\n"
        "      5   1 day    tomorrow\n"
        "      6   3 days   testmatch\n"
        "      7   1 week   nextweek\n"
        "\n"
        "  > Pick 1-7, or type a duration such as 6h: "
        "  ✔ each job may run for 8 h   next time: --runtime 8h\n"
        "\n"
    )
    # where a batch system names none, the same run times, without names
    unnamed = Terminal()
    assert _placement.asked_runtime(Terminal("4\n"), unnamed) == 8 * 3600
    assert "      4   8 h\n" in unnamed.getvalue() and "workday" not in unnamed.getvalue()
    assert _placement.asked_runtime(Terminal("6h\n"), Terminal()) == 6 * 3600
    assert _placement.asked_runtime(Terminal("workday\n"), Terminal()) == 8 * 3600
    # what is no answer is said, and asked again: a bare number is a choice, never seconds
    again = Terminal()
    assert _placement.asked_runtime(Terminal("9\n\nsoon\n2d\n"), again) == 2 * 86400
    said = again.getvalue()
    assert said.count("✘ pick a number from 1 to 7, or a duration such as 6h") == 2
    assert "✘ 'soon' is not understood: pick a number from 1 to 7" in said
    assert "each job may run for 2 days   next time: --runtime 2d" in said
    with pytest.raises(ProfileError, match="nothing was chosen; give --runtime"):
        _placement.asked_runtime(Terminal(""), Terminal())
    with pytest.raises(ProfileError, match=r"say it with --runtime: .* \(such as 20m, 1h, 2h, 8h"):
        _placement.asked_runtime(io.StringIO("4\n"), Terminal())  # no terminal: never assumed
    # on a terminal that shows color, what is asked stands out from what explains it
    monkeypatch.delenv("NO_COLOR")
    monkeypatch.setenv("TERM", "xterm-256color")
    styled = Terminal()
    _placement.asked_runtime(Terminal("1\n"), styled, named)
    assert "\x1b[1mHow long may one job run?\x1b[0m" in styled.getvalue()
    assert "\x1b[36m4\x1b[0m   8 h      \x1b[2mworkday\x1b[0m" in styled.getvalue()


def test_how_much_memory_a_job_may_use_is_asked_as_its_run_time_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from k4opt.execution.profiles import memory_bytes

    monkeypatch.setenv("NO_COLOR", "1")
    err = Terminal()
    assert _placement.asked_memory(Terminal("3\n"), err) == 8 * 10**9
    said = err.getvalue()
    assert "? How much memory may one job use?" in said
    assert "      3   8 GB" in said and "      5   32 GB" in said
    assert "✔ each job may use 8 GB   next time: --memory 8GB" in said
    assert _placement.asked_memory(Terminal("6GB\n"), Terminal()) == 6 * 10**9
    with pytest.raises(ProfileError, match=r"say it with --memory: .*such as 2GB, 4GB, 8GB"):
        _placement.asked_memory(io.StringIO("3\n"), Terminal())
    assert memory_bytes("6") == memory_bytes("6GB") == 6 * 10**9
    assert memory_bytes("512 MiB") == 512 * 2**20
    for text in ("lots", "0GB", "-2GB"):
        with pytest.raises(ValueError, match="is no memory"):
            memory_bytes(text)


# --- the copy beside the output, and the launch


def test_what_the_jobs_would_not_see_is_copied_beside_the_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = workspace(tmp_path / "local" / "hub")
    shutil.rmtree(root / ".git")
    output = tmp_path / "eos" / "runs" / "scan"
    output.parent.mkdir(parents=True)
    part = _snapshot.Part("python-0123456789abcdef", 7, 700, {})
    frozen = Frozen(("export A=1",), (part, replace(part, name="site-0")), (), (), (), {}, {})
    monkeypatch.setattr(_environment, "frozen", lambda into, unreachable, bar=None: frozen)
    unreachable = seen(tmp_path / "local")
    copy = _placement.copied(root, output, unreachable, software=True)
    assert copy.root == tmp_path / "eos" / "runs" / ".k4opt" / "snapshots"
    assert copy.origin == root and copy.workspace is not None
    assert (copy.root / copy.workspace / "studies" / "scan.yaml").is_file()
    assert copy.software == ("python-0123456789abcdef", "site-0") and copy.frozen == frozen
    assert (copy.counts["workspace"][0], copy.counts["software"]) == (4, (14, 1400))
    # a path of the workspace is found in its copy, any other is where it was
    assert _placement.moved(root / "studies" / "scan.yaml", copy) == (
        copy.root / copy.workspace / "studies" / "scan.yaml"
    )
    assert _placement.moved(tmp_path / "eos" / "data.root", copy) == tmp_path / "eos" / "data.root"
    # a profile that says its environment keeps its own software
    only = _placement.copied(root, output, unreachable, software=False)
    assert (only.software, only.frozen, only.workspace) == ((), None, copy.workspace)
    # all of it where the jobs see it: copied all the same, so that it may be edited while the
    # study runs (the same files: the same part, not copied again)
    assert _placement.copied(root, output, seen(), software=False).workspace == copy.workspace
    with pytest.raises(RunError, match="give an --output on a filesystem they see"):
        _placement.copied(root, tmp_path / "local" / "runs" / "scan", unreachable, software=True)


def test_what_was_settled_is_written_down_without_a_value_and_read_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    profile = Profile(
        "condor",
        "htcondor",
        jobs=100,
        environment=("export HOME=/afs/h", "export MY_NOTE='a private value'", "source x.sh"),
        memory=4 * 10**9,
        settings={"directory": Path("/afs/h/.cache/k4opt/htcondor"), "schedd": "bigbird"},
        runtime=8 * 3600,
    )
    launch = launch_of(profile, 60)
    kept = launch["environment"]
    assert kept == _placement.keep_environment(profile, seen())  # once for one environment
    (file,) = (tmp_path / "config" / "k4opt" / "environments").iterdir()
    assert kept["file"] == str(file) and kept["variables"] == ["HOME", "MY_NOTE"]
    assert file.stat().st_mode & 0o777 == 0o600 and file.parent.stat().st_mode & 0o777 == 0o700
    assert launch["schema"] == "k4opt.launch/1" and launch["staging"] == "shared"
    path = _placement.write_launch(launch, tmp_path / "sessions")
    assert path.stat().st_mode & 0o777 == 0o600
    assert "MY_NOTE" in path.read_text() and "a private value" not in path.read_text()
    read = _placement.read_launch(path)
    assert read == json.loads(json.dumps(launch))
    back = _placement.profile_of(read)  # type: ignore[arg-type]
    assert back == Profile(**{**_fields(profile), "jobs": 60})
    assert back.recipe.sha256 == profile.recipe.sha256 and back.complete
    file.write_text("[]")  # what another study wrote is never taken for this one's
    assert _placement.keep_environment(profile, seen()) == kept
    assert _placement.profile_of(launch) == back and file.stat().st_mode & 0o777 == 0o600
    assert _placement.read_launch(tmp_path / "none.json") is None
    with pytest.raises(RunError, match="cannot be read"):
        _placement.profile_of({"schema": "k4opt.launch/0"})
    file.write_text(file.read_text().replace("private", "another"))
    with pytest.raises(RunError, match=r"was changed since. Start the study again"):
        _placement.profile_of(launch)
    file.unlink()
    with pytest.raises(RunError, match=r"Only the user who started the study can go on with it"):
        _placement.profile_of(launch)
    # where the jobs do not see the shell's: in the home they have
    monkeypatch.setenv("HOME", str(tmp_path / "afs"))
    elsewhere = _placement.keep_environment(profile, seen(tmp_path / "config"))
    assert Path(elsewhere["file"]).parent == tmp_path / "afs/.config/k4opt/environments"


def test_what_a_study_runs_on_is_said_without_a_value(tmp_path: Path) -> None:
    libraries = tmp_path / "ddsim" / "lib"
    libraries.mkdir(parents=True)
    snapshots = Path("/eos/runs/.k4opt/snapshots")
    lines = (
        "export HOME=/afs/h",
        f"export KEY4HEP_STACK={VIEW}/setup.sh",
        f"export LD_LIBRARY_PATH={libraries}:/cvmfs/lib",
        "export MY_NOTE='a private\nvalue'",
        f"export LD_PRELOAD='{libraries}/a.so {libraries}/b.so'",
        f"export PYTHONPATH={snapshots}/k4opt-0/site-packages:{tmp_path}/helpers",
    )
    (tmp_path / "helpers").mkdir()
    for name in ("a.so", "b.so"):
        (libraries / name).touch()
    kept = (f"{tmp_path}/helpers", "/home/me/project")
    settings = {"directory": Path("/afs/h/.cache/k4opt/htcondor"), "schedd": "bigbird"}
    profile = Profile(
        "condor", "htcondor", environment=lines, settings=settings, memory=4 * 10**9, runtime=28800
    )
    frozen = Frozen(
        lines,
        (),
        ("MY_URL",),
        tuple(f"/home/me/{n}" for n in range(5)),
        kept,
        {"build-0": "/home/me/k4geo"},
        {"/home/me/project": "it holds no file to copy"},
    )
    copy = _placement.Copied(
        snapshots,
        "workspace-0123456789abcdef",
        ("python-fedcba9876543210",),
        Path("/home/me/k4OptHub"),
        {"workspace": (214, 1_400_000), "software": (5120, 95 * 1024**2)},
        kept=kept,
        originals=dict(frozen.originals),
        frozen=frozen,
    )
    said = _placement.described(profile, 60, copy, output=Path("/eos/runs/scan")).splitlines()
    assert said == [
        "Running on HTCondor (profile condor, built in)",
        "  jobs       up to 60 at once, at most 8 h and 4 GB each (--jobs, --runtime, --memory)",
        "  output     /eos/runs/scan  (results, and each task's log)",
        "  software   Key4hep devkey-head/Sat/x86_64-el9-gcc16-opt",
        f"             {libraries}  (LD_LIBRARY_PATH)",
        f"             {libraries}/a.so  (LD_PRELOAD)",
        f"             {libraries}/b.so  (LD_PRELOAD)",
        "             k4opt and your Python packages (5120 files, 95 MB), copied",
        "             /home/me/k4geo  (yours, copied)",
        f"             {tmp_path}/helpers  (not copied: do not change it)",
        "             /home/me/project  (not copied: do not change it) (it holds no file to copy)",
        "             the 6 environment variables of your shell",
        "             without MY_URL: its value looks like a secret",
        "             PATH without /home/me/0, /home/me/1, /home/me/2 and 2 more: not seen by the "
        "batch machines",
        f"  k4opt      {_placement.k4opt_origin()}",  # which one runs: never in doubt
        "  code       /home/me/k4OptHub (214 files, 1 MB), copied",
        "  copies     /eos/runs/.k4opt/snapshots",
        "  job logs   /afs/h/.cache/k4opt/htcondor  (what HTCondor writes of each job)",
    ]
    # what was left out of the copy is said below it, in one line
    names = (".env", "a.pem", "b.pem", "c.pem", "d.pem")
    for left, text in ((names[:1], ".env"), (names, ".env, a.pem, b.pem and 2 more")):
        without = _placement.described(profile, 60, replace(copy, left=left)).splitlines()
        assert f"             without {text}: named like credentials" in without
    # a profile's own lines, as they are, and nothing of what k4opt adds itself
    own = (lines[0], f"source {VIEW}/setup.sh", "cd /afs/h/k4geo && k4_local_repo")
    own = (*own, "export K4OPT_CONTEXT=JULIA_PROJECT")
    bare = replace(copy, software=(), counts={}, frozen=None)
    resumed = _placement.described(replace(profile, environment=own), 60, bare, reused=True)
    assert "  software   Key4hep devkey-head/Sat/x86_64-el9-gcc16-opt\n" in resumed
    assert "             cd /afs/h/k4geo && k4_local_repo\n" in resumed
    assert "as the study was started" in resumed and "Python packages" not in resumed
    assert "HOME" not in resumed and "K4OPT_CONTEXT" not in resumed


@pytest.mark.parametrize(
    ("listed", "others"),
    [
        ("system:administrators rlidwka\n  someone rlidwka\n  system:anyuser l\n", ""),
        ("system:anyuser rl\n  someone rlidwka\n", "system:anyuser"),
        ("someone rlidwka\n  zp:friends rlidwk\nNegative rights:\n  other r\n", "zp:friends"),
        ("", ""),  # it cannot be said
    ],
)
def test_values_are_kept_on_afs_only_where_no_one_else_can_read(
    monkeypatch: pytest.MonkeyPatch, listed: str, others: str
) -> None:
    where = Path("/afs/cern.ch/user/s/someone/.config/k4opt/environments")
    text = f"Access list for {where} is\nNormal rights:\n  {listed}" if listed else ""
    monkeypatch.setattr(_placement, "writable", lambda directory: None)
    monkeypatch.setattr(_placement.pwd, "getpwuid", lambda uid: SimpleNamespace(pw_name="someone"))
    done = SimpleNamespace(stdout=text)
    monkeypatch.setattr(_placement.subprocess, "run", lambda *args, **more: done)
    if not others:
        _placement.private(where)
        return
    with pytest.raises(RunError, match=f"can be read by {others}, ") as raised:
        _placement.private(where)
    assert str(raised.value).endswith(f"\nfs setacl {where} {others} none")


def test_a_launch_says_its_batch_system(tmp_path: Path) -> None:
    # a launch names its backend and keeps its settings under that name
    profile = Profile(
        "condor",
        "htcondor",
        jobs=10,
        environment=("source /cvmfs/key4hep/setup.sh",),
        settings={"directory": Path("/afs/h/ops"), "flavour": "workday"},
    )
    launch = launch_of(profile, 10)
    assert launch["backend"] == "htcondor"
    assert launch["htcondor"] == {"directory": "/afs/h/ops", "flavour": "workday"}
    back = _placement.profile_of(json.loads(json.dumps(launch)))
    assert back.backend == "htcondor" and back.htcondor == profile.settings
    assert back == profile
    with pytest.raises(RunError, match="backend 'pbs', which this k4opt does not know"):
        _placement.profile_of({**launch, "backend": "pbs"})
    # a record that was damaged or edited
    for name in ("root", "workspace", "origin"):
        copy = {**launch["snapshot"], name: None}
        with pytest.raises(RunError, match=r"cannot be read .*start the study again"):
            _placement.profile_of({**launch, "snapshot": copy})
    with pytest.raises(RunError, match=r"cannot be read .*start the study again"):
        _placement.profile_of({**launch, "cwd": None})


@pytest.mark.parametrize(
    ("limit", "seconds"),
    [({"flavour": "workday"}, 8 * 3600), ({"max_runtime": 3600}, 3600), ({}, 4 * 3600)],
)
def test_a_study_resumed_on_another_batch_system_keeps_how_long_a_job_may_run(
    tmp_path: Path, limit: dict[str, Any], seconds: int
) -> None:
    # an HTCondor study says it in its own settings (a flavour), which a Slurm profile has no
    # place for: it is kept, the Slurm profile's own runtime with it, and the resumed command
    # starts again
    before = Profile(
        "condor",
        "htcondor",
        environment=("source /cvmfs/key4hep/setup.sh",),
        memory=4 * 10**9,
        settings={"directory": Path("/afs/h/ops")} | limit,
    )
    now = Profile(
        "perlmutter",
        "slurm",
        jobs=50,
        environment=("source /cvmfs/other.sh",),
        settings={"directory": tmp_path / "ops", "qos": "shared"},
        runtime=4 * 3600,
    )
    # from a launch as this k4opt writes it
    launch = launch_of(before, 10)
    resumed = _placement.resumed(_placement.profile_of(json.loads(json.dumps(launch))), now)
    assert (resumed.backend, resumed.runtime, resumed.complete) == ("slurm", seconds, True)
    assert resumed.settings == now.settings and resumed.environment == before.environment
    # what the command line says wins, as on any resume
    assert _placement.resumed(before, now, runtime=600).runtime == 600
    # nothing anywhere: the profile says it needs one, and the command line asks
    bare = replace(now, runtime=None)
    if not limit:
        assert not _placement.resumed(before, bare).limited


VIEW = "/cvmfs/sft-nightlies.cern.ch/lcg/views/devkey-head/Sat/x86_64-el9-gcc16-opt"


def _fields(profile: Profile) -> dict[str, Any]:
    return {name: getattr(profile, name) for name in profile.__dataclass_fields__}


def test_a_k4opt_started_again_reads_what_was_settled_and_settles_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import argparse

    from k4opt.execution import cli
    from k4opt.execution.batch import Batch, htcondor

    monkeypatch.setattr(htcondor, "_user", lambda: "someone")
    profile = Profile(
        "condor",
        "htcondor",
        jobs=100,
        environment=("export MARKER=made",),
        settings={"directory": tmp_path / "ops"},
        runtime=7200,
    )
    launch = launch_of(profile, 40)
    path = _placement.write_launch(launch, tmp_path / "ops" / "sessions")
    monkeypatch.setenv(_placement.LAUNCH, str(path))
    monkeypatch.setenv(_restart.UNDER, profile.recipe.sha256)
    # its shell is no longer the one the command was given in: nothing is taken from it
    monkeypatch.delenv("KEY4HEP_STACK", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "no-profiles-here"))
    args = argparse.Namespace(on="condor", workers=None, jobs=None, runtime=None, output="o")
    batch = cli.placed(args, 1)
    assert isinstance(batch, Batch) and batch.capacity == 40 and batch.profile == "condor"
    assert batch.recipe.commands == ("export MARKER=made",)
    assert _where.launched_with() == launch  # which a study keeps
    assert not {_placement.LAUNCH, _restart.UNDER} & set(os.environ)  # nor does what it runs
    assert batch.jobs.runtime == 7200 and batch.staging == "shared"
    assert batch.directory == tmp_path / "ops" / "sessions"
    # on this machine: its workers
    here = replace(_placement.here(3), environment=profile.environment)
    path.write_text(json.dumps(launch_of(here, None)))
    monkeypatch.setenv(_placement.LAUNCH, str(path))
    monkeypatch.setenv(_restart.UNDER, profile.recipe.sha256)
    assert cli.placed(argparse.Namespace(on="local", workers=3, jobs=None, output="o"), 1) == 3
    path.write_text(json.dumps(launch))
    monkeypatch.setenv(_placement.LAUNCH, str(path))
    monkeypatch.setenv(_restart.UNDER, "0" * 64)  # another's launch: never run as this one
    with pytest.raises(ProfileError, match="is not the one this k4opt was started under"):
        cli.placed(args, 1)
    assert profile_named("condor", tmp_path / "none.yaml").source == "built in"


def test_a_directory_that_cannot_be_written_says_why_and_on_afs_what_to_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # without an AFS token, a Kerberos ticket alone leaves AFS unwritable: that ended in a
    # traceback after the code was copied
    def refused(self: Path, *args: Any, **more: Any) -> None:
        raise PermissionError(13, "Permission denied", str(self))

    monkeypatch.setattr(Path, "mkdir", refused)
    with pytest.raises(RunError, match="run kinit and then aklog"):
        _placement.writable(Path("/afs/cern.ch/user/s/someone/.cache/k4opt/htcondor/sessions"))
    with pytest.raises(RunError, match="cannot be written: Permission denied") as raised:
        _placement.write_launch({}, tmp_path / "elsewhere")
    assert "aklog" not in str(raised.value)


def test_the_copy_is_made_in_parallel_and_says_how_far_it_got(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = {}
    for index in range(40):
        path = tmp_path / "src" / f"m{index}.py"
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"x = {index}\n")
        files[f"pkg/m{index}.py"] = path
    told: list[tuple[int, int]] = []
    part = _snapshot.make("python", files, tmp_path / "shared", progress=lambda *a: told.append(a))
    assert told[-1] == (40, 40) and len(told) == 40 and part.files == 40
    assert (tmp_path / "shared" / part.name / "pkg" / "m39.py").read_text() == "x = 39\n"
    again = _snapshot.make("python", files, tmp_path / "shared", progress=lambda *a: told.append(a))
    assert again.name == part.name and len(told) == 40  # there already: nothing copied or said
    # a terminal sees one bar redrawn in place, anything else one line for all parts
    lines = io.StringIO()
    bar = _placement.progress_bar(lines, tmp_path / "shared")
    for show in (bar("the workspace"), bar("the Python packages")):
        for done in range(1, 41):
            show(done, 40)
    said = lines.getvalue().splitlines()
    assert said == [f"k4opt: copying what the study runs to {tmp_path / 'shared'}"]
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("TERM", "xterm")
    drawn = Terminal()
    show = _placement.progress_bar(drawn, tmp_path / "shared")("the Python packages")
    for done in range(1, 41):
        show(done, 40)
    # one step, redrawn as it goes, done with how many files and how long it took
    assert "copying the Python packages  39/40 files" in drawn.getvalue()
    last = drawn.getvalue().split("\r\x1b[2K")[-1]
    assert last.startswith("  ✔ copying the Python packages (40 files)") and last.endswith(" s\n")


# --- nothing for a person to deal with: what differs by where it runs, credentials, the session


def test_what_the_environment_derives_from_where_it_runs_is_found_and_never_compared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a setup may derive JULIA_PROJECT from where it runs (the stack does, from HOME): found by
    # setting it up twice, and left out of what is compared, by the coordinator and its jobs
    # alike; every other variable still is, HOME included, which the recipe must set
    from k4opt.software.identity import CONTEXT, Software, compared_variables

    setup = tmp_path / "setup.sh"
    setup.write_text('export JULIA_PROJECT="$TMPDIR/.julia"\nexport STACK_BUILD=gcc16\n')
    lines = ("export HOME=/afs/someone", f"source {setup}")
    assert _placement.context_variables(lines, tmp_path / "ops", cwd=tmp_path) == ["JULIA_PROJECT"]
    made = _placement.with_context(lines, tmp_path / "ops", cwd=tmp_path)
    assert made == (*lines, f"export {CONTEXT}=JULIA_PROJECT")
    assert _placement.with_context(made, tmp_path / "ops", cwd=tmp_path) == made  # said once
    steady = ("export HOME=/afs/someone", "export STACK_BUILD=gcc16")
    assert _placement.with_context(steady, tmp_path / "ops", cwd=tmp_path) == steady
    # a recipe that leaves HOME as each machine has it: the jobs would read other files there
    with pytest.raises(RunError, match="sets up HOME from where it runs"):
        _placement.context_variables(lines[1:], tmp_path / "ops", cwd=tmp_path)
    here = {CONTEXT: "JULIA_PROJECT", "JULIA_PROJECT": "/home/a/.julia", "STACK_BUILD": "gcc16"}
    there = {**here, "JULIA_PROJECT": "/afs/b/.julia"}
    assert compared_variables(here) == compared_variables(there) == {"STACK_BUILD": "gcc16"}
    assert not Software.now(here, site=[]).differences(Software.now(there, site=[]))
    other = {**there, "STACK_BUILD": "gcc15"}  # what the software is: still refused
    assert Software.now(here, site=[]).differences(Software.now(other, site=[]))
    told = {CONTEXT: "HOME", "HOME": "/home/a"}  # never left out, whatever a recipe says
    assert compared_variables(told) == {"HOME": "/home/a"}
    with pytest.raises(RunError, match="cannot be set up here"):
        _placement.context_variables(("source /nowhere/setup.sh",), tmp_path / "ops", cwd=tmp_path)
    # set up where the command and its jobs set it up: a relative path is read from there, and
    # the place says nothing a job would see otherwise
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "setup.sh").write_text("export WHERE=$(pwd)\nexport STACK_BUILD=gcc16\n")
    relative = ("export HOME=/afs/someone", "source ./setup.sh")
    assert _placement.context_variables(relative, tmp_path / "ops", cwd=tmp_path / "work") == []


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("PYTHONPATH", "$TMPDIR/lib"),
        ("LD_LIBRARY_PATH", "$HOME/lib"),
        ("CALIBRATION_FILE", "$HOME/calibration.root"),
        ("CACHE_DIR", "$TMPDIR/cache"),
    ],
)
def test_any_other_variable_set_up_from_where_it_runs_is_refused_and_always_compared(
    tmp_path: Path, name: str, value: str
) -> None:
    # left out of what is compared, the code or the data a job reads through it would differ
    # unseen: only those known to change nothing of what a study computes are left out
    # (CONTEXTUAL); a setup that derives another is refused, and a recipe that names one as
    # context has it compared all the same
    from k4opt.software.identity import CONTEXT, compared_variables

    lines = (f'export {name}="{value}"',)
    with pytest.raises(RunError, match=f"sets up .*{name}.* from where it runs"):
        _placement.context_variables(lines, tmp_path / "ops", cwd=tmp_path)
    told = {CONTEXT: f"JULIA_PROJECT {name}", name: "/home/a/x", "JULIA_PROJECT": "/home/a"}
    assert compared_variables(told) == {name: "/home/a/x"}


def test_jobs_go_only_to_machines_of_this_one_s_system_and_architecture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.execution.batch import JobRequest, JobTags, htcondor
    from k4opt.execution.batch.htcondor import HTCondorJobs, HTCondorSettings

    monkeypatch.setattr(htcondor, "_user", lambda: "someone")
    release = tmp_path / "os-release"
    release.write_text('NAME="AlmaLinux"\nVERSION_ID="9.6"\n')
    real = Path.read_text

    def read(self: Path, *args: Any, **more: Any) -> str:
        return real(release if str(self) == "/etc/os-release" else self, *args, **more)

    monkeypatch.setattr(Path, "read_text", read)
    monkeypatch.setattr("platform.machine", lambda: "x86_64")
    wanted = '(Arch == "X86_64") && (OpSysMajorVer == 9)'
    assert htcondor.platform_requirement() == wanted
    request = JobRequest(JobTags("o", "w", "t", "0" * 16), ("/usr/bin/python3",), tmp_path / "log")
    jobs = HTCondorJobs(HTCondorSettings(tmp_path, max_runtime=60))
    assert jobs.description(request)["requirements"] == wanted
    site = HTCondorJobs(
        HTCondorSettings(tmp_path, max_runtime=60, submit={"requirements": 'Machine =!= "x"'})
    )
    assert site.description(request)["requirements"] == f'({wanted}) && (Machine =!= "x")'
    anywhere = HTCondorJobs(HTCondorSettings(tmp_path, max_runtime=60, same_platform=None))
    assert "requirements" not in anywhere.description(request)
    release.write_text('NAME="Something"\n')  # a system that does not say: nothing assumed
    assert htcondor.platform_requirement() is None


def test_credentials_are_made_where_no_password_is_needed_and_asked_for_where_one_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ran: list[list[str]] = []
    answers = {"klist": 0, "tokens": 0, "aklog": 0, "kinit": 0}

    def run(command: Any) -> int | None:
        ran.append(list(command))
        return answers.get(command[0])

    monkeypatch.setattr(_placement, "_run", run)
    monkeypatch.setattr(_placement, "_has_token", lambda: False)
    _placement.ensure_credentials(afs=True)
    assert ["aklog"] in ran  # an AFS token from the ticket: nothing to type
    ran.clear()
    _placement.ensure_credentials(afs=False)
    assert ["aklog"] not in ran
    answers["klist"] = 1  # no valid ticket: only a person can make one
    with pytest.raises(RunError, match=r"no valid Kerberos ticket, which AFS needs"):
        _placement.ensure_credentials(afs=True)
    # nothing on AFS (a Slurm site with klist and no ticket): none is needed, none asked for
    _placement.ensure_credentials(afs=False)
    assert _placement.keep_credentials(lambda message: None) is None  # nothing to renew
    answers.pop("klist")  # no Kerberos on this machine at all: nothing to ask for
    _placement.ensure_credentials(afs=False)
    answers["klist"] = 0
    # while a study runs: renewed every few hours, and told a day before it can no longer be
    ran.clear()
    told: list[str] = []
    ending = _placement.TicketEnd(time.time() + 3600, True)
    monkeypatch.setattr(_placement, "_ticket_end", lambda: ending)
    rounds, done = [0], threading.Event()

    def sleep(seconds: float) -> None:
        rounds[0] += 1
        if rounds[0] > 2:  # two renewals, then it waits for good (a daemon thread)
            done.set()
            threading.Event().wait()

    monkeypatch.setattr(_placement.time, "sleep", sleep)
    _placement.keep_credentials(told.append, every=0.0)
    assert done.wait(10)
    assert ran[0] == ["klist", "-s"]  # a valid ticket is there to renew
    assert ran[1:5] == [["kinit", "-R"], ["aklog"], ["kinit", "-R"], ["aklog"]]
    assert told == []  # the one there was as the study started: said then


def _warned(
    monkeypatch: pytest.MonkeyPatch, ends: list[_placement.TicketEnd | None], needed: bool = True
) -> list[str]:
    """What is said of tickets that end as ``ends`` says, one at each renewal."""
    told: list[str] = []
    left, done = list(ends), threading.Event()

    def ending() -> _placement.TicketEnd | None:
        return left.pop(0)

    def sleep(seconds: float) -> None:
        if not left:
            done.set()
            threading.Event().wait()  # for good (a daemon thread)

    monkeypatch.setattr(_placement, "_run", lambda command: 0)
    monkeypatch.setattr(_placement, "_ticket_end", ending)
    monkeypatch.setattr(_placement.time, "sleep", sleep)
    _placement.keep_credentials(told.append if needed else None, every=0.0)
    assert done.wait(10)  # renewed each time, whether it is needed or not
    return told


def test_each_later_ticket_is_warned_of_once_and_one_that_lasts_never(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = time.time()
    lasting = _placement.TicketEnd(now + 5 * 86400, True)
    login = _placement.TicketEnd(now + 80000, False)
    ends = [
        _placement.TicketEnd(now + 3600, False),  # said as the study started
        lasting,
        None,  # klist did not say
        login,  # another login's, in its place
        login,
    ]
    monkeypatch.setattr(_placement, "offered", lambda: True)
    (said,) = _warned(monkeypatch, ends)
    assert _placement._day(login.at) in said and "start it again" in said
    assert _warned(monkeypatch, ends, needed=False) == []  # the study does not stop with it
    assert said.endswith("\nk4opt auth setup") and "kinit" not in said


NEEDS = _placement.needs_ticket  # no other test needs a ticket (tests/conftest.py)


def _said(
    monkeypatch: pytest.MonkeyPatch,
    ends: _placement.TicketEnd | None,
    backend: str = "htcondor",
    path: str = "/data/out",
    offered: bool = True,
    **settings: Any,
) -> tuple[bool, str]:
    """What a study that starts says of a ticket that ends as ``ends`` says; ``None``: no ticket."""
    monkeypatch.setattr(_placement, "kerberos", lambda: ends is not None)
    monkeypatch.setattr(_placement, "_ticket_end", lambda: ends)
    monkeypatch.setattr(_placement, "offered", lambda: offered)
    monkeypatch.delenv("K4OPT_KERBEROS", raising=False)
    err = io.StringIO()
    profile = Profile("p", backend, jobs=1, settings=settings)
    needed = NEEDS(profile, ["s.yaml", path])
    if needed:
        _placement.said_ticket(Steps(err), profile)
    return needed, err.getvalue()


@pytest.mark.parametrize("renewable", [False, True], ids=["ssh", "kinit"])
def test_a_study_that_starts_says_when_its_ticket_ends_and_names_the_setup(
    monkeypatch: pytest.MonkeyPatch, renewable: bool
) -> None:
    ends = _placement.TicketEnd(time.time() + 80000, renewable)
    needed, said = _said(monkeypatch, ends)
    assert needed and f"when your Kerberos ticket ends: {_placement._day(ends.at)}" in said
    assert "run once: k4opt auth setup" in said and "kinit" not in said


@pytest.mark.parametrize("path", ["/eos/user/j/jdoe/out", "/afs/cern.ch/user/j/jdoe/out"])
def test_a_study_on_this_machine_says_it_where_its_files_need_a_ticket(
    monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    ends = _placement.TicketEnd(time.time() + 80000, False)
    assert _said(monkeypatch, ends, "local") == (False, "")
    elsewhere = {"credential": False, "directory": "/data/jobs"}
    assert _said(monkeypatch, ends, "htcondor", **elsewhere) == (False, "")
    needed, said = _said(monkeypatch, ends, "local", path)
    assert needed and "k4opt auth setup" in said
    needed, said = _said(monkeypatch, None, "local", path)
    assert needed and "no valid Kerberos ticket, which EOS and AFS need" in said
    assert "k4opt auth setup" in said and "kinit" not in said


@pytest.mark.parametrize(
    ("backend", "settings"), [("slurm", {}), ("htcondor", {"credential": False})]
)
@pytest.mark.parametrize("named", [True, False], ids=["named", "in-the-home"])
def test_the_directory_of_the_jobs_on_afs_needs_a_ticket_too(
    monkeypatch: pytest.MonkeyPatch, backend: str, settings: dict[str, Any], named: bool
) -> None:
    """The renewal, which says nothing of the first ticket, took it as said when it was not."""
    home = Path("/afs/cern.ch/user/j/jdoe")
    monkeypatch.setattr(_placement, "shared_home", lambda unreachable: home)
    if named:
        settings = {**settings, "directory": str(home / "jobs")}
    ends = _placement.TicketEnd(time.time() + 80000, False)
    needed, said = _said(monkeypatch, ends, backend, **settings)
    assert needed and said.count("when your Kerberos ticket ends") == 1
    # none: refused as the directory is checked (ensure_credentials), not said twice
    assert _said(monkeypatch, None, backend, **settings) == (True, "")
    monkeypatch.setattr(_placement, "shared_home", lambda unreachable: Path("/home/jdoe"))
    if not named:
        assert _said(monkeypatch, ends, backend, **settings) == (False, "")


def test_nothing_is_said_of_a_ticket_kept_valid_nor_of_a_setup_that_would_not_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ends = _placement.TicketEnd(time.time() + 80000, False)
    _, said = _said(monkeypatch, ends, offered=False)  # a site without CERN's tools
    assert "when your Kerberos ticket ends" in said and "auth setup" not in said
    monkeypatch.setattr(_placement._kerberos, "managed", lambda: True)
    assert _said(monkeypatch, ends) == (False, "")


class _EnteredError(Exception):
    """Raised in place of becoming the k4opt that runs in the profile's software."""


@pytest.mark.parametrize("managed", [False, True], ids=["own-ticket", "k5start"])
@pytest.mark.parametrize(
    ("runs_on", "output"),
    [
        ({}, "/eos/user/j/jdoe/out"),
        ({}, "/data/out"),
        ({"environment": ("true",)}, "/eos/user/j/jdoe/out"),
        ({"environment": ("true",)}, "/data/out"),
        ({"container": ("apptainer", "exec", "i.sif")}, "/eos/user/j/jdoe/out"),
    ],
    ids=["here", "here-local-files", "software", "software-local-files", "container"],
)
def test_a_local_study_says_when_its_ticket_ends_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    runs_on: dict[str, Any],
    output: str,
    managed: bool,
) -> None:
    """The output was not looked at, only the study file. The k4opt started again, which runs the
    study, renews the ticket (below)."""
    study = tmp_path / "study.yaml"
    study.write_text("")
    profile = Profile("p", "local", **runs_on)
    renewing: list[object] = []
    monkeypatch.setattr(_placement, "needs_ticket", NEEDS)
    monkeypatch.setattr(_placement._kerberos, "managed", lambda: managed)
    monkeypatch.setattr(_placement, "kerberos", lambda: True)
    ends = _placement.TicketEnd(time.time() + 80000, False)
    monkeypatch.setattr(_placement, "_ticket_end", lambda: ends)
    monkeypatch.setattr(_placement, "keep_credentials", renewing.append)
    monkeypatch.setattr(_where, "_CONTAINER", [()])
    monkeypatch.setattr(profiles, "profile_named", lambda name: profile)
    monkeypatch.delenv(_placement.LAUNCH, raising=False)

    def enter(*given: object) -> None:
        raise _EnteredError

    monkeypatch.setattr(execution_cli, "_enter", enter)
    args = argparse.Namespace(
        study=str(study), output=output, resume=False, on="p", workers=1, jobs=None
    )
    err = io.StringIO()
    if profile.entered:
        monkeypatch.setattr(_entry, "taken", lambda: None)
        with pytest.raises(_EnteredError):
            execution_cli.placed(args, 1, err)
        monkeypatch.setattr(_entry, "taken", lambda: _entry.Entry(profile, None))
    assert execution_cli.placed(args, 1, err) == 1
    needed = output.startswith("/eos/") and not managed
    assert err.getvalue().count("when your Kerberos ticket ends") == needed
    assert not renewing  # this process is about to be another


@pytest.mark.parametrize("output", ["/eos/user/j/jdoe/out", "/data/out"])
def test_a_study_s_ticket_is_renewed_and_warned_of_only_where_it_is_needed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, output: str
) -> None:
    """One whose files are all elsewhere was told, hours later, that it stops with the ticket."""
    profile = replace(_placement.here(1), environment=("true",))
    launch = {**launch_of(profile, None), "container": []}
    renewing: list[object] = []
    monkeypatch.setenv(_placement.LAUNCH, str(tmp_path / "launch.json"))
    monkeypatch.setenv(_restart.UNDER, "given")
    monkeypatch.setattr(_placement, "read_launch", lambda path: launch)
    monkeypatch.setattr(_placement, "profile_of", lambda launch: profile)
    monkeypatch.setattr(_restart, "under", lambda profile: None)
    monkeypatch.setattr(_where, "_CONTAINER", [()])
    monkeypatch.setattr(_placement, "needs_ticket", NEEDS)
    monkeypatch.setattr(_placement._kerberos, "managed", lambda: False)
    monkeypatch.setattr(_placement, "keep_credentials", renewing.append)
    args = argparse.Namespace(study=None, output=output, resume=False, on="p")
    assert execution_cli.placed(args, 1, io.StringIO()) == 1
    (warn,) = renewing
    assert (warn is not None) == output.startswith("/eos/")


def test_a_batch_study_says_when_its_ticket_ends_where_its_jobs_directory_needs_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    study = tmp_path / "study.yaml"
    study.write_text("")
    # no number of jobs: refused right after what is said of the ticket
    profile = Profile("p", "slurm", settings={"directory": "/afs/cern.ch/user/j/jdoe/jobs"})
    monkeypatch.setattr(_placement, "needs_ticket", NEEDS)
    monkeypatch.setattr(_placement._kerberos, "managed", lambda: False)
    monkeypatch.setattr(_placement, "kerberos", lambda: True)
    ends = _placement.TicketEnd(time.time() + 80000, False)
    monkeypatch.setattr(_placement, "_ticket_end", lambda: ends)
    monkeypatch.setattr(_entry, "taken", lambda: None)
    monkeypatch.setattr(profiles, "profile_named", lambda name: profile)
    monkeypatch.delenv(_placement.LAUNCH, raising=False)
    args = argparse.Namespace(
        study=str(study), output="/data/out", resume=False, on="p", workers=None, jobs=None
    )
    err = io.StringIO()
    with pytest.raises(ProfileError, match="how many jobs"):
        execution_cli.placed(args, 1, err)
    assert err.getvalue().count("when your Kerberos ticket ends") == 1


@pytest.mark.parametrize(
    ("listed", "end", "renewable"),
    [
        ("\trenew until 12/21/2026 08:00:00\n", "12/21/2026 08:00:00", True),
        ("\trenew until 12/21/26 08:00:00, Flags: FRIA\n", "12/21/2026 08:00:00", True),
        ("", "12/17/2026 09:00:00", False),
    ],
)
def test_when_a_ticket_ends_is_that_of_the_one_the_others_are_made_from(
    monkeypatch: pytest.MonkeyPatch, listed: str, end: str, renewable: bool
) -> None:
    said = (
        "Ticket cache: FILE:/tmp/krb5cc\nDefault principal: jdoe@CERN.CH\n\n"
        "Valid starting       Expires              Service principal\n"
        f"12/16/2026 08:00:00  12/17/2026 09:00:00  krbtgt/CERN.CH@CERN.CH\n{listed}"
        "12/16/2026 08:01:00  12/16/2026 19:00:00  afs@CERN.CH\n"
        "\trenew until 12/20/2026 08:00:00\n"  # another's: says nothing of it
    )
    done = subprocess.CompletedProcess(["klist"], 0, stdout=said, stderr="")
    monkeypatch.setattr(_placement.subprocess, "run", lambda *a, **k: done)
    at = time.mktime(time.strptime(end, "%m/%d/%Y %H:%M:%S"))
    assert _placement._ticket_end() == _placement.TicketEnd(at, renewable)
    done.stdout = "klist: No credentials cache found\n"
    assert _placement._ticket_end() is None


def test_a_command_that_ends_with_the_login_is_told(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cgroup = tmp_path / "cgroup"
    conf = tmp_path / "logind.conf"
    real = Path.read_text

    def read(self: Path, *args: Any, **more: Any) -> str:
        mapped = {"/proc/self/cgroup": cgroup, "/etc/systemd/logind.conf": conf}
        return real(mapped.get(str(self), self), *args, **more)

    monkeypatch.setattr(Path, "read_text", read)
    cgroup.write_text("0::/user.slice/user-1.slice/session-42.scope\n")
    conf.write_text("[Login]\n#KillUserProcesses=no\nKillUserProcesses = yes\n")
    assert _placement.ends_with_logout()
    conf.write_text("[Login]\nKillUserProcesses=no\n")
    assert not _placement.ends_with_logout()
    conf.write_text("KillUserProcesses=yes\n")
    # started through systemd-run: it outlives a logout only for a user who lingers
    linger = tmp_path / "linger"
    monkeypatch.setattr(_placement, "LINGER", linger)
    cgroup.write_text(f"0::/user.slice/user@{os.getuid()}.service/app.slice/run-u7.scope\n")
    assert _placement.ends_with_logout()
    assert "loginctl enable-linger" in _placement.LOGOUT
    assert "tmux -L" in _placement.LOGOUT  # never a session of a tmux that ends with the login
    linger.mkdir()
    assert _placement.ends_with_logout()
    (linger / pwd.getpwuid(os.getuid()).pw_name).touch()
    assert not _placement.ends_with_logout()
    cgroup.write_text("0::/system.slice/slurmstepd.scope/job_1\n")  # a job: no login to end
    assert not _placement.ends_with_logout()


def test_copied_packages_are_kept_as_the_distributions_they_are_not_file_by_file(
    tmp_path: Path,
) -> None:
    # what a study keeps of what it runs: the packages of a copy beside its output, kept file
    # by file, took minutes on EOS; installed distributions are public, named and versioned
    from k4opt.software.overlays import Local
    from k4opt.software.source import origins

    packages = tmp_path / "python-0123456789abcdef" / "site-packages"
    (packages / "optuna").mkdir(parents=True)
    (packages / "optuna" / "__init__.py").write_text("version = '5.1.0'\n")
    info = packages / "optuna-5.1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: optuna\nVersion: 5.1.0\n")
    (info / "RECORD").write_text("optuna/__init__.py,,\n")
    entry = Local("PYTHONPATH", str(packages), "0" * 64, 2, 100)
    (found,) = origins([entry], None)
    assert found.kind == "environment" and found.distributions == ("optuna==5.1.0",)
    assert not found.files


def test_a_resume_runs_what_the_study_ran_and_gives_its_jobs_what_is_asked_now() -> None:
    # what the jobs run is the study's; what they are given (memory, disk, run time) and where
    # they are submitted is not part of what is computed: a job that ran out of scratch disk is
    # given more by the profile's resources: disk, as one out of memory by --memory
    before = Profile(
        "condor",
        "htcondor",
        jobs=10,
        environment=("export HOME=/afs/a", "source setup.sh"),
        memory=4 * 10**9,
        disk=10 * 10**9,
        settings={"directory": Path("/afs/a/ops"), "flavour": "workday"},
    )
    now = Profile(
        "bigger",
        "htcondor",
        jobs=50,
        environment=("source other.sh",),
        memory=1 * 10**9,
        disk=40 * 10**9,
        settings={"directory": Path("/afs/a/ops2"), "schedd": "bigbird99", "flavour": "espresso"},
    )
    resumed = _placement.resumed(before, now, memory=8 * 10**9)
    assert resumed.environment == before.environment and resumed.name == "bigger"
    assert (resumed.memory, resumed.disk) == (8 * 10**9, 40 * 10**9)
    assert resumed.htcondor == {
        "directory": Path("/afs/a/ops2"),
        "schedd": "bigbird99",
        "flavour": "workday",
    }
    unsaid = _placement.resumed(
        before, Profile("c", "htcondor", settings={"directory": Path("/d")})
    )
    assert (unsaid.memory, unsaid.disk) == (before.memory, before.disk)  # as it was started


def test_a_private_file_is_never_readable_by_others_while_it_is_copied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # it was written with the umask's permissions (0644) and made private only once written
    source = tmp_path / "secret.yaml"
    source.write_text("token: x\n")
    source.chmod(0o600)
    seen: list[int] = []
    real = os.fdopen

    def watching(handle: int, *args: Any, **kwargs: Any) -> Any:
        seen.append(os.fstat(handle).st_mode & 0o777)
        return real(handle, *args, **kwargs)

    monkeypatch.setattr(_snapshot.os, "fdopen", watching)
    _snapshot._copy(source, tmp_path / "copy.yaml")
    assert seen == [0o600] and (tmp_path / "copy.yaml").stat().st_mode & 0o777 == 0o600


def test_an_expired_afs_token_is_none_and_credentials_are_renewed_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    listed = "User's (AFS ID 12345) tokens for afs@cern.ch [Expires Dec 13 10:00]\n"
    expired = "User's (AFS ID 12345) tokens for afs@cern.ch [>> Expired <<]\n"
    for said, has in ((listed, True), (expired, False), ("--End of list--\n", False)):
        done = subprocess.CompletedProcess(["tokens"], 0, stdout=said, stderr="")
        monkeypatch.setattr(_placement.subprocess, "run", lambda *a, done=done, **k: done)
        assert _placement._has_token() is has
    # a ticket with less left than the time between two renewals: renewed at once, not after it
    ran: list[list[str]] = []
    monkeypatch.setattr(_placement, "_run", lambda command: ran.append(command) or 0)
    monkeypatch.setattr(_placement, "_ticket_end", lambda: None)
    _placement.keep_credentials(lambda message: None, every=3600.0)
    for _ in range(100):
        if ["kinit", "-R"] in ran:
            break
        time.sleep(0.01)
    assert ["kinit", "-R"] in ran and ["aklog"] in ran


def test_a_link_to_data_elsewhere_is_never_read_nor_counted_as_copied(tmp_path: Path) -> None:
    # data on EOS linked from the workspace, as the limit's message says to do: it was read
    # whole to be hashed, and counted against the 1 GB a copy may take
    data = tmp_path / "eos" / "events.root"
    data.parent.mkdir()
    data.write_bytes(b"x" * 4096)
    root = tmp_path / "hub"
    root.mkdir()
    (root / "study.yaml").write_text("a: 1\n")
    (root / "events.root").symlink_to(data)
    files = {"study.yaml": root / "study.yaml", "events.root": root / "events.root"}
    _, hashes, size = _snapshot.digest_of(files)
    assert size == len("a: 1\n")  # the link copies none of what it leads to
    data.write_bytes(b"y" * 4096)  # its content is no part of the copy's identity
    assert _snapshot.digest_of(files)[1] == hashes
    part = _snapshot.make("workspace", files, tmp_path / "shared", limit=100)
    assert os.readlink(tmp_path / "shared" / part.name / "events.root") == str(data)


def test_a_part_of_no_files_is_made_all_the_same(tmp_path: Path) -> None:
    # a workspace git ignores whole: its part has no file, and its manifest had no directory
    part = _snapshot.make("workspace", {}, tmp_path / "shared")
    assert part.files == 0 and _snapshot.verified(tmp_path / "shared" / part.name) == {}


def test_a_resume_knows_of_the_copy_all_that_its_launch_says(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "hub"
    (root / "data").mkdir(parents=True)
    (root / "data" / "real.yaml").write_text("a: 1\n")
    (root / "data" / "study.yaml").symlink_to("real.yaml")
    (root / ".gitignore").write_text("data/\n")
    who = ("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false")
    for command in (["init", "-q"], ["add", "."], ["commit", "-qm", "all"]):
        subprocess.run(["git", "-C", str(root), *who, *command], check=True)
    frozen = Frozen((), (), (), (), ("/home/me/project",), {}, {})
    monkeypatch.setattr(_environment, "frozen", lambda *_: frozen)
    said = revision.Checkout(
        revision.GitInfo("a" * 40, False), revision.Origin(None, "a" * 40, ".")
    )
    monkeypatch.setattr(_placement, "checkout_of", lambda at, files: said if at == root else None)
    given = root / "data" / "study.yaml"
    copy = _placement.copied(root, tmp_path / "runs" / "scan", seen(), software=True, named=[given])
    launch = json.loads(json.dumps({"snapshot": copy.to_dict()}))
    err = io.StringIO()
    again = execution_cli._recorded_copy(
        launch, argparse.Namespace(study=str(given)), err, lambda paths: []
    )
    assert again.to_dict() == copy.to_dict() and again.checkouts and again.kept
    assert err.getvalue() == ""  # nothing changed
    shutil.rmtree(root / ".git")
    monkeypatch.setattr(_snapshot, "MOST", 1)  # what is in the workspace by now is not copied
    assert (
        execution_cli._recorded_copy(
            launch, argparse.Namespace(study=str(given)), err, lambda paths: []
        ).to_dict()
        == copy.to_dict()
    )
    # a file git ignores that the command names by a link is there by that name
    held = _placement.moved(given, copy)
    assert held.read_text() == "a: 1\n" and held.resolve().is_relative_to(copy.root)


@pytest.mark.parametrize("local", ["runs", "copies", "helpers", "lib/b.so", None])
def test_a_study_of_this_machine_goes_on_as_jobs_only_where_they_see_all_of_it(
    tmp_path: Path, local: str | None
) -> None:
    for name in ("runs", "copies", "helpers", "lib"):
        (tmp_path / name).mkdir()
    for name in ("lib/a.so", "lib/b.so"):
        (tmp_path / name).touch()
    snapshot = {"root": f"{tmp_path}/copies", "kept": [f"{tmp_path}/helpers"]}
    environment = (f"export LD_PRELOAD='{tmp_path}/lib/a.so {tmp_path}/lib/b.so'",)
    unseen = seen() if local is None else seen(tmp_path / local)
    told = (tmp_path / "runs" / "scan", snapshot, environment, unseen)
    if local is None:
        _placement.check_seen(*told)
        return
    with pytest.raises(RunError, match=f"{local}.*, which the batch machines do not see: go on"):
        _placement.check_seen(*told)


def test_a_command_given_where_the_copy_holds_nothing_runs_from_the_copy_s_top(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # given in a directory git ignores (runs/), it would start in a directory the copy has not
    from k4opt.execution import cli

    workspace = tmp_path / "hub"
    (workspace / "runs").mkdir(parents=True)
    root = tmp_path / "eos" / ".k4opt" / "snapshots"
    (root / "workspace-0123456789abcdef").mkdir(parents=True)
    copy = _placement.Copied(root, "workspace-0123456789abcdef", (), workspace, {})
    monkeypatch.chdir(workspace / "runs")
    here, there = cli._run_from(copy, tmp_path / "eos" / "out", lambda paths: [])
    assert here == workspace / "runs" and there == root / "workspace-0123456789abcdef"


@pytest.mark.parametrize("git", [False, True], ids=["walked", "git"])
@pytest.mark.parametrize("configured", ["home", "workspace"])
def test_the_account_s_credentials_are_never_copied_for_a_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, git: bool, configured: str
) -> None:
    """A study in the home directory itself made that the workspace: the copy its jobs read, on a
    filesystem others may read, held the key of k4opt auth and the SSH keys."""
    home = tmp_path / "home"
    root = home if configured == "home" else tmp_path / "work"
    config = root / ".config" if configured == "home" else root / "settings"
    monkeypatch.setenv("HOME", str(home))
    if configured == "workspace":
        monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    else:
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    kept = ["study.yaml", f"{config.relative_to(root)}/k4opt/profiles.yaml"]
    secret = [config / "k4opt" / "kerberos" / "jdoe@CERN.CH.keytab"]
    secret += [home / ".ssh" / "id_rsa", home / ".netrc", home / ".globus" / "userkey.pem"]
    secret += [config / "k4opt" / "kerberos" / "left-behind"]
    for path in [*(root / name for name in kept), *secret]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
    if git:
        subprocess.run(["git", "init", "-q", str(root)], check=True)
    if root == home and not git:  # not all of a home
        with pytest.raises(RunError, match="the study is in your home directory"):
            _snapshot.workspace_files(root)
        return
    assert sorted(_snapshot.workspace_files(root)) == sorted(kept)


@pytest.mark.parametrize("git", [False, True], ids=["walked", "git"])
def test_a_key_stays_behind_where_k4opt_is_not_told_where_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, git: bool
) -> None:
    """The copy is made by a k4opt that entered its profile's software, through the launcher,
    which passes on no ``XDG_CONFIG_HOME``: the key in a workspace was copied again."""
    root = tmp_path / "work"
    place = root / "settings" / "k4opt" / "kerberos"
    (place / "new-abc").mkdir(parents=True)
    for path in (place / "jdoe@CERN.CH.keytab", place / "new-abc" / "new.keytab"):
        path.write_text("x")
    (root / "study.yaml").write_text("x")
    if git:
        subprocess.run(["git", "init", "-q", str(root)], check=True)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(root / "settings"))
    source = str(Path(k4opt.__file__).resolve().parents[1])
    lines = [f"export PYTHONPATH={shlex.quote(os.pathsep.join([source, *filter(None, sys.path)]))}"]
    if libraries := os.environ.get("LD_LIBRARY_PATH"):  # a stack's Python may need them
        lines.append(f"export LD_LIBRARY_PATH={shlex.quote(libraries)}")
    code = (
        "import json, os, sys; from pathlib import Path; from k4opt.execution import _snapshot; "
        "print(json.dumps([os.environ.get('XDG_CONFIG_HOME'), "
        "sorted(_snapshot.workspace_files(Path(sys.argv[1])))]))"
    )
    recipe = Recipe(tuple(lines)).write(tmp_path)
    command = launcher(recipe, tmp_path, [sys.executable, "-c", code, str(root)])
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout.splitlines()[-1]) == [None, ["study.yaml"]]


def test_a_home_reached_through_a_link_keeps_its_credentials_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = tmp_path / "disk" / "jdoe"
    (real / ".ssh").mkdir(parents=True)
    (real / ".ssh" / "id_rsa").write_text("x")
    (tmp_path / "home").symlink_to(real)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    subprocess.run(["git", "init", "-q", str(real)], check=True)
    assert _snapshot.workspace_files(real) == {}  # as a study's workspace is: by its real path


def test_who_can_read_the_values_is_looked_at_also_where_the_user_is_not_known(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A container may have no entry of the user in its passwd."""
    where = Path("/afs/cern.ch/user/s/someone/.config/k4opt/environments")
    rights = "Normal rights:\n  someone rlidwka\n"
    monkeypatch.setattr(_placement, "writable", lambda directory: None)
    monkeypatch.setattr(_placement.pwd, "getpwuid", lambda uid: {}[uid])
    monkeypatch.setenv("USER", "someone")
    done = SimpleNamespace(stdout=rights)
    monkeypatch.setattr(_placement.subprocess, "run", lambda *args, **more: done)
    _placement.private(where)
    done.stdout = f"{rights}  system:anyuser rl\n"
    with pytest.raises(RunError, match="can be read by system:anyuser, "):
        _placement.private(where)


def test_what_a_stage_read_in_another_study_s_copies_is_looked_for_in_this_one_s(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # beside an output of any name, and on another machine, whose own disks are not looked at here
    old, new = (tmp_path / each / ".k4opt" / "snapshots" for each in ("x=1, a;b", "new"))
    monkeypatch.setattr(_reuse, "checkable_here", lambda ran: lambda path: False)
    a, b, c, d, e = (f"{digit * 16}" for digit in "abcde")
    run = tmp_path / "x=1, a;b" / "scan" / "trial"
    checks = itertools.count()

    def held(files: dict[str, str], missing: tuple[str, ...] = ()) -> str | None:
        """Why a stage that read ``files`` of the first study does not stand in, less what is
        said of every one."""
        for name, text in files.items():
            write(old / name, text)
        read = {str(old / name): identity(str(old / name)) for name in files}
        said = Footprint("files", read, tuple(str(old / name) for name in missing)).to_dict()
        # of its own: a file written again within a tick of the kernel's clock is not told apart
        path = run / f"footprint-{next(checks)}"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gzip.compress(json.dumps(said).encode()))
        footprint = (path, hashlib.sha256(path.read_bytes()).hexdigest())
        observed = {"level": "files", "complete": True}
        why = _reuse.Source(
            path, 1, "", "", "", run, None, observed, footprint, True, True, ran={"host": "other"}
        ).refused()
        return None if why is None else why.removeprefix("what its stage read differs now: ")

    # the build in /one was edited, the one in /two was not; both have a table
    made = {f"build-{a}": "/one", f"build-{b}": "/two", f"python-{d}": "/tools"}
    launch = {"schema": _placement.SCHEMA, "snapshot": {"originals": made}}
    write(run.parent.parent / "launch.json", json.dumps(launch))
    # nearer ones of other programs
    write(run / "launch.json", "// an editor's\n{}")
    write(run.parent / "launch.json", '{"version": "0.2.0"}')
    for name, text in {
        f"workspace-{b}/calib": "1",
        f"python-{a}/pkg.py": "1",
        f"python-{e}/cuts.txt": "2",
        f"python-{e}/tool.py": "1",
        f"build-{c}/table": "1",
        f"build-{c}/edited": "2",
        f"build-{b}/table": "2",
    }.items():
        write(new / name, text)
    snapshot = {
        "root": str(new),
        "workspace": f"workspace-{b}",
        "software": [f"python-{a}", f"python-{e}", f"build-{b}", f"build-{c}"],
        "originals": {f"build-{c}": "/one", f"build-{b}": "/two", f"python-{e}": "/tools"},
    }
    monkeypatch.setattr(_where, "_LAUNCH", [{"snapshot": snapshot}])
    same = {f"workspace-{a}/calib": "1", f"python-{a}/pkg.py": "1"}
    same |= {f"build-{a}/table": "1", f"build-{b}/table": "2", f"python-{d}/tool.py": "1"}
    assert held(same, (f"build-{a}/lib/libY.so",)) is None
    assert held({f"workspace-{a}/calib": "0"}) == f"{new}/workspace-{b}/calib changed"
    assert held({f"python-{d}/cuts.txt": "1"}) == f"{new}/python-{e}/cuts.txt changed"
    assert held({f"build-{a}/edited": "1"}) == f"{new}/build-{c}/edited changed"
    assert held({}, (f"build-{a}/table",)) == f"{new}/build-{c}/table appeared"
    # other packages, or a build of another directory: where the file would be is not known
    for other in (f"python-{b}/pkg.py", f"build-{d}/table"):
        assert held({other: "1"}) == f"{old}/{other} could not be identified"
    # two files that are one now: not both can be what they were
    both = {f"workspace-{a}/calib": "1", f"workspace-{c}/calib": "0"}
    for files in (both, dict(reversed(both.items()))):
        assert held(files) == f"{new}/workspace-{b}/calib could not be identified"
