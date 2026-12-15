"""Internal: enter what a profile's tasks run on, before anything reads the software.

A profile may name the software its tasks run on (``software: {key4hep: nightly}``), the container
it runs in (``container: apptainer exec ...``), or both: k4opt then needs neither Key4hep nor its
system on the machine it is started on. The k4opt a person starts (the *host*) reads nothing of
the software. It resolves the profile, makes the recipe that *enters*, and runs the same command
again under it, in the container if the profile names one:

* the recipe is the study's own on ``--resume`` of a study that keeps one (``launch.json``):
  what it ran is what it resumes on, whatever the build of today, and no setup is made again;
  else the profile's ``environment``, if it gives one; else the **bootstrap**: Key4hep's own
  setup of the build it names (:attr:`~k4opt.execution.profiles.Key4hep.setup`), then k4opt's
  *payload* on ``PYTHONPATH`` (:func:`payload`: k4opt, and the pure-Python packages the stack
  lacks, which ``setup.sh --host`` makes in the checkout);
* the command run under it first checks, in a person's words, that the software can run k4opt
  at all (:mod:`k4opt.execution._check_entry`), then runs k4opt;
* without a container, the host becomes that command (``exec``); with one, it starts it and
  stays as its parent (:mod:`k4opt.execution._supervise`): signals reach it, and a container
  that does not stop, or leaves something running, is stopped.

The k4opt so started takes what the host resolved from :data:`ENTRY` (:func:`taken`, which
removes it from the environment, so that no task is given it): the profile as its file said it,
with the container's program by its absolute path, and the study file's identity, which it
checks it sees at the same path. From there, it goes the way it goes on a machine where the
software is set up by hand: the environment of the jobs is derived from the one it runs in, the
Python packages it runs with are copied for them, and a study is started again under their recipe
(:mod:`k4opt.execution._placement`, :mod:`k4opt.execution._restart`).
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn, TextIO

from k4opt.execution._placement import ENTRY_PROTOCOL, profile_of, writable
from k4opt.execution._snapshot import PAYLOAD_MARKER
from k4opt.execution._supervise import supervise
from k4opt.execution.errors import RunError
from k4opt.execution.profiles import (
    Key4hep,
    Profile,
    ProfileError,
    container_words,
    profile_from_entry,
)
from k4opt.jsonio import publish
from k4opt.software.recipe import PYTHON as SYSTEM_PYTHON
from k4opt.software.recipe import RECIPE_FAILED, Recipe, launcher
from k4opt.terminal import Steps, Style, color, homed

ENTRY = "K4OPT_ENTRY"
"""The environment variable that names the private file which gives a k4opt that entered its
profile's software what the host resolved (:func:`write_entry`): a file, since a profile's
``environment`` is in it, which no command line may show. Both are removed as they are read
(:func:`taken`): no task, worker or job is given them."""

PROTOCOL = ENTRY_PROTOCOL
"""What the host and the k4opt it starts agree on (:data:`ENTRY`). A launch records it (its
``entry``): a study whose code does not speak it is never resumed in a container."""

PAYLOAD = Path(".k4opt") / "payload"
"""The file, in k4opt's checkout, that names its current payload directory (beside it)."""

MARKER = PAYLOAD_MARKER
"""The file that marks a directory as a payload of k4opt: what its snapshot copies
(:func:`k4opt.execution._snapshot.python_files`)."""

DESCRIPTORS = Path("/proc/self/fd")
"""Where a process finds the files it has open, by number, also those that have no name."""

CHECK = Path(__file__).with_name("_check_entry.py")

START_WAIT = 1800.0
"""How long a container may take to start, in seconds: the first time, its runtime may have an
image to fetch and unpack."""


@dataclass(frozen=True, slots=True)
class Entry:
    """What a k4opt that entered its profile's software was given: the ``profile`` as the host
    resolved it, and the study file the host was given with its SHA-256, if any."""

    profile: Profile
    study: tuple[str, str] | None


# --- the host


def checkout() -> Path | None:
    """The checkout this k4opt runs from (where ``setup.sh`` is), if it runs from one."""
    import k4opt

    root = Path(k4opt.__file__).resolve().parent.parent
    return root if (root / "setup.sh").is_file() else None


def payload() -> Path:
    """The payload of this k4opt's checkout: the directory that holds k4opt (a link to its
    package) and the pure-Python packages the stack lacks, which ``setup.sh --host`` made.
    Raises :class:`RunError` where there is none."""
    root = checkout()
    hint = "set it up on this machine: source setup.sh --host (in k4opt's checkout)"
    if root is None:
        raise RunError(
            "k4opt runs Key4hep's software for itself only from its checkout, which this k4opt "
            f"is not installed from; {hint}"
        )
    try:
        name = (root / PAYLOAD).read_text(encoding="utf-8").strip()
    except OSError:
        name = ""
    directory = root / PAYLOAD.parent / name
    if not name or "/" in name or not (directory / MARKER).is_file():
        raise RunError(f"k4opt is not set up to run Key4hep's software for itself here; {hint}")
    return directory


def bootstrap(software: Key4hep, packages: Path) -> tuple[str, ...]:
    """The recipe that enters the official build ``software`` with k4opt's payload
    ``packages``. What Key4hep's setup says is shown only if it fails, as it is: it names the
    builds there are, or the system it does not run on."""
    failed = f"k4opt: {software.label} could not be set up: see above"
    elsewhere = (
        "k4opt: it can run in a container here: name one in the profile (container:), see "
        "https://key4hep.github.io/k4Opt/guides/run-in-a-container/"
    )
    setup = f"""\
k4opt_said=$(mktemp)
{software.setup} > "$k4opt_said"
k4opt_status=$?
if [ "$k4opt_status" -ne 0 ] || [ -z "$KEY4HEP_STACK" ]; then
    cat "$k4opt_said" >&2
    echo {shlex.quote(failed)} >&2
    if grep -q "Unsupported OS" "$k4opt_said"; then echo {shlex.quote(elsewhere)} >&2; fi
    rm -f "$k4opt_said"
    trap - EXIT
    exit {RECIPE_FAILED}
fi
rm -f "$k4opt_said"
unset k4opt_said k4opt_status"""
    quoted = shlex.quote(str(packages))
    return (setup, f'export PYTHONPATH={quoted}"${{PYTHONPATH:+:$PYTHONPATH}}"')


def resolved_container(container: Sequence[str]) -> tuple[str, ...]:
    """The command of a container, its program by its absolute path, as found here: what runs it
    is never looked for again, where nothing finds it (a job is given no ``PATH``). Raises
    :class:`ProfileError` where there is no such program."""
    if not container:
        return ()
    found = shutil.which(container[0])
    if found is None:
        raise ProfileError(
            f"{container[0]}, which the profile's container is run with, is not found on this "
            "machine"
        )
    return (os.path.abspath(found), *container[1:])


def label(profile: Profile, recorded: Mapping[str, Any] | None) -> str:
    """What the software entered is, for a person."""
    if recorded is not None:
        return "the software the study was started with"
    if profile.environment:
        return "the software the profile's environment sets up"
    return (profile.software or Key4hep("nightly")).label


def study_identity(args: argparse.Namespace) -> tuple[str, str] | None:
    """The study file of a command, by its absolute path and SHA-256, if it has one here."""
    given = getattr(args, "study", None)
    if not isinstance(given, str):
        return None
    path = Path(os.path.abspath(Path(given).expanduser()))
    try:
        return str(path), hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def where_written(args: argparse.Namespace) -> Path:
    """Where the host writes the recipe that enters: beside the study's output (which the
    software must see anyway: what k4opt writes goes there), else below the user's home."""
    output = getattr(args, "output", None)
    if isinstance(output, str):
        return Path(os.path.abspath(Path(output).expanduser())).parent / ".k4opt" / "entry"
    return Path(os.path.expanduser("~")) / ".cache" / "k4opt" / "entry"


def write_entry(
    profile: Profile, container: Sequence[str], study: tuple[str, str] | None, directory: Path
) -> Path:
    """Write what the host resolved into a new file, readable by its owner alone: its path, for
    :data:`ENTRY`. For a container, a file of ``directory``, which the host removes at the end.
    Without one the host becomes the k4opt it starts, and no one is left to remove a file if that
    one never gets to read it: the file has no name then."""
    told = {
        "protocol": PROTOCOL,
        "profile": profile.name,
        "source": profile.source,
        "given": profile.given,
        "container": list(container),
        "study": None if study is None else list(study),
    }
    text = json.dumps(told, indent=1, sort_keys=True) + "\n"
    if not container:
        return _nameless(text)
    path = directory / f"entry-{secrets.token_hex(8)}.json"
    try:
        publish(path, text, private=True)
    except OSError as exc:
        raise RunError(f"{directory} cannot be written: {exc.strerror or exc}") from None
    return path


def _nameless(text: str) -> Path:
    """A file that holds ``text`` and has no name, so that it is gone with the last process that
    has it open: the path by which this process, and what it becomes (``exec``), reads it."""
    try:
        with tempfile.TemporaryFile() as file:
            file.write(text.encode())
            file.flush()
            # not closed by exec, and out of the way of the descriptors a setup script or bash uses
            return DESCRIPTORS / str(fcntl.fcntl(file.fileno(), fcntl.F_DUPFD, 100))
    except OSError as exc:
        raise RunError(
            f"{tempfile.gettempdir()} cannot be written: {exc.strerror or exc}; give TMPDIR a "
            "directory of yours that can"
        ) from None


def entry_command(
    entry: Path,
    container: Sequence[str],
    recipe: Sequence[str],
    directory: Path,
    cwd: Path,
    argv: Sequence[str],
    what: str,
) -> list[str]:
    """The command that runs ``k4opt ARGV`` in ``cwd`` under ``recipe`` (its file written into
    ``directory``), in ``container`` if any, given what the host resolved, in the file ``entry``."""
    from k4opt.execution._restart import ENV, PYTHON, kept

    path = Recipe(tuple(recipe)).write(directory)
    where = "container" if container else "machine"
    inner = [ENV, f"{ENTRY}={entry}", *kept(), PYTHON, str(CHECK), where, what, *argv]
    return [*container, *launcher(path, cwd, inner)]


def check_container(
    name: str | None, container: Sequence[str], paths: Sequence[Path | str]
) -> None:
    """Raise :class:`RunError` unless the ``container`` (of the profile ``name``) starts here, has
    the system's Python (which k4opt's launcher runs on), and sees each of ``paths`` as this
    machine does: said before anything runs in it, which could say no more than that a file is
    not there."""
    script = 'for p; do [ -e "$p" ] || echo "k4opt-unseen $p"; done; echo k4opt-started'
    wanted = list(dict.fromkeys(str(path) for path in paths))
    this = "the container" if name is None else f"the container of profile {name!r}"
    try:
        done = subprocess.run(
            [*container, "/bin/sh", "-c", script, "k4opt", SYSTEM_PYTHON, *wanted],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=START_WAIT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise RunError(f"{this} did not start within {START_WAIT / 60:g} min") from None
    except OSError as exc:
        raise RunError(f"{this} does not start: {exc}") from None
    said = done.stdout.splitlines()
    if "k4opt-started" not in said:
        why = "\n".join((done.stderr.strip() or done.stdout.strip()).splitlines()[-5:])
        raise RunError(
            f"{this} does not start here:\n{why or f'it ended with status {done.returncode}'}"
        )
    unseen = [line.partition(" ")[2] for line in said if line.startswith("k4opt-unseen ")]
    if SYSTEM_PYTHON in unseen:
        raise RunError(
            f"{this} has no {SYSTEM_PYTHON}, which k4opt starts with: use an image that has it"
        )
    if unseen:
        raise RunError(
            f"{this} does not see what this machine does at the same "
            "path; mount it there (its bind or volume option, such as Apptainer's -B):\n"
            + "\n".join(unseen)
        )


def recipe_of(profile: Profile, recorded: Mapping[str, Any] | None) -> tuple[str, ...]:
    """The recipe that enters what ``profile`` runs on: the study's own (``recorded``, its
    launch), the profile's ``environment``, or the bootstrap of the build it names."""
    if recorded is not None:
        if profile.container and recorded.get("entry") != PROTOCOL:
            raise ProfileError(
                "this study was started by a k4opt that cannot resume it in a container: resume "
                "it on a profile without one"
            )
        return tuple(str(line) for line in recorded["environment"])
    if profile.environment:
        return profile.environment
    return bootstrap(profile.software or Key4hep("nightly"), payload())


def enter(
    profile: Profile,
    args: argparse.Namespace,
    argv: Sequence[str],
    err: TextIO,
    recorded: Mapping[str, Any] | None = None,
) -> NoReturn:
    """Run ``k4opt ARGV`` (``args``, as :func:`~k4opt.execution.cli.argv_of` writes it) again in
    what ``profile`` runs on: under the recipe that enters it (:func:`recipe_of`), in its
    container if it names one. Returns never: this process becomes that command, or, with a
    container, ends with its exit status."""
    if profile.batch and profile.container:
        raise ProfileError(
            f"profile {profile.name!r} runs batch jobs in a container, which this k4opt does not "
            "do yet; run them without one, or run on this machine in the container (backend: "
            "local)"
        )
    container = resolved_container(profile.container)
    recipe = recipe_of(profile, recorded)
    for commands in (recipe, profile.environment):
        if commands:
            Recipe(commands)  # refuses one that holds a secret, before any of it is written
    what = label(profile, recorded)
    directory, study = where_written(args), study_identity(args)
    cwd = Path.cwd()
    if recorded is not None and recorded.get("cwd"):
        # where the study's recipe ran: its lines may name files from there (source ./setup.sh).
        # The command's own paths are absolute already
        cwd = Path(recorded["cwd"])
        if not cwd.is_dir():
            raise RunError(f"{cwd}, where the study's software is set up from, is not there")
    writable(directory)
    style = Style(color(err))
    if container:
        shown = " ".join(shlex.quote(word) for word in profile.container)
        lines = [
            style.bold("Running in a container") + style.dim(f" (profile {profile.name})"),
            "  " + style.cyan("container".ljust(11)) + homed(shown),
            "  " + style.cyan("software".ljust(11)) + what,
        ]
        print("\n".join(lines) + "\n", file=err)
        needed: list[Path | str] = [directory, CHECK, cwd]
        if study is not None:
            needed.append(study[0])
        if recorded is not None:  # where the study keeps its code, and what its jobs were given
            kept = [profile_of(recorded).directory]
            if recorded.get("snapshot") is not None:
                kept.append(Path(recorded["snapshot"]["root"]))
            needed += [path for path in kept if path.exists()]
        elif profile.software is not None:
            needed += [profile.software.script, payload()]
        steps = Steps(err)
        steps("starting the container")
        try:
            check_container(profile.name, container, needed)
        except BaseException:
            steps.done(ok=False)
            raise
        steps.done()
    else:
        print(style.dim(f"Setting up {what} (profile {profile.name})"), file=err)
    for stream in (sys.stdout, err):
        stream.flush()
    entry = write_entry(profile, container, study, directory)  # last: nothing refuses it now
    try:
        command = entry_command(entry, container, recipe, directory, cwd, argv, what)
        if not container:
            os.execv(command[0], command)
        sys.exit(supervise(command, err))
    finally:
        _removed(entry)  # read and removed by now, unless it never got there


def try_container(command: str) -> None:
    """Run k4opt on Key4hep's nightly in the container ``command`` starts, as a study on a profile
    that names it would, and end at once: what ``setup.sh --container`` shows. Raises
    :class:`RunError` or :class:`ProfileError` saying what would keep a study from running."""
    from k4opt.execution._restart import PYTHON

    container = resolved_container(container_words(command, "--container"))
    software, packages = Key4hep("nightly"), payload()
    directory = packages.parent / "entry"
    recipe = Recipe(bootstrap(software, packages)).write(directory)
    check_container(None, container, [directory, CHECK, packages, software.script])
    inner = [PYTHON, str(CHECK), "container", software.label, "--version"]
    done = subprocess.run(
        [*container, *launcher(recipe, directory, inner)], stdout=subprocess.DEVNULL, check=False
    )
    if done.returncode != 0:
        raise RunError("Key4hep's nightly cannot run k4opt in that container (see above)")


# --- the k4opt that entered


def _removed(entry: Path) -> None:
    """Remove the file ``entry`` (:func:`write_entry`), if it is there and can be; one without a
    name goes as it is closed."""
    with contextlib.suppress(OSError):
        if entry.parent == DESCRIPTORS:
            os.close(int(entry.name))
        else:
            entry.unlink()


def taken(environ: MutableMapping[str, str] | None = None) -> Entry | None:
    """What the host gave this k4opt, in the file :data:`ENTRY` names, which is removed once it
    proved to be one, as the variable is from ``environ`` (``os.environ`` if ``None``); ``None``
    for a k4opt that was not started so. Raises :class:`RunError` for what cannot be read, or
    another protocol than this k4opt's."""
    environ = os.environ if environ is None else environ
    named = environ.pop(ENTRY, None)
    if named is None:
        return None
    try:
        told = json.loads(Path(named).read_text(encoding="utf-8"))
        if told["protocol"] != PROTOCOL:
            raise RunError(
                f"the k4opt that started this one speaks protocol {told['protocol']}, this one "
                f"{PROTOCOL}: start both from the same checkout"
            )
        profile = profile_from_entry(
            str(told["profile"]),
            told["given"],
            str(told["source"]),
            tuple(str(word) for word in told["container"]),
        )
        study = told["study"]
        entry = Entry(profile, None if study is None else (str(study[0]), str(study[1])))
    except (OSError, KeyError, TypeError, ValueError, IndexError) as exc:
        raise RunError(
            f"what the k4opt that started this one gave it cannot be read: {exc!r}"
        ) from None
    _removed(Path(named))
    return entry


def check_seen(entry: Entry) -> None:
    """Raise :class:`RunError` unless the study file the host was given is the same file here, at
    the same path: what a container does not see where the machine does, no task could read."""
    if entry.study is None:
        return
    path, sha256 = entry.study
    try:
        same = hashlib.sha256(Path(path).read_bytes()).hexdigest() == sha256
    except OSError:
        same = False
    if not same:
        where = (
            "the container does not see"
            if entry.profile.container
            else "this software does not see"
        )
        raise RunError(
            f"{where} {path} as this machine does: make its directory visible there at the same "
            "path (the container's bind or volume option)"
        )
