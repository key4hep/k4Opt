"""``k4opt init``: the workspace it makes, what it refuses to touch, and that its study works, also
with each change its files suggest. Needs no Key4hep stack."""

from __future__ import annotations

import io
import math
import os
import re
import shlex
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import k4opt.init
from k4opt import Sample
from k4opt.cli import main
from k4opt.init import FILES, GITIGNORE, InitError, create_workspace
from k4opt.jsonio import publish
from k4opt.measurement import InconclusiveError
from k4opt.usercode import load_class
from k4opt.workspace import ROOT_MARKER, find_root
from tests.support.workspaces import replace

MADE = {*FILES, ".gitignore", ROOT_MARKER}


@pytest.fixture(autouse=True)
def _without_key4hep(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("K4GEO", raising=False)
    monkeypatch.chdir(tmp_path)


def run(*arguments: str | Path) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    status = main([str(a) for a in arguments], stdout=out, stderr=err)
    return status, out.getvalue(), err.getvalue()


def tree(directory: Path) -> dict[str, bytes | str | None]:
    """Everything below ``directory``: a file's content, where a link leads, None for a
    directory."""
    found: dict[str, bytes | str | None] = {}
    for path in directory.rglob("*"):
        name = path.relative_to(directory).as_posix()
        if path.is_symlink():
            found[name] = os.readlink(path)
        else:
            found[name] = path.read_bytes() if path.is_file() else None
    return found


def files(directory: Path) -> set[str]:
    return {name for name, content in tree(directory).items() if content is not None}


def check_usable(root: Path, said: str = "scan of 2 candidates") -> None:
    """The study of the workspace ``root`` is explained, and what is ``said`` of it."""
    path = root / "studies" / "example.yaml"
    assert find_root(path) == root.resolve()
    status, out, err = run("explain", path)
    assert status == 0, err
    assert said in out


# --- what it makes -------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["my-study", "a/b/my-study", "my study's", "./x"])
@pytest.mark.parametrize("absolute", [False, True])
def test_a_new_workspace_is_complete_and_the_printed_cd_leads_to_it(
    tmp_path: Path, name: str, absolute: bool
) -> None:
    given = tmp_path / name if absolute else Path(name)
    status, out, err = run("init", given)
    assert (status, err) == (0, "")
    assert files(tmp_path / name) == MADE
    (cd,) = [line.strip() for line in out.splitlines() if line.strip().startswith("cd ")]
    command, target = shlex.split(cd)
    assert command == "cd" and (tmp_path / target).samefile(tmp_path / name)
    check_usable(tmp_path / name)


def test_a_name_that_looks_like_an_option_is_none_of_cd(tmp_path: Path) -> None:
    status, out, _ = run("init", "./-test")
    assert status == 0 and files(tmp_path / "-test") == MADE
    assert "    cd ./-test\n" in out


def test_the_current_directory_becomes_a_workspace_without_a_cd(tmp_path: Path) -> None:
    status, out, _ = run("init", ".")
    assert status == 0
    assert files(tmp_path) == MADE
    assert "Created workspace in this directory" in out
    assert "cd " not in out


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.mark.parametrize(
    ("typed", "made"),
    [("ecal study\n", "ecal study"), ("  b \n", "b"), ("\n", "my-study"), (".\n", ".")],
)
def test_a_name_left_out_is_asked_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, typed: str, made: str
) -> None:
    monkeypatch.setattr(sys, "stdin", Terminal(typed))
    monkeypatch.setenv("NO_COLOR", "1")
    out = Terminal()
    assert main(["init"], stdout=out, stderr=io.StringIO()) == 0
    assert "Name your workspace" in out.getvalue() and "Name [my-study] " in out.getvalue()
    assert files(tmp_path / made) == MADE


def test_leaving_the_question_creates_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Interrupted(Terminal):
        def readline(self, *_: object) -> str:
            raise KeyboardInterrupt

    for stream in (Terminal(""), Interrupted()):  # Ctrl-D, Ctrl-C
        monkeypatch.setattr(sys, "stdin", stream)
        err = io.StringIO()
        assert main(["init"], stdout=Terminal(), stderr=err) == 1
        assert "cancelled; nothing was created" in err.getvalue()
    assert tree(tmp_path) == {}


@pytest.mark.parametrize(
    ("stdin", "stdout"), [(io.StringIO, Terminal), (Terminal, io.StringIO)], ids=["in", "out"]
)
def test_without_a_terminal_to_ask_on_a_name_must_be_given(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stdin: type[io.StringIO],
    stdout: type[io.StringIO],
) -> None:
    # k4opt init > log: the question would go to the file, and the command wait for its answer
    monkeypatch.setattr(sys, "stdin", stdin("ignored\n"))
    out, err = stdout(), io.StringIO()
    assert main(["init"], stdout=out, stderr=err) == 1
    assert out.getvalue() == ""
    assert "the workspace needs a name:\nk4opt init my-study" in err.getvalue()
    assert tree(tmp_path) == {}


def test_the_output_names_every_file_and_the_whole_first_workflow() -> None:
    _, out, _ = run("init", "my-study")
    assert [name for name in FILES if name not in out] == []
    commands = [line.strip() for line in out.splitlines() if line.startswith("    k4opt ")]
    assert commands == [
        "k4opt explain studies/example.yaml",
        "k4opt run studies/example.yaml --workers 2",
        "k4opt show runs/example",
    ]
    assert "\x1b" not in out  # no colors outside a terminal


def test_a_terminal_gets_colors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.delenv("NO_COLOR", raising=False)
    out = Terminal()
    assert main(["init", "my-study"], stdout=out, stderr=io.StringIO()) == 0
    assert "\x1b[32m✔\x1b[0m \x1b[1mCreated workspace my-study\x1b[0m" in out.getvalue()
    assert "\x1b[36mk4opt explain studies/example.yaml\x1b[0m" in out.getvalue()


def test_other_files_and_a_gitignore_are_kept(tmp_path: Path) -> None:
    (tmp_path / ".gitignore").write_text("mine\n")
    (tmp_path / "notes.md").write_text("mine too\n")
    (tmp_path / "measurements").mkdir()
    (tmp_path / "measurements" / "other.yaml").write_text("x: 1\n")
    before = tree(tmp_path)
    assert run("init", ".")[0] == 0
    after = tree(tmp_path)
    assert {name: after[name] for name in before} == before
    assert files(tmp_path) == MADE | {"notes.md", "measurements/other.yaml"}


def test_the_gitignore_hides_runs_and_caches_only() -> None:
    lines = [x for x in GITIGNORE.splitlines() if x and not x.startswith("#")]
    assert lines == ["/runs/", "__pycache__/", "*.py[cod]"]


def test_a_link_to_a_directory_and_a_place_in_another_workspace_are_fine(tmp_path: Path) -> None:
    (tmp_path / ROOT_MARKER).touch()
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to("real")
    assert run("init", "link")[0] == 0
    check_usable(tmp_path / "real")


def test_a_workspace_can_be_moved(tmp_path: Path) -> None:
    create_workspace(tmp_path / "here")
    (tmp_path / "elsewhere").mkdir()
    check_usable((tmp_path / "here").rename(tmp_path / "elsewhere" / "there"))


# --- what is in the way --------------------------------------------------------------------------


def test_a_second_init_is_refused(tmp_path: Path) -> None:
    run("init", "my-study")
    before = tree(tmp_path)
    status, out, err = run("init", "my-study")
    assert (status, out) == (1, "")
    assert "my-study is already a k4opt workspace" in err
    assert tree(tmp_path) == before


@pytest.mark.parametrize(
    ("path", "kind", "said"),
    [
        ("w", "file", "w is not a directory"),
        ("w", "dangling", "w is not a directory"),
        ("w/measurements", "file", "w/measurements is a file"),
        ("w/studies", "link", "w/studies is a link"),
        ("w/measurements", "dangling", "w/measurements is a link"),
        ("w/studies/example.yaml", "file", "w already has studies/example.yaml"),
        ("w/measurements/example.py", "dangling", "w already has measurements/example.py"),
        (f"w/{ROOT_MARKER}", "dangling", "already a k4opt workspace"),
    ],
)
def test_what_is_in_the_way_is_named_and_nothing_is_written(
    tmp_path: Path, path: str, kind: str, said: str
) -> None:
    (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
    if kind == "file":
        (tmp_path / path).write_text("mine")
    else:
        (tmp_path / "target").mkdir()
        (tmp_path / path).symlink_to(tmp_path / ("target" if kind == "link" else "nowhere"))
    before = tree(tmp_path)
    status, out, err = run("init", "w")
    assert (status, out) == (1, "")
    assert err.startswith("k4opt: error: ") and said in err
    assert tree(tmp_path) == before


def test_a_path_through_a_directory_that_is_not_there_is_the_one_checked(tmp_path: Path) -> None:
    # once new is made, new/../w is w: what is in w is seen before anything is written
    (tmp_path / "w").mkdir()
    (tmp_path / "outside").mkdir()
    (tmp_path / "w" / "measurements").symlink_to("../outside")
    before = tree(tmp_path)
    status, _, err = run("init", "new/../w")
    assert status == 1 and "w/measurements is a link" in err
    assert tree(tmp_path) == before

    status, out, _ = run("init", "new/../v")
    assert status == 0 and files(tmp_path / "v") == MADE
    assert not (tmp_path / "new").exists()
    assert f"cd {shlex.quote(str((tmp_path / 'v').resolve()))}\n" in out


def test_the_printed_cd_leads_through_a_link_to_the_workspace(tmp_path: Path) -> None:
    (tmp_path / "actual" / "child").mkdir(parents=True)
    (tmp_path / "study").mkdir()  # where a shell's cd link/../study goes
    (tmp_path / "link").symlink_to("actual/child")
    status, out, _ = run("init", "link/../study")
    made = tmp_path / "actual" / "study"
    assert status == 0 and files(made) == MADE and files(tmp_path / "study") == set()
    assert f"cd {shlex.quote(str(made.resolve()))}\n" in out


@pytest.mark.parametrize("name", ["", "  "])
def test_an_empty_name_is_not_the_current_directory(tmp_path: Path, name: str) -> None:
    status, _, err = run("init", name)
    assert status == 1 and "the workspace needs a name" in err
    assert tree(tmp_path) == {}


@pytest.mark.parametrize("name", ["measurements", "studies"])
def test_a_directory_that_is_a_workspace_of_its_own_is_refused(tmp_path: Path, name: str) -> None:
    (tmp_path / "w" / name).mkdir(parents=True)
    (tmp_path / "w" / name / ROOT_MARKER).touch()
    before = tree(tmp_path)
    status, _, err = run("init", "w")
    assert status == 1 and f"w/{name} is a workspace of its own" in err
    assert tree(tmp_path) == before


@pytest.mark.parametrize("name", ["~", "~no-such-user-here"])
def test_a_tilde_below_this_directory_is_no_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    status, out, _ = run("init", f"./{name}")
    assert status == 0 and files(tmp_path) == {f"{name}/{made}" for made in MADE}
    assert f"cd '{name}'" in out  # quoted: the shell takes it for no home either


def test_a_home_is_followed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert run("init", "~/study")[0] == 0
    assert files(tmp_path / "home" / "study") == MADE


def test_a_failure_here_names_this_directory(monkeypatch: pytest.MonkeyPatch) -> None:
    failing(monkeypatch, 1, OSError(28, "No space left on device"))
    assert "this directory: the workspace cannot be created" in run("init", ".")[2]


def test_an_unknown_home_is_an_error(tmp_path: Path) -> None:
    status, _, err = run("init", "~no-such-user-here")
    assert status == 1 and "~no-such-user-here: there is no such home directory" in err
    assert tree(tmp_path) == {}


def test_a_file_above_the_directory_is_named(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("mine")
    status, _, err = run("init", "file/a/b")
    assert status == 1 and "file is not a directory" in err


# --- a write that fails --------------------------------------------------------------------------


def failing(monkeypatch: pytest.MonkeyPatch, call: int, error: BaseException) -> None:
    """Have the ``call``-th file that is written fail with ``error``."""
    calls = iter(range(1, 100))

    def write(path: Path, content: bytes) -> None:
        if next(calls) == call:
            raise error
        publish(path, content)

    monkeypatch.setattr(k4opt.init, "publish", write)


@pytest.mark.parametrize("given", ["w", "new/../w"])
@pytest.mark.parametrize("call", range(1, len(MADE) + 1))
def test_a_failed_write_leaves_the_directory_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, call: int, given: str
) -> None:
    (tmp_path / "w" / "studies").mkdir(parents=True)
    (tmp_path / "w" / "notes.md").write_text("mine")
    before = tree(tmp_path)
    failing(monkeypatch, call, OSError(28, "No space left on device"))
    status, _, err = run("init", given)
    assert status == 1 and "w: the workspace cannot be created: No space left on device" in err
    assert tree(tmp_path) == before


def test_new_parents_go_too_and_an_interrupt_stays_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    failing(monkeypatch, 3, KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        create_workspace(tmp_path / "a" / "b")
    assert tree(tmp_path) == {}


def test_a_file_of_another_in_a_new_directory_survives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def write(path: Path, content: bytes) -> None:
        if path.name == ROOT_MARKER:
            (tmp_path / "w" / "measurements" / "theirs.yaml").write_text("theirs")
            raise OSError(5, "Input/output error")
        publish(path, content)

    monkeypatch.setattr(k4opt.init, "publish", write)
    with pytest.raises(InitError, match="Input/output error"):
        create_workspace(tmp_path / "w")
    assert files(tmp_path) == {"w/measurements/theirs.yaml"}


def test_a_failed_cleanup_does_not_hide_why(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(path: Path, *_: object, **__: object) -> None:
        raise PermissionError(13, "Permission denied")

    failing(monkeypatch, 4, OSError(28, "No space left on device"))
    monkeypatch.setattr(Path, "rmdir", refuse)
    with pytest.raises(InitError, match="No space left on device"):
        create_workspace(tmp_path / "w")


# --- the study, and the ideas for changing it ----------------------------------------------------

STUDY, MEASUREMENT = Path("studies") / "example.yaml", Path("measurements") / "example.py"


def uncomment(path: Path, first: str) -> None:
    """Remove the ``# `` of the line of ``path`` that says ``first``, as a reader would."""
    text = path.read_text(encoding="utf-8").splitlines()
    (at,) = [n for n, line in enumerate(text) if line.strip().startswith(f"# {first}")]
    text[at] = text[at].replace("# ", "", 1)
    path.write_text("\n".join(text) + "\n", encoding="utf-8")


def suggested(path: Path, idea: int) -> str:
    """What an idea beside a value says to write in its place."""
    (found,) = re.findall(rf"Idea {idea}: [^,]*, ([\[{{].*[\]}}])$", path.read_text(), re.MULTILINE)
    assert isinstance(found, str)
    return found


@pytest.fixture
def root(tmp_path: Path) -> Path:
    create_workspace(tmp_path)
    return tmp_path


def test_every_idea_is_one_tested_here(root: Path) -> None:
    text = "".join((root / name).read_text(encoding="utf-8") for name in FILES)
    assert sorted(re.findall(r"Idea (\d)", text)) == ["1", "2", "3", "4", "5"]


def test_idea_1_several_energies(root: Path) -> None:
    replace(root / STUDY, "energy: 10 GeV", f"energy: {suggested(root / STUDY, 1)}")
    check_usable(root, "3 points, 50 events each")


def test_idea_2_a_setting_of_the_measurement(root: Path) -> None:
    uncomment(root / STUDY, "core: {sets:")
    uncomment(root / STUDY, "core: [5 mrad")
    check_usable(root, "scan of 6 candidates")
    assert "2 simulations (100 events)" in run("explain", root / STUDY)[1]


def test_idea_3_a_trend(root: Path) -> None:
    replace(root / STUDY, "cell_size: [5.1 mm, 20 mm]", f"cell_size: {suggested(root / STUDY, 3)}")
    check_usable(root, "scan of 4 candidates")


def test_idea_5_a_search(root: Path) -> None:
    path = root / STUDY
    text = path.read_text(encoding="utf-8")
    scan, search = text.index("scan:\n"), text.index("# optimize:")
    lines = [line.removeprefix("# ") for line in text[search:].splitlines()]
    path.write_text("\n".join([text[:scan], *lines, ""]), encoding="utf-8")
    check_usable(root, "search, at most 15 candidates")


def photon_shower(root: Path) -> Any:
    return load_class(f"{root / MEASUREMENT}:PhotonShower", "measurement")


def measure(root: Path, *photons: SimpleNamespace) -> dict[str, Any]:
    """What the workspace's class makes of ``photons``."""
    found = photon_shower(root)(photons=Sample(photons), hits="ECal")()
    return {name: value.value for name, value in vars(found).items()}


def xyz(x: float, y: float, z: float) -> SimpleNamespace:
    return SimpleNamespace(x=x, y=y, z=z)


def event(*hits: tuple[float, float], converted: bool = False) -> SimpleNamespace:
    """A photon along x, and a hit of an energy at 2 m, ``y`` mm beside its line, for each of
    ``hits`` (``y``, energy)."""
    photon = SimpleNamespace(
        getGeneratorStatus=lambda: 1,
        isDecayedInTracker=lambda: converted,
        getMomentum=lambda: xyz(10, 0, 0),
    )
    cells = [
        SimpleNamespace(
            getEnergy=lambda energy=energy: energy, getPosition=lambda y=y: xyz(2000, y, 0)
        )
        for y, energy in hits
    ]
    return SimpleNamespace(hits=cells, particles=[photon])


def test_idea_4_a_metric_and_what_is_measured(root: Path) -> None:
    for line in ("energy_in_cells = ", "energy.append(", '"energy_in_cells": '):
        uncomment(root / MEASUREMENT, line)
    check_usable(root)
    assert measure(
        root,
        event((0, 0.3), (4, 0.1)),  # its center 1 mm off the line
        event((0, 0.2)),
        event((500, 9.0), converted=True),  # left out, as is one that missed
        event(),
        event((500, 0.0)),  # or whose hits hold no energy
    ) == {
        "direction_error": pytest.approx(1000 * math.atan(1 / 2000) / 2),
        "cells_hit": pytest.approx(1.5),
        "energy_in_cells": pytest.approx(0.3),
    }


def test_a_cell_far_from_the_shower_is_hit_but_does_not_move_its_center(root: Path) -> None:
    measured = measure(root, event((0, 0.3), (4, 0.1), (30, 0.35)))
    assert measured["direction_error"] == pytest.approx(1000 * math.atan(1 / 2000))
    assert measured["cells_hit"] == 3


def test_no_photon_in_the_calorimeter_says_nothing(root: Path) -> None:
    with pytest.raises(InconclusiveError, match="no photon reached the calorimeter"):
        measure(root, event(), event((0, 1.0), converted=True))
