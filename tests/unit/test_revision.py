"""``k4opt.revision``: git revisions of files and the identity of k4opt's own code."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

import pytest

import k4opt
from k4opt import geometry, revision
from k4opt.revision import (
    GitInfo,
    Origin,
    checkout_of,
    code_fingerprint,
    code_identity,
    code_unchanged,
    origin_of,
    source_digest,
    stage_fingerprint,
    tracked_revision,
    web_address,
)
from tests.support.common import git, git_checkout, requires_git, write_tree

PACKAGE = {"pkg/__init__.py": "x = 1\n", "pkg/sub/mod.py": "y = 2\n", "pkg/data.txt": "not code\n"}


def test_the_digest_follows_the_code_not_its_location(tmp_path: Path) -> None:
    first = write_tree(tmp_path / "a", PACKAGE) / "pkg"
    second = write_tree(tmp_path / "elsewhere" / "b", PACKAGE) / "pkg"
    assert source_digest(first) == source_digest(second)
    (second / "data.txt").write_text("other data\n")  # only .py files are code
    (second / "__pycache__").mkdir()
    (second / "__pycache__" / "mod.cpython-313.pyc").write_bytes(b"\0")
    assert source_digest(first) == source_digest(second)


def test_an_edit_a_new_file_or_a_rename_changes_the_digest(tmp_path: Path) -> None:
    package = write_tree(tmp_path, PACKAGE) / "pkg"
    before = source_digest(package)
    (package / "sub" / "mod.py").write_text("y = 3\n")
    edited = source_digest(package)
    (package / "new.py").write_text("")
    added = source_digest(package)
    (package / "sub" / "mod.py").rename(package / "sub" / "other.py")
    renamed = source_digest(package)
    assert len({before, edited, added, renamed}) == 4


def test_the_code_of_the_stages_is_that_of_the_same_moment_without_what_no_stage_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = ("revision.py", "run/a.py", "ddsim/a.py", "ddsim/run/a.py")
    package = write_tree(tmp_path, {f"pkg/{name}": "x = 1\n" for name in files}) / "pkg"
    monkeypatch.setattr(revision, "__file__", str(package / "revision.py"))

    def identified() -> tuple[str, str]:
        revision._own_sources.cache_clear()
        return code_fingerprint(), stage_fingerprint()

    try:
        whole, stages = identified()
        (package / "run" / "a.py").write_text("x = 2\n")
        assert identified()[0] != whole and identified()[1] == stages
        (package / "ddsim" / "run" / "a.py").write_text("x = 2\n")  # another directory run
        assert identified()[1] != stages

        revision._own_sources.cache_clear()
        whole = code_fingerprint()
        (package / "ddsim" / "a.py").write_text("x = 2\n")  # edited before the other is asked for
        edited = stage_fingerprint()
        assert not code_unchanged()
        (package / "ddsim" / "a.py").write_text("x = 1\n")
        assert code_unchanged()
        assert identified() == (whole, edited)
    finally:
        revision._own_sources.cache_clear()


def test_the_running_code_is_identified_by_its_files() -> None:
    package = Path(k4opt.__file__).parent
    assert code_fingerprint() == source_digest(package)
    assert code_unchanged()
    identity = code_identity()
    assert identity["sha256"] == code_fingerprint()
    checkout = identity["git"]  # None when k4opt is installed rather than checked out
    assert checkout is None or set(checkout) == {"commit", "dirty"}


def test_the_geometry_component_still_exports_git_info() -> None:
    assert geometry.GitInfo is GitInfo


@requires_git
def test_a_file_tracked_by_a_checkout_has_its_revision(tmp_path: Path) -> None:
    commit = git_checkout(tmp_path, {"study/measurement.py": "", "study/helper.py": ""})
    revision = tracked_revision(tmp_path / "study" / "measurement.py")
    assert revision is not None
    assert (revision.commit, revision.dirty) == (commit, False)
    (tmp_path / "study" / "helper.py").write_text("changed = True\n")  # another tracked file
    revision = tracked_revision(tmp_path / "study" / "measurement.py")
    assert revision is not None and revision.dirty


@requires_git
@pytest.mark.parametrize("asked", ["tracked_revision", "origin_of", "checkout_of"])
def test_a_checkout_is_read_without_writing_to_its_index(tmp_path: Path, asked: str) -> None:
    names = ("a.py", "b.root", "c.py")
    git_checkout(tmp_path, dict.fromkeys(names, "\0 as binary data\n"))
    for name in names:
        os.utime(tmp_path / name, (0, 0))  # git would note the new time in its index
    (tmp_path / "c.py").write_text("edited\n")
    index = (tmp_path / ".git" / "index").read_bytes()
    if asked == "tracked_revision":
        found = tracked_revision(tmp_path / "a.py")
        assert found is not None and found.dirty
    elif asked == "origin_of":
        origin = origin_of(tmp_path, files_of(tmp_path, *names))
        assert origin is not None and origin.changed == ("c.py",)
    else:
        said = checkout_of(tmp_path, names)
        assert said is not None and said.origin.changed == ("c.py",)
    assert (tmp_path / ".git" / "index").read_bytes() == index


@requires_git
def test_an_edit_as_late_as_the_index_is_seen(tmp_path: Path) -> None:
    # of the same size and time: git reads such a file again, by the time of its index
    write_tree(tmp_path, {"a.yaml": "x: 1\n"})
    os.utime(tmp_path / "a.yaml", (10**9, 10**9))
    git(tmp_path, "init", "--quiet")
    git(tmp_path, "config", "core.trustctime", "false")
    git(tmp_path, "add", "a.yaml")
    git(tmp_path, "commit", "--quiet", "--message", "a")
    (tmp_path / "a.yaml").write_text("x: 2\n")
    for each in ("a.yaml", ".git/index"):
        os.utime(tmp_path / each, (10**9, 10**9))
    origin = origin_of(tmp_path, files_of(tmp_path, "a.yaml"))
    assert origin is not None and origin.changed == ("a.yaml",)


@requires_git
def test_a_file_no_checkout_tracks_has_no_revision(tmp_path: Path) -> None:
    git_checkout(tmp_path / "repo", {"tracked.py": ""})
    (tmp_path / "repo" / "new.py").write_text("")  # not in any commit of that checkout
    assert tracked_revision(tmp_path / "repo" / "new.py") is None
    git(tmp_path / "repo", "add", "new.py")  # staged: the checkout tracks it, but has changes
    staged = tracked_revision(tmp_path / "repo" / "new.py")
    assert staged is not None and staged.dirty
    outside = tmp_path / "outside"
    outside.mkdir()
    shutil.copy(tmp_path / "repo" / "tracked.py", outside)
    assert tracked_revision(outside / "tracked.py") is None


@pytest.mark.parametrize(
    ("remote", "address"),
    [
        ("git@github.com:key4hep/k4OptHub.git", "https://github.com/key4hep/k4OptHub"),
        ("https://github.com/key4hep/k4OptHub", "https://github.com/key4hep/k4OptHub"),
        ("https://ada:s3cret@github.com/key4hep/a.git", "https://github.com/key4hep/a"),
        ("https://github.com/key4hep/a?token=x#y", "https://github.com/key4hep/a"),
        ("ssh://git@gitlab.cern.ch:7999/fcc/det/a.git", "https://gitlab.cern.ch/fcc/det/a"),
        ("/afs/cern.ch/user/a/ada/study.git", None),
        ("../study.git", None),
        ("file:///home/ada/study.git", None),
        ("ada@pc42:study.git", None),
        ("https://localhost/study", None),
        ("https://[broken/study", None),
        ("https://github.com/", None),
        ("javascript:alert(1)", None),
        ("ada@lxplus.cern.ch:~ada/study.git", None),
        ("ada@lxplus.cern.ch:/afs/cern.ch/user/a/ada/study.git", None),
        ("ssh://ada@lxplus.cern.ch/~ada/study.git", None),
        ("ssh://ada@lxplus.cern.ch/afs/cern.ch/user/a/ada/study.git", None),
        ("ssh://ada@example.org/home/ada/study.git", None),
        ("ssh://lxplus.cern.ch/afs/cern.ch/user/a/ada/study.git", None),
        ("ada@lxplus.cern.ch:study.git", None),
        ("ssh://git@github.com/key4hep/a.git", "https://github.com/key4hep/a"),
        ("http://127.0.0.1/study", None),
        ("https://github.com/org/../study", None),
    ],
)
def test_a_remote_becomes_a_web_address_of_host_and_path_alone(
    remote: str, address: str | None
) -> None:
    assert web_address(remote) == address


def files_of(folder: Path, *names: str) -> dict[str, str]:
    return {name: str(folder / name) for name in names}


@requires_git
def test_files_come_from_the_commit_and_the_folder_they_are_in(tmp_path: Path) -> None:
    files = {"work/studies/a.yaml": "a: 1\n", "work/problems/a.yaml": "", "README": ""}
    commit = git_checkout(tmp_path, files)
    git(tmp_path, "remote", "add", "upstream", "git@github.com:key4hep/k4OptHub.git")
    work, names = tmp_path / "work", ("studies/a.yaml", "problems/a.yaml")
    origin = origin_of(work, files_of(work, *names))
    assert origin == Origin("https://github.com/key4hep/k4OptHub", commit, "work", ())
    assert Origin.from_dict(origin.to_dict()) == origin
    (tmp_path / "README").write_text("edited\n")  # none of the files asked for
    assert origin_of(work, files_of(work, *names)) == origin
    (work / "studies" / "a.yaml").write_text("a: 2\n")
    git(tmp_path, "add", "work/studies/a.yaml")  # staged is not committed
    (work / "new.yaml").write_text("")
    edited = origin_of(work, files_of(work, *names, "new.yaml"))
    assert edited is not None and edited.changed == ("studies/a.yaml", "new.yaml")


@requires_git
def test_a_name_git_takes_for_a_pattern_is_a_name(tmp_path: Path) -> None:
    names = ("ecal[5mm].yaml", ":top.yaml", "a*b.yaml")
    git_checkout(tmp_path, dict.fromkeys(names, ""))
    for name in names:
        (tmp_path / name).write_text("edited\n")
    origin = origin_of(tmp_path, files_of(tmp_path, *names))
    assert origin is not None and origin.changed == names


@requires_git
def test_a_commit_made_meanwhile_is_not_taken_for_the_one_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commit = git_checkout(tmp_path, {"a.yaml": "old\n"})
    real = revision._git

    def then_commit(args: list[str], cwd: Path, **options: Any) -> str | None:
        said = real(args, cwd, **options)
        if args[0] == "rev-parse" and "HEAD" in args:
            (tmp_path / "a.yaml").write_text("new\n")
            git(tmp_path, "commit", "--quiet", "--all", "--message", "meanwhile")
        return said

    monkeypatch.setattr(revision, "_git", then_commit)
    origin = origin_of(tmp_path, files_of(tmp_path, "a.yaml"))
    assert origin is not None and (origin.commit, origin.changed) == (commit, ("a.yaml",))


@requires_git
def test_a_link_is_as_the_commit_has_it_only_if_it_leads_where_it_did(tmp_path: Path) -> None:
    repo, elsewhere = tmp_path / "repo", tmp_path / "elsewhere"
    files = ("study.yaml", "a.yaml", "b.yaml", "one/c.yaml", "two/c.yaml")
    git_checkout(repo, {name: name for name in files})
    write_tree(elsewhere, {"d.yaml": ""})
    (repo / "events.yaml").symlink_to("a.yaml")
    (repo / "samples").symlink_to("one")
    git(repo, "add", "--all")
    git(repo, "commit", "--quiet", "--message", "links")
    commit = git(repo, "rev-parse", "HEAD").strip()
    (tmp_path / "work").symlink_to(repo)  # not of the repository: it says nothing of the files
    names = ("study.yaml", "events.yaml", "samples/c.yaml", "a.yaml")

    def changed(*asked: str) -> tuple[str, ...]:
        origin = origin_of(tmp_path / "work", files_of(tmp_path / "work", *asked))
        assert origin is not None and (origin.commit, origin.folder) == (commit, ".")
        return origin.changed

    assert changed(*names) == ()
    (repo / "a.yaml").write_text("edited")  # both names lead to it
    assert changed(*names) == ("events.yaml", "a.yaml")
    git(repo, "checkout", "--quiet", "a.yaml")
    (repo / "events.yaml").unlink()
    (repo / "events.yaml").symlink_to("b.yaml")
    (repo / "samples").unlink()
    (repo / "samples").symlink_to("two")
    assert changed(*names) == ("events.yaml", "samples/c.yaml")
    (repo / "events.yaml").unlink()
    (repo / "events.yaml").symlink_to(elsewhere / "d.yaml")
    assert changed("study.yaml", "events.yaml") == ("events.yaml",)
    assert origin_of(repo, files_of(repo, "events.yaml", "study.yaml")) is None
    # a link that leads up to the root of the file system and down again
    (repo / "events.yaml").unlink()
    up = "/".join([".."] * (len(repo.resolve().parts) - 1))
    (repo / "events.yaml").symlink_to(f"{up}{repo.resolve()}/a.yaml")
    git(repo, "add", "events.yaml")
    git(repo, "commit", "--quiet", "--message", "up and down")
    origin = origin_of(repo, files_of(repo, "events.yaml"))
    assert origin is not None and origin.changed == ()


def test_a_repository_called_after_git_is_read_back() -> None:
    address = web_address("https://github.com/team/project.git.git")
    assert address == "https://github.com/team/project.git"
    origin = Origin(address, "a" * 40, ".")
    assert Origin.from_dict(origin.to_dict()) == origin


@requires_git
def test_the_remote_called_origin_is_the_one_of_several(tmp_path: Path) -> None:
    git_checkout(tmp_path, {"a.yaml": ""})
    git(tmp_path, "remote", "add", "fork", "https://github.com/ada/a")
    git(tmp_path, "remote", "add", "other", "https://github.com/ben/a")
    origin = origin_of(tmp_path, files_of(tmp_path, "a.yaml"))
    assert origin is not None and (origin.repository, origin.folder) == (None, ".")
    git(tmp_path, "remote", "add", "origin", "https://github.com/key4hep/a")
    origin = origin_of(tmp_path, files_of(tmp_path, "a.yaml"))
    assert origin is not None and origin.repository == "https://github.com/key4hep/a"


@requires_git
def test_a_file_its_checkout_does_not_have_comes_from_no_commit(tmp_path: Path) -> None:
    git_checkout(tmp_path / "repo", {"a.yaml": "", ".gitignore": "runs\n"})
    write_tree(tmp_path / "repo", {"new.yaml": "", "runs/b.yaml": ""})
    for name in ("new.yaml", "runs/b.yaml"):
        assert origin_of(tmp_path / "repo", files_of(tmp_path / "repo", name)) is None
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "a.yaml").write_text("")
    assert origin_of(tmp_path / "outside", files_of(tmp_path / "outside", "a.yaml")) is None
    git(tmp_path, "init", "--quiet", "empty")  # a repository without a commit
    (tmp_path / "empty" / "a.yaml").write_text("")
    assert origin_of(tmp_path / "empty", files_of(tmp_path / "empty", "a.yaml")) is None


@pytest.mark.parametrize(
    "change",
    [
        {"repository": "javascript:alert(1)"},
        {"repository": "https://ada:s3cret@github.com/a/b"},
        {"repository": "https://github.com/a/b?token=x"},
        {"repository": "https://github.com/a/b/"},
        {"repository": "https://[broken/a"},
        {"commit": "main"},
        {"folder": None},
        {"changed": "a.yaml"},
        {"changed": [1]},
        {"path": "/home/ada"},
    ],
)
def test_an_origin_that_is_none_is_refused(change: dict[str, object]) -> None:
    whole = Origin("https://github.com/a/b", "a" * 40, ".").to_dict()
    with pytest.raises(ValueError, match="an origin"):
        Origin.from_dict(whole | change)
