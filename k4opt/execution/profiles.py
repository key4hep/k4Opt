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
      perlmutter:
        backend: slurm
        jobs: 50
        runtime: 4h                    # how long one job may run, on any batch system
        slurm: {account: m1234, qos: shared, constraint: cpu}
      big:
        backend: local
        workers: 32
      el9:                             # Key4hep in a container, on a machine it does not run on
        backend: local
        container: apptainer exec -B /cvmfs /images/el9.sif
        software: {key4hep: nightly}   # or {key4hep: nightly, slot: Fri}, {key4hep: "2026-04-08"}

``local`` is always there: this machine, with the workers the command line gives; so is one
profile of each kind of batch system (``condor``, ``slurm``), unless the file defines one of that
name. A batch profile's ``environment`` is its recipe (:class:`~k4opt.software.recipe.Recipe`):
the lines that make the software where a job runs, from an empty environment. Its section named
after its ``backend`` (``htcondor:``, ``slurm:``) says how its batch system is reached, which its
:class:`~k4opt.execution.batch.Scheduler` reads; its ``directory`` holds what k4opt and the batch
system keep of the jobs (the recipe's file, logs): small files, on a filesystem every machine
reads (AFS at CERN, whose schedds refuse them on EOS).

:func:`resolve` turns a profile's name and what the command line adds (``--workers``, ``--jobs``)
into what :meth:`~k4opt.execution.EvaluationSession.open` takes as ``workers``.
"""

from __future__ import annotations

import datetime
import os
import re
import shlex
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

import yaml

from k4opt.credentials import secrets_in
from k4opt.errors import ConfigError
from k4opt.execution._where import Workers
from k4opt.execution.batch import Batch, Scheduler, Timing, kinds, scheduler_for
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

CONDOR = "condor"
"""The HTCondor profile that is there unless the file defines one of that name: what it does not
say (the environment, where HTCondor writes, how long a job may run) is settled when it is used
(:mod:`k4opt.execution._placement`). Each kind of batch system has such a profile
(:attr:`~k4opt.execution.batch.Scheduler.profile`: ``slurm`` for Slurm)."""

BUILT_IN = "built in"
"""Where a profile no file defines comes from, as a message says it."""

STAGINGS = ("shared",)
"""How what a job runs and what it makes reach it and come back (a profile's ``staging``):
``shared``, on a filesystem the machines of the batch system and this one mount at the same
paths. The only way for now; a key of its own, so that another (a batch system's own file
transfer) is a value more, not another kind of profile."""

DEFAULT_JOBS = 100
"""How many jobs the built-in batch profile submits at once."""

SESSIONS = "sessions"
"""Where, in a batch profile's directory, k4opt keeps what its sessions give their jobs (the
recipe's file, the launcher, each session's description): named by their content, shared by
every study of the profile."""

_UNITS = {
    "B": 1,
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
    "staging",
    "runtime",
    "container",
    "software",
)
_LOCAL = ("backend", "workers", "container", "software", "environment")
"""What a local profile may say: its workers, and what its software is and runs in."""
_RESOURCES = ("memory", "disk")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


class ProfileError(ConfigError):
    """The profiles file is malformed, names no such profile, or a profile cannot be used as the
    command line asks."""


_FIELDS = Fields(ProfileError)
_fail = _FIELDS.fail

NIGHTLIES = "/cvmfs/sw-nightlies.hsf.org/key4hep/setup.sh"
"""Key4hep's own setup of its nightly builds: ``-r`` picks a weekday's slot or ``latest``."""

RELEASES = "/cvmfs/sw.hsf.org/key4hep/setup.sh"
"""Key4hep's own setup of its stable releases: ``-r`` picks a release by its date."""

SLOTS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "latest")
"""The slots of the nightly builds, as Key4hep's setup names them (there are no Sunday builds)."""

_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


@dataclass(frozen=True, slots=True)
class Key4hep:
    """An official build of Key4hep, as a profile's ``software:`` names it: ``nightly`` (with a
    weekday's ``slot``, or Key4hep's own default) or a stable release by its date. k4opt keeps no
    list of them: Key4hep's own setup is given the choice, and says if there is no such build."""

    release: str
    slot: str | None = None

    @property
    def script(self) -> str:
        """Key4hep's own setup, which sets this build up."""
        return NIGHTLIES if self.release == "nightly" else RELEASES

    @property
    def setup(self) -> str:
        """The line that sets this build up, as a person would type it."""
        chosen = self.slot if self.release == "nightly" else self.release
        return f"source {self.script}" + (f" -r {chosen}" if chosen else "")

    @property
    def label(self) -> str:
        """The build for a person: ``Key4hep nightly (Fri)``, ``Key4hep 2026-04-08``."""
        return f"Key4hep {self.release}" + (f" ({self.slot})" if self.slot else "")


def _software(value: object, where: str) -> Key4hep | None:
    """A profile's ``software:``: ``current`` (``None``: the software of the shell k4opt starts
    in) or ``{key4hep: nightly|DATE, slot: DAY}``. A date may be given as YAML reads one."""
    if value == "current":
        return None
    given = _FIELDS.mapping(value, where, ("key4hep", "slot"), required=("key4hep",))
    release = given["key4hep"]
    if isinstance(release, datetime.date):  # 2026-04-08 unquoted is a date to YAML
        release = release.isoformat()
    if not isinstance(release, str) or not (release == "nightly" or _DATE.fullmatch(release)):
        raise _fail(
            join(where, "key4hep"),
            f"is 'nightly' or a release's date (2026-04-08), got {release!r}",
        )
    slot = given.get("slot")
    if slot is not None:
        if release != "nightly":
            raise _fail(join(where, "slot"), "is for the nightly: a release is one build")
        if slot not in SLOTS:
            raise _fail(join(where, "slot"), f"is one of {', '.join(SLOTS)}, got {slot!r}")
    return Key4hep(release, slot)


def container_words(value: object, where: str) -> tuple[str, ...]:
    """A profile's ``container:``, the command that runs what follows it in the container: a
    string, split as a shell splits words (nothing else of a shell: no variable, no ``~``), or a
    list of its words."""
    if isinstance(value, str):
        try:
            words = shlex.split(value)
        except ValueError as exc:
            raise _fail(where, f"cannot be split into words: {exc}") from None
    else:
        items = _FIELDS.sequence(value, where)
        words = [_FIELDS.text(word, f"{where}[{index}]") for index, word in enumerate(items)]
    if not words:
        raise _fail(where, "is empty; leave it out to run on this machine's own system")
    for word in words:
        if "$" in word or word.startswith("~"):
            raise _fail(
                where,
                f"{word!r}: k4opt runs the command as it is written, without a shell; write the "
                "path out",
            )
    if secrets_in(" ".join(words).encode()):
        raise _fail(
            where, "holds what looks like a secret; a credential belongs in the environment"
        )
    return tuple(words)


@dataclass(frozen=True, slots=True)
class Profile:
    """One execution profile, as its file says it. ``workers`` is a local profile's (``None``:
    whatever the caller's default is), everything else a batch profile's: ``jobs`` at once,
    the ``environment`` its recipe is made of, ``memory`` and ``disk`` per job in bytes,
    ``retries`` of a lost attempt, the ``poll`` and ``patience`` of its clocks (``None``:
    :class:`~k4opt.execution.batch.Timing`'s own), and ``settings``, those of its batch system
    as its section of the file gives them (``htcondor:``, ``slurm:``), as keywords.

    A batch profile may leave its ``environment``, the ``directory`` of its settings and how
    long a job may run unsaid: it is :attr:`complete` once they were settled
    (:mod:`k4opt.execution._placement`). ``runtime`` (seconds) is how long a job may run, as the
    profile's ``runtime:`` or the command line said it, before what its settings say (an
    HTCondor flavour). ``staging`` is one of
    :data:`STAGINGS`, and ``source`` where the profile comes from (its file, or
    :data:`BUILT_IN`).

    Every profile, local or batch, may name the ``software`` its tasks run on (an official
    :class:`Key4hep` build; ``None``: the shell's, or its ``environment``) and the ``container``
    they run in (the words of the command that runs a program in it): k4opt then enters them
    first (:attr:`entered`, :mod:`k4opt.execution._entry`). ``given`` is the profile's entry as
    its file says it, which a k4opt so started is given, never compared."""

    name: str
    backend: str = "local"
    workers: int | Literal["auto", "inline"] | None = None
    jobs: int | None = None
    environment: tuple[str, ...] = ()
    memory: int | None = None
    disk: int | None = None
    retries: int = 2
    poll: float | None = None
    patience: float | None = None
    settings: Mapping[str, Any] | None = None
    runtime: int | None = None
    staging: str = "shared"
    source: str = BUILT_IN
    container: tuple[str, ...] = ()
    software: Key4hep | None = None
    given: Mapping[str, Any] | None = field(default=None, compare=False, repr=False)

    @property
    def batch(self) -> bool:
        return self.backend != "local"

    @property
    def entered(self) -> bool:
        """Whether k4opt first enters what the profile runs on: its container, or the software it
        names (:mod:`k4opt.execution._entry`), before it does anything that reads the software."""
        return (
            bool(self.container)
            or self.software is not None
            or (not self.batch and bool(self.environment))
        )

    @property
    def scheduler(self) -> Scheduler:
        """What k4opt knows of a batch profile's kind of batch system."""
        assert self.batch
        return scheduler_for(self.backend)

    @property
    def htcondor(self) -> Mapping[str, Any] | None:
        """The settings of an HTCondor profile (``None`` for another)."""
        return self.settings if self.backend == "htcondor" else None

    @property
    def limited(self) -> bool:
        """Whether a batch profile says how long a job may run."""
        return self.runtime is not None or self.scheduler.runtime(self.settings or {}) is not None

    @property
    def complete(self) -> bool:
        """Whether a batch profile says all a batch of its jobs needs (but its memory, which a
        study's own option may give: :attr:`memory` ``None`` is the batch system's default)."""
        return bool(self.environment) and "directory" in (self.settings or {}) and self.limited

    @property
    def recipe(self) -> Recipe:
        """The recipe of a batch profile's ``environment``."""
        assert self.batch
        return Recipe(self.environment)

    @property
    def directory(self) -> Path:
        """Where a batch profile keeps what its sessions give their jobs (:data:`SESSIONS`)."""
        assert self.settings is not None
        return Path(self.settings["directory"]) / SESSIONS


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


def _built_in() -> dict[str, Profile]:
    """The profiles there are without a file: :data:`LOCAL`, and one of each kind of batch
    system, which a file may define otherwise."""
    found = {LOCAL: Profile(LOCAL)}
    for kind in kinds():
        name = scheduler_for(kind).profile
        found[name] = Profile(name, kind, jobs=DEFAULT_JOBS, settings={})
    return found


def load_profiles(path: str | os.PathLike[str] | None = None) -> dict[str, Profile]:
    """The profiles of the file :func:`profiles_file` gives, by name, with :data:`LOCAL` (which
    a file cannot define otherwise); without a file, that one alone. Raises
    :class:`ProfileError` for a file that cannot be read or is no profiles file."""
    file = profiles_file(path)
    found = _built_in()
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
            found[name] = replace(_profile(name, entry, where), source=str(file))
    except ProfileError as exc:
        raise ProfileError(f"{file}: {exc}") from None
    return found


def _profile(name: str, entry: object, where: str) -> Profile:
    known = kinds()  # each kind of batch system has a section of its own, named after it
    given = _FIELDS.mapping(entry, where, (*_PROFILE, *known), required=("backend",))
    backend = _FIELDS.choice(given["backend"], join(where, "backend"), ("local", *known))
    container = (
        container_words(given["container"], join(where, "container"))
        if "container" in given
        else ()
    )
    if "software" in given and "environment" in given:
        raise _fail(
            join(where, "software"),
            "and environment: both say what sets the software up; give one of them",
        )
    software = (
        _software(given["software"], join(where, "software")) if "software" in given else None
    )
    if container and "software" in given and software is None:
        raise _fail(
            join(where, "software"),
            "current is the software of the shell k4opt starts in, which has none in a "
            "container: name a Key4hep build (software: {key4hep: nightly}) or list what sets it "
            "up (environment: [...])",
        )
    if container and software is None and "environment" not in given:
        software = Key4hep("nightly")  # what a container runs unless the profile says
    if backend == "local":
        for key in given:
            if key not in _LOCAL:
                raise _fail(join(where, key), "is a batch profile's; a local profile has workers")
        workers = given.get("workers")
        if workers is not None and workers not in ("auto", "inline"):
            workers = _FIELDS.integer(workers, join(where, "workers"), minimum=1)
        return Profile(
            name,
            "local",
            workers,
            environment=_environment(given, where),
            container=container,
            software=software,
            given=_plain(entry),
        )
    if "workers" in given:
        raise _fail(join(where, "workers"), "is a local profile's; a batch profile has jobs")
    for kind in kinds():  # the section of another kind of batch system: not for this one
        if kind != backend and kind in given:
            raise _fail(
                join(where, kind), f"is for a {kind} profile; this one's backend is {backend}"
            )
    environment = _environment(given, where)
    staging = given.get("staging", STAGINGS[0])
    if staging not in STAGINGS:
        raise _fail(
            join(where, "staging"),
            f"{staging!r} is not supported yet; the only one is {STAGINGS[0]!r} (a filesystem "
            "the batch system's machines share with this one)",
        )
    resources = _FIELDS.mapping(given.get("resources", {}), join(where, "resources"), _RESOURCES)
    jobs = given.get("jobs")
    runtime = given.get("runtime")
    return Profile(
        name,
        backend,
        jobs=None if jobs is None else _FIELDS.integer(jobs, join(where, "jobs"), minimum=1),
        environment=environment,
        memory=_size(resources.get("memory"), join(where, "resources.memory")),
        disk=_size(resources.get("disk"), join(where, "resources.disk")),
        retries=_FIELDS.integer(given.get("retries", 2), join(where, "retries"), minimum=0),
        poll=_seconds(given.get("poll"), join(where, "poll")),
        patience=_seconds(given.get("patience"), join(where, "patience")),
        settings=scheduler_for(backend).settings(
            _FIELDS, given.get(backend, {}), join(where, backend)
        ),
        runtime=None if runtime is None else _runtime(runtime, join(where, "runtime")),
        staging=staging,
        container=container,
        software=software,
        given=_plain(entry),
    )


def _environment(given: Mapping[str, Any], where: str) -> tuple[str, ...]:
    """A profile's ``environment``: the lines that set its software up."""
    lines = _FIELDS.sequence(given.get("environment", []), join(where, "environment"))
    environment = tuple(
        _FIELDS.text(line, f"{join(where, 'environment')}[{index}]")
        for index, line in enumerate(lines)
    )
    if "environment" in given and not environment:
        raise _fail(
            join(where, "environment"),
            "is empty; leave it out for the environment of the shell k4opt is started in",
        )
    return environment


def _plain(value: Any) -> Any:
    """A profile's entry as JSON holds it (a YAML date as its ISO text): what a k4opt entering
    its container is given, and parses as its file said it (:func:`profile_from_entry`)."""
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(item) for item in value]
    if isinstance(value, datetime.date):
        return value.isoformat()
    return value


def profile_from_entry(
    name: str,
    given: Mapping[str, Any] | None,
    source: str,
    container: tuple[str, ...],
    settings: Mapping[str, Any] | None = None,
) -> Profile:
    """The profile ``name`` as its file's entry ``given`` says it (``None``: a built-in one), as
    the k4opt that resolved it read it from ``source``, with the ``container`` command it
    resolved (its program by its absolute path) and the ``settings`` of its batch system as it
    resolved them (paths with ``~`` or relative ones are where they were there). Raises
    :class:`ProfileError` as reading the file would."""
    profile = _built_in()[name] if given is None else _profile(name, given, join("profiles", name))
    resolved = replace(profile, source=source, container=container or profile.container)
    return resolved if settings is None else replace(resolved, settings=dict(settings))


def _runtime(value: object, where: str) -> int:
    """How long a job may run, as a profile says it: a duration (``8h``) or seconds."""
    if isinstance(value, str):
        try:
            return runtime_seconds(value)
        except ValueError as exc:
            raise _fail(where, str(exc)) from None
    return _FIELDS.integer(value, where, minimum=1)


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


def memory_bytes(text: str) -> int:
    """The memory ``--memory`` says (``8GB``, ``500MiB``; a number alone is GB), in bytes.
    :class:`ValueError` otherwise."""
    given = text.strip()
    if given.replace(".", "", 1).isdigit():
        given += "GB"
    match = _SIZE.fullmatch(given)
    size = (
        round(float(match.group(1)) * _UNITS[match.group(2)])
        if match and match.group(2) in _UNITS
        else 0
    )
    if size < 1:
        raise ValueError(
            f"{text!r} is no memory: give a size such as 4GB or 8GB ({', '.join(_UNITS)})"
        )
    return size


_DURATION = re.compile(r"\s*([0-9]+(?:\.[0-9]+)?)\s*(s|m|min|h|d|w)?\s*")
_SECONDS = {None: 1, "s": 1, "m": 60, "min": 60, "h": 3600, "d": 86400, "w": 7 * 86400}


def runtime_seconds(text: str) -> int:
    """How long a job may run as ``--runtime`` says it, in seconds: a duration (``20m``, ``8h``,
    ``2d``, ``1w``; a number alone is seconds) or the name of one of CERN's job flavours, which
    stands for its duration (``workday``: 8 h). :class:`ValueError` otherwise."""
    from k4opt.execution.batch.htcondor import FLAVOURS

    if text.strip() in FLAVOURS:
        return FLAVOURS[text.strip()]
    match = _DURATION.fullmatch(text)
    seconds = round(float(match.group(1)) * _SECONDS[match.group(2)]) if match else 0
    if seconds < 1:
        raise ValueError(
            f"{text!r} is no run time: give a duration such as 20m, 8h or 2d, or one of "
            f"{', '.join(FLAVOURS)}"
        )
    return seconds


def duration(seconds: float) -> str:
    """``seconds`` as a person says a run time: ``20 min``, ``8 h``, ``1 day``, ``3 days``."""
    for size, one, many in ((7 * 86400, "week", "weeks"), (86400, "day", "days")):
        if seconds >= size and seconds % size == 0:
            count = int(seconds // size)
            return f"{count} {one if count == 1 else many}"
    if seconds >= 3600 and seconds % 3600 == 0:
        return f"{int(seconds // 3600)} h"
    if seconds >= 60 and seconds % 60 == 0:
        return f"{int(seconds // 60)} min"
    return f"{seconds:g} s"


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
    Raises :class:`ProfileError` for ``workers`` on a batch profile, ``jobs`` on a local one, a
    batch profile that says nowhere how many jobs, or a profile whose software k4opt must enter
    first (:attr:`Profile.entered`): only the command line starts itself again in it, and a
    session opened here would run on this process's software instead."""
    profile = profile_named(on, path)
    if profile.entered:
        what = "a container" if profile.container else "software"
        raise ProfileError(
            f"profile {profile.name!r} names {what} to run in, which only the command line sets "
            f"up: run the study with k4opt optimize or k4opt evaluate, --on {profile.name}"
        )
    if not profile.batch:
        return local_workers(profile, workers=workers, jobs=jobs, default=default)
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
    if not profile.limited:  # first: what the profile itself must say
        raise ProfileError(
            f"profile {profile.name!r} does not say how long a job may run; say it in the "
            "profile (runtime: 8h), or run the study from the command line, which asks "
            "(--runtime)"
        )
    if not profile.complete:
        from k4opt.execution._placement import settled

        profile = settled(profile)  # what it leaves unsaid, from this process's environment
    return batch_of(profile, capacity)


def local_workers(
    profile: Profile,
    *,
    workers: Workers | None = None,
    jobs: int | None = None,
    default: int | Literal["auto", "inline"] = "inline",
) -> Workers:
    """Where the tasks of a session run on the local ``profile``: ``workers`` if given, else the
    profile's, else ``default``. Raises :class:`ProfileError` for ``jobs``."""
    if jobs is not None:
        raise ProfileError(
            f"--jobs is for a batch profile; {profile.name!r} runs on this machine (--workers)"
        )
    if workers is not None:
        return workers
    return default if profile.workers is None else profile.workers


def batch_of(
    profile: Profile,
    capacity: int,
    launch: Mapping[str, Any] | None = None,
    name: str | None = None,
) -> Batch:
    """The batch of ``capacity`` jobs at once of the :attr:`~Profile.complete` batch profile
    ``profile``; ``launch`` is what a command line settled to make it, which a study keeps, and
    ``name`` what the batch system shows its jobs under (the study's output, by its name)."""
    assert profile.settings is not None
    assert profile.complete
    timing = Timing()
    if profile.poll is not None or profile.patience is not None:
        timing = Timing(
            poll=timing.poll if profile.poll is None else profile.poll,
            patience=timing.patience if profile.patience is None else profile.patience,
            grace=timing.grace,
            overrun=timing.overrun,
        )
    return Batch(
        # how long a job may run as the profile or the command line says it, before what its
        # settings say
        profile.scheduler.manager(profile.settings, profile.runtime, name),
        profile.recipe,
        capacity,
        profile.directory,
        retries=profile.retries,
        timing=timing,
        memory=profile.memory,
        disk=profile.disk,
        profile=profile.name,
        staging=profile.staging,
        launch=launch,
        container=profile.container,
    )
