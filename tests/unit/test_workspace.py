"""``k4opt.workspace``: the root a configuration file's local references are relative to, the
references a place may hold, and the files that belong to a workspace."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import k4opt.workspace
from k4opt.errors import ConfigError
from k4opt.workspace import (
    ROOT_MARKER,
    WorkspaceError,
    as_given,
    check_belongs,
    check_reference,
    find_root,
    same_root,
)


def workspace(path: Path) -> Path:
    """``path``, made a workspace root by its marker."""
    path.mkdir(parents=True, exist_ok=True)
    (path / ROOT_MARKER).touch()
    return path


def file(path: Path, text: str = "x: 1\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# --- find_root -----------------------------------------------------------------------------------


def test_the_root_is_the_nearest_marked_directory_above_the_entry(tmp_path: Path) -> None:
    outer = workspace(tmp_path / "outer")
    inner = workspace(outer / "inner")
    assert find_root(file(inner / "studies" / "a.yaml")) == inner  # the nearest, not the outer
    assert find_root(file(outer / "problems" / "b.yaml")) == outer
    assert find_root(file(outer / "c.yaml")) == outer  # beside the marker


def test_an_entry_without_a_marker_above_it_is_a_workspace_of_its_own_directory(
    tmp_path: Path,
) -> None:
    entry = file(tmp_path / "standalone" / "problem.yaml")
    assert find_root(entry) == entry.parent


def test_the_marker_of_a_directory_below_the_entry_plays_no_part(tmp_path: Path) -> None:
    entry = file(tmp_path / "here" / "study.yaml")
    workspace(tmp_path / "here" / "below")
    assert find_root(entry) == entry.parent


def test_the_root_is_found_from_where_the_entry_really_is_not_from_a_link_to_it(
    tmp_path: Path,
) -> None:
    root = workspace(tmp_path / "real")
    entry = file(root / "studies" / "s.yaml")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "s.yaml").symlink_to(entry)
    assert find_root(elsewhere / "s.yaml") == root


def test_the_working_directory_does_not_change_the_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = workspace(tmp_path / "space")
    entry = file(root / "problems" / "p.yaml")
    other = workspace(tmp_path / "other")
    monkeypatch.chdir(other)
    assert find_root(entry) == root
    monkeypatch.chdir(root / "problems")
    assert find_root(Path("p.yaml")) == root  # a relative entry, read from where it is


# --- check_reference -----------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["evaluators/pfo_pi0.py", "a.yaml", "./a.yaml", "x/y/z.yaml"])
def test_a_relative_reference_below_the_root_is_one_anywhere(value: str) -> None:
    assert check_reference(value, external=False) is None
    assert check_reference(value, external=True) is None


@pytest.mark.parametrize(
    "value", ["../a.yaml", "a/../b.yaml", "parameters/..", "a\\..\\b.yaml", ".."]
)
def test_a_reference_that_goes_up_is_refused_even_for_data(value: str) -> None:
    for external in (False, True):
        reason = check_reference(value, external=external)
        assert reason is not None and "'..'" in reason and ROOT_MARKER in reason


def test_a_name_that_only_holds_two_dots_is_no_way_up() -> None:
    assert check_reference("a..b/c...yaml", external=False) is None


@pytest.mark.parametrize("value", ["/abs/data.root", "~/data.root", "$DATA/sample.root"])
def test_data_may_lie_elsewhere_but_configuration_is_of_the_workspace(value: str) -> None:
    assert check_reference(value, external=True) is None  # an external reference: data
    reason = check_reference(value, external=False)
    assert reason is not None and "relative to the workspace root" in reason


def test_an_empty_reference_is_none() -> None:
    assert check_reference("", external=True) == "is empty"


# --- check_belongs -------------------------------------------------------------------------------


def test_a_file_below_the_root_belongs_to_it(tmp_path: Path) -> None:
    root = workspace(tmp_path / "space")
    check_belongs(root, file(root / "parameters" / "cld" / "geometry.yaml"), "include")
    check_belongs(root, file(root / "top.yaml"), "include")


def test_a_link_within_the_workspace_belongs_to_it(tmp_path: Path) -> None:
    root = workspace(tmp_path / "space")
    target = file(root / "shared" / "pi0.yaml")
    (root / "samples").mkdir()
    (root / "samples" / "pi0.yaml").symlink_to(target)
    check_belongs(root, root / "samples" / "pi0.yaml", "include")


def test_a_link_to_a_file_outside_the_workspace_is_refused(tmp_path: Path) -> None:
    root = workspace(tmp_path / "space")
    outside = file(tmp_path / "outside" / "fragment.yaml")
    (root / "fragment.yaml").symlink_to(outside)
    with pytest.raises(WorkspaceError, match="outside the workspace") as caught:
        check_belongs(root, root / "fragment.yaml", "!include fragment.yaml")
    message = str(caught.value)
    assert message.startswith("!include fragment.yaml: ")
    assert str(outside) in message and "absolute path" in message
    assert isinstance(caught.value, ConfigError)


def test_a_linked_directory_leading_outside_the_workspace_is_refused(tmp_path: Path) -> None:
    root = workspace(tmp_path / "space")
    file(tmp_path / "outside" / "evaluators" / "mine.py", "class Mine: ...\n")
    (root / "evaluators").symlink_to(tmp_path / "outside" / "evaluators")
    with pytest.raises(WorkspaceError, match="outside the workspace"):
        check_belongs(root, root / "evaluators" / "mine.py", "evaluator 'mine'")


def test_a_file_of_a_workspace_nested_in_the_root_belongs_to_that_one(tmp_path: Path) -> None:
    root = workspace(tmp_path / "space")
    nested = workspace(root / "community" / "cld")
    fragment = file(nested / "samples" / "pi0.yaml")
    with pytest.raises(WorkspaceError, match="belongs to the workspace") as caught:
        check_belongs(root, fragment, "include")
    assert str(nested) in str(caught.value)
    check_belongs(nested, fragment, "include")  # read in its own, it is one of its files


def test_a_link_into_another_workspace_is_refused_for_it(tmp_path: Path) -> None:
    root = workspace(tmp_path / "space")
    other = workspace(root / "vendor")
    file(other / "parameters.yaml")
    (root / "parameters.yaml").symlink_to(other / "parameters.yaml")
    with pytest.raises(WorkspaceError, match="belongs to the workspace"):
        check_belongs(root, root / "parameters.yaml", "include")


def test_a_root_reached_through_a_link_holds_the_files_below_where_it_really_is(
    tmp_path: Path,
) -> None:
    root = workspace(tmp_path / "real")
    fragment = file(root / "a.yaml")
    link = tmp_path / "link"
    link.symlink_to(root)
    check_belongs(link, link / "a.yaml", "include")
    check_belongs(link, fragment, "include")


# --- a problem of another workspace ---------------------------------------------------------------


def test_a_problem_a_study_names_relatively_must_share_its_root(tmp_path: Path) -> None:
    root = workspace(tmp_path / "space")
    problem = file(root / "problems" / "p.yaml")
    assert same_root(root, problem, "problems/p.yaml") == root


def test_a_problem_of_a_nested_workspace_named_relatively_is_refused_with_what_to_do(
    tmp_path: Path,
) -> None:
    root = workspace(tmp_path / "space")
    nested = workspace(root / "imported")
    problem = file(nested / "p.yaml")
    with pytest.raises(WorkspaceError) as caught:
        same_root(root, problem, "imported/p.yaml")
    message = str(caught.value)
    assert message.startswith("problem: imported/p.yaml: ")
    assert str(nested) in message and "absolute path" in message and ROOT_MARKER in message


def test_an_external_problem_named_absolutely_keeps_the_root_of_its_own_workspace(
    tmp_path: Path,
) -> None:
    study_root = workspace(tmp_path / "mine")
    other = workspace(tmp_path / "theirs")
    problem = file(other / "problems" / "p.yaml")
    reference = str(problem)
    assert os.path.isabs(reference)
    assert check_reference(reference, external=True) is None  # a place for data or a problem
    assert find_root(problem) == other != study_root  # its references read against its own root
    with pytest.raises(WorkspaceError):
        check_belongs(study_root, problem, "problem")  # it is no file of the study's workspace


# --- a workspace read from its copy ---------------------------------------------------------------


def test_a_message_names_the_person_s_file_and_says_what_the_copy_lacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(k4opt.workspace, "_COPIES", {})
    origin, copy = tmp_path / "hub", tmp_path / "disk" / "copy"
    file(origin / "data" / "my geometry" / "a.xml")
    file(origin / "p.yaml")
    file(copy / "p.yaml")
    (tmp_path / "link").symlink_to(tmp_path / "disk")
    k4opt.workspace.copied(tmp_path / "link" / "copy", origin)
    for at in (copy, tmp_path / "link" / "copy"):  # as it is written, and where it leads
        assert as_given(f"{at}/p.yaml: no name") == f"{origin}/p.yaml: no name"
        assert as_given(f"no {at}/other.") == f"no {origin}/other."
        for lacking in ("data/my geometry/a.xml", "data/my geometry"):
            said = as_given(f"no such file: {at}/{lacking}.").split("\n")
            assert said[0] == f"no such file: {origin}/{lacking}."
            assert said[1].startswith(f"{lacking} is left out of the study's copy")


def test_a_copy_whose_path_ends_with_another_s_is_named_whole(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for copies in (["/tmp/x", "/private/tmp/x"], ["/private/tmp/x", "/tmp/x"]):
        monkeypatch.setattr(k4opt.workspace, "_COPIES", dict.fromkeys(copies, "/hub"))
        for copy in copies:
            assert as_given(f"{copy}/p.yaml: no name") == "/hub/p.yaml: no name"
