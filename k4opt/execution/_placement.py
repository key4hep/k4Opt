"""Internal: what a command settles before it runs, on this machine or on a batch profile, so that
nothing has to be set up by hand.

A batch profile may say nothing but that it is one (the built-in ``condor``, ``slurm``). What a
batch of its jobs needs is then settled from where the command is given, said, and kept:

* the **environment** its jobs run in: the one of this shell, with its Python code from copies
  (:mod:`k4opt.execution._environment`), and a ``HOME`` the batch system's machines have, where
  this machine's is a disk of its own;
* **where the batch system writes** what it keeps of each job: a directory of k4opt's own
  below that ``HOME`` (:attr:`~k4opt.execution.batch.Scheduler.defaults`);
* **how long a job may run**, which nothing can tell from a study: asked for
  (:func:`asked_runtime`), never assumed;
* **a copy of the code** (:mod:`k4opt.execution._snapshot`), beside the study's output, which the
  batch system's machines must see anyway.

All of it is printed before anything is submitted (:func:`described`): what runs is what the
lines say. It is written down as a *launch* (:func:`write_launch`), which the command started
again under the recipe reads in place of settling anything again (the environment it would
settle from is no longer the shell's), and which a study keeps (``launch.json``), so that a
resume runs on what the study was started with. A launch names the environment, never a value of
it: others may read a study, and a variable may hold anything. The values are in a file of the
person's own (:func:`keep_environment`).
"""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import pwd
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple, TextIO

import k4opt
from k4opt.auth.key import offered
from k4opt.execution import _environment, _kerberos, _snapshot
from k4opt.execution._builds import CHECKOUTS
from k4opt.execution._environment import Bar, Frozen, Unreachable
from k4opt.execution._where import Workers
from k4opt.execution.batch import Batch, kinds
from k4opt.execution.errors import RunError
from k4opt.execution.profiles import (
    BUILT_IN,
    LOCAL,
    SESSIONS,
    Profile,
    ProfileError,
    duration,
    runtime_seconds,
)
from k4opt.jsonio import publish
from k4opt.jsonio import replace as replace_file
from k4opt.revision import Checkout, GitInfo, checkout_of
from k4opt.software import overlays
from k4opt.terminal import Steps, Style, color, homed, interactive, step_done
from k4opt.workspace import ROOT_MARKER

LAUNCH = "K4OPT_LAUNCH"
"""The environment variable that names the launch of a k4opt started again under a recipe."""

SCHEMA = "k4opt.launch/1"

SNAPSHOTS = Path(".k4opt") / "snapshots"
"""Where the copies of what studies run are kept, below the directory their outputs are in."""

HOMES = ("/afs/cern.ch/user/{initial}/{user}",)
"""Where sites keep a user's home on a filesystem every machine mounts, tried where this
machine's own is a disk of its own: ``{user}`` is the account, ``{initial}`` its first letter."""

CHOICES = (20 * 60, 3600, 2 * 3600, 8 * 3600, 86400, 3 * 86400, 7 * 86400)
"""The run times a person is offered, in seconds (also CERN's job flavours, named beside them on
HTCondor)."""

ENVIRONMENTS = Path("k4opt") / "environments"
"""Where the environments studies were started in are kept, in the user's configuration directory:
beside the profiles, not in a cache, which people empty: a study without its environment cannot
resume."""


@dataclass(frozen=True, slots=True)
class Copied:
    """The copy of what a study runs: the directory ``root`` its parts are in, the names of its
    ``workspace`` part and of those of its ``software`` (none where a profile sets that up), the
    workspace it was taken from (``origin``), how many files and bytes each of the two holds, the
    files of the workspace that were ``left`` out as ones that hold credentials, by their names,
    what git said of what was copied (``checkouts``, by the directory of the copy below ``root``),
    where the software lies that stays in place, not copied (``kept``), what the copies of local
    builds, of directories of modules and of k4opt were made from (``originals``, by the directory
    of the copy below ``root``), and, as it is made, the environment of the ``software``."""

    root: Path
    workspace: str
    software: tuple[str, ...]
    origin: Path
    counts: Mapping[str, tuple[int, int]]
    left: tuple[str, ...] = ()
    checkouts: Mapping[str, Checkout] = field(default_factory=dict)
    kept: tuple[str, ...] = ()
    originals: Mapping[str, str] = field(default_factory=dict)
    frozen: Frozen | None = None

    def why(self, path: str) -> str:
        """Why the software in ``path`` is ``kept``, to follow what is said of it; nothing where
        that is not known (a resume)."""
        reason = "" if self.frozen is None else self.frozen.why.get(path, "")
        return f" ({reason})" if reason else ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "root": str(self.root),
            "workspace": self.workspace,
            "software": list(self.software),
            "origin": str(self.origin),
            "checkouts": {name: said.to_dict() for name, said in self.checkouts.items()},
            "kept": list(self.kept),
            "originals": dict(self.originals),
        }


# --- what a profile leaves unsaid


def seen_as(path: Path, unreachable: Unreachable) -> Path:
    """``path`` (absolute) as the batch system's machines see it: as it is written, or, where only
    a link on its way lies on a disk of this machine (a site's ``/homes`` that leads to a shared
    filesystem), where it leads, which needs no link there. As it is written if they see
    neither."""
    if not unreachable([path]):
        return path
    leads = Path(os.path.realpath(path))
    return path if unreachable([leads]) else leads


def shared_home(unreachable: Unreachable) -> Path:
    """The home directory the jobs have: this process's, if the batch system's machines see it
    (:func:`seen_as`); otherwise the first there is of the sites' conventions (:data:`HOMES`).
    Raises :class:`~k4opt.execution.profiles.ProfileError` if none is found."""
    home = seen_as(Path(os.path.expanduser("~")), unreachable)
    if not unreachable([home]):
        return home
    user = pwd.getpwuid(os.getuid()).pw_name
    for pattern in HOMES:
        candidate = Path(pattern.format(user=user, initial=user[:1]))
        if candidate.is_dir() and not unreachable([candidate]):
            return candidate
    raise ProfileError(
        f"your home directory, {home}, is on a disk of this machine, which the batch machines do "
        "not see; start k4opt with a directory of yours that they see as HOME: HOME=/shared/path "
        "k4opt ... (by default, your profiles are then read from its .config/k4opt/profiles.yaml)"
    )


def settled(
    profile: Profile,
    *,
    unreachable: Unreachable | None = None,
    frozen: Frozen | None = None,
) -> Profile:
    """``profile`` with what it leaves unsaid settled from this process's environment: its
    ``environment`` (the one ``frozen``, once its copies were made) and the directory its batch
    system writes in; and, first, ``HOME``, where its lines do not set it: the home the jobs have,
    so that the coordinator and every job read the same files from it (``~/.rootrc``, what a program
    finds there). How long a job may run is not settled here. Raises
    :class:`~k4opt.execution.profiles.ProfileError` where the environment says too little."""
    if unreachable is None:
        from k4opt.execution.batch._mounts import local_paths

        unreachable = local_paths
    settings = dict(profile.settings or {})
    environment = list(profile.environment)
    homed = any(line.startswith("export HOME=") for line in environment)
    if not environment or "directory" not in settings or not homed:
        home = shared_home(unreachable)
        if not environment:
            if not os.environ.get("KEY4HEP_STACK"):
                raise ProfileError(
                    "no Key4hep stack is set up in this shell (KEY4HEP_STACK is not set), which "
                    "the jobs would run on: source the stack first, or say it in a profile "
                    "(environment: [...])"
                )
            environment = [] if frozen is None else list(frozen.lines)
        if not homed:
            environment = [f"export HOME={shlex.quote(str(home))}", *environment]
        if "directory" not in settings:
            defaults = profile.scheduler.defaults(home)
            settings |= {key: value for key, value in defaults.items() if key not in settings}
    return replace(profile, environment=tuple(environment), settings=settings)


def resumed(
    before: Profile, now: Profile, *, runtime: int | None = None, memory: int | None = None
) -> Profile:
    """The profile a study started on ``before`` resumes on, asked to run on ``now`` (settled):
    what its jobs run as it was started (the environment, the copy of its code) and what they
    are given (memory, disk, how long one may run) as then, but the ``runtime`` and ``memory``
    the command line gives now and the disk ``now`` gives, which a resume may raise (none is
    part of what is computed). How long a job may run is carried over in seconds to another
    kind of batch system, or taken from ``now`` where nothing said it then (the result may still
    say nothing: :attr:`~Profile.limited` tells). Where and how they are submitted (the
    batch system, the directory, the site's settings, retries and clocks) as ``now`` says. The
    jobs left on the batch system the study submitted to before are found by the study's own
    record (``schedulers.json``), whatever it runs on now."""
    assert before.settings is not None
    assert now.settings is not None
    settings = dict(now.settings)
    if not before.batch:  # started on this machine: nothing was said of jobs
        return replace(
            now,
            environment=before.environment,
            memory=now.memory if memory is None else memory,
            runtime=now.runtime if runtime is None else runtime,
        )
    if before.backend == now.backend:  # what of its settings says how long a job may run: as then
        limits = now.scheduler.limits
        settings = {key: value for key, value in settings.items() if key not in limits}
        settings |= {key: value for key, value in before.settings.items() if key in limits}
        then = before.runtime
    else:  # on another kind of batch system: what its settings allowed then, in seconds
        then = before.runtime
        if then is None:
            then = before.scheduler.runtime(before.settings)
        if then is None:  # nothing to carry over: as the profile it resumes on says it
            then = now.runtime
    return replace(
        now,
        environment=before.environment,
        staging=before.staging,
        memory=memory if memory is not None else before.memory,
        disk=now.disk if now.disk is not None else before.disk,
        runtime=runtime if runtime is not None else then,
        settings=settings,
    )


def here(workers: Workers) -> Profile:
    """The profile a command runs on on this machine with ``workers``, but its environment: what
    k4opt writes to start itself again is kept in the user's cache."""
    cache = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    directory = Path(os.path.abspath(cache)) / "k4opt" / "local"
    assert not isinstance(workers, Batch)
    return Profile(LOCAL, workers=workers, settings={"directory": directory})


def check_seen(
    output: Path, snapshot: Mapping[str, Any], environment: Sequence[str], unreachable: Unreachable
) -> None:
    """Raise :class:`RunError` if a study started on this machine cannot go on as jobs: the batch
    machines do not see its ``output``, its copies (its launch's ``snapshot``), the Python code
    that was not copied, or what else its ``environment`` leads to."""
    from k4opt.software.overlays import is_local, role_of

    used = [(str(output), "its output"), (snapshot["root"], "its copies")]
    used += [(path, "not copied") for path in snapshot["kept"]]
    for name, value in exported(environment).items():
        if name in ("HOME", "KEY4HEP_STACK", *CHECKOUTS) or role_of(name) is not None:
            entries = re.split(r"[:\s]+", value) if name == "LD_PRELOAD" else value.split(":")
            used += [(entry, name) for entry in entries if is_local(entry)]
    for path, what in used:
        if unreachable([Path(path)]):
            raise RunError(
                f"the study was started on this machine and uses {path} ({what}), which the "
                "batch machines do not see: go on with it here (--on local), or start "
                "it again with another --output"
            )


def exported(environment: Sequence[str]) -> dict[str, str]:
    """The variables the lines of a frozen ``environment`` set."""
    lines = (shlex.split(line)[1].partition("=") for line in environment)
    return {name: value for name, _, value in lines}


def environments(unreachable: Unreachable) -> Path | None:
    """The directory the environments of studies are kept in, where every machine a study may be
    resumed on sees it: in ``$XDG_CONFIG_HOME``, or in ``.config`` of the home the jobs have
    (:func:`shared_home`); ``None`` if there is none."""
    given = os.environ.get("XDG_CONFIG_HOME")
    if given and not unreachable([Path(given)]):
        return Path(os.path.abspath(given)) / ENVIRONMENTS
    try:
        return shared_home(unreachable) / ".config" / ENVIRONMENTS
    except ProfileError:
        return None


def keep_environment(profile: Profile, unreachable: Unreachable) -> dict[str, Any]:
    """Keep the environment of ``profile`` for as long as a study may be resumed, in a file its
    owner alone can read, and return how a launch names it: the ``file``, its SHA-256 and the names
    of the ``variables`` it sets. Without a home the jobs have, it is kept where the profile keeps
    what its jobs are given."""
    directory = environments(unreachable) or profile.directory
    text = json.dumps(list(profile.environment), indent=1) + "\n"
    sha256 = hashlib.sha256(text.encode()).hexdigest()
    private(directory)
    path = directory / f"environment-{sha256[:16]}.json"
    try:
        try:
            publish(path, text, private=True)
        except FileExistsError:  # the same environment, unless someone changed the file
            if path.read_bytes() != text.encode():
                replace_file(path, text, private=True)
    except OSError as exc:
        raise RunError(_unwritable(directory, exc)) from None
    names = [found[1] for line in profile.environment if (found := _EXPORT.match(line))]
    return {"file": str(path), "sha256": sha256, "variables": sorted(set(names))}


_EXPORT = re.compile(r"export\s+([A-Za-z_]\w*)=")


def environment_of(launch: Mapping[str, Any]) -> tuple[str, ...]:
    """The lines of the environment a ``launch`` names (:func:`keep_environment`). Raises
    :class:`RunError` if its file is gone, or is not the one that was kept."""
    kept = launch["environment"]
    try:
        text = Path(kept["file"]).read_text(encoding="utf-8")
    except OSError as exc:
        raise RunError(
            f"{kept['file']}, which holds the environment the study was started in, cannot be "
            f"read: {exc.strerror or exc}. Only the user who started the study can go on with it, "
            "while that file is there. Without it, start the study again with another --output"
        ) from None
    if hashlib.sha256(text.encode()).hexdigest() != kept["sha256"]:
        raise RunError(
            f"{kept['file']}, which holds the environment the study was started in, was changed "
            "since. Start the study again with another --output"
        )
    return tuple(str(line) for line in json.loads(text))


def private(directory: Path) -> None:
    """Make ``directory``, for files with values of variables, or raise :class:`RunError` if it
    cannot be written, or if others can read what is in it: on AFS, the access list of a directory
    says who can, whatever the mode of a file is. Where nothing can tell (a container without
    ``fs``), the host did (:func:`private_on_afs`)."""
    writable(directory)
    if not os.path.realpath(directory).startswith("/afs/"):
        return
    try:
        listed = subprocess.run(
            ["fs", "listacl", str(directory)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return
    try:
        user = pwd.getpwuid(os.getuid()).pw_name
    except KeyError:  # a container that does not know the user
        user = os.environ.get("USER", "")
        if not user:  # nothing tells the user's own rights from another's
            return
    mine = (user, "system:administrators")
    normal = listed.partition("Normal rights:")[2].partition("Negative rights:")[0]
    given = [line.rpartition(" ") for line in map(str.strip, normal.splitlines())]
    others = [who for who, _, rights in given if "r" in rights and who and who not in mine]
    if others:
        raise RunError(
            f"{directory} can be read by {', '.join(others)}, and k4opt keeps the values of your "
            "environment variables there. Make it yours alone, then start k4opt again:\n"
            f"fs setacl {shlex.quote(str(directory))} "
            + " ".join(f"{shlex.quote(name)} none" for name in others)
        )


def private_on_afs(directories: Iterable[Path | None]) -> None:
    """:func:`private` for those of ``directories`` that are on AFS: before a container is started,
    in which k4opt writes there and nothing may tell who can read it."""
    for directory in directories:
        if directory is not None and os.path.realpath(directory).startswith("/afs/"):
            private(directory)


# --- where jobs are submitted from


def container() -> str | None:
    """The name of the container this process runs in, if its environment says it runs in one
    (Apptainer, Singularity)."""
    for kind, name in (
        ("Apptainer", "APPTAINER_CONTAINER"),
        ("Singularity", "SINGULARITY_CONTAINER"),
    ):
        if os.environ.get(name):
            return kind
    return None


_PROBE = (
    "import importlib.util, sys\n"
    "if importlib.util.find_spec('htcondor2') is None: sys.exit(3)\n"
    "import htcondor2\n"
)


CANDIDATES = ("{k4opt}", "{path}", "/usr/bin/python3")
"""Where the Python with HTCondor's bindings is looked for, in order, when a profile names none:
the one that runs k4opt, the first ``python3`` on ``PATH``, and the system's (CERN installs the
bindings as the system's packages)."""

_BINDINGS: list[str | None] = []

FOUND_PYTHON = "K4OPT_HTCONDOR_PYTHON"
"""The environment variable that names the Python with HTCondor's bindings that the shell a
k4opt was started from found (:func:`bindings_python`), for the k4opt it becomes under its
software's recipe: its ``PATH`` and its own Python may have none. Never compared."""


def bindings_python() -> str | None:
    """The Python of this machine that has HTCondor's bindings (``htcondor2``): the first of
    :data:`CANDIDATES` whose bindings load, in the environment the helper is given, by its
    absolute path. Where none does, the first that has bindings that fail (they cannot read
    HTCondor's configuration, or do not load at all), which :func:`check_submitter` then says
    what is wrong with; ``None`` if none has any. Looked for once, and first the one the shell
    this k4opt was started from found (:data:`FOUND_PYTHON`)."""
    if not _BINDINGS:
        working = failing = None
        told = os.environ.get(FOUND_PYTHON)
        for candidate in [*([told] if told else []), *candidates()]:
            code, _ = _probed(candidate)
            if code == 0:
                working = candidate
                break
            if code not in (None, 3) and failing is None:  # 3: no bindings
                failing = candidate
        _BINDINGS.append(working or failing)
    return _BINDINGS[0]


def _probed(python: str) -> tuple[int | None, list[str]]:
    """How ``python`` answers :data:`_PROBE` in the environment HTCondor's helper is given (a
    stack's ``LD_LIBRARY_PATH`` can break the system's bindings), and what it said of it;
    ``None`` if it does not run, or not in time."""
    from k4opt.execution.batch.htcondor import helper_environment

    try:
        done = subprocess.run(
            [python, "-I", "-c", _PROBE],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            env=helper_environment(),
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, [str(exc)]
    return done.returncode, done.stderr.strip().splitlines()


def candidates() -> list[str]:
    """:data:`CANDIDATES` as they are on this machine, each once."""
    named = {"{k4opt}": sys.executable, "{path}": shutil.which("python3") or ""}
    found = [os.path.abspath(named.get(each, each)) for each in CANDIDATES if named.get(each, each)]
    return list(dict.fromkeys(found))


def check_submitter(python: str | None) -> None:
    """Raise :class:`RunError` unless HTCondor can be used from here with ``python`` (``None``:
    no Python here has HTCondor's bindings, :func:`bindings_python`): asked before anything else
    is, since nothing can be submitted otherwise. Says which it is: no bindings (the usual reason
    is a shell inside a container), or bindings that cannot read HTCondor's configuration, which
    at CERN needs a valid Kerberos ticket. Asked as the helper runs."""
    code, said = (3, []) if python is None else _probed(python)
    if code is None:  # it does not run at all, or not in time: what it is, not "no bindings"
        raise RunError(
            f"{python}, which runs HTCondor's helper, does not run here "
            f"({said[-1] if said else 'no reason given'}); name one that does in a profile "
            "(htcondor: {python: ...})"
        )
    lacking = (
        "no Python here has HTCondor bindings"
        if python is None
        else (f"{python} has no HTCondor bindings")
    )
    if code == 0:
        return
    if code != 3:  # the bindings are there, and could not be loaded
        why = next((line.strip() for line in said if "ERROR" in line), said[-1] if said else "")
        said_so = f"HTCondor cannot be used from here: {why or 'it did not say why'}"
        if not _no_ticket():
            raise RunError(said_so)
        if any("Unauthorized 401" in line for line in said):  # the ticket: what it says is no help
            raise RunError(no_ticket("HTCondor, EOS and AFS need"))
        raise RunError(f"{said_so}\n{no_ticket('HTCondor may need')}")
    inside = container()
    if inside is not None:
        raise RunError(
            f"this shell runs inside a container ({inside}), from which HTCondor jobs cannot be "
            f"submitted ({lacking.replace(' here ', ' there ')}"
            f"{'' if python is None else ' there'}, and EOS and AFS may not be mounted); leave the "
            "container and start k4opt on the machine itself"
        )
    raise RunError(
        f"HTCondor jobs cannot be submitted from here: {lacking} "
        "(htcondor2); start k4opt on a machine that submits to HTCondor (at CERN: lxplus), or "
        "name the Python that has them in a profile (htcondor: {python: ...})"
    )


def _no_ticket() -> bool:
    """Whether Kerberos is used here and holds no valid ticket (``klist -s``); ``False`` where
    there is no Kerberos to ask."""
    try:
        return subprocess.run(["klist", "-s"], check=False, timeout=30).returncode != 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# --- what the environment derives from where it runs


def context_variables(lines: Sequence[str], scratch: Path, *, cwd: Path) -> list[str]:
    """The variables whose value the environment ``lines`` sets up from where it runs: those that
    differ when it is set up twice in the working directory ``cwd``, where the command and its
    jobs set it up (a relative path of a line is read from there), from another ``HOME`` and
    temporary directory (each a new directory below ``scratch``). A job runs where those differ
    from the coordinator's (its own scratch directory, the home of the batch system's machines),
    and a setup that reads them (the Key4hep stack sets ``JULIA_PROJECT=$HOME/...``) would set
    up, by their value alone, what would refuse every job. Raises :class:`RunError` if
    ``lines`` fail, or if one of them is not known to leave what a study computes as it is
    (:data:`~k4opt.software.identity.CONTEXTUAL`): left out, it would not be compared."""
    from k4opt.software.identity import CONTEXTUAL, compared_variables
    from k4opt.software.recipe import Recipe, launcher

    recipe = Recipe(tuple(lines)).write(scratch)
    found: list[dict[str, str]] = []
    for side in ("a", "b"):
        place = scratch / f"context-{side}-{secrets.token_hex(4)}"
        for directory in ("home", "tmp"):
            (place / directory).mkdir(parents=True)
        env = {
            **{name: value for name, value in os.environ.items() if name != "HOME"},
            "HOME": str(place / "home"),
            "TMPDIR": str(place / "tmp"),
        }
        try:
            done = subprocess.run(
                launcher(recipe, cwd, ["/usr/bin/env", "-0"]),
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=600,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise RunError("the environment takes more than 600 s to set up here") from None
        finally:
            shutil.rmtree(place, ignore_errors=True)
        if done.returncode != 0:
            said = done.stderr.decode(errors="replace").strip().splitlines()
            raise RunError(
                "the environment cannot be set up here: "
                + (said[-1].removeprefix("k4opt: ") if said else f"exit {done.returncode}")
            )
        pairs = (item.partition("=") for item in done.stdout.decode(errors="replace").split("\0"))
        found.append(compared_variables({name: value for name, _, value in pairs if name}))
    first, second = found
    names = sorted(name for name in {*first, *second} if first.get(name) != second.get(name))
    unknown = [name for name in names if name not in CONTEXTUAL]
    if unknown:  # left out, what a job reads through it would be compared no more
        raise RunError(
            f"the environment sets up {', '.join(unknown)} from where it runs (HOME or the "
            "temporary directory), so the jobs could read other code or data "
            "than this machine; set it up from absolute paths, in a profile (environment: [...])"
        )
    return names


def with_context(lines: Sequence[str], scratch: Path, *, cwd: Path) -> tuple[str, ...]:
    """``lines`` with, at their end, the line that names the variables they derive from where
    they run (:func:`context_variables`, set up in ``cwd``), if any: the coordinator and its
    jobs then leave the same ones out of what they compare."""
    from k4opt.software.identity import CONTEXT

    kept = [line for line in lines if not line.startswith(f"export {CONTEXT}=")]
    names = context_variables(
        kept, scratch, cwd=cwd
    )  # found anew, not as an earlier finding left it
    if not names:
        return tuple(kept)
    return (*kept, f"export {CONTEXT}={shlex.quote(' '.join(names))}")


# --- credentials and the session the command runs in


def _run(command: Sequence[str]) -> int | None:
    """The exit status of ``command``, ``None`` if it is not there or does not end in time."""
    try:
        return subprocess.run(
            list(command), stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=False
        ).returncode
    except (OSError, subprocess.TimeoutExpired):
        return None


def kerberos() -> bool | None:
    """Whether this machine uses Kerberos and holds a valid ticket (``None``: no Kerberos)."""
    status = _run(["klist", "-s"])
    return None if status is None else status == 0


def ensure_credentials(afs: bool) -> None:
    """Have what the files k4opt writes on AFS (``afs``) need of the user's credentials: a valid
    Kerberos ticket (only a person can make one: :class:`RunError` says how) and a token
    for AFS, made from the ticket (``aklog``) if there is none. Nothing where nothing is on AFS:
    what the jobs themselves need is their batch system's to check
    (:attr:`~k4opt.execution.batch.Scheduler.check`)."""
    if not afs:
        return
    if kerberos() is False:
        raise RunError(no_ticket("AFS needs"))
    if _run(["tokens"]) is not None and not _has_token():
        _run(["aklog"])  # an AFS token from the ticket: nothing to type


def _has_token() -> bool:
    try:
        done = subprocess.run(["tokens"], capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return True  # cannot say: what writes on AFS says it then
    # a token that expired is listed too, "[>> Expired <<]": none
    return any(
        ("AFS ID" in line or "tokens for afs" in line.lower()) and "expired" not in line.lower()
        for line in done.stdout.splitlines()
    )


RENEW_EVERY = 4 * 3600.0
"""Seconds between two renewals of the credentials of a running study."""


def keep_credentials(
    warn: Callable[[str], None] | None, every: float = RENEW_EVERY
) -> threading.Thread | None:
    """Renew, every ``every`` seconds while this process runs, the Kerberos ticket (as long as it
    may be renewed) and the AFS token made from it, so that a study that runs longer than a
    ticket lasts goes on; ``warn`` is told once of each ticket that ends within a day and is not
    renewed beyond: not at first, which was said as the study started (:func:`said_ticket`).
    ``None`` for a study not known to need one (:func:`needs_ticket`), whose ticket is renewed all
    the same: what it reads elsewhere (its software, the files of its samples) may.
    Nothing where there is no valid ticket to renew (none is used there), or where ``k5start``
    keeps it valid (:mod:`k4opt.execution._kerberos`)."""
    if _kerberos.managed() or kerberos() is not True:
        return None

    def renew() -> None:
        warned: float | None = None  # when the last ticket said to end does
        for turn in itertools.count():
            if turn:  # at once at first: a ticket with less than ``every`` left is renewed
                time.sleep(every)
            _run(["kinit", "-R"])
            _run(["aklog"])
            ends = _ticket_end()
            if ends is None or (ends.renewable and ends.at - time.time() >= 86400):
                continue
            if warned is not None and abs(ends.at - warned) < 3600:
                continue
            warned = ends.at
            if turn and warn is not None:
                said = f"The study stops when your Kerberos ticket ends: {_day(ends.at)}"
                todo = "To go on after that, stop it, run this, and start it again:"
                warn(f"{said}\n{todo}\nk4opt auth setup" if offered() else said)

    thread = threading.Thread(target=renew, name="k4opt-credentials", daemon=True)
    thread.start()
    return thread


def no_ticket(need: str) -> str:
    """What is said where there is no valid Kerberos ticket, which ``need`` it ("AFS needs")."""
    said = f"You have no valid Kerberos ticket, which {need}"
    if offered():
        return f"{said}\nTo have k4opt get one for every study, run once:\nk4opt auth setup"
    return f"{said}\nGet one, then start k4opt again:\nkinit"


def jobs_directory(profile: Profile) -> Path | None:
    """Where a batch profile keeps what its jobs are given: its own, or the one that would be
    settled for it here (in the shared home), if there is one."""
    named = profile_directory(profile)
    if named is not None:
        return named
    from k4opt.execution.batch._mounts import local_paths

    try:
        home = shared_home(local_paths)
    except ProfileError:
        return None
    found = profile.scheduler.defaults(home).get("directory")
    return None if found is None else Path(found)


def profile_directory(profile: Profile) -> Path | None:
    """Where a batch profile keeps what its jobs are given, if it says (else it is settled in the
    container, from the home seen there)."""
    named = (profile.settings or {}).get("directory")
    return None if named is None else Path(named)


def on_eos_or_afs(profile: Profile, paths: Sequence[Path | str]) -> bool:
    """Whether one of ``paths``, or the directory of the jobs of ``profile`` (the one that would be
    settled unless the profile names it), is on EOS or AFS, which need a Kerberos ticket."""
    reached = [*paths, *([jobs_directory(profile)] if profile.batch else [])]
    return any(
        os.path.realpath(os.path.expanduser(path)).startswith(("/eos/", "/afs/"))
        for path in reached
        if path is not None
    )


def _jobs_need(profile: Profile) -> bool:
    """Whether the jobs of ``profile`` are given the user's Kerberos ticket: HTCondor's are."""
    return profile.backend == "htcondor" and bool((profile.settings or {}).get("credential", True))


def needs_ticket(profile: Profile, paths: Sequence[str | None]) -> bool:
    """Whether a study on ``profile`` lasts only as long as the user's Kerberos ticket: it needs
    one for HTCondor's jobs, or for what is on EOS or AFS of ``paths`` (its file, its output) and
    the directory of its jobs, and no ``k5start`` keeps it valid."""
    if _kerberos.managed():
        return False
    given = [path for path in paths if path is not None]
    return _jobs_need(profile) or on_eos_or_afs(profile, given)


def said_ticket(steps: Steps, profile: Profile) -> None:
    """Say, as a study that needs it starts (:func:`needs_ticket`), when the user's Kerberos ticket
    ends, or that there is none; nothing where there is no Kerberos. Where HTCondor, or the
    directory of the jobs on AFS, needs one and there is none, that is refused as they are checked
    (:func:`ensure_credentials`)."""
    valid = kerberos()
    refused = _jobs_need(profile) or (
        profile.batch and str(jobs_directory(profile)).startswith("/afs/")
    )
    if valid is False and not refused:
        steps.warn(no_ticket("EOS and AFS need"))
    ends = _ticket_end() if valid else None
    if ends is not None:
        said = f"The study stops when your Kerberos ticket ends: {_day(ends.at)}"
        todo = "To have k4opt renew it for every study, run once:\nk4opt auth setup"
        steps.warn(f"{said}\n{todo}" if offered() else said)


def _day(at: float) -> str:
    return time.strftime("%d %b %H:%M", time.localtime(at))


class TicketEnd(NamedTuple):
    """When the Kerberos ticket ends for good (seconds since the epoch): until when it may be
    renewed, if it is ``renewable``, else when it expires."""

    at: float
    renewable: bool


def _ticket_end() -> TicketEnd | None:
    """When the user's ticket ends, if ``klist`` says: that of the ticket the others are made
    from (``krbtgt/``), whatever is listed of the others."""
    try:
        done = subprocess.run(
            ["klist"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
            env={**os.environ, "LC_ALL": "C"},  # its dates as they are parsed below
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    expires = renews = None
    granting = False  # whether the line is of the ticket the others are made from
    for line in done.stdout.splitlines():
        words = line.split()
        if len(words) >= 5 and "@" in words[4]:  # a ticket: from, until, what it is for
            granting = words[4].startswith("krbtgt/") and expires is None
            if granting:
                expires = _klist_time(f"{words[2]} {words[3]}")
        elif granting and "renew until" in line:
            renews = _klist_time(line.split("renew until", 1)[1])
    if renews is not None:
        return TicketEnd(renews, True)
    return None if expires is None else TicketEnd(expires, False)


def _klist_time(text: str) -> float | None:
    """The time ``klist`` writes as ``text`` (what may follow it, the ticket's flags, aside)."""
    said = " ".join(text.split(",")[0].split())
    for form in ("%m/%d/%Y %H:%M:%S", "%m/%d/%y %H:%M:%S"):
        try:
            return time.mktime(time.strptime(said, form))
        except ValueError:
            continue
    return None


LOGOUT = (
    "The study stops when you log out\n"
    "To keep it running, start it in a tmux of its own:\n"
    "loginctl enable-linger && systemd-run --scope --user tmux -L k4opt new -A -s study"
)
"""What is said to a person whose command :func:`ends_with_logout`. The ``tmux`` is one of its own
(``-L``): a new session of one that runs already would be where that was started, in the login
session as a rule, and end with it."""

LINGER = Path("/var/lib/systemd/linger")
"""Where systemd keeps, as a file of their name each, the users whose processes outlive their
last login (``loginctl enable-linger``)."""


def ends_with_logout() -> bool:
    """Whether this process ends as the person logs out: it belongs to a login session that ends
    its processes then (systemd: ``KillUserProcesses``), as a command started in a plain
    terminal or a plain ``tmux`` does, or to the person's own systemd (``systemd-run --user``),
    which ends with their last login unless they linger (:data:`LINGER`)."""
    try:
        cgroup = Path("/proc/self/cgroup").read_text(encoding="utf-8")
    except OSError:
        return False
    if f"/user@{os.getuid()}.service/" in cgroup:
        try:
            os.stat(LINGER / pwd.getpwuid(os.getuid()).pw_name)
        except FileNotFoundError:
            return True
        except (OSError, KeyError):  # not known
            return False
        return False
    if "/session-" not in cgroup:
        return False
    for path in (
        "/etc/systemd/logind.conf",
        *sorted(map(str, Path("/etc/systemd/logind.conf.d").glob("*.conf"))),
    ):
        try:
            text = Path(path).read_text(encoding="utf-8")
        except OSError:
            continue
        for line in text.splitlines():
            key, _, value = line.partition("=")
            if key.strip() == "KillUserProcesses" and value.strip().lower() in ("yes", "true", "1"):
                return True
    return False


# --- how long a job may run


def asked_runtime(stdin: TextIO, err: TextIO, named: Mapping[int, str] | None = None) -> int:
    """How long one job may run, in seconds, as the person at the terminal chooses it from a
    short list (or types it), each with the name its batch system gives it, if ``named`` says
    one. Raises :class:`~k4opt.execution.profiles.ProfileError` without a terminal to ask at: the
    option says it then."""
    named = named or {}
    return _asked(
        stdin,
        err,
        option="--runtime",
        question="How long may one job run?",
        meaning=(
            "A simulation or measurement that needs longer is stopped,",
            "and the study with it.",
        ),
        choices=[(seconds, duration(seconds), named.get(seconds, "")) for seconds in CHOICES],
        typed="a duration such as 6h",
        parse=runtime_seconds,
        written=_option,
        said=lambda seconds: f"each job may run for {duration(seconds)}",
    )


MEMORIES = (2 * 10**9, 4 * 10**9, 8 * 10**9, 16 * 10**9, 32 * 10**9)
"""The memories a person is offered for each job, in bytes."""


def asked_memory(stdin: TextIO, err: TextIO) -> int:
    """How much memory each job may use, in bytes, as the person at the terminal chooses it.
    Raises :class:`~k4opt.execution.profiles.ProfileError` without a terminal to ask at."""
    from k4opt.execution.profiles import memory_bytes

    return _asked(
        stdin,
        err,
        option="--memory",
        question="How much memory may one job use?",
        meaning=(
            "A job that uses more is stopped, and the study with it, saying what it used.",
            "Simulating a large detector can take several GB (ALLEGRO's ECAL: 6 GB).",
        ),
        choices=[(size, f"{size // 10**9} GB", "") for size in MEMORIES],
        typed="a size such as 6GB",
        parse=memory_bytes,
        written=lambda size: f"{size / 10**9:g}GB",
        said=lambda size: f"each job may use {size / 10**9:g} GB",
    )


def _asked(
    stdin: TextIO,
    err: TextIO,
    *,
    option: str,
    question: str,
    meaning: tuple[str, ...],
    choices: Sequence[tuple[int, str, str]],
    typed: str,
    parse: Callable[[str], int],
    written: Callable[[int], str],
    said: Callable[[int], str],
) -> int:
    """One question at the terminal, answered by picking one of ``choices`` (value, how it
    reads, a note) or typing a value ``parse`` reads; the ``option`` that says the same is shown
    with the answer. :class:`~k4opt.execution.profiles.ProfileError` without a terminal."""
    if not (stdin.isatty() and err.isatty()):
        examples = ", ".join(written(value) for value, _, _ in choices)
        raise ProfileError(
            f"say it with {option}: {question.lower().rstrip('?')} (such as {examples}); "
            f"{' '.join(meaning)}"
        )
    style = Style(color(err))
    width = max(len(text) for _, text, _ in choices)
    lines = ["", f"  {style.cyan('?')} {style.bold(question)}"]
    lines += ["    " + style.dim(line) for line in meaning]
    lines.append("")
    for index, (_, text, note) in enumerate(choices, 1):
        lines.append(f"      {style.cyan(str(index))}   {text:<{width}}   {style.dim(note)}")
    print("\n".join(line.rstrip() for line in lines) + "\n", file=err)
    count = len(choices)
    ask = f"  {style.cyan('>')} Pick 1-{count}, or type {typed}: "
    while True:
        print(ask, end="", file=err, flush=True)
        answer = stdin.readline()
        if not answer:
            raise ProfileError(f"nothing was chosen; give {option}")
        answer = answer.strip()
        problem: str | None = None
        value = 0
        if answer.isdigit() and 1 <= int(answer) <= count:
            value = choices[int(answer) - 1][0]
        elif answer.isdigit() or not answer:
            problem = f"pick a number from 1 to {count}, or {typed}"
        else:
            try:
                value = parse(answer)
            except ValueError:
                problem = (
                    f"{answer!r} is not understood: pick a number from 1 to {count}, or {typed}"
                )
        if problem is not None:
            print(f"  {style.red('✘')} {problem}", file=err)
            continue
        print(
            f"  {style.green('✔')} {style.bold(said(value))}   "
            + style.dim(f"next time: {option} {written(value)}")
            + "\n",
            file=err,
        )
        return value


def _option(seconds: int) -> str:
    """``seconds`` as ``--runtime`` takes it, in the largest unit that holds it whole."""
    for size, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if seconds % size == 0:
            return f"{seconds // size}{unit}"
    return f"{seconds}s"


# --- the copy of what a study runs


def copied(
    workspace: Path,
    output: Path,
    unreachable: Unreachable,
    *,
    software: bool,
    named: Sequence[Path] = (),
    bar: Bar | None = None,
) -> Copied:
    """The copy of what a study of ``workspace`` whose output is ``output`` runs, made now: the
    workspace, and (if ``software``: where no profile sets that up) what makes this process's
    environment (:mod:`k4opt.execution._environment`). Made also where the batch system's machines
    would see them as they are: a study runs what it was started with, whatever is edited meanwhile,
    and a file changed under a running study would stop it. Beside the output, which they must see:
    :class:`RunError` otherwise. The files the command ``named`` are copied though git ignores
    them."""
    into = output.parent / SNAPSHOTS
    unseen = unreachable([output.parent])
    if unseen:
        raise RunError(
            f"{unseen[0]}; give an --output on a filesystem they see: the code they run is "
            "copied beside it"
        )
    left: list[str] = []
    try:
        into.mkdir(parents=True, exist_ok=True)
        if not (ignore := into.parent / ".gitignore").exists():
            ignore.write_text("*\n")  # a checkout the output lies in has nothing to do with it
    except OSError as exc:
        raise RunError(f"cannot make {into}: {exc.strerror or exc}") from None
    files = _snapshot.workspace_files(workspace, left)
    _take(files, workspace, named)
    _seen_through(files, unreachable)
    progress = None if bar is None else bar("the workspace")
    checkout = checkout_of(workspace, files)
    with tempfile.NamedTemporaryFile() as marker:  # or its root is looked for above the copy
        os.chmod(marker.name, 0o644)
        files.setdefault(ROOT_MARKER, Path(marker.name))
        part = _snapshot.make("workspace", files, into, _snapshot.LIMIT, progress)
    checkouts = {} if checkout is None else {part.name: checkout}
    for inside in _checkouts_in(workspace, files):
        held = [name.removeprefix(f"{inside}/") for name in files if name.startswith(f"{inside}/")]
        if (said := checkout_of(workspace / inside, held)) is not None:
            checkouts[f"{part.name}/{inside}"] = said
    counts = {"workspace": (part.files, part.size)}
    if not software:
        return Copied(into, part.name, (), workspace, counts, tuple(left), checkouts)
    made = _environment.frozen(into, of_the_machine(unreachable), bar)
    python = [part for part in made.parts if part.name not in made.originals]
    counts["software"] = (sum(p.files for p in python), sum(p.size for p in python))
    names = tuple(each.name for each in made.parts)
    package = Path(k4opt.__file__).resolve().parent
    originals = dict(made.originals)
    holds = {name: _snapshot.recorded(into / name) for name in originals}
    for name in (each for each in names if each.startswith("k4opt-")):
        at = f"{name}/{_environment.PACKAGES}/k4opt"
        originals[at], holds[at] = str(package), overlays.packaged(str(package))
    for at, original in originals.items():
        if (said := checkout_of(Path(original), holds[at])) is not None:
            checkouts[at] = said
    originals.update(made.code)
    return Copied(
        into,
        part.name,
        names,
        workspace,
        counts,
        tuple(left),
        checkouts,
        made.kept,
        originals,
        made,
    )


def _take(
    files: dict[str, Path], workspace: Path, named: Sequence[Path], *, now: bool = False
) -> None:
    """Add to ``files`` those of ``named`` in ``workspace``, as they are named and the files links
    lead to; ``now``: in place of what ``files`` holds for them."""
    for path in named:
        for each in (Path(os.path.abspath(path)), Path(os.path.realpath(path))):
            if each.is_relative_to(workspace) and each.is_file():
                there = each.relative_to(workspace).as_posix()
                if not any(above.as_posix() in files for above in PurePosixPath(there).parents):
                    files[there] = each if now else files.get(there, each)  # not by a link


def recopied(
    copy: Copied,
    workspace: Path,
    unreachable: Unreachable,
    named: Sequence[Path],
    bar: Bar | None = None,
) -> Copied:
    """``copy`` with a new workspace part beside its other parts, as ``bar`` draws it: that of
    ``copy`` with the files ``named`` as they are in ``workspace`` now, and nothing else changed:
    a study whose classes were edited measures with them, and with all else as it was started. What
    git said of the copy names the files that differ as changed."""
    old = copy.root / copy.workspace
    then = _snapshot.recorded(old)
    files = {name: old / name for name in then}
    _take(files, workspace, named, now=True)
    _seen_through(files, unreachable)
    progress = None if bar is None else bar("the workspace")
    part = _snapshot.make("workspace", files, copy.root, _snapshot.LIMIT, progress)
    differ = [name for name, sha256 in part.hashes.items() if then.get(name) != sha256]
    checkouts = {}
    for at, said in copy.checkouts.items():
        if at != copy.workspace and not at.startswith(f"{copy.workspace}/"):  # of the software
            checkouts[at] = said
            continue
        below = at.removeprefix(copy.workspace)  # empty, or /DIR of a checkout of its own
        mine = {
            name.removeprefix(f"{below[1:]}/"): name not in then
            for name in differ
            if f"/{name}".startswith(f"{below}/")
        }
        if mine:  # a file the copy did not have is none of the commit either
            changed = tuple(sorted({*said.origin.changed, *mine}))
            new = tuple(sorted({*said.new, *(name for name, added in mine.items() if added)}))
            git, origin = GitInfo(said.git.commit, True), replace(said.origin, changed=changed)
            said = replace(said, git=git, origin=origin, new=new)
        checkouts[part.name + below] = said
    counts = {**copy.counts, "workspace": (part.files, part.size)}
    return replace(copy, workspace=part.name, counts=counts, checkouts=checkouts)


def _checkouts_in(workspace: Path, files: Iterable[str]) -> list[str]:
    """The directories below ``workspace`` that hold some of ``files`` and are git checkouts of
    their own (submodules, clones)."""
    folders = {str(each) for name in files for each in PurePosixPath(name).parents} - {"."}
    return sorted(each for each in folders if (workspace / each / ".git").exists())


def of_the_machine(unreachable: Unreachable) -> Unreachable:
    """``unreachable`` for software: in a container, what its image holds is seen by every job,
    which runs in the same one."""
    from k4opt.execution import _where
    from k4opt.execution.batch import _mounts

    if not _where.container():
        return unreachable
    return lambda paths: unreachable([path for path in paths if not _mounts.of_the_image(path)])


def _seen_through(files: Mapping[str, Path], unreachable: Unreachable) -> None:
    """Raise :class:`RunError` for a link among ``files`` that the copy keeps as a link to a file
    it does not hold (outside the workspace, or one of it the copy leaves out, git ignores) and
    the batch machines do not see: read where it leads, their jobs would find nothing."""
    for name, leads in _snapshot.links_of(files).items():
        if os.path.isabs(leads) and unreachable([Path(leads)]):
            raise RunError(
                f"{files[name]} is a link to {leads}, which the copy does not hold and the batch "
                "machines do not see; put what it leads to on EOS or AFS, or into the workspace "
                "(where git does not ignore it)"
            )


def moved(path: Path, copy: Copied | None) -> Path:
    """``path`` (absolute) where the copy holds it, if it lies in the workspace that was copied;
    itself otherwise."""
    if copy is None:
        return path
    for form in (path, Path(os.path.realpath(path))):
        try:
            return copy.root / copy.workspace / form.relative_to(copy.origin)
        except ValueError:
            continue
    return path


def progress_bar(err: TextIO, into: Path) -> Callable[[str], Callable[[int, int], None]]:
    """What draws, on ``err``, the copy of each part into ``into`` as it goes: on a terminal, a
    step redrawn in place with how many files were copied, done (``✔``) with how many and how long
    it took (:func:`~k4opt.terminal.step_done`); otherwise one line in all, as the first part
    is copied."""
    drawn = interactive(err)
    said = [False]
    style = Style(color(err))

    def of(what: str) -> Callable[[int, int], None]:
        told = [-1]
        began = time.monotonic()

        def show(done: int, total: int) -> None:
            if not drawn:
                if not said[0]:
                    said[0] = True
                    print(f"k4opt: copying what the study runs to {homed(str(into))}", file=err)
                    err.flush()
                return
            percent = done * 100 // max(total, 1)
            if percent == told[0] and done != total:
                return
            told[0] = percent
            if done == total:
                line = step_done(f"copying {what} ({total} files)", time.monotonic() - began, style)
                print(f"\r\x1b[2K{line}", file=err, flush=True)
                return
            counted = style.gray(f"{done}/{total} files")
            print(f"\r\x1b[2K  {style.cyan('…')} copying {what}  {counted}", end="", file=err)
            err.flush()

        return show

    return of


# --- the launch


def launch_of(
    profile: Profile,
    jobs: int | None,
    copy: Copied,
    environment: Mapping[str, Any],
    cwd: Path,
) -> dict[str, Any]:
    """What was settled for a command on ``profile``, a :attr:`~Profile.complete` batch profile or
    this machine (:func:`here`), as it is written down: what a study runs (its environment, its
    ``copy`` and ``cwd``), which every resume runs again, and where, which a resume may change;
    ``environment`` names its environment (:func:`keep_environment`), ``cwd`` is the directory its
    recipe runs in, from which a line reads a relative path (``source ./setup.sh``): a resume runs
    it there again, wherever it is given."""
    settings = {
        key: str(value) if isinstance(value, Path) else value
        for key, value in (profile.settings or {}).items()
    }
    return {
        "schema": SCHEMA,
        "profile": profile.name,
        "backend": profile.backend,
        "source": profile.source,
        "staging": profile.staging,
        "environment": dict(environment),
        "jobs": jobs,
        "workers": profile.workers,
        "runtime": profile.runtime,
        "resources": {"memory": profile.memory, "disk": profile.disk},
        "retries": profile.retries,
        "poll": profile.poll,
        "patience": profile.patience,
        profile.backend: settings,
        "snapshot": copy.to_dict(),
        "cwd": str(cwd),
        # the container its jobs run their launcher in, if any
        "container": list(profile.container),
    }


def profile_of(launch: Mapping[str, Any]) -> Profile:
    """The complete profile a launch holds. Raises :class:`RunError` for what is none."""
    try:
        if launch["schema"] != SCHEMA:
            raise ValueError(f"schema {launch['schema']!r}, not {SCHEMA!r}")
        backend = str(launch["backend"])
        if backend != LOCAL and backend not in kinds():
            raise ValueError(f"backend {backend!r}, which this k4opt does not know")
        copy = launch["snapshot"]
        _ = [copy[each] for each in ("software", "checkouts", "kept", "originals")]
        _ = [Path(each) for each in (copy["root"], copy["workspace"], copy["origin"])]
        _ = Path(launch["cwd"])
        settings = dict(launch[backend])
        settings["directory"] = Path(settings["directory"])
        return Profile(
            str(launch["profile"]),
            backend,
            workers=launch["workers"],
            jobs=launch["jobs"],
            environment=environment_of(launch),
            memory=launch["resources"]["memory"],
            disk=launch["resources"]["disk"],
            retries=int(launch["retries"]),
            poll=launch["poll"],
            patience=launch["patience"],
            settings=settings,
            runtime=launch["runtime"],
            staging=str(launch["staging"]),
            source=str(launch["source"]),
            # as the host that started it resolved it: what its jobs run their launcher in
            container=tuple(str(word) for word in launch["container"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise RunError(
            f"what the study was started with cannot be read ({exc!r}): another version of k4opt "
            "started it. Go on with that one, or start the study again with "
            "another --output"
        ) from None


def write_launch(launch: Mapping[str, Any], directory: Path) -> Path:
    """Write ``launch`` into a new file of ``directory`` (what the profile's sessions give their
    jobs), readable by its owner alone; its path. Raises :class:`RunError` if it cannot be
    written (:func:`writable` says why)."""
    writable(directory)
    path = directory / f"launch-{secrets.token_hex(8)}.json"
    try:
        publish(path, json.dumps(launch, indent=1, sort_keys=True) + "\n", private=True)
    except OSError as exc:
        raise RunError(_unwritable(directory, exc)) from None
    return path


def writable(directory: Path) -> None:
    """Make ``directory`` (where k4opt and the batch system keep what they write of the jobs), or
    raise :class:`RunError` saying why it cannot be: on AFS, most often a missing token."""
    try:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError as exc:
        raise RunError(_unwritable(directory, exc)) from None


def _unwritable(directory: Path, error: OSError) -> str:
    said = f"{directory} cannot be written: {error.strerror or error}"
    if str(directory).startswith("/afs/") and isinstance(error, PermissionError):
        said += (
            "; writing to AFS needs an AFS token as well as a Kerberos ticket (tokens shows "
            "none?): run kinit and then aklog, and start k4opt again"
        )
    return said


def read_launch(path: Path) -> dict[str, Any] | None:
    """The launch in the file ``path``, ``None`` if there is no such file. Raises
    :class:`RunError` for a file that holds none."""
    try:
        launch = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise RunError(f"{path} cannot be read: {exc}") from None
    if not isinstance(launch, dict):
        raise RunError(f"{path} holds no launch")
    return launch


def directory_of(profile: Profile) -> Path:
    """Where a complete batch profile keeps what its sessions give their jobs."""
    assert profile.settings is not None
    return Path(profile.settings["directory"]) / SESSIONS


# --- said before anything is submitted


def described(
    profile: Profile,
    jobs: int,
    copy: Copied,
    reused: bool = False,
    style: Style | None = None,
    output: Path | None = None,
) -> str:
    """What a command on the complete batch ``profile`` uses, for a person to read before
    anything is submitted, in a few short lines: how many jobs and what each may use, where the
    results go (``output``, with each task's log), the
    software (:func:`_software`), the code and where it was copied, and what its batch system says
    of itself (where it writes). With ``style``, what each line is about stands out from what it
    says."""
    style = style or Style(False)
    whence = BUILT_IN if profile.source == BUILT_IN else f"from {homed(profile.source)}"
    assert profile.settings is not None
    scheduler = profile.scheduler
    limits = []
    if profile.runtime is not None:
        limits.append(f"at most {duration(profile.runtime)}")
    elif (said := scheduler.limit(profile.settings)) is not None:
        limits.append(said)
    limits.append(
        "the batch system's default memory"
        if profile.memory is None
        else f"{profile.memory / 10**9:g} GB"
    )

    def label(text: str) -> str:
        return "  " + style.cyan(f"{text:<11}")

    blank = " " * 13
    lines = [
        style.bold(f"Running on {scheduler.title}")
        + style.dim(f" (profile {profile.name}, {whence})"),
        label("jobs")
        + f"up to {jobs} at once, {' and '.join(limits)} each"
        + style.dim(" (--jobs, --runtime, --memory)"),
    ]
    if output is not None:
        lines.append(
            label("output") + homed(str(output)) + style.dim("  (results, and each task's log)")
        )
    software = _software(profile.environment, copy, style)
    for index, line in enumerate(software):
        lines.append((blank if index else label("software")) + line)
    if reused:
        lines.append(blank + style.dim("(as the study was started: it resumes on what it ran)"))
    lines.append(label("k4opt") + k4opt_origin())
    said = style.dim(_counted(copy.counts.get("workspace")))
    lines.append(label("code") + f"{homed(str(copy.origin))}{said}, copied")
    if copy.left:
        shown = ", ".join(copy.left[:3])
        more = f" and {len(copy.left) - 3} more" if len(copy.left) > 3 else ""
        lines.append(blank + style.dim(f"without {shown}{more}: named like credentials"))
    lines.append(label("copies") + homed(str(copy.root)))
    for what, text, note in scheduler.described(profile.settings):
        lines.append(label(what) + homed(text) + (style.dim(f"  ({note})") if note else ""))
    return "\n".join(lines)


def k4opt_origin() -> str:
    """Which k4opt this process runs, for a person: where it is and, in a git checkout, its
    commit (``~/k4Opt (commit 8ad0133, with changes)``), else its version."""
    import k4opt
    from k4opt.revision import tracked_revision

    package = Path(k4opt.__file__).resolve().parent
    git = tracked_revision(package)
    where = homed(str(package.parent))
    if git is None:
        return f"{where} (version {k4opt.__version__})"
    return f"{where} (commit {git.commit[:7]}{', with changes' if git.dirty else ''})"


_VIEW = re.compile(r"^source\s+'?(/cvmfs/[^ ']*/views/([^ ']+))/setup\.sh'?$")
"""A line that sets up an LCG view of the Key4hep stack: its release, slot and platform."""


def used_in_place(environment: Sequence[str], copy: Copied) -> list[tuple[str, str]]:
    """The local software a frozen ``environment`` leads to that is neither in the ``copy`` nor
    said to be ``kept`` (a library directory added by hand), each with the variable it is in."""
    apart = (copy.root, *map(Path, copy.kept))
    used = [
        (entry, name)
        for name, value in exported(environment).items()
        if name in CHECKOUTS or overlays.role_of(name) is not None
        for entry in re.split(r"[:\s]+" if name == "LD_PRELOAD" else ":", value)
        if overlays.is_local(entry) and os.path.exists(entry)
        if not any(map(Path(entry).is_relative_to, apart))
    ]
    return list(dict.fromkeys(used))


def _software(environment: Sequence[str], copy: Copied, style: Style) -> list[str]:
    """The software of ``environment`` as a person reads it: for that of the shell k4opt was
    started from (it comes with copies), the stack by its build, the local software used where it
    is, by the variable that leads to it, and what was copied and left out, never a value; a
    profile's own lines as they are, but ``HOME`` and the variables k4opt names itself."""
    from k4opt.software.identity import CONTEXT

    if not copy.software:
        own = tuple(f"export {name}=" for name in ("HOME", CONTEXT))
        lines = [(line, _VIEW.match(line)) for line in environment if not line.startswith(own)]
        return [f"Key4hep {view.group(2)}" if view else homed(line) for line, view in lines]
    values = exported(environment)
    stack = values.get("KEY4HEP_STACK", "")
    view = _VIEW.match(f"source {stack}")
    shown = [f"Key4hep {view.group(2)}" if view else homed(stack)] if stack else []
    used = used_in_place(environment, copy)
    shown += [homed(path) + style.dim(f"  ({name})") for path, name in used]
    said = style.dim(_counted(copy.counts.get("software")))
    shown.append(f"k4opt and your Python packages{said}, copied")
    built = [homed(path) for at, path in copy.originals.items() if at.startswith("build-")]
    shown += [each + style.dim("  (yours, copied)") for each in built]
    for path in copy.kept:
        shown.append(homed(path) + style.dim(f"  (not copied: do not change it){copy.why(path)}"))
    shown.append(f"the {len(values)} environment variables of your shell")
    if copy.frozen is not None:
        for name in copy.frozen.secrets:
            shown.append(style.dim(f"without {name}: its value looks like a secret"))
        if unseen := copy.frozen.unseen:
            more = f" and {len(unseen) - 3} more" if len(unseen) > 3 else ""
            named = ", ".join(homed(entry) for entry in unseen[:3])
            shown.append(style.dim(f"PATH without {named}{more}: not seen by the batch machines"))
    return shown


def _counted(count: tuple[int, int] | None) -> str:
    if count is None:
        return ""
    files, size = count
    amount = f"{size / 1024**2:.0f} MB" if size >= 1024**2 else f"{max(size // 1024, 1)} kB"
    return f" ({files} files, {amount})"
