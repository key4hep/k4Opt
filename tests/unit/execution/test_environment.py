"""The environment a study is started in, made again from copies of its code: a Python started
there imports what the shell's did, also once the originals are gone (no Key4hep)."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

import k4opt
from k4opt.execution import _environment, _snapshot
from k4opt.execution._environment import PACKAGES
from tests.support.shell import Shell, write

# what a Python finds: each name it is given, as the first line of the module says it
FIND = """
import importlib, json, sys
found = {}
for name in sys.argv[1:]:
    try:
        module = importlib.import_module(name)
        found[name] = getattr(module, "WHERE", "another")
    except ImportError:
        found[name] = None
print(json.dumps(found))
"""


@pytest.mark.parametrize("no_user_site", [False, True])
@pytest.mark.parametrize("plain", [False, True])
def test_each_module_is_the_copy_of_the_one_the_shell_imports(
    tmp_path: Path, plain: bool, no_user_site: bool
) -> None:
    """Conflicting packages at every level, in the order Python looks at them, also with a virtual
    environment that sees none of the user's packages."""
    shell = Shell(tmp_path, plain)
    helpers = tmp_path / "helpers"
    shell.path.insert(0, str(helpers))
    shell.path.append(str(tmp_path / "helpers-last"))
    if no_user_site:
        shell.variables["PYTHONNOUSERSITE"] = "1"
    names = ("a", "b", "c", "d", "e", "colorsys")  # the last is of the standard library
    levels = {
        "PYTHONPATH": (helpers, "a"),
        "venv": (shell.site, "bda"),
        "venv .pth": (tmp_path / "projects" / "one", "abcd"),
        "user": (shell.user, "abcde"),
        "PYTHONPATH's end": (tmp_path / "helpers-last", "d"),
    }
    for level, (where, given) in levels.items():
        for name in (*given, *(["colorsys"] if level == "venv" else [])):
            write(where / name / "__init__.py", f"WHERE = {level!r}\n")
    (shell.site / "one.pth").write_text(f"# a comment\n{tmp_path}/projects/one\nimport sys\n")
    before = json.loads(shell.run("python", "-P", "-c", FIND, *names))
    assert before["a"] == "PYTHONPATH" and before["d"] == "PYTHONPATH's end"
    assert before["colorsys"] == "another"
    shell.freeze()
    shell.lose_everything()
    assert json.loads(shell.frozen("python", "-P", "-c", FIND, *names)) == before


def test_k4opt_is_a_copy_apart_so_that_an_edit_to_it_copies_no_package_again(
    tmp_path: Path,
) -> None:
    shell = Shell(tmp_path)
    write(shell.site / "tool" / "__init__.py", "WHERE = 'venv'\n")
    write(shell.own / "k4opt-0.1.0.dist-info" / "METADATA", "Name: k4opt\nVersion: 0.1.0\n")
    write(shell.own / "k4opt-0.1.0.dist-info" / "RECORD", "k4opt/__init__.py,,\n_hook.py,,\n")
    write(shell.own / "_hook.py", "")
    write(shell.own / "pip" / "__init__.py", "")
    parts, _, _ = shell.freeze()
    own = [part for part in parts if part.startswith("k4opt-")]
    held = _snapshot.recorded(shell.into / own[0])
    assert f"{PACKAGES}/k4opt/__init__.py" in held
    assert f"{PACKAGES}/k4opt-0.1.0.dist-info/METADATA" in held  # its version
    packages = [
        name
        for part in parts
        if part.startswith("python-")
        for name in _snapshot.recorded(shell.into / part)
    ]
    assert f"{PACKAGES}/tool/__init__.py" in packages
    tops = {name.removeprefix(f"{PACKAGES}/").split("/")[0] for name in packages}
    assert not [top for top in tops if top.startswith("k4opt") or top in ("_hook.py", "pip")]
    first = shell.frozen("python", "-P", "-c", "import k4opt; print(k4opt.__file__)")
    assert first.strip() == str(shell.into / own[0] / PACKAGES / "k4opt" / "__init__.py")
    # another k4opt: another copy of it, and of nothing else
    (shell.own / "k4opt").unlink()
    shutil.copytree(Path(k4opt.__file__).resolve().parent, shell.own / "k4opt")
    write(shell.own / "k4opt" / "added.py", "")
    again, _, _ = shell.freeze()
    assert [part for part in again if part not in parts] == [
        part for part in again if part.startswith("k4opt-")
    ]


def test_the_copies_run_from_wherever_they_are(tmp_path: Path) -> None:
    shell = Shell(tmp_path)
    write(shell.site / "tool.py", "WHERE = 'venv'\n")
    shell.freeze()
    moved = tmp_path / "elsewhere" / "deep"
    moved.parent.mkdir()
    shutil.move(shell.into, moved)
    shell.lines = [line.replace(str(shell.into), str(moved)) for line in shell.lines]
    shell.lose_everything()
    assert json.loads(shell.frozen("python", "-P", "-c", FIND, "tool")) == {"tool": "venv"}


# --- packages installed in place

HOOK = """
import importlib.util, os, sys
MAPPING = {mapping}
NAMESPACES = {spaces}
class Finder:
    @staticmethod
    def find_spec(name, path=None, target=None):
        if name in MAPPING:
            place = MAPPING[name]
            if not os.path.isdir(place):
                return importlib.util.spec_from_file_location(name, place + ".py")
            return importlib.util.spec_from_file_location(name, place + "/__init__.py")
"""


def in_place(
    shell: Shell, name: str, code: str, spaces: dict[str, Any], first: bool, path: str = ""
) -> Path:
    """The package ``name`` installed in place, as setuptools does: by its import hook, asked
    ``first`` if so, or by the directory ``path`` of its project; the file that holds it."""
    project = shell.at / "projects" / name
    file = write(project / path / code, "WHERE = 'before'\n")
    place = project / path / Path(code).with_suffix("")
    place = place.parent if place.name == "__init__" else place
    info = shell.site / f"{name}-1.dist-info"
    write(
        info / "direct_url.json",
        json.dumps({"url": project.as_uri(), "dir_info": {"editable": True}}),
    )
    write(info / "METADATA", f"Name: {name}\nVersion: 1\n")
    hook = f"_hook_of_{name}"
    write(info / "RECORD", f"{hook}.py,,\n{name}.pth,,\n" if not path else f"{name}.pth,,\n")
    if path:
        write(shell.site / f"{name}.pth", f"{project / path}\n")
        return file
    text = HOOK.replace("{mapping}", repr({name: str(place)})).replace("{spaces}", repr(spaces))
    install = "sys.meta_path.insert(0, Finder)" if first else "sys.meta_path.append(Finder)"
    write(shell.site / f"{hook}.py", f"{text}\n{install}\n")
    write(shell.site / f"{name}.pth", f"import {hook}\n")
    return file


KINDS: dict[str, tuple[str, dict[str, Any], bool, str]] = {
    "a directory on the path": ("pkgx/__init__.py", {}, False, "src"),
    "a package a hook names": ("code/__init__.py", {}, False, ""),
    "a module a hook names": ("pkgx.py", {}, False, ""),
    "a hook asked first": ("pkgx/__init__.py", {}, True, ""),
    "a namespace": ("pkgx/__init__.py", {"other": []}, False, ""),
}
SOFTWARE = "from k4opt.software import Software; print(Software.now().id)"


@pytest.mark.parametrize("kind", KINDS)
def test_a_package_in_place_is_copied_or_checked_where_it_is(tmp_path: Path, kind: str) -> None:
    """Never a mix: either an edit changes nothing in the frozen environment, or it is another
    software there, which stops a study."""
    shell = Shell(tmp_path)
    code, spaces, first, path = KINDS[kind]
    file = in_place(shell, "pkgx", code, {k: [str(tmp_path)] for k in spaces}, first, path)
    shell.freeze()
    find = ("python", "-P", "-c", FIND, "pkgx")
    assert json.loads(shell.frozen(*find)) == {"pkgx": "before"}
    then = shell.frozen("python", "-P", "-c", SOFTWARE)
    file.write_text("WHERE = 'after'\n")
    copied = not first and not spaces
    assert shell.kept == ([] if copied else [f"{tmp_path}/projects/pkgx"])
    now = json.loads(shell.frozen(*find))
    assert now == {"pkgx": "before" if copied else "after"}
    assert (shell.frozen("python", "-P", "-c", SOFTWARE) == then) == copied
    if copied:
        shell.lose_everything()
        assert json.loads(shell.frozen(*find)) == {"pkgx": "before"}
    else:  # where the batch machines do not see it, said before anything is submitted
        said = shell.refused(tmp_path / "projects")
        assert f"The package pkgx (pip install -e) needs {tmp_path}/projects/pkgx, which" in said


# --- what is on PYTHONPATH


def test_a_directory_of_modules_is_copied_with_the_files_they_read_but_credentials(
    tmp_path: Path,
) -> None:
    shell = Shell(tmp_path)
    helpers = tmp_path / "helpers"
    write(
        helpers / "scales.py",
        """
        from pathlib import Path
        WHERE = Path(__file__).with_name("data").joinpath("scale.txt").read_text()
        """,
    )
    write(helpers / "data" / "scale.txt", "1.5")
    write(helpers / ".env", "KEY=x")
    write(shell.home / ".ssh" / "id_rsa", "KEY=y")
    (helpers / "data" / "id").symlink_to(shell.home / ".ssh" / "id_rsa")
    write(helpers / "runs" / "study.json", '{\n  "schema": "k4opt.study/1"\n}\n')
    write(helpers / "web" / "node_modules" / "tool.js", "")
    shell.path.append(f"./{helpers.name}/")  # relative to where k4opt is started
    parts, _, _ = shell.freeze()
    held = [set(_snapshot.recorded(shell.into / part)) for part in parts]
    assert {"scales.py", "data/scale.txt"} in held  # neither key, by its name or where it leads
    shell.lose_everything()
    assert json.loads(shell.frozen("python", "-P", "-c", FIND, "scales")) == {"scales": "1.5"}


def test_of_a_checkout_of_k4opt_only_the_modules_are_copied(tmp_path: Path) -> None:
    shell = Shell(tmp_path)
    (shell.own / "k4opt").unlink()
    shutil.copytree(Path(k4opt.__file__).parent, shell.own / "k4opt")
    write(shell.own / "conftest.py", "WHERE = 'checkout'\n")
    write(shell.own / "studio" / "page.svelte", "")
    parts, _, _ = shell.freeze()
    held = [set(_snapshot.recorded(shell.into / part)) for part in parts]
    assert {"conftest.py"} in held
    assert not any("studio/page.svelte" in part for part in held)


def test_a_local_build_stays_whole_and_a_rebuild_is_other_software(tmp_path: Path) -> None:
    """Set up as ``k4_local_repo`` does: a module may read a file of the build beside it."""
    shell, build = Shell(tmp_path), tmp_path / "k4Mine" / "install"
    read = (
        "from pathlib import Path\nWHERE = Path(__file__, '../../share/a').resolve().read_text()\n"
    )
    module, library = write(build / "python" / "mine.py", read), write(build / "lib" / "a.so", "1")
    write(build / "share" / "a", "table")
    write(tmp_path / "helpers" / "python" / "other.py", "WHERE = 'before'\n")  # of no build
    shell.path[:0] = [str(build / "python"), str(tmp_path / "helpers" / "python")]
    shell.variables["LD_LIBRARY_PATH"] = f"{build}/lib:{os.environ.get('LD_LIBRARY_PATH', '')}"
    shell.freeze()
    assert shell.kept == [f"{build}/python"]
    write(tmp_path / "helpers" / "python" / "other.py", "WHERE = 'after'\n")
    found = json.loads(shell.frozen("python", "-P", "-c", FIND, "mine", "other"))
    assert found == {"mine": "table", "other": "before"}
    ids = [shell.frozen("python", "-P", "-c", SOFTWARE)]
    for changed, text in ((module, f"{read}# edited\n"), (library, "2")):
        write(changed, text)
        ids.append(shell.frozen("python", "-P", "-c", SOFTWARE))
    assert len(set(ids)) == 3


def test_what_is_too_large_to_copy_stays_where_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("one", "two"):
        write(tmp_path / "helpers" / f"{name}.py", "")
        write(tmp_path / "helpers" / f"{name}.dat", "123")
    monkeypatch.setattr(_environment.overlays, "editables", lambda directories: [])

    def copier() -> _environment._Copier:
        return _environment._Copier(tmp_path / "copies", tmp_path, lambda paths: [], None)

    helpers = str(tmp_path / "helpers")
    assert copier().directory(helpers).startswith(f"{tmp_path}/copies/python-")
    with monkeypatch.context() as patch:
        patch.setattr(_snapshot, "LIMIT", 5)
        large = copier()
        assert large.directory(helpers) == helpers and list(large.stay) == [helpers]
        assert large.stay[helpers].startswith("it holds more than 50,000 files")
    monkeypatch.setattr(_environment.overlays, "importable", lambda entry: None)
    assert copier().directory(helpers) == helpers


# --- variables


def test_what_the_shell_set_is_carried_but_not_what_says_where_it_ran(tmp_path: Path) -> None:
    shell = Shell(tmp_path)
    kept = {"MY_SCALE": "1.5 'and'\ntwo $HOME", "K4GEO": str(tmp_path), "OMP_NUM_THREADS": "4"}
    shell.variables = {
        **kept,
        "SLURM_JOB_ID": "3",
        "_CONDOR_SLOT": "slot1",
        "APPTAINER_NAME": "x.sif",
        "VIRTUAL_ENV": str(shell.venv),
        "BASH_FUNC_module%%": "() { :; }",
        "UID": "0",  # which no shell can set
        "BASH_ENV": "/nowhere/init.sh",
        "1_NAME": "x",
        "MY_TOKEN": "abc",  # a credential: the machine's own
        "MY_URL": "https://me:hunter2hunter2@somewhere/",
    }
    _, secrets, _ = shell.freeze()
    assert secrets == ["MY_URL"] and "hunter2" not in "".join(shell.lines)
    there = dict(
        line.partition("=")[::2] for line in shell.frozen("/usr/bin/env", "-0").split("\0") if line
    )
    assert {name: there.get(name) for name in shell.variables} == {
        name: kept.get(name) for name in shell.variables
    }


def test_a_python_path_set_to_nothing_adds_no_directory(tmp_path: Path) -> None:
    shell = Shell(tmp_path)
    write(shell.site / "own.pth", "\n".join(shell.path))
    shell.variables = {"PYTHONPATH": ""}
    shell.freeze()
    write(tmp_path / "random.py", "")  # in the directory the job runs in
    where = shell.frozen("python", "-P", "-c", "import random; print(random.__file__)")
    assert Path(where.strip()).parent != tmp_path


def test_local_software_the_batch_machines_do_not_see_is_refused_by_name(tmp_path: Path) -> None:
    shell = Shell(tmp_path)
    build = tmp_path / "build" / "lib"
    build.mkdir(parents=True)
    tools = tmp_path / "build" / "bin"
    tools.mkdir()
    shell.variables["PATH"] = f"{tools}:{shell.environment()['PATH']}"
    _, _, unseen = shell.freeze(tmp_path / "build")
    assert unseen == [str(tools)]  # a program may be there or not: said, never refused
    given = os.environ.get("LD_LIBRARY_PATH", "")
    for name, value in (("LD_LIBRARY_PATH", f"{build}:{given}"), ("K4GEO", str(build))):
        shell.variables = {name: value}
        assert f"{name} needs {build}, which is not copied and which the batch machines do" in (
            shell.refused(tmp_path / "build")
        )


def test_a_relative_path_is_read_from_where_k4opt_was_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    write(tmp_path / "lib" / "libx.so", "")
    given = {
        "LD_LIBRARY_PATH": ("lib:/usr/lib::nowhere", f"{tmp_path}/lib:/usr/lib::nowhere"),
        "LD_PRELOAD": ("./lib/libx.so libx.so", f"{tmp_path}/lib/libx.so libx.so"),
        "K4GEO": ("./lib", f"{tmp_path}/lib"),
        "PKG_CONFIG_PATH": ("lib:/usr/share/pkgconfig", f"{tmp_path}/lib:/usr/share/pkgconfig"),
        "MY_NOTE": ("lib", "lib"),
    }
    for name, (value, there) in given.items():
        assert _environment._absolute(name, value) == there


# --- programs


def test_the_programs_of_packages_run_on_the_copies(tmp_path: Path) -> None:
    shell = Shell(tmp_path)
    write(shell.site / "tool.py", "WHERE = 'venv'\n")
    write(shell.user / "mine.py", "WHERE = 'user'\n")
    python, bin_ = shell.venv / "bin" / "python3", shell.home / ".local" / "bin"
    show = "import sys, tool; print(sys.argv[1:], tool.WHERE)\n"
    programs = {
        shell.venv / "bin" / "short": f"#!{python}\n{show}",
        shell.venv / "bin" / "options": f"#!{python} -P\n{show}",
        shell.venv / "bin" / "long": f"#!/bin/sh\n'''exec' {python} \"$0\" \"$@\"\n' '''\n{show}",
        shell.venv / "bin" / "pipeline": "#!/bin/sh\necho pipeline\n",  # named like pip
        shell.venv / "bin" / "shown": "#!/bin/sh\ncat $1\n",
        shell.venv / "bin" / "text": f"#!{shell.venv}/bin/shown\nnot Python\n",
        bin_ / "mine": "#!/usr/bin/env python3\nimport mine; print(mine.WHERE)\n",
        bin_ / "by-venv": f"#!{python}\nimport mine; print(mine.WHERE)\n",  # pip install --user
        bin_ / "by-hand": "#!/bin/sh\necho by hand\n",  # no package's: it stays where it is
    }
    for path, text in programs.items():
        write(path, text).chmod(0o755)
    write(
        shell.user / "mine-1.dist-info" / "RECORD",
        "".join(f"../../../bin/{name},,\n" for name in ("mine", "by-venv")),
    )
    ask = "short a; options 'b c'; long 'd e'; pipeline; mine; by-venv; by-hand"
    shell.variables["PATH"] = shell.environment()["PATH"].replace(str(bin_), f"{bin_}/")
    before = shell.run("/bin/sh", "-c", ask)
    assert before.splitlines() == [
        "['a'] venv",
        "['b c'] venv",
        "['d e'] venv",
        "pipeline",
        "user",
        "user",
        "by hand",
    ]
    shell.freeze()
    assert shell.frozen("/bin/sh", "-c", ask) == before
    text = shell.frozen("/bin/sh", "-c", 'cat "$(command -v text)"')
    assert text == programs[shell.venv / "bin" / "text"]  # as it was: no Python runs it
    which = shell.frozen("/bin/sh", "-c", "command -v python3 by-hand").split()
    assert which == [str(Path(sys.base_prefix, "bin", "python3")), f"{bin_}/by-hand"]
    shell.lose_everything()
    assert shell.frozen("/bin/sh", "-c", ask.removesuffix("; by-hand")) == before[:-8]


def test_a_package_without_init_is_copied_with_its_libraries_and_data(tmp_path: Path) -> None:
    """As wheels of CUDA are: no module of theirs names the files, which another package loads."""
    shell = Shell(tmp_path)
    for name in ("nvidia/cu/lib/libcu.so.12", "nvidia/cu/table.dat", "nvidia/cu/a.py"):
        write(shell.site / name, "x")
    write(shell.site / "native" / "lib" / "libonly.so.1", "x")  # no module in it at all
    write(shell.site / "some.libs" / "libg.so.5.0", "x")
    parts, _, _ = shell.freeze()
    held = {name for part in parts for name in _snapshot.recorded(shell.into / part)}
    inside = f"{_environment.PACKAGES}/"
    # beside them, the packages of the Python that runs the tests
    ours = tuple(f"{inside}{name}/" for name in ("nvidia", "native", "some.libs"))
    assert {name.removeprefix(inside) for name in held if name.startswith(ours)} == {
        "native/lib/libonly.so.1",
        "nvidia/cu/lib/libcu.so.12",
        "nvidia/cu/table.dat",
        "nvidia/cu/a.py",
        "some.libs/libg.so.5.0",
    }


def test_a_virtual_environment_of_a_python_path_has_not_keeps_it(tmp_path: Path) -> None:
    shell = Shell(tmp_path)
    older = write(tmp_path / "older" / "python3", "#!/bin/sh\necho 3.9\n")
    older.chmod(0o755)
    shell.variables["PATH"] = f"{shell.venv}/bin:{older.parent}:/usr/bin:/bin"
    write(shell.site / "mine.py", "WHERE = 'here'\n")
    shell.freeze()
    shell.lose_everything()
    show = "import mine, sys; print(mine.WHERE, '%d.%d' % sys.version_info[:2], sys.base_prefix)"
    ours = f"{sys.version_info.major}.{sys.version_info.minor}"
    assert shell.frozen("python3", "-P", "-c", show).split() == ["here", ours, sys.base_prefix]


def test_a_python_the_batch_machines_do_not_see_is_refused(tmp_path: Path) -> None:
    shell = Shell(tmp_path)
    older = write(tmp_path / "older" / "python3", "#!/bin/sh\necho 3.9\n")
    older.chmod(0o755)
    shell.variables["PATH"] = f"{shell.venv}/bin:{older.parent}:/usr/bin:/bin"
    said = shell.refused(Path(sys.base_prefix))
    assert "the study would run on is another (3.9)" in said
