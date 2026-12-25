"""Packages installed in place (``pip install -e``), most with real pip: an edit to one is other
software, however Python is led to it, and nothing else in its project is."""

from __future__ import annotations

import errno
import json
import os
import shutil
import subprocess
import sys
import types
import venv
from collections.abc import Callable
from pathlib import Path

import pytest

from k4opt.software import overlays
from k4opt.software.observe import covered
from k4opt.software.overlays import IN_PLACE, PROJECT, InPlace, Local, in_place, site_identified
from k4opt.software.source import origins

SETUPTOOLS = '[build-system]\nrequires = ["setuptools"]\nbuild-backend = "setuptools.build_meta"\n'
# a build tool of its own, as meson-python or hatchling's dev-mode-exact install a package: an
# import hook, here asked before Python's path, and no top_level.txt
HOOK_ONLY = '[build-system]\nrequires = []\nbuild-backend = "tool"\nbackend-path = ["."]\n'
TOOL = """
import zipfile
from pathlib import Path

HOOK = '''
import importlib.util, sys
class Finder:
    @staticmethod
    def find_spec(name, path=None, target=None):
        if name == "pkgx":
            return importlib.util.spec_from_file_location(name, {!r})
sys.meta_path.insert(0, Finder)
'''

def build_editable(directory, settings=None, metadata=None):
    info = "pkgx-1.dist-info"
    files = {
        "_hook_of_pkgx.py": HOOK.format(str(Path("pkgx/__init__.py").resolve())),
        "pkgx.pth": "import _hook_of_pkgx\\n",
        f"{info}/METADATA": "Metadata-Version: 2.1\\nName: pkgx\\nVersion: 1\\n",
        f"{info}/WHEEL": "Wheel-Version: 1.0\\nRoot-Is-Purelib: true\\nTag: py3-none-any\\n",
    }
    record = "".join(f"{name},,\\n" for name in [*files, f"{info}/RECORD"])
    with zipfile.ZipFile(Path(directory, "pkgx-1-py3-none-any.whl"), "w") as wheel:
        for name, text in {**files, f"{info}/RECORD": record}.items():
            wheel.writestr(name, text)
    return "pkgx-1-py3-none-any.whl"
"""

# what a k4opt started now runs on, and what it says once the file named changed
LOOK = """
import json, sys
from k4opt.software import Software
then = Software.now()
if len(sys.argv) > 1:
    with open(sys.argv[1], "a") as file:
        file.write("V = 'two'\\n")
print(json.dumps([then.id, then.differences(Software.now()), [e.path for e in then.local]]))
"""


class Installed:
    """The project ``pkgx``, installed in place into a virtual environment of its own."""

    def __init__(self, tmp_path: Path, files: list[str], build: str, tables: str = "") -> None:
        self.project = tmp_path / "pkgx"  # named as its package, as projects are
        for name in [*files, "tests/__init__.py"]:
            (self.project / name).parent.mkdir(parents=True, exist_ok=True)
            (self.project / name).write_text("V = 'one'\n")
        (self.project / "notes").mkdir(parents=True)
        (self.project / "pyproject.toml").write_text(
            f'{build}[project]\nname = "pkgx"\nversion = "1"\n{tables}'
        )
        (self.project / "tool.py").write_text(TOOL)
        venv.create(tmp_path / "venv", system_site_packages=True)
        self.python = tmp_path / "venv" / "bin" / "python"

    def install(self, *options: str) -> None:
        quiet = ("--quiet", "--disable-pip-version-check")
        alone = ("--no-index", "--no-deps", "--no-build-isolation")
        into = ("--prefix", str(self.python.parent.parent), *options)
        subprocess.run(
            [sys.executable, "-m", "pip", "install", *quiet, *alone, *into, "-e", self.project],
            check=True,
        )

    def look(
        self, edited: str | None = None, cwd: Path | None = None, python: str | None = None
    ) -> tuple[str, list[str]]:
        """The software of a new process and what it says changed after ``edited`` was; of another
        ``python``, with the environment's packages on ``PYTHONPATH``."""
        entries = [entry for entry in sys.path if entry]
        if python is not None:
            entries += map(str, self.python.parent.parent.glob("lib/python*/site-packages"))
        path = os.pathsep.join(entries)
        argv = [] if edited is None else [str(self.project / edited)]
        done = subprocess.run(
            [python or self.python, "-c", LOOK, *argv],
            env={**os.environ, "PYTHONPATH": path},
            cwd=cwd or self.project.parent,
            stdout=subprocess.PIPE,
            check=True,
        )
        identity, said, self.local = json.loads(done.stdout)
        return identity, said


def only(*packages: str, **places: str) -> str:
    """The table that installs ``packages``, each of ``places`` from the directory it says."""
    listed = [*packages, *(name.replace("_", ".") for name in places)]
    table = f"[tool.setuptools]\npackages = {json.dumps(listed)}\n"
    for index, (name, place) in enumerate(places.items()):
        head = "" if index else "[tool.setuptools.package-dir]\n"
        table += f'{head}"{name.replace("_", ".")}" = "{place}"\n'
    return table


CASES = {
    "setuptools, src": (["src/pkgx/__init__.py"], SETUPTOOLS, "", []),
    "setuptools, strict": (
        ["src/pkgx/__init__.py"],
        SETUPTOOLS,
        "",
        ["--config-settings", "editable_mode=strict"],
    ),
    "setuptools, no src": (["pkgx/__init__.py"], SETUPTOOLS, only("pkgx"), []),
    "setuptools, one file": (
        ["pkgx.py"],
        SETUPTOOLS,
        '[tool.setuptools]\npy-modules = ["pkgx"]\n',
        [],
    ),
    "setuptools, one file beside a directory of its name": (
        ["pkgx.py", "pkgx/notes.txt"],
        SETUPTOOLS,
        '[tool.setuptools]\npy-modules = ["pkgx"]\n',
        [],
    ),
    "setuptools, the project itself": (["__init__.py"], SETUPTOOLS, only(pkgx="."), []),
    "setuptools, namespace": (["shared/pkgx/__init__.py"], SETUPTOOLS, only("shared.pkgx"), []),
    "setuptools, a subpackage elsewhere": (
        ["other/sub/__init__.py", "src_a/__init__.py"],
        SETUPTOOLS,
        only(pkgx="src_a", pkgx_sub="other/sub"),
        [],
    ),
    "setuptools, a directory no import names": (
        ["shared-code/pkgx/__init__.py"],
        SETUPTOOLS,
        only(shared_pkgx="shared-code/pkgx"),
        [],
    ),
    "a hook alone": (["pkgx/__init__.py"], HOOK_ONLY, "", []),
}


@pytest.mark.parametrize("case", CASES)
def test_an_edit_to_a_package_installed_in_place_is_other_software(
    tmp_path: Path, case: str
) -> None:
    files, build, tables, options = CASES[case]
    installed = Installed(tmp_path, files, build, tables)
    installed.install(*options)
    before, _ = installed.look()
    changed, said = installed.look(edited=files[0])  # while a session runs
    assert changed == before
    (what,) = said
    assert what.startswith("what Python imports from ") and str(installed.project) in what
    assert installed.look()[0] != before  # and before a resume


def test_a_package_with_a_known_place_is_that_place_alone(tmp_path: Path) -> None:
    installed = Installed(tmp_path, ["pkgx/__init__.py"], SETUPTOOLS, only("pkgx"))
    installed.install()
    (installed.project / "pkgx" / "scale.json").write_text("1.0")
    before, _ = installed.look()
    assert str(installed.project / "pkgx") in installed.local
    for unused in ("tests/__init__.py", "tool.py", "notes/plot.py"):
        assert installed.look(edited=unused)[1] == []
    assert installed.look()[0] == before
    assert installed.look(edited="pkgx/scale.json")[1]  # its data is a part of it


@pytest.mark.parametrize(("build", "tables"), [(SETUPTOOLS, only("pkgx")), (HOOK_ONLY, "")])
def test_the_software_is_the_same_wherever_k4opt_is_started(
    tmp_path: Path, build: str, tables: str
) -> None:
    """The working directory is on Python's path, and may hold a directory named as the package."""
    installed = Installed(tmp_path, ["pkgx/__init__.py"], build, tables)
    installed.install()
    places = (tmp_path, installed.project, installed.project / "pkgx", Path("/"))
    assert len({installed.look(cwd=place)[0] for place in places}) == 1


def test_a_project_of_no_package_is_not_looked_at(tmp_path: Path) -> None:
    installed = Installed(tmp_path, [], SETUPTOOLS, only())
    installed.install()
    assert installed.look(edited="notes/plot.py")[1] == []


def test_a_package_no_hook_was_loaded_for_is_not_looked_at(tmp_path: Path) -> None:
    """Python reads no .pth file in a directory of PYTHONPATH: it cannot import the package."""
    installed = Installed(tmp_path, ["pkgx/__init__.py"], SETUPTOOLS, only("pkgx"))
    installed.install()
    for edited in ("tests/__init__.py", "pkgx/__init__.py"):
        assert installed.look(edited=edited, python=sys.executable)[1] == []


# --- without pip


def metadata(site: Path, name: str, url: object, record: str = "", **more: object) -> None:
    """The metadata pip writes of ``name``, installed in place from ``url``."""
    info = site / f"{name}-1.0.dist-info"
    info.mkdir(parents=True)
    said = {"url": url, "dir_info": {"editable": True}, **more}
    (info / "direct_url.json").write_text(json.dumps(said))
    (info / "RECORD").write_text(record)


def test_which_packages_are_in_place(tmp_path: Path) -> None:
    site = tmp_path / "site-packages"
    metadata(site, "mine", "file:///code/my%20project/")
    metadata(site, "part", "file:///code/all", subdirectory="my-packages/part")
    metadata(site, "k4opt", "file:///code/k4Opt")  # its code is identified apart
    metadata(site, "k4opt_plugin", "file:///code/plugin")
    metadata(site, "copied", "file:///code/copied", dir_info={})
    metadata(site, "odd", None)
    metadata(site, "nowhere", "file://")
    assert in_place([str(site)]) == InPlace(
        (), ("/code/plugin", "/code/my project", "/code/all/my-packages/part")
    )


def test_a_hook_that_names_a_place_that_is_gone_names_it_still(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site, hook = tmp_path / "site-packages", types.ModuleType("_hook_of_mine")
    metadata(site, "mine", "file:///code/mine", "_hook_of_mine.py,,\n")
    vars(hook).update(MAPPING={"mine": "/code/mine/mine"}, NAMESPACES={})
    monkeypatch.setitem(sys.modules, "_hook_of_mine", hook)
    assert in_place([str(site)]) == InPlace(("/code/mine/mine",), ())


def test_a_filesystem_that_fails_does_not_make_a_package_another(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site, source = tmp_path / "site-packages", tmp_path / "src"
    source.mkdir()
    metadata(site, "mine", "file:///code/mine")
    metadata(site, "other", "file:///code/other", "other.pth,,\n")
    (site / "other.pth").write_text(f"{source}\n")
    found = in_place([str(site)])
    assert found.projects == ("/code/mine",)

    def fail(*args: object, **kwargs: object) -> object:
        raise OSError(errno.EIO, os.strerror(errno.EIO))

    def fail_at(ending: str) -> Callable[..., object]:
        return lambda path, **more: (fail if path.endswith(ending) else open)(path, **more)

    for unread in ("direct_url.json", "RECORD", ".pth"):
        with monkeypatch.context() as patched:
            patched.setattr(overlays, "open", fail_at(unread), raising=False)
            with pytest.raises(OSError, match="Input/output error"):
                in_place([str(site)])
    assert in_place([str(site)]) == found


@pytest.mark.parametrize("variable", [IN_PLACE, PROJECT])
def test_what_is_in_place_is_its_code_and_nothing_k4opt_wrote(
    tmp_path: Path, variable: str
) -> None:
    def write(name: str, text: str = "") -> None:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)

    def entry() -> Local:
        where = (str(tmp_path),)
        found = InPlace(where, ()) if variable == IN_PLACE else InPlace((), where)
        return site_identified([], found)[1][0]

    write("shared-code/pkgx/__init__.py")
    write("shared-code/pkgx/scale.json")
    write("tool.py")
    before = entry()
    assert (before.variable, before.files) == (variable, 3)
    write(".git/hook.py")
    write("env/pyvenv.cfg")
    write("env/lib/module.py")
    write("runs/a/study.json")
    write("runs/a/software/kept.py")
    write("shared-code/pkgx/runs/study.json")
    write("runs/b/reconstruction/attempts/ab12/k4opt.opts.py")
    assert entry() == before
    write("notes/plot.png")  # a package's data, where the directory is known to be one
    assert (entry() == before) == (variable == PROJECT)
    (tmp_path / "notes/plot.png").unlink()
    for name in ("shared-code/pkgx/__init__.py", "shared-code/pkgx/scale.json", "tool.py"):
        write(name, "changed")
        assert entry() != before
        write(name)
    for name in ("tool.py", "shared-code/pkgx/__init__.py", "shared-code/__pycache__/a.pyc"):
        assert covered(str(tmp_path / name), [before])
    for name in ("runs/a/software/kept.py", ".git/hook.py", ".git/__pycache__/hook.pyc"):
        assert not covered(str(tmp_path / name), [before])
    shutil.rmtree(tmp_path / ".git")  # as a build removes the one it ran in
    assert not covered(str(tmp_path / ".git/hook.py"), [before])


def test_a_filesystem_that_fails_to_list_a_site_directory_does_not_hide_what_it_adds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(path: str) -> list[str]:
        raise OSError(errno.EIO, os.strerror(errno.EIO))

    monkeypatch.setattr(overlays.site, "getsitepackages", lambda: [str(tmp_path)])
    monkeypatch.setattr(os, "listdir", fail)
    with pytest.raises(OSError, match="Input/output error"):
        overlays.sites()


def test_a_filesystem_that_fails_does_not_make_a_file_of_a_study_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "study.json").write_text("")
    _, local = site_identified([], InPlace((), (str(tmp_path),)))

    def fail(path: str) -> list[str]:
        raise OSError(errno.EIO, os.strerror(errno.EIO))

    with monkeypatch.context() as patched:
        patched.setattr(os, "listdir", fail)
        with pytest.raises(OSError, match="Input/output error"):
            covered(str(tmp_path / "runs" / "kept.py"), local)
    assert not covered(str(tmp_path / "runs" / "kept.py"), local)


def test_a_study_keeps_the_code_of_a_package_in_place(tmp_path: Path) -> None:
    package, project = tmp_path / "pkgx", tmp_path / "other"
    for directory in (package, project):
        directory.mkdir()
        (directory / "code.py").write_text("V = 1\n")
        (directory / "fast.so").write_bytes(b"\x7fELF compiled")
    _, local = site_identified([], InPlace((str(package),), (str(project),)))
    found = origins(local, None)
    assert [(o.kind, o.entries) for o in found] == [
        ("directory", (str(package),)),
        ("directory", (str(project),)),
    ]
    for origin in found:
        assert list(origin.files) == ["code.py"]
        assert [os.path.basename(binary.file) for binary in origin.binaries] == ["fast.so"]


def test_what_python_keeps_compiled_of_a_package_is_no_file_of_its_own(tmp_path: Path) -> None:
    package, module = tmp_path / "pkgx", tmp_path / "one.py"
    cached = tmp_path / "__pycache__"
    for directory in (package / "__pycache__", cached):
        directory.mkdir(parents=True)
    for path in (package / "__init__.py", package / "scale.json", module):
        path.write_text("")
    _, local = site_identified([], InPlace((str(package), str(module)), ()))
    assert [entry.variable for entry in local] == [IN_PLACE, IN_PLACE]
    for path in (
        package / "__init__.py",
        package / "__pycache__" / "f.nbi",
        module,
        cached / "one.cpython-314.pyc",
    ):
        path.touch()
        assert covered(str(path), local)
    for path in (package / "scale.json", cached / "other.cpython-314.pyc"):
        path.touch()
        assert not covered(str(path), local)
