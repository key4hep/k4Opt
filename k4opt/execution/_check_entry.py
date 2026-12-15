"""Internal: the first thing a k4opt that entered its profile's software runs, there: whether
that software can run k4opt at all, said in a person's words; then k4opt.

Run as a file by the software's own Python (``python _check_entry.py WHERE LABEL COMMAND...``),
before anything of k4opt is imported: an old release's Python could not even read k4opt's code, and
would answer with a traceback. So this file uses nothing but the standard library and a syntax
every Python 3.7 reads. ``WHERE`` is ``container`` or ``machine``; ``LABEL`` names the software
for a person (``Key4hep 2026-04-08``).
"""

from __future__ import annotations

import os
import sys

# run as a file, Python put this file's directory first on its path: nothing is imported from it
if sys.path and os.path.realpath(sys.path[0]) == os.path.dirname(os.path.realpath(__file__)):
    del sys.path[0]

import importlib.util
import re
import runpy
import subprocess

NEEDED = (3, 13, 4)
"""The oldest Python k4opt runs on (``requires-python``)."""

MODULES = ("lxml", "yaml", "rich")
"""What k4opt imports of the software it runs on (its dependencies, from the stack)."""

FAILED = 2
"""The exit status of a k4opt whose software cannot run it: nothing of k4opt ran."""


def said(message: str) -> str:
    """An error as k4opt's command line says it (:func:`k4opt.terminal.error_text`, simply)."""
    if sys.stderr.isatty():
        return f"\n  ✘ {message}\n"
    return f"k4opt: error: {message}"


def problem(label: str) -> str | None:
    """What keeps the software named ``label`` from running k4opt, if anything."""
    if sys.version_info[:3] < NEEDED:
        have = ".".join(str(part) for part in sys.version_info[:3])
        need = ".".join(str(part) for part in NEEDED)
        return (
            f"{label} brings Python {have}, and k4opt needs {need} or later: choose a newer "
            "build in the profile (software:)"
        )
    for name in MODULES:
        if importlib.util.find_spec(name) is None:
            return f"{label} has no Python package {name}, which k4opt needs"
    # Optuna is one strategy's, which says itself if it is missing: a grid needs none
    return None


def missing_library() -> str | None:
    """The first library of the system that Key4hep's simulation looks for and does not find,
    if any. Key4hep is built for a system with the libraries of CERN's ``HEP_OSlibs``, which
    many images lack: every simulation would fail on it, each as if its candidate were at
    fault. Any other failure is left to the program that meets it."""
    if importlib.util.find_spec("DDG4") is None:
        return None
    done = subprocess.run(
        [sys.executable, "-c", "import DDG4"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    if done.returncode == 0:
        return None
    text = done.stdout.decode(errors="replace")
    found = re.search(r"([\w.+-]+\.so[.0-9]*): cannot open shared object file", text)
    return found.group(1) if found else None


def main(argv: list[str]) -> int:
    where, label, command = argv[1], argv[2], argv[3:]
    found = problem(label)
    if found is None and where == "container":
        library = missing_library()
        if library is not None:
            found = (
                f"the container has no {library}, a library of the system that Key4hep needs: "
                "use an image with the packages of HEP_OSlibs"
            )
    if found is not None:
        print(said(found), file=sys.stderr)
        return FAILED
    sys.argv = ["k4opt", *command]
    runpy.run_module("k4opt", run_name="__main__", alter_sys=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
