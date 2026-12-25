"""A shell of a person's: a virtual environment, a home and variables of its own, from which k4opt
is started, and what a job runs in the environment made again from its copies."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
import venv
from pathlib import Path

import pytest

import k4opt
from k4opt.execution._environment import PACKAGES
from k4opt.software.recipe import Recipe, launcher

INSTALLED = ("site-packages", "dist-packages")
FREEZE = """
import json, sys
from pathlib import Path
from k4opt.execution._environment import frozen
hidden = sys.argv[2:]
unreachable = lambda paths: [f"{p} is not seen" for p in paths if any(
    Path(p).is_relative_to(each) for each in hidden)]
made = frozen(Path(sys.argv[1]), unreachable)
parts = [part.name for part in made.parts]
said = [made.lines, parts, made.secrets, made.unseen, made.kept, made.originals, made.why]
print(json.dumps(said))
"""


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text))
    return path


class Shell:
    """A shell with a virtual environment, a home and variables of its own."""

    def __init__(self, tmp_path: Path, plain: bool = False) -> None:
        self.at = tmp_path
        self.venv, self.home, self.into = (tmp_path / each for each in ("venv", "home", "copies"))
        self.into.mkdir(parents=True)
        venv.create(self.venv, system_site_packages=not plain)
        self.site = self.venv / PACKAGES
        self.user = self.home / ".local" / PACKAGES
        self.user.mkdir(parents=True)
        # this k4opt, and what it needs itself, wherever the tests' Python has it
        self.own = tmp_path / "own"
        self.own.mkdir()
        (self.own / "k4opt").symlink_to(Path(k4opt.__file__).resolve().parent)
        elsewhere = [p for p in sys.path if os.path.basename(p) in INSTALLED]
        self.path = [str(self.own), *(p for p in elsewhere if not p.startswith(sys.base_prefix))]
        self.variables: dict[str, str] = {}

    def environment(self) -> dict[str, str]:
        kept = {n: os.environ[n] for n in ("LD_LIBRARY_PATH", "USER") if n in os.environ}
        bins = [self.venv / "bin", self.home / ".local" / "bin", Path(sys.base_prefix, "bin")]
        return {
            **kept,
            "HOME": str(self.home),
            "PATH": os.pathsep.join([*map(str, bins), "/usr/bin", "/bin"]),
            "PYTHONPATH": os.pathsep.join(self.path),
            "KEY4HEP_STACK": "/cvmfs/nowhere/setup.sh",
            **self.variables,
        }

    def run(self, *argv: str) -> str:
        done = subprocess.run(
            argv, env=self.environment(), cwd=self.at, capture_output=True, text=True, check=False
        )
        assert done.returncode == 0, done.stderr
        return done.stdout

    def freeze(self, *hidden: Path) -> tuple[list[str], list[str], list[str]]:
        """Freeze it: its parts, what was left out of it as secret and as unseen."""
        said = self.run("python", "-P", "-c", FREEZE, str(self.into), *map(str, hidden))
        self.lines, parts, secrets, unseen, self.kept, self.originals, self.why = json.loads(said)
        return parts, secrets, unseen

    def refused(self, *hidden: Path) -> str:
        with pytest.raises(AssertionError) as raised:
            self.freeze(*hidden)
        return str(raised.value)

    def frozen(self, *argv: str) -> str:
        """What ``argv`` says in the frozen environment, as a job runs it."""
        recipe = Recipe((f"export HOME={self.home}", *self.lines)).write(self.at / "ops")
        environment = {"PATH": "/usr/bin:/bin", "HOME": "/", "USER": os.environ.get("USER", "x")}
        done = subprocess.run(
            launcher(recipe, self.at, argv),
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        assert done.returncode == 0, done.stderr
        return done.stdout

    def lose_everything(self, but: str = "") -> None:
        """All of it is gone, ``but`` what the home holds under that name."""
        in_home = [each for each in self.home.iterdir() if each.name != but] if but else [self.home]
        beside = [self.at / "helpers", self.at / "projects"]
        for path in (self.venv, self.own, *in_home, *beside):
            shutil.rmtree(path, ignore_errors=True)
