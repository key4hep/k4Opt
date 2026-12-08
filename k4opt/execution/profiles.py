"""Execution profiles: where and how the tasks of a study run, by name (``--on PROFILE``).

A profile says nothing of what is evaluated: the same study gives the same records on every
profile. The profiles of a user are in one file, ``$XDG_CONFIG_HOME/k4opt/profiles.yaml``
(``~/.config/k4opt/profiles.yaml``):

.. code-block:: yaml

    schema_version: k4opt.profiles/v1alpha1
    profiles:
      condor:
        backend: htcondor
        jobs: 60                       # jobs submitted at once, queued or running
        environment:                   # what sets up the software, as a person's shell would
          - source /cvmfs/sw-nightlies.hsf.org/key4hep/setup.sh
          - source /eos/user/j/jdoe/k4Opt/py-venv/bin/activate
        resources: {memory: 4GB, disk: 10GB}   # per job; disk is the machine's scratch
        retries: 2
        htcondor: {flavour: workday, directory: /afs/cern.ch/work/j/jdoe/k4opt-jobs}
      big:
        backend: local
        workers: 32

``local`` is always there: this machine, with the workers the command line gives. A batch
profile's ``environment`` is its recipe (:class:`~k4opt.software.recipe.Recipe`): the lines that
make the software where a job runs, from an empty environment. ``htcondor.directory`` holds what
k4opt and HTCondor keep of the jobs (the recipe's file, logs): small files, on a filesystem the
schedd can write and every machine reads (AFS at CERN, whose schedds refuse them on EOS).

:func:`resolve` turns a profile's name and what the command line adds (``--workers``, ``--jobs``)
into what :meth:`~k4opt.execution.EvaluationSession.open` takes as ``workers``.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import yaml

from k4opt.errors import ConfigError
from k4opt.execution._where import Workers
from k4opt.execution.batch import Batch, Timing
from k4opt.fields import Fields, join
from k4opt.software.recipe import Recipe
from k4opt.yamlio import UniqueKeyLoader

SCHEMA_VERSION = "k4opt.profiles/v1alpha1"

PROFILES = "K4OPT_PROFILES"
"""The environment variable that names the profiles file, before the user's configuration
directory: how a k4opt restarted under a profile's recipe finds the file it was started with,
whatever the recipe made of ``HOME``."""

LOCAL = "local"
"""The profile that is always there: this machine."""

SESSIONS = "sessions"
"""Where, in a batch profile's directory, k4opt keeps what its sessions give their jobs (the
recipe's file, the launcher, each session's description): named by their content, shared by
every study of the profile."""

_UNITS = {
    "kB": 10**3,
    "MB": 10**6,
    "GB": 10**9,
    "TB": 10**12,
    "KiB": 2**10,
    "MiB": 2**20,
    "GiB": 2**30,
    "TiB": 2**40,
}
_SIZE = re.compile(r"\s*([0-9]+(?:\.[0-9]+)?)\s*([A-Za-z]+)\s*")

_TOP = ("schema_version", "profiles")
_PROFILE = (
    "backend",
    "workers",
    "jobs",
    "environment",
    "resources",
    "retries",
    "poll",
    "patience",
    "htcondor",
)
_RESOURCES = ("memory", "disk")
_HTCONDOR = (
    "directory",
    "flavour",
    "max_runtime",
    "schedd",
    "pool",
    "python",
    "timeout",
    "submit",
    "credential",
)
_BACKENDS = ("local", "htcondor")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


class ProfileError(ConfigError):
    """The profiles file is malformed, names no such profile, or a profile cannot be used as the
    command line asks."""


_FIELDS = Fields(ProfileError)
_fail = _FIELDS.fail


@dataclass(frozen=True, slots=True)
class Profile:
    """One execution profile, as its file says it. ``workers`` is a local profile's (``None``:
    whatever the caller's default is), everything else a batch profile's: ``jobs`` at once,
    the ``environment`` its recipe is made of, ``memory`` and ``disk`` per job in bytes,
    ``retries`` of a lost attempt, the ``poll`` and ``patience`` of its clocks (``None``:
    :class:`~k4opt.execution.batch.Timing`'s own), and ``htcondor``, the settings of its
    :class:`~k4opt.execution.batch.htcondor.HTCondorSettings` as keywords."""

    name: str
    backend: Literal["local", "htcondor"] = "local"
    workers: int | Literal["auto", "inline"] | None = None
    jobs: int | None = None
    environment: tuple[str, ...] = ()
    memory: int | None = None
    disk: int | None = None
    retries: int = 2
    poll: float | None = None
    patience: float | None = None
    htcondor: Mapping[str, Any] | None = None

    @property
    def batch(self) -> bool:
        return self.backend != "local"

    @property
    def recipe(self) -> Recipe:
        """The recipe of a batch profile's ``environment``."""
        assert self.batch
        return Recipe(self.environment)

    @property
    def directory(self) -> Path:
        """Where a batch profile keeps what its sessions give their jobs (:data:`SESSIONS`)."""
        assert self.htcondor is not None
        return Path(self.htcondor["directory"]) / SESSIONS


def profiles_file(path: str | os.PathLike[str] | None = None) -> Path:
    """The profiles file: ``path`` if given, else the one :data:`PROFILES` names, else
    ``k4opt/profiles.yaml`` in the user's configuration directory (``$XDG_CONFIG_HOME``,
    ``~/.config``). It need not exist."""
    if path is not None:
        return Path(os.path.abspath(Path(path).expanduser()))
    named = os.environ.get(PROFILES)
    if named:
        return Path(os.path.abspath(named))
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(os.path.abspath(base)) / "k4opt" / "profiles.yaml"


def load_profiles(path: str | os.PathLike[str] | None = None) -> dict[str, Profile]:
    """The profiles of the file :func:`profiles_file` gives, by name, with :data:`LOCAL` (which
    a file cannot define otherwise); without a file, that one alone. Raises
    :class:`ProfileError` for a file that cannot be read or is no profiles file."""
    file = profiles_file(path)
    found = {LOCAL: Profile(LOCAL)}
    try:
        text = file.read_text(encoding="utf-8")
    except FileNotFoundError:
        return found
    except (OSError, UnicodeDecodeError) as exc:
        raise ProfileError(f"{file}: cannot be read: {exc}") from None
    try:
        document = yaml.load(text, Loader=UniqueKeyLoader)
    except yaml.YAMLError as exc:
        raise ProfileError(f"{file}: {exc}") from None
    try:
        top = _FIELDS.mapping(document, "", _TOP, required=_TOP)
        if top["schema_version"] != SCHEMA_VERSION:
            raise _fail("schema_version", f"must be {SCHEMA_VERSION!r}")
        entries = _FIELDS.mapping(top["profiles"], "profiles", _keys(top["profiles"]))
        for name, entry in entries.items():
            where = join("profiles", name)
            if not _NAME.fullmatch(name):
                raise _fail(where, "a profile's name holds letters, digits, '_', '.' and '-'")
            if name == LOCAL:
                raise _fail(where, f"{LOCAL!r} is this machine, always; name a profile otherwise")
            found[name] = _profile(name, entry, where)
    except ProfileError as exc:
        raise ProfileError(f"{file}: {exc}") from None
    return found


def _profile(name: str, entry: object, where: str) -> Profile:
    given = _FIELDS.mapping(entry, where, _PROFILE, required=("backend",))
    backend = _FIELDS.choice(given["backend"], join(where, "backend"), _BACKENDS)
    if backend == "local":
        for key in given:
            if key not in ("backend", "workers"):
                raise _fail(join(where, key), "is a batch profile's; a local profile has workers")
        workers = given.get("workers")
        if workers is not None and workers not in ("auto", "inline"):
            workers = _FIELDS.integer(workers, join(where, "workers"), minimum=1)
        return Profile(name, "local", workers)
    if "workers" in given:
        raise _fail(join(where, "workers"), "is a local profile's; a batch profile has jobs")
    for key in ("environment", "htcondor"):
        if key not in given:
            hint = f"\n{suggested_environment()}" if key == "environment" else ""
            raise _fail(where, f"a profile of {backend} needs {key!r}{hint}")
    lines = _FIELDS.sequence(given["environment"], join(where, "environment"))
    environment = tuple(
        _FIELDS.text(line, f"{join(where, 'environment')}[{index}]")
        for index, line in enumerate(lines)
    )
    if not environment:
        raise _fail(join(where, "environment"), f"is empty\n{suggested_environment()}")
    resources = _FIELDS.mapping(given.get("resources", {}), join(where, "resources"), _RESOURCES)
    jobs = given.get("jobs")
    return Profile(
        name,
        "htcondor",
        jobs=None if jobs is None else _FIELDS.integer(jobs, join(where, "jobs"), minimum=1),
        environment=environment,
        memory=_size(resources.get("memory"), join(where, "resources.memory")),
        disk=_size(resources.get("disk"), join(where, "resources.disk")),
        retries=_FIELDS.integer(given.get("retries", 2), join(where, "retries"), minimum=0),
        poll=_seconds(given.get("poll"), join(where, "poll")),
        patience=_seconds(given.get("patience"), join(where, "patience")),
        htcondor=_htcondor(given["htcondor"], join(where, "htcondor")),
    )


def _keys(value: object) -> tuple[str, ...]:
    """The keys of a mapping whose keys are free (names): any of them is allowed."""
    return tuple(key for key in value if isinstance(key, str)) if isinstance(value, Mapping) else ()


def _seconds(value: object, where: str) -> float | None:
    return None if value is None else float(_FIELDS.seconds(value, where))


def _size(value: object, where: str) -> int | None:
    """A size as a profile writes it (``4GB``, ``500 MiB``), in bytes: decimal and binary units
    are told apart, and a number without one is refused."""
    if value is None:
        return None
    match = _SIZE.fullmatch(value) if isinstance(value, str) else None
    if match is None or match.group(2) not in _UNITS:
        raise _fail(
            where, f"must be a size with its unit ({', '.join(_UNITS)}), like 4GB, got {value!r}"
        )
    size = round(float(match.group(1)) * _UNITS[match.group(2)])
    if size < 1:
        raise _fail(where, f"must be a positive size, got {value!r}")
    return size


def _htcondor(value: object, where: str) -> dict[str, Any]:
    """The keywords of an :class:`~k4opt.execution.batch.htcondor.HTCondorSettings`, as far as
    this file can check them: the settings check the rest when they are made."""
    given = _FIELDS.mapping(value, where, _HTCONDOR, required=("directory",))
    settings: dict[str, Any] = {}
    text = _FIELDS.text(given["directory"], join(where, "directory"))
    directory = Path(os.path.abspath(Path(text).expanduser()))
    for form in (str(directory), os.path.realpath(directory)):
        if form == "/eos" or form.startswith("/eos/"):
            raise _fail(
                join(where, "directory"),
                f"{text} is on EOS, where CERN's schedds refuse a job's log; give a directory "
                "on AFS (it holds small files only)",
            )
    settings["directory"] = directory
    for key in ("flavour", "schedd", "pool", "python"):
        if key in given:
            settings[key] = _FIELDS.text(given[key], join(where, key))
    if "max_runtime" in given:
        settings["max_runtime"] = _FIELDS.integer(
            given["max_runtime"], join(where, "max_runtime"), minimum=1
        )
    if "timeout" in given:
        settings["timeout"] = float(_FIELDS.seconds(given["timeout"], join(where, "timeout")))
    if "credential" in given:
        if not isinstance(given["credential"], bool):
            raise _fail(join(where, "credential"), "must be true or false")
        settings["credential"] = given["credential"]
    if "submit" in given:
        submit = _FIELDS.mapping(given["submit"], join(where, "submit"), _keys(given["submit"]))
        settings["submit"] = {
            key: _FIELDS.text(text, join(join(where, "submit"), key))
            for key, text in submit.items()
        }
    return settings


def suggested_environment() -> str:
    """The ``environment`` of a batch profile that would make this process's software again, as
    far as its environment tells: the Key4hep stack that is set up and the virtual environment
    that is active. A suggestion to check, never used as it is."""
    lines = []
    stack = os.environ.get("KEY4HEP_STACK")
    lines.append(f"source {stack}" if stack else "source /cvmfs/.../key4hep/setup.sh")
    venv = os.environ.get("VIRTUAL_ENV")
    if venv:
        lines.append(f"source {venv}/bin/activate")
    listed = "\n".join(f"      - {line}" for line in lines)
    return (
        "its environment lists what sets up the software where a job runs, as you would in a "
        f"new shell; for this shell's, as far as it tells:\n    environment:\n{listed}"
    )


def profile_named(on: str | None, path: str | os.PathLike[str] | None = None) -> Profile:
    """The profile ``on`` names (``None``: :data:`LOCAL`). Raises :class:`ProfileError` for a
    name the file does not have."""
    name = LOCAL if on is None else on
    profiles = load_profiles(path)
    if name not in profiles:
        file = profiles_file(path)
        known = ", ".join(sorted(profiles))
        there = f"{file} has" if file.is_file() else f"there is no {file}:"
        raise ProfileError(f"no execution profile {name!r}; {there} {known}")
    return profiles[name]


def resolve(
    on: str | None,
    *,
    workers: Workers | None = None,
    jobs: int | None = None,
    default: int | Literal["auto", "inline"] = "inline",
    path: str | os.PathLike[str] | None = None,
) -> Workers:
    """Where the tasks of a session run on the profile ``on`` (``None``: :data:`LOCAL`), as
    :meth:`~k4opt.execution.EvaluationSession.open` takes it: for a local profile, ``workers``
    if given (a :class:`~k4opt.execution.batch.Batch` made by hand is taken as it is), else the
    profile's, else ``default``; for a batch profile, a
    :class:`~k4opt.execution.batch.Batch` of ``jobs`` at once (the profile's, if not given).
    Raises :class:`ProfileError` for ``workers`` on a batch profile, ``jobs`` on a local one, or
    a batch profile that says nowhere how many jobs."""
    profile = profile_named(on, path)
    if not profile.batch:
        if jobs is not None:
            raise ProfileError(
                f"--jobs is for a batch profile; {profile.name!r} runs on this machine (--workers)"
            )
        if workers is not None:
            return workers
        return default if profile.workers is None else profile.workers
    if workers is not None:
        raise ProfileError(
            f"--workers is for this machine; {profile.name!r} runs batch jobs (--jobs)"
        )
    capacity = profile.jobs if jobs is None else jobs
    if capacity is None:
        raise ProfileError(
            f"profile {profile.name!r} does not say how many jobs to submit at once; give "
            "jobs: in the profile, or --jobs"
        )
    if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity < 1:
        raise ProfileError(f"--jobs must be a positive number, got {capacity!r}")
    return _batch(profile, capacity)


def _batch(profile: Profile, capacity: int) -> Batch:
    from k4opt.execution.batch.htcondor import HTCondorJobs, HTCondorSettings

    assert profile.htcondor is not None
    timing = Timing()
    if profile.poll is not None or profile.patience is not None:
        timing = Timing(
            poll=timing.poll if profile.poll is None else profile.poll,
            patience=timing.patience if profile.patience is None else profile.patience,
            grace=timing.grace,
            overrun=timing.overrun,
        )
    return Batch(
        HTCondorJobs(HTCondorSettings(**profile.htcondor)),
        profile.recipe,
        capacity,
        profile.directory,
        retries=profile.retries,
        timing=timing,
        memory=profile.memory,
        disk=profile.disk,
        profile=profile.name,
    )
