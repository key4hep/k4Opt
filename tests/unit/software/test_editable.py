"""Packages installed in place (``pip install -e``), with real pip: an edit to one is other
software, however Python is led to it."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import venv
from pathlib import Path

import pytest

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
    open(sys.argv[1], "a").write("V = 'two'\\n")
print(json.dumps([then.id, then.differences(Software.now()), [e.path for e in then.local]]))
"""


class Installed:
    """The project ``pkgx``, installed in place into a virtual environment of its own."""

    def __init__(self, tmp_path: Path, files: list[str], build: str, tables: str = "") -> None:
        self.project = tmp_path / "pkgx"  # named as its package, as projects are
        for name in [*files, "tests/__init__.py"]:
            (self.project / name).parent.mkdir(parents=True, exist_ok=True)
            (self.project / name).write_text("V = 'one'\n")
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

    def look(self, edited: str | None = None, cwd: Path | None = None) -> tuple[str, list[str]]:
        """The software of a new process and what it says changed after ``edited`` was."""
        path = os.pathsep.join(entry for entry in sys.path if entry)
        argv = [] if edited is None else [str(self.project / edited)]
        done = subprocess.run(
            [self.python, "-c", LOOK, *argv],
            env={**os.environ, "PYTHONPATH": path},
            cwd=cwd or self.project.parent,
            stdout=subprocess.PIPE,
            check=True,
        )
        identity, said, self.local = json.loads(done.stdout)
        return identity, said


def only(*packages: str) -> str:
    return f"[tool.setuptools]\npackages = {json.dumps(list(packages))}\n"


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
    "setuptools, namespace": (["shared/pkgx/__init__.py"], SETUPTOOLS, only("shared.pkgx"), []),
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
    assert what.startswith("what Python imports from ") and "pkgx" in what
    assert installed.look()[0] != before  # and before a resume


def test_a_package_with_a_known_place_is_that_place_alone(tmp_path: Path) -> None:
    installed = Installed(tmp_path, ["pkgx/__init__.py"], SETUPTOOLS, only("pkgx"))
    installed.install()
    (installed.project / "pkgx" / "scale.json").write_text("1.0")
    before, _ = installed.look()
    assert str(installed.project / "pkgx") in installed.local
    for unused in ("tests/__init__.py", "tool.py"):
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
