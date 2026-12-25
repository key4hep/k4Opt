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
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn, TextIO

from k4opt.execution import _placement
from k4opt.execution._placement import jobs_directory, profile_directory, profile_of, writable
from k4opt.execution._snapshot import PAYLOAD_MARKER
from k4opt.execution._supervise import supervise
from k4opt.execution.batch import _relay, htcondor, slurm
from k4opt.execution.batch._mounts import local_paths
from k4opt.execution.batch._relay import RELAY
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

PROTOCOL = 2
"""What the host and the k4opt it starts agree on (:data:`ENTRY`): a k4opt that speaks another
(the study's copy of an older one, on a resume) is refused, never run as the host did not mean."""

PAYLOAD = Path(".k4opt") / "payload"
"""The file, in k4opt's checkout, that names its current payload directory (beside it)."""

MARKER = PAYLOAD_MARKER
"""The file that marks a directory as a payload of k4opt."""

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
        # as the host resolved them (~, relative paths): read where HOME and the working
        # directory may be others, they would name other places than the host checked
        "settings": _settings_of(profile),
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


def _settings_of(profile: Profile) -> dict[str, Any] | None:
    """The settings of a batch profile's scheduler as JSON holds them: each path as its text,
    named in ``paths``."""
    if profile.settings is None:
        return None
    settings = dict(profile.settings)
    paths = sorted(key for key, value in settings.items() if isinstance(value, Path))
    return {
        "values": {key: str(value) if key in paths else value for key, value in settings.items()},
        "paths": paths,
    }


def _settings_from(told: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if told is None:
        return None
    paths = set(told["paths"])
    return {key: Path(value) if key in paths else value for key, value in told["values"].items()}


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
    relay: int | None = None,
    ticket: Path | None = None,
) -> list[str]:
    """The command that runs ``k4opt ARGV`` in ``cwd`` under ``recipe`` (its file written into
    ``directory``), in ``container`` if any, given what the host resolved, in the file ``entry``,
    the descriptor of its end of the ``relay``, if it has one, and its copy of the user's
    Kerberos ``ticket``, if it has one (:class:`Ticket`)."""
    from k4opt.execution._restart import ENV, PYTHON, kept

    path = Recipe(tuple(recipe)).write(directory)
    where = "container" if container else "machine"
    relayed = [] if relay is None else [f"{RELAY}={relay}"]
    relayed += [] if ticket is None else [f"KRB5CCNAME=FILE:{ticket}"]
    told = [f"{ENTRY}={entry}", *relayed, *kept()]
    inner = [ENV, *told, PYTHON, str(CHECK), where, what, *argv]
    # the ticket from the start, for the launcher, the recipe and what they read (on EOS, they
    # are read with it), with a runtime that passes on no variable of the host's too
    given = [] if ticket is None else [ENV, f"KRB5CCNAME=FILE:{ticket}"]
    return [*container, *given, *launcher(path, cwd, inner)]


def check_container(
    name: str | None,
    container: Sequence[str],
    paths: Sequence[Path | str],
    optional: Sequence[Path | str] = (),
    ticket: Path | None = None,
) -> list[str]:
    """Raise :class:`RunError` unless the ``container`` (of the profile ``name``) starts here, has
    the system's Python (which k4opt's launcher runs on), and sees each of ``paths`` as this
    machine does, with the Kerberos ``ticket`` it is given, if any (EOS is seen with it): said
    before anything runs in it, which could say no more than that a file is not there. Returns
    those of ``optional`` it does not see, asked in the same start."""
    script = 'for p; do [ -e "$p" ] || echo "k4opt-unseen $p"; done; echo k4opt-started'
    wanted = list(dict.fromkeys(str(path) for path in [*paths, *optional]))
    this = "the container" if name is None else f"the container of profile {name!r}"
    try:
        from k4opt.execution._restart import ENV

        given = [] if ticket is None else [ENV, f"KRB5CCNAME=FILE:{ticket}"]
        done = subprocess.run(
            [*container, *given, "/bin/sh", "-c", script, "k4opt", SYSTEM_PYTHON, *wanted],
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
    spared = {str(path) for path in optional} - {str(path) for path in paths}
    missing = [path for path in unseen if path in spared]
    unseen = [path for path in unseen if path not in spared]
    if SYSTEM_PYTHON in unseen:
        raise RunError(
            f"{this} has no {SYSTEM_PYTHON}, which k4opt starts with: use an image that has it"
        )
    if missing and ticket is not None and any(p.startswith(("/eos/", "/afs/")) for p in unseen):
        # EOS and AFS are not seen without the ticket, which is in what it does not see
        raise RunError(
            f"{this} does not see this machine's /tmp, where k4opt gives it your Kerberos "
            "ticket, which EOS and AFS need: mount /tmp there (its bind or volume option, such "
            "as Apptainer's -B)"
        )
    if unseen:
        raise RunError(
            f"{this} does not see what this machine does at the same "
            "path; mount it there (its bind or volume option, such as Apptainer's -B):\n"
            + "\n".join(unseen)
        )
    return missing


def recipe_of(profile: Profile, recorded: Mapping[str, Any] | None) -> tuple[str, ...]:
    """The recipe that enters what ``profile`` runs on: the study's own (``recorded``, its
    launch), the profile's ``environment``, or the bootstrap of the build it names."""
    if recorded is not None:
        return _placement.environment_of(recorded)
    if profile.environment:
        return profile.environment
    return bootstrap(profile.software or Key4hep("nightly"), payload())


def enter(
    profile: Profile,
    args: argparse.Namespace,
    argv: Sequence[str],
    err: TextIO,
    recorded: Mapping[str, Any] | None = None,
    left: Sequence[Mapping[str, str]] = (),
) -> NoReturn:
    """Run ``k4opt ARGV`` (``args``, as :func:`~k4opt.execution.cli.argv_of` writes it) again in
    what ``profile`` runs on: under the recipe that enters it (:func:`recipe_of`), in its
    container if it names one. With a container, this process stays its parent, and runs for it
    the commands of the batch system it submits to, or of those its study may have ``left`` jobs
    on (:mod:`k4opt.execution.batch._relay`). Returns never: this process becomes that command,
    or, with a container, ends with its exit status."""
    systems = reached(profile, left)
    container = resolved_container(profile.container)
    relayed = bool(container) and bool(systems)
    recipe = recipe_of(profile, recorded)
    for commands in (recipe, profile.environment):
        if commands:
            Recipe(commands)  # refuses one that holds a secret, before any of it is written
    what = label(profile, recorded)
    directory, study = where_written(args), study_identity(args)
    if recorded is not None:  # its lines hold what the shell's variables did: never by the output
        directory = Path(recorded["environment"]["file"]).parent
    cwd = Path.cwd()
    if recorded is not None and recorded.get("cwd"):
        # where the study's recipe ran: its lines may name files from there (source ./setup.sh).
        # The command's own paths are absolute already
        cwd = Path(recorded["cwd"])
        if not cwd.is_dir():
            raise RunError(f"{cwd}, where the study's software is set up from, is not there")
    writable(directory)
    if container:
        written_in = [profile.directory] if "directory" in (profile.settings or {}) else []
        environments = _placement.environments(local_paths)
        _placement.private_on_afs([environments, _placement.here("inline").directory, *written_in])
    ticket = Ticket.of_user() if container else None
    if ticket is not None:
        ticket.prepared()  # seen in the container: checked below
    style = Style(color(err))
    if container:
        shown = " ".join(shlex.quote(word) for word in profile.container)
        lines = [
            style.bold("Running in a container") + style.dim(f" (profile {profile.name})"),
            "  " + style.cyan("container".ljust(11)) + homed(shown),
            "  " + style.cyan("software".ljust(11)) + what,
        ]
        print("\n".join(lines), file=err)
        steps = Steps(err)
        steps.apart()
        needed: list[Path | str] = [directory, CHECK, cwd]
        if study is not None:
            needed.append(study[0])
        jobs = profile_directory(profile) if profile.batch else None
        if jobs is not None:  # what the jobs are given, which the coordinator writes there
            writable(jobs)
            needed.append(jobs)
        if recorded is not None:  # where the study keeps its code, and what its jobs were given
            kept = [profile_of(recorded).directory]
            kept.append(Path(recorded["environment"]["file"]))
            if recorded.get("snapshot") is not None:
                kept.append(Path(recorded["snapshot"]["root"]))
            needed += [path for path in kept if path.exists()]
        elif profile.software is not None:
            needed += [profile.software.script, payload()]
        if relayed:  # what concerns this machine and the person, said here: not in a container
            written: list[Path | None] = []
            written += [profile_of(recorded).directory] if recorded is not None else []
            written += [jobs_directory(profile)] if profile.batch else []
            _placement.ensure_credentials(
                afs=any(str(path).startswith("/afs/") for path in written if path is not None)
            )
            if _placement.ends_with_logout():
                steps.warn(_placement.LOGOUT)
        if relayed and profile.batch:  # before anything else: its commands answer here
            steps(f"checking {profile.scheduler.title} here")
            try:
                profile.scheduler.check(profile.settings or {}, None, None)
            except BaseException:
                steps.done(ok=False)
                raise
            steps.done()
        steps("starting the container")
        try:
            # copied first: what the container is checked to see, it sees with the ticket
            copied = None if ticket is None else _copied(ticket)
            given = [] if ticket is None else [ticket.directory]
            if check_container(profile.name, container, needed, given, copied):
                if _placement.on_eos_or_afs(profile, needed):  # without it otherwise
                    raise RunError(
                        f"the container of profile {profile.name!r} does not see this machine's "
                        "/tmp, where k4opt gives it your Kerberos ticket, which EOS and AFS need: "
                        "mount /tmp there (its bind or volume option, such as Apptainer's -B)"
                    )
                if ticket is not None:
                    ticket.removed()
                ticket = copied = None
        except BaseException:
            if ticket is not None:
                ticket.removed()
            steps.done(ok=False)
            raise
        steps.done()
    else:
        copied = None
        print(style.dim(f"Setting up {what} (profile {profile.name})"), file=err)
    for stream in (sys.stdout, err):
        stream.flush()
    try:
        entry = write_entry(profile, container, study, directory)  # last: nothing refuses it now
    except BaseException:
        if ticket is not None:  # copied already: never left behind
            ticket.removed()
        raise
    try:
        if not container:
            if profile.backend == "htcondor" and not (profile.settings or {}).get("python"):
                # the Python with HTCondor's bindings, found in this shell before the software
                # is set up (whose PATH may have none), is passed on (K4OPT_HTCONDOR_PYTHON)
                _placement.bindings_python()
            command = entry_command(entry, container, recipe, directory, cwd, argv, what)
            os.execv(command[0], command)
        # a study may run longer than a ticket lasts: renewed here, where it is, and copied
        # anew for the container as it is (Ticket)
        paths = [getattr(args, "study", None), getattr(args, "output", None)]
        known = _placement.needs_ticket(profile, paths)
        _placement.keep_credentials(Steps(err).warn_amid if known else None)
        if not relayed:
            command = entry_command(
                entry, container, recipe, directory, cwd, argv, what, ticket=copied
            )
            sys.exit(supervise(command, err))
        here, there = socket.socketpair()
        with here, there:
            os.set_inheritable(there.fileno(), True)
            command = entry_command(
                entry, container, recipe, directory, cwd, argv, what, there.fileno(), copied
            )
            allowed, pythons, logs = (
                commands_of(profile, left),
                pythons_of(profile, left),
                helper_logs(),
            )
            _relay.serve(
                here,
                {
                    "slurm": lambda asked: slurm.answer(asked, allowed),
                    "htcondor": lambda asked: htcondor.answer(asked, pythons, logs),
                },
            )
            sys.exit(supervise(command, err, given=there))
    finally:
        _removed(entry)  # read and removed by now, unless it never got there
        try:
            if ticket is not None:  # first: never left behind, whatever interrupts what follows
                ticket.removed()
        finally:
            htcondor.closed_helpers()  # what answered the k4opt in the container ends with it


def _copied(ticket: Ticket) -> Path:
    """The copy of the user's ``ticket`` the container is given, made now; :class:`RunError` if
    it cannot be read (gone, or no longer readable, since it was found)."""
    try:
        return ticket.copied()
    except OSError as exc:
        ticket.removed()
        raise RunError(
            f"your Kerberos ticket ({ticket.source}) cannot be read: {exc.strerror}; log in again, "
            "then start k4opt again"
        ) from exc


RELAYED = ("slurm", "htcondor")
"""The batch systems whose commands a k4opt in a container reaches through a relay."""


class Ticket:
    """The user's Kerberos ticket, given to the k4opt a host starts in a container: a container
    need not see where the machine keeps it (lxplus: ``/run/user/UID``, which Apptainer does not
    mount), and EOS and AFS refuse what is written without it. So the host gives it a copy, in a
    directory of the user's alone on this machine's ``/tmp`` (where Kerberos keeps tickets by
    default, and which Apptainer mounts: never on AFS, where file modes protect nothing, or EOS),
    kept as the ticket is renewed, and removed at the end. Only a ticket kept in a file can be
    copied (``FILE:``, or a path); a job is given its own by its batch system."""

    REFRESH = 60.0
    """How often the copy is made again where the ticket changed, in seconds."""

    PLACE = Path("/tmp")
    """Where the directory of the copies is."""

    def __init__(self, source: Path) -> None:
        self.source = source
        self.directory = self.PLACE / f"k4opt-credentials-{os.getuid()}"
        self.copy = self.directory / f"krb5cc-{secrets.token_hex(8)}"
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._made: tuple[int, int, int] | None = None

    @classmethod
    def of_user(cls) -> Ticket | None:
        """The ticket of the user, where it is in a file, as Kerberos finds it."""
        named = os.environ.get("KRB5CCNAME") or f"FILE:/tmp/krb5cc_{os.getuid()}"
        kind, colon, place = named.partition(":")
        if colon and kind != "FILE":  # in a keyring, a KCM or a directory of tickets
            return None
        path = Path(place if colon else named)
        return cls(path) if path.is_file() else None

    def prepared(self) -> None:
        """Make the directory of the copies, unless it is there; raise :class:`RunError` for
        one that is not the user's alone (another user's, or a link), which is not written."""
        try:
            with contextlib.suppress(FileExistsError):
                os.mkdir(self.directory, 0o700)
            found = os.lstat(self.directory)
        except OSError as exc:
            raise RunError(
                f"{self.directory}, where k4opt gives the container your Kerberos ticket, cannot "
                f"be made ({exc.strerror})"
            ) from exc
        if not stat.S_ISDIR(found.st_mode) or found.st_uid != os.getuid() or found.st_mode & 0o077:
            raise RunError(
                f"{self.directory}, where k4opt gives the container your Kerberos ticket, is not "
                "a directory that only you can read: remove it, then start k4opt again"
            )

    def copied(self) -> Path:
        """The copy, made now, and kept as the ticket changes while this process runs."""
        self._made_again()
        thread = threading.Thread(target=self._keep, name="k4opt-ticket", daemon=True)
        thread.start()
        return self.copy

    def removed(self) -> None:
        with self._lock:  # not made again once it is gone
            self._stop.set()
            for path in (self.copy, self._new):
                with contextlib.suppress(OSError):
                    path.unlink()

    @property
    def _new(self) -> Path:
        return self.copy.with_name(self.copy.name + ".new")

    def _keep(self) -> None:
        while not self._stop.wait(self.REFRESH):
            with contextlib.suppress(OSError):
                self._made_again()

    def _made_again(self) -> None:
        with self._lock:
            if self._stop.is_set():
                return
            found = self.source.stat()
            # a renewal replaces the file, or rewrites it: either changes one of these
            changed = (found.st_ino, found.st_mtime_ns, found.st_size)
            if changed == self._made:
                return
            data = self.source.read_bytes()  # first: nothing is written of what cannot be read
            descriptor = os.open(self._new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                with os.fdopen(descriptor, "wb") as written:
                    written.write(data)
                os.replace(self._new, self.copy)
            except BaseException:
                with contextlib.suppress(OSError):
                    self._new.unlink()
                raise
            self._made = changed


def reached(profile: Profile, left: Sequence[Mapping[str, str]]) -> set[str]:
    """The batch systems a k4opt on ``profile`` reaches, for its jobs or those its study ``left``
    on one. Raises :class:`ProfileError` for one it cannot reach from the profile's container."""
    systems = {str(where.get("kind")) for where in left}
    systems |= {profile.backend} if profile.batch else set()
    if profile.container and systems - set(RELAYED):
        unrelayed = ", ".join(sorted(systems - set(RELAYED)))
        raise ProfileError(
            f"profile {profile.name!r} runs in a container, from which this k4opt cannot reach "
            f"{unrelayed} yet: run without a container, or on Slurm or HTCondor"
        )
    return systems


def commands_of(profile: Profile, left: Sequence[Mapping[str, str]]) -> set[str | None]:
    """The directories of Slurm's commands the relay may run them from: those the profile and
    the batch systems its study left jobs on name, and the one this machine finds (``None``)."""
    named = {(profile.settings or {}).get("commands") if profile.backend == "slurm" else None}
    named |= {where.get("commands") for where in left if where.get("kind") == "slurm"}
    return {None, *(str(each) for each in named if each is not None)}


def pythons_of(profile: Profile, left: Sequence[Mapping[str, str]]) -> set[str | None]:
    """The Pythons the relay may run HTCondor's helper with: the profile's (``None``: the one
    found on this machine), and those the schedds its study left jobs on were reached with."""
    named: set[str | None] = set()
    if profile.backend == "htcondor":
        python = (profile.settings or {}).get("python")
        named.add(None if python is None else str(python))
    named |= {where.get("python") for where in left if where.get("kind") == "htcondor"}
    return named


def helper_logs() -> Path:
    """Where the helpers the relay runs here write their logs: this machine's own place for
    them, whatever the k4opt in the container names (a home of its own)."""
    return Path(os.path.expanduser("~/.cache/k4opt/htcondor"))


def try_container(command: str) -> list[str]:
    """Run k4opt on Key4hep's nightly in the container ``command`` starts, as a study on a profile
    that names it would, and end at once: what ``setup.sh --container`` shows. Raises
    :class:`RunError` or :class:`ProfileError` saying what would keep a study from running; what
    a study there would do without is returned, to be said: what ``strace`` records
    (:func:`unobserved`), batch jobs (:func:`check_relay`)."""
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
    why = unobserved(container, recipe, directory)
    lacking = [] if why is None else [why]
    try:
        check_relay(container, recipe, directory)
    except RunError as exc:
        lacking.append(str(exc))
    return lacking


IMAGE = "ghcr.io/key4hep/key4hep-images/alma9"
"""An image that has all a study needs of one: Key4hep's own, which the documentation names."""

OBSERVE_CHECK = (
    "from k4opt.program import unobservable\n"
    "why = unobservable('files')\n"
    "print('k4opt-observed:' + ' '.join((why or '').split()))\n"
)


def unobserved(container: Sequence[str], recipe: Path, directory: Path) -> str | None:
    """What a study goes without in ``container`` where no ``strace`` there records the files a
    stage reads (none is installed, or it may not trace: :func:`k4opt.program.unobservable`), for
    a person; ``None`` only if the check ran there and found that one does. A check that did not
    run to its end is said as such: it tells neither."""
    from k4opt.execution._restart import PYTHON

    try:
        done = subprocess.run(
            [*container, *launcher(recipe, directory, [PYTHON, "-c", OBSERVE_CHECK])],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=START_WAIT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return f"{_UNCHECKED}: it did not answer within {START_WAIT / 60:g} min"
    except OSError as exc:
        return f"{_UNCHECKED}: {exc}"
    marked = "k4opt-observed:"  # the recipe may print lines of its own
    said = [line for line in done.stdout.splitlines() if line.startswith(marked)]
    if done.returncode != 0 or not said:
        last = done.stderr.strip().splitlines()[-1:]
        return f"{_UNCHECKED}: {last[0] if last else f'it ended with status {done.returncode}'}"
    why = said[-1].removeprefix(marked).strip()
    if not why:
        return None
    return (
        f"in the container, {why}: other studies cannot reuse the simulations made there, and a "
        "study whose parameters set values in files needs --observe libraries (or none)"
        + (f" ({IMAGE} is an image with strace)" if "not installed" in why else "")
    )


_UNCHECKED = "whether strace works in the container could not be checked"


RELAY_CHECK = (
    "import os, socket\n"
    "s = socket.socket(fileno=int(os.environ['K4OPT_RELAY']))\n"
    "s.sendall(b'k4opt-relay\\n')\n"
)


def check_relay(container: Sequence[str], recipe: Path, directory: Path) -> None:
    """Raise :class:`RunError` unless a socket this process passes reaches the software's Python
    in ``container``, through the launcher and ``recipe``, as the relay a k4opt there submits
    batch jobs through (:mod:`k4opt.execution.batch._relay`)."""
    from k4opt.execution._restart import ENV, PYTHON

    deadline = time.monotonic() + START_WAIT  # for all of it: the answer, the end, the cleanup
    here, there = socket.socketpair()
    with here, there, tempfile.TemporaryFile() as errors:  # a file: no pipe it could fill
        inner = [ENV, f"{RELAY}={there.fileno()}", PYTHON, "-c", RELAY_CHECK]
        process = subprocess.Popen(
            [*container, *launcher(recipe, directory, inner)],
            pass_fds=(there.fileno(),),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=errors,
            start_new_session=True,  # stopped as a whole if it does not end in time
        )
        there.close()
        said = b""
        late = False
        try:
            with contextlib.suppress(OSError):
                while not said.endswith(b"\n"):
                    here.settimeout(max(deadline - time.monotonic(), 0.001))
                    chunk = here.recv(64)
                    if not chunk:
                        break
                    said += chunk
            process.wait(timeout=max(deadline - time.monotonic(), 0.001))
        except subprocess.TimeoutExpired:
            late = True
        except BaseException:  # Ctrl-C: it is in a session of its own, which it does not reach
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            raise
        if late:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        errors.seek(0)
        stderr = errors.read()
    said_last = stderr.decode(errors="replace").strip().splitlines()[-3:]
    why: list[str] | None = said_last
    if late:
        why = [f"it did not end within {START_WAIT / 60:g} min", *said_last]
    elif process.returncode != 0:
        why = [f"it ended with status {process.returncode}", *said_last]
    elif said == b"k4opt-relay\n":
        why = None
    if why is not None:  # a socket that arrived, in a container that then failed, is no pass
        raise RunError(
            "the container does not pass on what k4opt gives it to reach the batch system (an "
            "inherited socket): batch jobs cannot be submitted from it, studies on this machine "
            "can" + (f"\n{chr(10).join(why)}" if why else "")
        )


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
            _settings_from(told["settings"]),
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
