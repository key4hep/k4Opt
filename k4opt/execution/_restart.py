"""Internal: start k4opt again in the environment a study runs in, made by a recipe.

A job of a batch system runs in an environment made from nothing but the profile's recipe
(:mod:`k4opt.software.recipe`), and refuses a session whose software is another: every variable
is compared. The shell a person starts k4opt from holds far more than a recipe makes (its
language, an editor, the site's own variables), so a session opened there would be refused by
each of its jobs. ``k4opt ... --on PROFILE`` therefore becomes, once, the same command run through
the launcher its jobs run through: an emptied environment, the recipe, then k4opt. What the
coordinator and its jobs run on is then the same by construction, whatever the shell held. On this
machine the command is started again too, by the same launcher, so that a study runs on the copies
of its code from its first import, whatever is edited or installed meanwhile.

The process so started knows it by :data:`UNDER`, which holds the SHA-256 of the recipe it was
started under, and reads what was settled for it (its profile, complete, and where its code was
copied) from the file :data:`~k4opt.execution._placement.LAUNCH` names: it settles nothing
again, since its environment is no longer the shell's, and reads no profiles file (the launcher
keeps neither ``XDG_CONFIG_HOME`` nor, if the recipe sets another, ``HOME``). Both are set after
the recipe ran (by ``env``, between the recipe and k4opt), so no recipe changes them, and a job,
whose launcher is given neither, has neither.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from k4opt.execution._placement import LAUNCH
from k4opt.execution.batch import kinds, scheduler_for
from k4opt.execution.batch._relay import RELAY
from k4opt.execution.errors import RunError
from k4opt.execution.profiles import Profile, ProfileError
from k4opt.software.recipe import RECIPE_FAILED, launcher

UNDER = "K4OPT_UNDER_RECIPE"
"""The environment variable of a k4opt started under a recipe: the recipe's SHA-256."""

TERMINAL = ("TERM", "COLUMNS", "LINES", "NO_COLOR")
"""What the coordinator keeps of the terminal it was started in, besides what every job gets:
how its progress is drawn, which no task reads (none of them is compared)."""

ENV = "/usr/bin/env"
PYTHON = "python3"
"""The Python a recipe puts first on its ``PATH``: the one of the software it sets up. It is run
with ``-P``, as a job's is: the k4opt it imports is the installed one, never a directory of that
name where the command happens to be given."""

_PROBE_TIMEOUT = 600.0  # seconds a recipe may take here, as for the session's probe


def under(profile: Profile) -> bool:
    """Whether this process was started under the recipe of ``profile``. Raises
    :class:`~k4opt.execution.profiles.ProfileError` if it was started under another: what it
    was started with changed since, and a second restart would only hide that."""
    held = os.environ.get(UNDER)
    if held is None:
        return False
    if held != profile.recipe.sha256:
        raise ProfileError(
            f"the environment of profile {profile.name!r} is not the one this k4opt was started "
            "under: start k4opt again"
        )
    return True


def kept() -> list[str]:
    """What a k4opt started again keeps of this shell, as ``env`` takes it: how its terminal is
    drawn on (:data:`TERMINAL`), and which batch systems the coordinator's clients talk to, for
    those clients alone (no job is given them, and they are never compared). Of every kind, not
    only its profile's: a resume removes first the jobs its study left on another
    (``schedulers.json``)."""
    found = [f"{name}={os.environ[name]}" for name in TERMINAL if name in os.environ]
    if RELAY in os.environ:  # a k4opt in a container, started again: its relay goes with it
        found.append(f"{RELAY}={os.environ[RELAY]}")
    clients: dict[str, str] = {}
    for kind in kinds():
        clients |= scheduler_for(kind).client()
    return found + [f"{name}={value}" for name, value in sorted(clients.items())]


def command(profile: Profile, argv: Sequence[str], launch: Path, cwd: Path) -> list[str]:
    """The command that runs ``k4opt ARGV`` in ``cwd`` under the recipe of ``profile``, whose
    file is written into the profile's directory first; ``launch`` is the file that holds what
    was settled, which the command reads in place of settling it again."""
    recipe = profile.recipe.write(profile.directory)
    assigned = [f"{UNDER}={profile.recipe.sha256}", f"{LAUNCH}={launch}", *kept()]
    return launcher(recipe, cwd, [ENV, *assigned, PYTHON, "-P", "-m", "k4opt", *argv])


_CHECKED: set[tuple[str, Path]] = set()
"""The recipes (by SHA-256) this process found to run, and where: checked once."""


def check(profile: Profile, cwd: Path) -> None:
    """Check that the recipe of ``profile`` runs here, in ``cwd``, and makes a Python that has
    k4opt, while this process can still say what is wrong:
    :class:`~k4opt.execution.RunError` otherwise. Once for a recipe and a place."""
    if (profile.recipe.sha256, cwd) in _CHECKED:
        return
    recipe = profile.recipe.write(profile.directory)
    try:
        done = subprocess.run(
            launcher(recipe, cwd, [PYTHON, "-P", "-c", "import k4opt"]),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=_PROBE_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise RunError(
            f"the environment of profile {profile.name!r} took more than {_PROBE_TIMEOUT:g} s "
            "to set up here"
        ) from None
    if done.returncode == 0:
        _CHECKED.add((profile.recipe.sha256, cwd))
        return
    said = done.stderr.strip().splitlines()
    last = said[-1] if said else "no message"
    if not profile.batch:
        raise RunError(f"k4opt does not run on the copies of your Python packages: {last}")
    if done.returncode == RECIPE_FAILED:
        raise RunError(
            f"the environment of profile {profile.name!r} cannot be set up here: "
            f"{last.removeprefix('k4opt: ')} (its lines are numbered from 1)"
        )
    raise RunError(
        f"the environment of profile {profile.name!r} gives a python that cannot run k4opt "
        f"({last}); add the line that sets it up (the virtual environment it is installed in)"
    )


def restart(profile: Profile, argv: Sequence[str], launch: Path, cwd: Path) -> None:
    """Become ``k4opt ARGV`` in ``cwd`` under the recipe of ``profile``, unless this process is
    that already (:func:`under`); it returns only then."""
    if under(profile):
        return
    check(profile, cwd)
    started = command(profile, argv, launch, cwd)
    for stream in (sys.stdout, sys.stderr):
        stream.flush()
    os.execv(started[0], started)
