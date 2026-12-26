"""The identity of what candidates run on: the build of the stack, the system and the variables.

A Key4hep nightly is a slot that a later build overwrites, so a path says nothing of what is in it:
:class:`Build` reads what the stack says of itself. An LCG view is identified by when it was
generated and the SHA-256 of its ``setup.sh`` and of both manifests of its release. A stable release
of Key4hep is one build, identified by its date and the SHA-256 of its ``setup.sh``. Anything else
is *unrecognized*, and identified by the content of the file ``KEY4HEP_STACK`` names, or by that
text if there is no such file. No location enters a build, so ``latest`` and the weekday it points
to are one build.

Every environment variable a program would inherit may change what it does, and a value leaves no
trace in any file. So every variable is compared unless :data:`IGNORED` lists it as known to be
irrelevant (or :data:`PLACE`, :data:`ELSEWHERE`), a user's own ``MY_SCALE`` as much as
``MARLIN_DLL``, or its name names a credential (:func:`~k4opt.credentials.names_credential`:
``ANTHROPIC_API_KEY``, ``HF_TOKEN``): a credential decides whether a program may read something,
never what it computes from what it reads, which is identified by its content. Values are kept as
digests: a difference names a variable, and cannot show its old value.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from k4opt.credentials import names_credential
from k4opt.frozen import FrozenMap
from k4opt.program import TERMINAL
from k4opt.software.errors import SoftwareError
from k4opt.software.overlays import (
    IN_PLACE,
    PROJECT,
    SITE,
    Local,
    Seen,
    identified,
    in_place,
    last_written,
    site_identified,
    sites,
)

type Kind = Literal["lcg", "release", "unrecognized"]

IGNORED = (
    *TERMINAL,  # neither ddsim, k4run nor a worker process is given them
    # shell and terminal state
    "_",
    "PWD",
    "OLDPWD",
    "SHLVL",
    "SHELL",
    "TERM",
    "COLUMNS",
    "LINES",
    "DISPLAY",
    "MOTD_SHOWN",
    # session, login
    "USER",
    "LOGNAME",
    "HOSTNAME",
    "TMPDIR",
    "SSH_*",
    "XDG_RUNTIME_DIR",
    "XDG_SESSION_*",
    "XDG_SEAT",
    "XDG_VTNR",
    "DBUS_*",
    "SELINUX_*",
    # new on every run of a service
    "INVOCATION_ID",
    "JOURNAL_STREAM",
    "MANAGERPID",
    "SYSTEMD_EXEC_PID",
    # bookkeeping of other tools
    "MODULEPATH",
    "CONDA_SHLVL",
    "CONDA_BACKUP_*",
    "VSCODE_*",
    "GIT_PAGER",
    "GIT_EDITOR",
    "GIT_ASKPASS",
    "PYTEST_*",
    # how a terminal is drawn on, and what a k4opt started under a profile's recipe is told
    # (k4opt.execution._restart): a coordinator's alone, which no task reads
    "NO_COLOR",
    "K4OPT_UNDER_RECIPE",
    "K4OPT_LAUNCH",
    "K4OPT_CONTEXT",
    "K4OPT_PROFILES",
    # what a host gives the k4opt it starts in a profile's software (k4opt.execution._entry):
    # removed as it is read, and never a task's
    "K4OPT_ENTRY",
    "K4OPT_RELAY",
    # which batch system a coordinator's client talks to, as its shell said
    # (k4opt.execution.batch.Scheduler.client): none of a task's concern
    "K4OPT_HTCONDOR_CLIENT",
    "K4OPT_HTCONDOR_PYTHON",
    "K4OPT_SLURM_CLIENT",
    # set by ROOT's Python in whatever process imports it, from the build
    "CPPYY_API_PATH",
    "CPPYY_NO_ROOT_FILTER",
)
"""The environment variables known to be irrelevant to what a program does; a name that ends
in ``*`` stands for every name it starts. Every other
variable is compared, but a credential (:func:`is_credential`). A wrongly compared variable costs
a refusal that names it, a wrongly ignored one could cost correctness, so the list stays short."""

PLACE = ("SLURM_*", "_CONDOR_*", "APPTAINER_*", "SINGULARITY_*")
"""The variables a batch system or a container gives what it runs: they say where a program runs.
Neither compared nor carried to a job, which has its own."""

ELSEWHERE = ("K4GEO", "KEY4HEP_STACK", "PYTHONUSERBASE")
"""The variables whose text is not compared because what they lead to is: the geometry, the build,
the interpreter's site directories. They matter as any other, and are carried to a job."""

CREDENTIALS = (
    "KRB5CCNAME",
    "X509_USER_PROXY",
    "X509_USER_CERT",
    "X509_USER_KEY",
    "BEARER_TOKEN",
    "BEARER_TOKEN_FILE",
    "K4OPT_KERBEROS",  # the ticket k5start keeps valid for a study (k4opt.execution._kerberos)
)
"""The environment variables that hold a credential, or say where one is (a Kerberos cache, a
grid proxy, a token), besides those whose name names one
(:func:`~k4opt.credentials.names_credential`): each machine has its own, which says nothing of
what a program computes. Never compared, digested, recorded or written anywhere."""

_KINDS = ("lcg", "release", "unrecognized")
RELEASE_BUILDS = Path("/cvmfs/sw.hsf.org/key4hep/releases")
"""Where the stable releases of Key4hep are, each as ``<date>/<platform>/key4hep-stack/<id>``."""
_LEFT_OUT = (*IGNORED, *PLACE, *ELSEWHERE)
_NAMES = frozenset(name for name in _LEFT_OUT if not name.endswith("*"))
_PREFIXES = tuple(name[:-1] for name in _LEFT_OUT if name.endswith("*"))
_GENERATED = re.compile(rb"^#\s*Generated:[ \t]*(.+?)[ \t\r]*$", re.MULTILINE)
_SHA256 = re.compile(r"[0-9a-f]{64}")


def is_credential(name: str) -> bool:
    """Whether the environment variable ``name`` holds a credential, or says where one is
    (:data:`CREDENTIALS`, or a name that names one): never compared, recorded or written."""
    return name in CREDENTIALS or names_credential(name)


CONTEXT = "K4OPT_CONTEXT"
"""The environment variable that names, separated by spaces, the variables whose value the
environment's own setup derives from where it runs (``JULIA_PROJECT`` from ``HOME``), as k4opt
found them by setting the environment up in two places
(:func:`k4opt.execution._placement.context_variables`): set by that environment's recipe, so
that the coordinator and its jobs leave the same ones out. They say where a program runs, not
what it runs; every other variable is compared."""


CONTEXTUAL = frozenset({"JULIA_PROJECT"})
"""The variables :data:`CONTEXT` may name: those an environment's setup may derive from where it
runs that are known not to change what a program of a study computes. The Key4hep stack sets
``JULIA_PROJECT`` from ``HOME``, and no program k4opt runs is Julia's. ``HOME`` itself is not
one: a program reads files from it (``~/.rootrc``), so a batch profile's recipe sets it, to the
home the jobs have (:func:`k4opt.execution._placement.settled`). Any other is compared whatever
a recipe says (a calibration file named from ``HOME`` is the user's choice of data), and a setup
that derives one from where it runs is refused
(:func:`k4opt.execution._placement.context_variables`)."""


def _context(variables: Mapping[str, str]) -> frozenset[str]:
    """What :data:`CONTEXT` names in ``variables`` of :data:`CONTEXTUAL`."""
    return frozenset(variables.get(CONTEXT, "").split()) & CONTEXTUAL


COPY = re.compile(
    r"(?<![^:;,\s=])/[^:;,\s=]*/\.k4opt/snapshots/"
    r"(?P<kind>workspace|k4opt|python|bin|site|build)-(?P<digest>[0-9a-f]{16})(?=[/:;,\s]|$)"
)
"""A copy a study runs from (:mod:`k4opt.execution._snapshot`), in the value of a variable. It lies
beside the output, so where it is says nothing of the software."""

IN_COPY = re.compile(
    r"/(?:.*/)?\.k4opt/snapshots/"
    r"(?P<name>(?P<kind>workspace|k4opt|python|bin|site|build)-[0-9a-f]{16})(?=/|$)",
    re.DOTALL,
)
"""The copy a path lies in, matched at the start of the path, whatever its directories."""


def _without_place(name: str, text: str, variables: Mapping[str, str]) -> str:
    """The ``text`` of the variable ``name`` with each copy (:data:`COPY`) by its name alone, which
    is that of its content: which copy a variable leads to, and their order, count. A study has one
    workspace, so an edit there is no other software; nor is one in a CLDConfig that only
    ``CLDCONFIG`` leads to. The files a stage read there are compared instead."""

    def named(found: re.Match[str]) -> str:
        copy = f"{found['kind']}-{found['digest']}"
        alone = name == "CLDCONFIG" and not any(
            copy in value for other, value in variables.items() if other != name
        )
        return f"<{found['kind'] if alone or found['kind'] == 'workspace' else copy}>"

    return COPY.sub(named, text)


def _compared(name: str, context: frozenset[str] = frozenset()) -> bool:
    return (
        name not in _NAMES
        and name not in context
        and not name.startswith(_PREFIXES)
        and not is_credential(name)
    )


def compared_variables(environment: Mapping[str, str] | None = None) -> dict[str, str]:
    """The variables of ``environment`` (``os.environ`` if ``None``) that are compared, as they
    are: what a process can change of what it runs on without touching a file, which is far cheaper
    to look at than :meth:`Software.now`."""
    variables = os.environ if environment is None else environment
    context = _context(variables)
    return {name: value for name, value in variables.items() if _compared(name, context)}


def carried_variables(environment: Mapping[str, str] | None = None) -> dict[str, str]:
    """The variables of ``environment`` (``os.environ`` if ``None``) that may change what a program
    does: those compared (:func:`compared_variables`), and :data:`ELSEWHERE`."""
    variables = os.environ if environment is None else environment
    also = {name: variables[name] for name in ELSEWHERE if name in variables}
    return compared_variables(variables) | also


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _digest(path: Path) -> str | None:
    """The SHA-256 of the file ``path``, ``None`` if it cannot be read."""
    try:
        return _sha256(path.read_bytes())
    except OSError:
        return None


def _keys(data: object, keys: frozenset[str], where: str) -> Mapping[str, object]:
    """``data`` as a mapping with exactly ``keys``; :class:`SoftwareError` naming ``where``."""
    if not isinstance(data, Mapping) or set(data) != keys:
        raise SoftwareError(f"{where} is not an object of {sorted(keys)}: {data!r}")
    return data


def _text(value: object, where: str) -> str | None:
    if value is not None and not isinstance(value, str):
        raise SoftwareError(f"{where} is {value!r}, not text")
    return value


@dataclass(frozen=True, slots=True)
class Build:
    """One build of the stack, whichever place holds it.

    ``kind`` says how it was recognized: ``lcg`` (a nightly), ``release`` (a stable release of
    Key4hep) or ``unrecognized``. ``release`` and ``platform`` are what its place says
    (``devkey-head`` or ``2026-04-08``, ``x86_64-el9-gcc16-opt``), ``built``
    the time an LCG view says it was generated, as it writes it, and ``digests`` the SHA-256 of
    each file that identifies it, by role, ``None`` for one that cannot be read.
    """

    kind: Kind
    release: str | None
    platform: str | None
    built: str | None
    digests: Mapping[str, str | None]

    def __post_init__(self) -> None:
        object.__setattr__(self, "digests", FrozenMap(self.digests))

    @classmethod
    def of(cls, stack: str | None) -> Build:
        """The build ``stack`` (the value of ``KEY4HEP_STACK``) names, read now."""
        if not stack:
            return cls("unrecognized", None, None, None, {})
        path = Path(os.path.realpath(stack))  # latest/<platform> leads to a weekday's
        try:
            setup = path.read_bytes()
        except OSError:
            return cls("unrecognized", None, None, None, {"text": _sha256(stack.encode())})
        unrecognized = cls("unrecognized", None, None, None, {"setup": _sha256(setup)})
        return _lcg(path, setup) or _release(path, setup) or unrecognized

    @property
    def label(self) -> str:
        """The build for a person: ``LCG devkey-head, built Sat Nov 7 04:17:32 2026``, ``release
        2026-04-08``."""
        if self.kind == "lcg":
            return f"LCG {self.release}, built {' '.join((self.built or '').split())}"
        if self.kind == "release":
            return f"release {self.release}"
        return "unrecognized stack"

    def to_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "release": self.release,
            "platform": self.platform,
            "built": self.built,
            "digests": dict(self.digests),
        }

    @classmethod
    def from_dict(cls, data: object) -> Build:
        """The build :meth:`to_dict` wrote, checked; raises :class:`SoftwareError`."""
        entry = _keys(data, _BUILD, "the build")
        kind = entry["kind"]
        if kind not in _KINDS:
            raise SoftwareError(f"the build's kind is {kind!r}, no kind of build")
        digests = entry["digests"]
        if not isinstance(digests, Mapping):
            raise SoftwareError(f"the build's digests are {digests!r}, not an object")
        return cls(
            cast(Kind, kind),
            _text(entry["release"], "the build's release"),
            _text(entry["platform"], "the build's platform"),
            _text(entry["built"], "the build's time"),
            {str(role): _text(value, f"its {role} digest") for role, value in digests.items()},
        )


_BUILD = frozenset(("kind", "release", "platform", "built", "digests"))


def _lcg(path: Path, setup: bytes) -> Build | None:
    """The build of the LCG view whose ``setup.sh`` is at ``path``, as
    ``…/views/<release>/<slot>/<platform>/setup.sh``, with the manifests of its release in
    ``…/nightlies/<release>/<slot>/``; ``None`` for anything else."""
    generated = _GENERATED.search(setup)
    if generated is None or len(path.parts) < 6 or path.parts[-5] != "views":
        return None
    release, slot, name = path.parts[-4:-1]
    manifests = path.parents[4] / "nightlies" / release / slot
    return Build(
        "lcg",
        release,
        name,
        generated.group(1).decode(errors="replace"),
        {
            "setup": _sha256(setup),
            "LCG_externals": _digest(manifests / f"LCG_externals_{name}.txt"),
            "LCG_contrib": _digest(manifests / f"LCG_contrib_{name}.txt"),
        },
    )


def _release(path: Path, setup: bytes) -> Build | None:
    """The build of the stable release whose ``setup.sh`` is at ``path``, below
    :data:`RELEASE_BUILDS` as ``<date>/<platform>/key4hep-stack/<id>/setup.sh``; ``None`` for
    anything else."""
    builds = os.path.realpath(RELEASE_BUILDS)  # as ``path`` is
    if not path.is_relative_to(builds):
        return None
    match path.relative_to(builds).parts:
        case (date, name, "key4hep-stack", _, "setup.sh"):
            return Build("release", date, name, None, {"setup": _sha256(setup)})
    return None


def release_setups(build: Build) -> list[Path]:
    """Every ``setup.sh`` the release ``build`` names has for its platform now, one unless it was
    installed again; empty if there is none, or CernVM-FS is not there."""
    names = build.release or "", build.platform or ""
    if not all(re.fullmatch(r"\w[\w.-]*", name, re.ASCII) for name in names):
        return []  # as a file may say it: no directory of a release, but perhaps one elsewhere
    stack = RELEASE_BUILDS.joinpath(*names, "key4hep-stack")
    return sorted(stack.glob("*/setup.sh"))


@dataclass(frozen=True, slots=True)
class System:
    """What of the machine a program depends on: the ``os``, the ``glibc`` version and the
    ``architecture``, each ``None`` where the system does not say. The ``os`` is the platform it
    is built for, as ``/etc/os-release`` names it (``PLATFORM_ID``: ``el9`` for RHEL, AlmaLinux
    and Rocky Linux 9 alike, which run the same builds: Key4hep's are named by it), or else its
    name and major version (``ubuntu 24``). lxplus runs RHEL 9 and CERN's batch machines
    AlmaLinux 9: one system."""

    os: str | None
    glibc: str | None
    architecture: str | None

    @classmethod
    def now(cls) -> System:
        """This machine's."""
        try:
            release = platform.freedesktop_os_release()
        except OSError:
            name = None
        else:
            platform_id = release.get("PLATFORM_ID", "").removeprefix("platform:").strip()
            major = release.get("VERSION_ID", "").split(".")[0]
            name = platform_id or " ".join(filter(None, (release.get("ID"), major))) or None
        library, version = platform.libc_ver()
        glibc = version if library == "glibc" and version else None
        return cls(name, glibc, platform.machine() or None)

    @property
    def label(self) -> str:
        """The system for a person: ``el9, glibc 2.34, x86_64``."""
        glibc = None if self.glibc is None else f"glibc {self.glibc}"
        return ", ".join(part for part in (self.os, glibc, self.architecture) if part) or "unknown"

    def to_dict(self) -> dict[str, object]:
        return {"os": self.os, "glibc": self.glibc, "architecture": self.architecture}

    @classmethod
    def from_dict(cls, data: object) -> System:
        """The system :meth:`to_dict` wrote, checked; raises :class:`SoftwareError`."""
        entry = _keys(data, _SYSTEM, "the system")
        return cls(
            _text(entry["os"], "the system's os"),
            _text(entry["glibc"], "the system's glibc"),
            _text(entry["architecture"], "the system's architecture"),
        )


_SYSTEM = frozenset(("os", "glibc", "architecture"))


@dataclass(frozen=True, slots=True)
class Software:
    """What candidates run on: the ``build``, the ``system`` and the SHA-256 of each compared
    variable by its name (``variables``), a local entry of a search path by the content it leads to
    (:mod:`k4opt.software.overlays`). Equal :attr:`id`\\ s, the same software. ``local`` says where
    each local entry is and what it holds: recorded, never part of the :attr:`id`, so the same
    build at another prefix is the same software.

    A record of one candidate holds the variables as one digest (:attr:`variables_sha256`,
    :meth:`to_dict` without ``variables``), since every record of a session holds the same: read
    back, ``variables`` is empty and ``digest`` holds it, which identifies them as well but cannot
    name one that differs."""

    build: Build
    system: System
    variables: Mapping[str, str]
    local: tuple[Local, ...] = ()
    site: str | None = None
    digest: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "variables", FrozenMap(self.variables))
        object.__setattr__(self, "local", tuple(self.local))

    @property
    def variables_sha256(self) -> str:
        """The SHA-256 of the variables' digests, by name: one digest of them all."""
        if self.digest is not None:
            return self.digest
        text = json.dumps(dict(self.variables), sort_keys=True, separators=(",", ":"))
        return _sha256(text.encode())

    @classmethod
    def now(
        cls, environment: Mapping[str, str] | None = None, site: Sequence[str] | None = None
    ) -> Software:
        """What this process would run on now: of ``environment`` (``os.environ`` if ``None``) and
        of the interpreter's ``site`` directories (:func:`~k4opt.software.overlays.sites` if
        ``None``), with the packages installed in place there."""
        variables = os.environ if environment is None else environment
        context = _context(variables)
        digests: dict[str, str] = {}
        local: list[Local] = []
        seen: Seen = {}
        compared = compared_variables(variables)
        for name, value in sorted(variables.items()):
            if _compared(name, context):
                text, found = identified(name, value, seen)
                digests[name] = _sha256(os.fsencode(_without_place(name, text, compared)))
                local += found
        site = sites() if site is None else site
        text, found = site_identified(site, in_place(site), seen)
        local += found
        build = Build.of(variables.get("KEY4HEP_STACK"))
        site_digest = _sha256(os.fsencode(text))
        return cls(build, System.now(), digests, tuple(local), site_digest)

    @property
    def id(self) -> str:
        """The SHA-256 of all of it but where its local entries are."""
        parts = {
            "build": self.build.to_dict(),
            "system": self.system.to_dict(),
            "variables": self.variables_sha256,
            "site": self.site,
        }
        return _sha256(json.dumps(parts, sort_keys=True, separators=(",", ":")).encode())

    def differences(self, now: Software) -> list[str]:
        """What differs in ``now``, each said for a person; empty for the same software."""
        found = []
        if self.build != now.build:
            found.append(_build_difference(self.build, now.build))
        if self.system != now.system:
            found.append(f"the system is {now.system.label}, not {self.system.label}")
        if self.digest is not None or now.digest is not None:  # one of them names none
            if self.variables_sha256 != now.variables_sha256:
                found.append("the environment's variables differ")
            names: list[str] = []
        else:
            names = sorted({*self.variables, *now.variables})
        changed = [n for n in names if self.variables.get(n) != now.variables.get(n)]
        rebuilt = [n for n in changed if _rebuilt(self, now, n)]
        for name in rebuilt:
            where = _said(_rebuilt(self, now, name))
            found.append(f"the files {name} leads to in {where} changed")
        others = [n for n in changed if n not in rebuilt]
        if others:
            found.append(f"the environment differs in {', '.join(others)}")
        if self.site != now.site:
            paths = [each for n in (SITE, IN_PLACE, PROJECT) for each in _rebuilt(self, now, n)]
            where = _said(paths) if paths else "the interpreter's site directories"
            found.append(f"what Python imports from {where} changed")
        return found

    def to_dict(self, variables: bool = True) -> dict[str, object]:
        """As JSON data; the variables each by name, or, without ``variables``, as one digest
        (:attr:`variables_sha256`)."""
        if variables and self.digest is not None:
            raise SoftwareError("software read with one digest of its variables cannot name them")
        return {
            "id": self.id,
            "build": self.build.to_dict(),
            "system": self.system.to_dict(),
            "variables": dict(self.variables) if variables else self.variables_sha256,
            "local": [entry.to_dict() for entry in self.local],
            "site": self.site,
        }

    @classmethod
    def from_dict(cls, data: object) -> Software:
        """The software :meth:`to_dict` wrote, checked: its ``id`` is that of its parts. Raises
        :class:`SoftwareError`."""
        entry = _keys(data, _SOFTWARE, "the software")
        variables: object = entry["variables"]
        digest: str | None = None
        if isinstance(variables, str) and _SHA256.fullmatch(variables):
            digest = variables
            variables = {}
        if not isinstance(variables, Mapping) or not all(
            isinstance(value, str) and _SHA256.fullmatch(value) for value in variables.values()
        ):
            raise SoftwareError("the software's variables are neither digests by name nor one")
        local = entry["local"]
        if not isinstance(local, Sequence) or isinstance(local, str):
            raise SoftwareError(f"the software's local entries are {local!r}, not a list")
        site = entry["site"]
        if site is not None and not (isinstance(site, str) and _SHA256.fullmatch(site)):
            raise SoftwareError(f"the software's site is {site!r}, no digest")
        software = cls(
            Build.from_dict(entry["build"]),
            System.from_dict(entry["system"]),
            dict(variables),
            tuple(_local(item) for item in local),
            site,
            digest,
        )
        if entry["id"] != software.id:
            raise SoftwareError(f"the software's id {entry['id']!r} is not that of its parts")
        return software


_SOFTWARE = frozenset(("id", "build", "system", "variables", "local", "site"))
_LOCAL = frozenset(("variable", "path", "sha256", "files", "bytes", "content"))


def _local(data: object) -> Local:
    entry = _keys(data, _LOCAL, "a local entry")
    variable, path, sha256 = entry["variable"], entry["path"], entry["sha256"]
    files, size, content = entry["files"], entry["bytes"], entry["content"]
    if not isinstance(variable, str) or not isinstance(path, str):
        raise SoftwareError(f"a local entry names no variable and path: {data!r}")
    if not isinstance(sha256, str) or not _SHA256.fullmatch(sha256):
        raise SoftwareError(f"a local entry's sha256 is {sha256!r}, no digest")
    if not all(isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in (files, size)):
        raise SoftwareError(f"a local entry's files and bytes are no counts: {data!r}")
    if not isinstance(content, bool):
        raise SoftwareError(f"a local entry's content is {content!r}, not true or false")
    return Local(variable, path, sha256, files, size, content)  # type: ignore[arg-type]


def _rebuilt(then: Software, now: Software, name: str) -> list[tuple[Local, Local]]:
    """The local entries of ``name`` in ``now`` that hold other content than the entries in the
    same places of the variable in ``then`` (a build rebuilt, here or after it moved), each with
    that one; empty if it has other local entries, or the same content in each."""
    before = [entry for entry in then.local if entry.variable == name]
    after = [entry for entry in now.local if entry.variable == name]
    if not before or len(before) != len(after):
        return []
    pairs = zip(after, before, strict=True)
    return [(entry, old) for entry, old in pairs if entry.sha256 != old.sha256]


def _said(entries: Sequence[tuple[Local, Local]]) -> str:
    """Where ``entries`` are, each with what changed there."""
    said = ((entry.path, last_written(entry, old)) for entry, old in entries)
    return ", ".join(path if last is None else f"{path} ({last})" for path, last in said)


def _build_difference(then: Build, now: Build) -> str:
    if then.label != now.label:
        return f"the Key4hep build is {now.label}, not {then.label}"
    roles = dict.fromkeys([*then.digests, *now.digests])
    changed = [role for role in roles if then.digests.get(role) != now.digests.get(role)]
    return f"the Key4hep build {now.label} is another one (other {', '.join(changed)})"
