"""What a stage used: the *footprint* of one observed run of a program, read from its raw traces.

A program run observed at the ``files`` level (:data:`k4opt.program.Observation`) leaves one trace
by process, which says each file it opened, each it failed to open, each program it started and
each connection it made. :func:`observe` reads them into a :class:`Footprint`, writes it beside the
stage's logs (:data:`FOOTPRINT`, gzipped JSON, kept private) and removes the traces; what the
record keeps of it is short (:meth:`Footprint.summary`): the packages of the stack the stage used,
the local entries it read from, the files it read that nothing else identifies, and whether it
used the network.

Each file the stage read is identified as it is when the stage ended: a file on CVMFS by the
content key CVMFS keeps of it, without reading it, any other by its SHA-256 (:mod:`k4opt.hashing`),
and a directory by the names in it (what a scan of it found). A file reached through a link is kept
under both names, so that a link retargeted to another file is seen though the old file stays. What
the stage made, what it was given and what it wrote, and the kernel's own files (:data:`IGNORED`),
are not part of it. A footprint *holds* (:meth:`Footprint.changes`) while each file it read is the
same, each directory holds the same names and no path it failed to find exists: so far as opening
files goes, the stage would find what it found. A file that could not be identified, or that
changed while the stage ran, never holds: what is not known is taken to differ.

A footprint is *complete* when its traces could be read to the end: every file the run opened or
looked for is in it, but one a thread was opening or looking at when the program's end killed it,
which it never had an answer about. A path a process named relative to its working directory, where
the trace does not say that directory (``access("name")``), is from the directory the program
started in, so long as no process changed its own (``chdir``): after one did, such a path is not
known.
Whether a path is there, looked at without opening it (``stat``, ``access``), is: one found must
still be there, one not found must still not be, each as the call
looked (a link followed, or the link itself: one that leads nowhere is not there, but is there as
named), what an ``access`` was granted or refused must still be, and a link the run read (as
``realpath`` does, which then opens the file by its own name) or changed its directory by must still
say the same. A file a
process read before it emptied it or made it anew was there before the run, which changed it: it
never holds. That is not every dependency of the run: what was decided from a file's size or time,
and an import that failed in Python, which answers from a listing it keeps, are not in it. With the
same software, both can only concern files outside the stack and the local builds.

At the ``libraries`` level only the libraries the loader loaded are known (``LD_DEBUG``): enough to
say which packages ran, not what else was read, so such a footprint never holds for another study.
"""

from __future__ import annotations

import errno
import functools
import gzip
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import time
import zlib
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from k4opt.errors import is_io_failure
from k4opt.frozen import Json
from k4opt.hashing import read_sha256, sha256_of, stat_of
from k4opt.jsonio import replace
from k4opt.program import Observation
from k4opt.software.errors import SoftwareError
from k4opt.software.overlays import _BESIDE, _LIBRARY, _MODULES, Local, _recent, apart, role_of

FOOTPRINT = "footprint.json.gz"
"""The file in a stage's directory that holds its footprint."""

SCHEMA = "k4opt.footprint/1"

IGNORED = ("/proc", "/sys", "/dev", "/run", "/var/run", "/var/lib/sss")
"""Where what a stage reads is the kernel's or the session's, never an input: the processes, the
devices, and the caches of the user database, which change as anyone logs in."""

SYSTEM = ("/usr", "/lib", "/lib64", "/bin", "/sbin", "/etc", "/opt/rh")
"""Where the system's package manager installs: identified, roughly, by the system
(:class:`~k4opt.software.System`), never listed among a stage's undeclared inputs. ``/opt/rh``
holds the compilers of Red Hat's toolsets (``gcc-toolset-13``), installed as system packages,
which differ from one machine to another (lxplus has some, CERN's batch machines none) and
which the stack's tools look for. ``/usr/local``, where software is installed by hand, is not
the system's, nor is the rest of ``/opt``, nor ``/var``."""

SERVICES = (
    "/var/run/nscd/socket",
    "/run/nscd/socket",
    "/var/lib/sss/pipes",
    "/run/systemd/journal",
    "/dev/log",
    "/run/dbus/system_bus_socket",
    "/var/run/dbus/system_bus_socket",
)
"""The local sockets of the system's own services (the user database, the journal, the system
bus), a connection to which is no input; one to any other may answer with anything."""

_LOCAL_SYSTEM = ("/usr/local",)

STACK = (
    "/cvmfs/sft.cern.ch",
    "/cvmfs/sft-nightlies.cern.ch",
    "/cvmfs/sw.hsf.org",
    "/cvmfs/sw-nightlies.hsf.org",
    "/cvmfs/geant4.cern.ch",
)
"""The CVMFS repositories the stack and its data come from: the LCG releases and nightlies, the
Key4hep ones and Geant4's data, all in directories of one version each, which the build and the
variables that name them (``G4LEDATA``) identify. Any other repository holds data like any other
filesystem: what a stage reads there is an undeclared input."""

_PACKAGE = re.compile(
    r"^/cvmfs/[^/]+/lcg/(?:nightlies/[^/]+/[^/]+|releases|latest)/(?:[^/]+/)*?"
    r"(?P<name>[^/]+)/(?P<version>[^/]+)/(?:x86_64|aarch64)-[^/]+/"
)
"""A file of an LCG package, in a nightly, a release or ``latest`` (where a nightly's package
directory links to when the build is shared, ``ROOT/6.40.04-edf55``): the package's name and
version."""

_COMPILED = re.compile(r"/([^/]+)\.(?!opt-)[^/.]+(?:\.opt-[^/.]+)?\.pyc$")
"""What Python compiled of the module ``\\1.py``, by its name."""
_BYTECODE = re.compile(r"\.pyc(?:\.\d+)?$")
"""A file Python writes what it compiled to; with a number, until it is complete."""
_REGISTRY = (".rootmap", ".components")
"""Files every package on the library path has read, whether its code runs or not: the registries
ROOT and Gaudi look a plugin up in."""

_MAKES = frozenset(
    (b"rename", b"renameat", b"renameat2", b"link", b"linkat", b"symlink", b"symlinkat", b"mkdir")
) | {b"mkdirat"}
"""The calls by which a program makes a path other than by opening it: the path is the last one
they name (``rename(from, to)``, ``symlinkat(target, dirfd, path)``)."""
_SENDS = frozenset((b"connect", b"sendto", b"sendmsg"))
"""The calls that name where a socket reaches: a connection, or a datagram sent without one."""
_LOOKS = frozenset(
    (b"stat", b"lstat", b"newfstatat", b"statx", b"access", b"faccessat", b"faccessat2")
) | {b"readlink", b"readlinkat"}
"""The calls by which a program looks whether a path is there (and what it may do with it, or
where a link leads) without opening it: ``os.path.exists``, ``access(path, R_OK)``,
``os.path.realpath``."""
_AT = re.compile(rb"^AT_FDCWD<([^>\\]*(?:\\.[^>\\]*)*)>")
"""What a call that may name a path from the working directory of its process starts with: that
directory."""
_MOVES = frozenset((b"chdir", b"fchdir"))
"""The calls by which a process changes its working directory, from which a path the trace does
not place is relative (``access("name")``)."""
_CALLS = _MAKES | _SENDS | _LOOKS | _MOVES
_CALLS |= {b"open", b"openat", b"openat2", b"execve", b"execveat", b"socket"}
_GONE = rb"(?:\(deleted\))?"
"""What strace writes after the path of a descriptor whose file was removed: ``3</path>(deleted)``.
Older ones leave what the kernel says, within it: ``3</path (deleted)>`` (:data:`_DELETED`)."""
_RESULT = re.compile(
    rb"^(?P<ret>-?\d+|\?)(?:<(?P<fd>[^>\\]*(?:\\.[^>\\]*)*)>" + _GONE + rb")?"
    rb"(?: (?P<errno>E[A-Z0-9]+)\b.*)?$"
)
"""What a call returned, as strace writes it after ``) = ``: a number, with the path of the
descriptor (``3</usr/lib64/libc.so.6>``), or ``-1`` and the error (``-1 ENOENT (No such ...)``), or
``?`` for a process killed in the call."""
_KILLED = re.compile(
    rb"^(?P<call>[a-z0-9_]+|\?+)\(.*(?:= \?(?: <unavailable>)?|<detached \.\.\.>)$"
)
"""The last line of a thread that was killed in a call, as a program that ends kills those it left
running: ``openat(...) = ?``, ``openat(...) = ? <unavailable>``, ``openat(... <detached ...>``, or
``???() = ?`` for one killed before it made the call."""
_STRING = rb'"([^"\\]*(?:\\.[^"\\]*)*)"'
_PLACE = rb"(?:AT_FDCWD|-?\d+)(?:<([^>\\]*(?:\\.[^>\\]*)*)>" + _GONE + rb")?, "
"""The directory a call starts from, as strace writes it before the path."""
_DIRFD = re.compile(rb"^" + _PLACE + _STRING)
_NAMED = re.compile(rb"(?:" + _PLACE + rb")?" + _STRING)
_PATH = re.compile(rb"^" + _STRING)
_ESCAPE = re.compile(rb"\\(x[0-9a-fA-F]{2}|[0-7]{1,3}|.)")
_SIMPLE = {b"n": b"\n", b"t": b"\t", b"r": b"\r", b"v": b"\v", b"f": b"\f"}
_WRITES = re.compile(rb"\b(O_WRONLY|O_TRUNC|O_TMPFILE)\b")
"""An open whose file the program wrote, never read: write-only, emptied, or a new nameless file.
Read-write is not one (a database opened to be queried), nor is create without exclusive (an
existing file opened as it is): such a file is read, and one the run then changed has no
identity."""
_CREATES = (re.compile(rb"\bO_CREAT\b"), re.compile(rb"\bO_EXCL\b"))
_ANEW = re.compile(rb"\b(O_TRUNC|O_TMPFILE)\b")
"""A write that leaves nothing of what the file held: emptied, or a new nameless file."""
"""An open that makes the file anew, or fails: a file of the run's own."""
_UNREADABLE = 5
"""How many lines a footprint keeps of those its traces held that could not be read."""
_INET = re.compile(rb"sa_family=(AF_INET6?)\b(?P<rest>.*)")
_UNIX = re.compile(
    rb'sa_family=AF_UNIX, sun_path=(?P<abstract>@?)"(?P<path>[^"\\]*(?:\\.[^"\\]*)*)"'
)
_SOCKET = re.compile(rb"^(?P<family>AF_INET6?)\b")
_LOADED = re.compile(rb"^\s*\d+:\s+calling init: (?P<path>.+?)\s*$")
MISSING = "missing"
"""How a stage failed to open a path that was not there, links followed: one that leads nowhere is
not there either."""
READ, WRITE, READ_WRITE, EXECUTE = "read", "write", "read-write", "execute"
"""How a stage was refused a path, or granted one it looked at: what the call asked of it."""
THERE = "there"
"""How a stage found a path it looked at without opening it, asking nothing more of it, links
followed (``stat``)."""
NAMED, ABSENT = "there as named", "absent as named"
"""How a stage found a path it looked at without following a link it is (``lstat``), or found
nothing by that name: a link that leads nowhere is there as named."""
_FOUND = (THERE, NAMED)
_GRANTED = "granted "
"""What the way a path was found starts with when the call asked more than that it is there:
``granted read``, as :meth:`Footprint.looked` says it."""
_LINK = "link to "
"""What the way a path was found starts with when the program read a link: ``link to v1``."""
_ACCESS = {
    READ: (os.R_OK, "read"),
    WRITE: (os.W_OK, "written"),
    READ_WRITE: (os.R_OK | os.W_OK, "read and written"),
    EXECUTE: (os.X_OK, "run"),
    "read-execute": (os.R_OK | os.X_OK, "read and run"),
    "write-execute": (os.W_OK | os.X_OK, "written and run"),
    "read-write-execute": (os.R_OK | os.W_OK | os.X_OK, "read, written and run"),
}
"""What :func:`os.access` asks for each way a path was refused or granted, and what it says once
granted: every mode an ``access`` call can ask together (``R_OK|X_OK``), as one."""
_BY_MASK = {mask: how for how, (mask, _) in _ACCESS.items()}
_RDWR = re.compile(rb"\bO_RDWR\b")
_WRONLY = re.compile(rb"\bO_WRONLY\b")
_MISSING = (b"ENOENT", b"ENOTDIR")
_DENIED = (b"EACCES", b"EPERM")
_CVMFS = "/cvmfs/"
"""Where CVMFS is mounted: its files are identified by the content key it keeps of each."""
_NO_ATTRIBUTE = frozenset(
    {getattr(errno, "ENOATTR", errno.ENODATA), errno.ENODATA, errno.ENOTSUP, errno.EOPNOTSUPP}
)
"""What :func:`os.getxattr` raises for an extended attribute a file does not have, or that its
filesystem does not keep: none to identify it by, unlike a filesystem that fails to give one."""
_SPECIAL = "special"
"""The identity of a device, a pipe or a socket: none that says what it gives."""
_LISTED = "names:"
"""What the identity of a directory starts with."""
_DELETED = " (deleted)"
"""What the kernel adds to the path of a descriptor whose file was removed. A file on CVMFS that is
still there can be said to be too: what it is now says whether it is."""


def _unescape(text: bytes) -> str:
    """A string as strace writes it (C escapes), as a path."""
    if b"\\" not in text:
        return os.fsdecode(text)

    def one(match: re.Match[bytes]) -> bytes:
        code = match.group(1)
        if code[:1] == b"x":
            return bytes([int(code[1:], 16)])
        if code[:1].isdigit():
            return bytes([int(code, 8) & 0xFF])
        return _SIMPLE.get(code, code)

    return os.fsdecode(_ESCAPE.sub(one, text))


def _descriptor(path: bytes) -> str:
    """The path of a descriptor as strace writes it, without what says its file was removed."""
    return _unescape(path).removesuffix(_DELETED)


def _under(path: str, roots: Iterable[str]) -> bool:
    return any(path == root or path.startswith(root.rstrip("/") + "/") for root in roots)


def identity(path: str, since: int | None = None) -> str | None:
    """What identifies ``path`` now, ``None`` if nothing is there to read (it went, or a link on
    its way leads nowhere) or it changed at or after the time ``since`` (in nanoseconds): then what
    it is now need not be what a run that began at that time read. Raises the :class:`OSError` of
    a filesystem that cannot say what is there (an I/O error, a stale handle, a permission that
    went with a token, :func:`k4opt.errors.is_io_failure`): that is neither a file that changed nor
    one that went, and whoever asked takes it for the machine's failure. ``names:`` and the
    SHA-256 of the names in a directory (but ``__pycache__``, which Python makes as it imports,
    whoever runs it), ``cvmfs:`` and the content key CVMFS keeps of a file on it (read without
    the file), ``sha256:`` and the SHA-256 of any other
    file, read once per version of it (:func:`k4opt.hashing.sha256_of`), or each time while it
    changed just now, and ``special`` for a device, a pipe or a socket, which may give other data
    every time it is read and so never vouches for what was read (:meth:`Footprint.changes`)."""
    try:
        status = os.stat(path)
        if since is not None and max(status.st_mtime_ns, status.st_ctime_ns) >= since:
            return None
        if stat.S_ISDIR(status.st_mode):  # what Python makes of its own accord is no name
            names = "\0".join(sorted(set(os.listdir(path)) - {"__pycache__"}))
            return _LISTED + hashlib.sha256(os.fsencode(names)).hexdigest()
        if not stat.S_ISREG(status.st_mode):
            return _SPECIAL
        if path.startswith(_CVMFS):
            for key in ("user.hash", "user.chunk_list"):
                try:
                    value = os.getxattr(path, key)
                except OSError as exc:
                    # an attribute it does not have, or a mount without them, is read by its
                    # bytes instead; one CVMFS cannot give now raises: no other identity of it
                    if exc.errno in _NO_ATTRIBUTE:
                        continue
                    raise
                return "cvmfs:" + hashlib.sha256(value).hexdigest()
        stamp = (status.st_size, status.st_mtime_ns, status.st_ctime_ns, status.st_ino)
        if _recent(stamp, time.time_ns()):  # its stat cannot tell it from a rewrite in that tick
            return "sha256:" + read_sha256(path)
        return "sha256:" + sha256_of(path, stamp)
    except OSError as exc:
        if is_io_failure(exc):
            raise
        return None


@dataclass(frozen=True, slots=True)
class Footprint:
    """What one observed run of a program read, found missing and started.

    ``level`` is how it was observed. ``read`` holds each file and directory it opened, by its
    path, with its :func:`identity`; ``missing`` each path it failed to find, ``denied`` each it was
    refused, with what each call refused asked of it (:data:`READ`, :data:`WRITE`,
    :data:`READ_WRITE`, :data:`EXECUTE`), ``ran`` each program it started and ``connected`` what
    it reached outside this machine's own services: each network address it connected to, each
    network socket it made (``AF_INET socket``: a datagram needs no connection) and each other
    local socket it connected to (``unix:<path>``), whose answers may come from anywhere.
    ``unread`` counts the lines of its traces that could not be read, of which ``unreadable``
    holds the first few, or why it is incomplete: a footprint with any is incomplete, and so is
    one at another level than ``files``. ``made`` holds the paths it wrote or made outside what
    the stage was given or made in its own directory: what a path another stage looked for in
    vain may have become since (a cache), by the study's own doing. ``found`` holds each path it
    looked at without opening it (``stat``, ``access``), with what each call found: there
    (:data:`THERE`; :data:`NAMED` for one that did not follow a link, ``lstat``), granted what an
    ``access`` asked (:data:`READ`, ...), a link it read, with what it says (``link to v1``), or,
    not following a link, nothing by that name (:data:`ABSENT`; one that followed links and found
    nothing is :attr:`missing`): what it found may have decided what the run did."""

    level: Observation
    read: Mapping[str, str | None] = field(default_factory=dict)
    missing: tuple[str, ...] = ()
    denied: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    ran: tuple[str, ...] = ()
    connected: tuple[str, ...] = ()
    unread: int = 0
    unreadable: tuple[str, ...] = ()
    made: tuple[str, ...] = ()
    found: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def complete(self) -> bool:
        """Whether it says every file the run opened."""
        return self.level == "files" and self.unread == 0

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": SCHEMA,
            "level": self.level,
            "read": dict(sorted(self.read.items())),
            "missing": list(self.missing),
            "denied": {path: list(asked) for path, asked in sorted(self.denied.items())},
            "ran": list(self.ran),
            "connected": list(self.connected),
            "unread": self.unread,
            "unreadable": list(self.unreadable),
            "made": list(self.made),
            "found": {path: list(asked) for path, asked in sorted(self.found.items())},
        }

    @classmethod
    def from_dict(cls, data: object) -> Footprint:
        """The footprint :meth:`to_dict` wrote; raises :class:`SoftwareError`."""
        keys = {"schema", "level", "read", "missing", "denied", "ran", "connected", "unread"}
        keys |= {"unreadable", "made", "found"}
        if not isinstance(data, Mapping) or set(data) != keys or data["schema"] != SCHEMA:
            raise SoftwareError(f"no footprint of {SCHEMA}")
        read, unread, denied, there = data["read"], data["unread"], data["denied"], data["found"]
        if data["level"] not in ("files", "libraries") or not isinstance(read, Mapping):
            raise SoftwareError("a footprint's level or files are not what a footprint holds")
        if not all(isinstance(v, str) or v is None for v in read.values()):
            raise SoftwareError("a footprint's files are not identities by path")
        names = ("missing", "ran", "connected", "unreadable", "made")
        lists = [data[key] for key in names]
        if not all(isinstance(x, list) and all(isinstance(i, str) for i in x) for x in lists):
            raise SoftwareError("a footprint's paths are not lists of paths")
        if not isinstance(denied, Mapping) or not all(
            isinstance(asked, list) and asked and all(how in _ACCESS for how in asked)
            for asked in denied.values()
        ):
            raise SoftwareError("a footprint's refused paths are not what each call asked")
        if not isinstance(there, Mapping) or not all(
            isinstance(asked, list)
            and asked
            and all(
                isinstance(how, str)
                and (how in (*_ACCESS, *_FOUND, ABSENT) or how.startswith(_LINK))
                for how in asked
            )
            for asked in there.values()
        ):
            raise SoftwareError("a footprint's paths found are not what each call asked")
        if isinstance(unread, bool) or not isinstance(unread, int) or unread < 0:
            raise SoftwareError(f"a footprint's unread lines are {unread!r}, no count")
        missing, ran, connected, unreadable, made = (tuple(cast(list[str], x)) for x in lists)
        refused = {str(path): tuple(cast(list[str], asked)) for path, asked in denied.items()}
        found = {str(path): tuple(cast(list[str], asked)) for path, asked in there.items()}
        return cls(
            data["level"],
            dict(read),
            missing,
            refused,
            ran,
            connected,
            unread,
            unreadable,
            made,
            found,
        )

    def changes(self, at_most: int = 3, where: Callable[[str], bool] | None = None) -> list[str]:
        """What no longer holds of it, each said for a person (the first ``at_most`` found);
        empty if every file it read is the same, every directory holds the same names, nothing
        it failed to find exists, everything it found by looking is still there and grants what
        the call asked, and nothing it was refused grants now what the call asked (a file refused
        for writing may be read: it holds while it cannot be written). A file that
        could not be identified when the stage ended, or changed while it ran, does not hold:
        what it read is not known. With ``where``, only the paths it says can be checked here are
        (a stage that ran on another machine, :func:`k4opt.execution._publish.checkable_here`).
        """
        found: list[str] = []
        kept = where or (lambda path: True)  # what can be checked here
        for path, then in self.read.items():
            if not kept(path):
                continue
            if then is None or then == _SPECIAL:  # a pipe gives what it is sent, each time
                found.append(f"{path} could not be identified")
            elif identity(path) != then:
                found.append(f"{path} changed" if _there(path, follow=False) else f"{path} went")
            if len(found) >= at_most:
                return found
        for path in self.missing:
            if kept(path) and _differs(path, MISSING):
                found.append(f"{path} appeared")
                if len(found) >= at_most:
                    return found
        for path, asked in self.found.items():
            if not kept(path):
                continue
            gone = not _there(path) and any(how in _ACCESS for how in asked)
            if gone or any(_differs(path, how) for how in asked if how in _FOUND):
                found.append(f"{path} went")
            elif ABSENT in asked and _differs(path, ABSENT):
                found.append(f"{path} appeared")
            elif any(_differs(path, how) for how in asked if how.startswith(_LINK)):
                found.append(
                    f"{path} leads elsewhere" if _there(path, follow=False) else f"{path} went"
                )
            else:
                refused = [
                    _ACCESS[how][1]
                    for how in asked
                    if how in _ACCESS and _differs(path, _GRANTED + how)
                ]
                if not refused:
                    continue
                found.append(f"{path} can no longer be {refused[0]}")
            if len(found) >= at_most:
                return found
        for path, asked in self.denied.items():
            if not kept(path):
                continue
            granted = [_ACCESS[how][1] for how in asked if _allows(path, _ACCESS[how][0])]
            if granted:
                found.append(f"{path} can be {granted[0]} now")
                if len(found) >= at_most:
                    return found
        return found

    def looked(self, local: Sequence[Local]) -> set[tuple[str, str]]:
        """The paths it looked for, of those outside the stack, the system and what the software
        identifies (:func:`covered`), each with how, once for each answer it had: in vain, as
        :data:`MISSING` or what a call it was refused asked (:attr:`denied`); or found without
        being opened (:attr:`found`), as :data:`THERE`, :data:`NAMED`, :data:`ABSENT`, ``link to``
        and what a link it read says, or ``granted`` and what a call asked (``granted read``).
        What a session and a resume watch, as inputs (:func:`differing`); those of many
        footprints are their union."""
        answered = {(path, MISSING) for path in self.missing}
        answered |= {(path, how) for path, asked in self.denied.items() for how in asked}
        answered |= {
            (path, _GRANTED + how if how in _ACCESS else how)
            for path, asked in self.found.items()
            for how in asked
        }
        return {
            (path, how) for path, how in answered if _undeclared(path) and not covered(path, local)
        }

    def appeared(self, local: Sequence[Local], made: Collection[str] = ()) -> list[str]:
        """The paths it looked for that a stage would find otherwise now (:meth:`looked`,
        :func:`differing`), but those in ``made``: what the stages of a study made themselves.
        What a resume refuses, as an input that changed."""
        return differing(self.looked(local), made)

    def summary(self, local: Sequence[Local]) -> dict[str, Json]:
        """What a stage's record keeps of it: how it was observed (``level``), whether that is
        complete, the ``packages`` of the stack whose files it used (an LCG package's name and
        version; never one it only listed, or whose registries alone it read), the ``local``
        entries it read a file from (their paths, of those in ``local``), the ``undeclared`` files
        and directories it read that neither the stack, the system, the software (:func:`covered`)
        nor the problem identify (with their identity), and what it reached of the ``network``
        (:attr:`connected`)."""
        # what it read, not what it listed: Python lists every directory of its path, used or not
        files = [p for p, then in self.read.items() if not (then or "").startswith(_LISTED)]
        packages: dict[str, str] = {}
        for path in files:
            found = _PACKAGE.match(path)
            if found is not None and not path.endswith(_REGISTRY):
                packages[found["name"]] = found["version"]
        roots = _roots(local)
        used = sorted({roots[root] for path in files for root in roots if _under(path, [root])})
        undeclared: dict[str, Json] = {}
        if self.level == "files":
            undeclared = {
                path: then
                for path, then in sorted(self.read.items())
                if _undeclared(path) and not covered(path, local)
            }
        return {
            "level": self.level,
            "complete": self.complete,
            "packages": cast(Json, dict(sorted(packages.items()))),
            "local": cast(Json, used),
            "undeclared": cast(Json, undeclared),
            "network": cast(Json, list(self.connected)),
        }


def undeclared(path: str) -> bool:
    """Whether ``path`` is outside what the stack and the system identify."""
    return _undeclared(path)


def _undeclared(path: str) -> bool:
    """Whether ``path`` is outside what the stack and the system identify."""
    if _under(path, STACK):
        return False
    return not _under(path, SYSTEM) or _under(path, _LOCAL_SYSTEM)


def covered(path: str, local: Sequence[Local]) -> bool:
    """Whether the software identifies the file ``path`` by its content: as one of what can be
    loaded through one of the ``local`` entries, by the entry's role
    (:mod:`k4opt.software.overlays`). A data file beside the libraries of a local build is not, nor
    is a directory: what they hold is watched as any undeclared input. A Python package's data is
    taken as not identified either, which is stricter than the software."""
    for entry in local:
        role = role_of(entry.variable)
        for root in {entry.path.rstrip("/"), os.path.realpath(entry.path)}:
            if path == root:
                return os.path.isfile(root)
            if role == "package" and _cached(path, root):
                return True
            if not path.startswith(f"{root}/") or os.path.isdir(path):
                continue
            parts = path[len(root) + 1 :].split("/")
            if role == "headers":
                return True
            if role in ("package", "project") and _of_the_code(root, parts):
                return True
            if role == "libraries" and len(parts) == 1 and _LIBRARY.search(parts[0]):
                return True
            if role == "python" and (
                "__pycache__" in parts
                or parts[0].endswith(_BESIDE)
                or (parts[-1].endswith(_MODULES) and _importable(root, parts[:-1]))
            ):
                return True
    return False


def _cached(path: str, module: str) -> bool:
    """Whether ``path`` is what Python keeps compiled of the one file ``module``."""
    directory, name = os.path.split(module)
    cache, kept = os.path.split(path)
    stem = name.removesuffix(".py")
    return (
        name.endswith(".py")
        and cache == os.path.join(directory, "__pycache__")
        and kept.startswith(f"{stem}.")
    )


def _of_the_code(root: str, parts: Sequence[str]) -> bool:
    """Whether the file ``parts`` name below ``root``, a project or a package in place, is a module
    the software lists of it, or what Python keeps compiled of one."""
    directories = list(parts[:-1])
    if directories[-1:] == ["__pycache__"]:
        directories.pop()
    elif not parts[-1].endswith(_MODULES):
        return False
    at = root
    for name in directories:
        at = os.path.join(at, name)
        try:
            if _apart(at, stat_of(at, strict=True)):
                return False
        except PermissionError:  # the software cannot look into it either
            return False
    return True


@functools.lru_cache(maxsize=4096)
def _apart(directory: str, version: object) -> bool:
    """:func:`~k4opt.software.overlays.apart`; ``version`` is the directory's stat, by which the
    answer is kept."""
    if apart(directory, ()):  # hidden: by its name alone, also once it is gone
        return True
    try:
        return apart(directory, os.listdir(directory))
    except OSError as exc:
        if is_io_failure(exc):
            raise
        return False


def _importable(root: str, directories: Sequence[str]) -> bool:
    """Whether Python can import what is in ``directories``, each in the one before it, from
    ``root``: every name is an identifier down to a regular package, of which the software lists
    every file. A module in ``my-study/`` is reached only by another entry of ``sys.path``."""
    at = root
    for name in directories:
        if not name.isidentifier():
            return False
        at = os.path.join(at, name)
        try:
            if _regular(at, stat_of(at, strict=True)):
                return True
        except PermissionError:  # Python cannot look into it either
            continue
    return True


@functools.lru_cache(maxsize=4096)
def _regular(directory: str, version: object) -> bool:
    """Whether ``directory`` is a regular package; ``version`` is its stat, by which the answer is
    kept."""
    try:
        return any(each.startswith("__init__.") for each in os.listdir(directory))
    except OSError as exc:
        if is_io_failure(exc):
            raise
        return False


def _roots(local: Sequence[Local]) -> dict[str, str]:
    """Where each local entry is, its links followed too, by that place: the entry's path."""
    roots: dict[str, str] = {}
    for entry in local:
        roots[entry.path] = entry.path
        roots[os.path.realpath(entry.path)] = entry.path
    return roots


@dataclass(slots=True)
class _Seen:
    read: dict[str, None] = field(default_factory=dict)
    missing: dict[str, None] = field(default_factory=dict)
    denied: dict[str, dict[str, None]] = field(default_factory=dict)  # path: what each call asked
    ran: dict[str, None] = field(default_factory=dict)
    connected: dict[str, None] = field(default_factory=dict)
    written: set[str] = field(default_factory=set)
    # found there without opening it: what each call asked and was granted
    looked: dict[str, dict[str, None]] = field(default_factory=dict)
    links: dict[str, None] = field(default_factory=dict)  # the links it read, as realpath does
    # the directories it changed to, as it named them; and every directory a process is said to have
    # been in, as strace writes it: a relative one is from one of these (its own, or the one its
    # parent was in as it started it)
    entered: dict[str, None] = field(default_factory=dict)
    places: set[bytes] = field(default_factory=set)
    # what the process whose trace is read wrote or made so far, and the paths a process read
    # before it wrote them itself: a file that was there before the run, if the run wrote it too
    mine: set[str] = field(default_factory=set)
    early: dict[str, None] = field(default_factory=dict)
    aliases: dict[str, str] = field(default_factory=dict)  # a path opened: the file it reached
    sockets: dict[str, None] = field(default_factory=dict)  # local sockets no one was at
    # files reached by a relative path from a directory the trace does not say
    unresolved: list[str] = field(default_factory=list)
    unread: int = 0
    unreadable: list[str] = field(default_factory=list)
    # the directory the program started in, which every process is in while none leaves it; how
    # many calls a path relative to it was taken from there, the first few of them, and whether
    # a process changed its directory (chdir), after which none is known to be there
    cwd: str | None = None
    assumed: int = 0
    assumptions: list[str] = field(default_factory=list)
    moved: bool = False


def _named(given: str, base: str | None) -> str | None:
    """The path ``given`` to a call from the directory ``base``, as the system walks it: a
    ``..`` after a link is not the directory before it, so a path with one is kept as it is;
    ``None`` for a relative path from a directory the trace does not say."""
    if not os.path.isabs(given):
        if base is None or not os.path.isabs(base):
            return None
        given = os.path.join(base, given)
    return given if ".." in given.split("/") else os.path.normpath(given)


def _resolved(seen: _Seen, given: str, base: str | None, here: bool) -> str | None:
    """:func:`_named`, but a relative path from the working directory of the process (``here``:
    a call that takes no directory, ``access``, or ``AT_FDCWD`` that strace did not follow) is
    taken from the directory the program started in, if it is known (:attr:`_Seen.cwd`): the
    process's while no process changed its directory, which :func:`_traced` checks after."""
    if base is None and here and seen.cwd is not None and not os.path.isabs(given):
        seen.assumed += 1
        base = seen.cwd
    return _named(given, base)


def _here(found: re.Match[bytes]) -> bool:
    """Whether the path a call names (:data:`_DIRFD`, :data:`_NAMED`) is relative to the working
    directory of its process: named without a directory, or from ``AT_FDCWD``, not from a
    descriptor."""
    return found.group(0).startswith((b'"', b"AT_FDCWD"))


def _opened(seen: _Seen, call: bytes, args: bytes, match: re.Match[bytes]) -> None:
    found = _DIRFD.match(args) if call != b"open" else _PATH.match(args)
    if found is None:
        seen.unread += 1
        return
    if call == b"open":
        base, given = None, _unescape(found.group(1))
    else:
        base = None if found.group(1) is None else _descriptor(found.group(1))
        given = _unescape(found.group(2))
    flags = args[found.end() :]
    # where the system looked: a .. after a link is not undone
    named = _resolved(seen, given, base, _here(found))
    if match["ret"] != b"?" and int(match["ret"]) >= 0:
        fd = match["fd"]
        if fd is None:
            seen.unread += 1
            return
        path = _descriptor(fd)
        if named is None:  # what it was opened by, and whether by a link: unknown, if it matters
            seen.unresolved.append(path)
        if _WRITES.search(flags) or all(flag.search(flags) for flag in _CREATES):
            # emptied or made anew, what this process reads of it is its own; appended to or
            # written in place (O_WRONLY alone), it still holds what it held before the run
            anew = _ANEW.search(flags) or all(flag.search(flags) for flag in _CREATES)
            for each in (path, path if named is None else named):
                seen.written.add(each)
                if anew:
                    seen.mine.add(each)
        else:
            seen.read[path] = None
            if path not in seen.mine:
                seen.early[path] = None
            if named is not None and named != path:
                seen.aliases[named] = path
        return
    if named is None:  # relative to a directory no one knows
        seen.unread += 1
        return
    path = named
    if match["errno"] in _MISSING:
        seen.missing[path] = None
    elif match["errno"] in _DENIED:  # what the open asked decides what would let it through
        asked = READ_WRITE if _RDWR.search(flags) else WRITE if _WRONLY.search(flags) else READ
        seen.denied.setdefault(path, {})[asked] = None
    elif match["errno"] == b"EEXIST":  # a probe that found it there: what is there decides
        seen.read[path] = None


def _started(seen: _Seen, args: bytes, match: re.Match[bytes]) -> None:
    plain = _PATH.match(args)  # execve; execveat names a directory first
    found = plain or _DIRFD.match(args)
    if found is None:
        seen.unread += 1
        return
    if plain is not None:
        base, given = None, _unescape(found.group(1))
    else:
        base = None if found.group(1) is None else _descriptor(found.group(1))
        given = _unescape(found.group(2))
    path = _resolved(seen, given, base, _here(found))
    if path is None:
        seen.unread += 1  # started from a relative path: its directory is not said
        return
    if match["ret"] == b"0" or match["ret"] == b"?":
        seen.ran[path] = None
        seen.read[path] = None
    elif match["errno"] in _MISSING:
        seen.missing[path] = None
    elif match["errno"] in _DENIED:
        seen.denied.setdefault(path, {})[EXECUTE] = None


def _connected(seen: _Seen, args: bytes, match: re.Match[bytes]) -> None:
    local = _UNIX.search(args)
    if local is not None:
        path = _unescape(local["path"])
        if local["abstract"]:  # a name no file has: whoever takes it later answers
            seen.connected[f"unix:@{path}"] = None
            return
        if _under(path, SERVICES):
            return
        if match["errno"] not in _MISSING:  # connected, connecting or refused: it decides
            seen.connected[f"unix:{path}"] = None
            return
        at = path if os.path.isabs(path) else _resolved(seen, path, None, True)
        if at is not None:  # no one there: one that comes would be another input
            seen.sockets[at] = None  # missing wherever it is, under /run as anywhere
        else:  # relative to a directory the trace does not say
            seen.unread += 1
        return
    found = _INET.search(args)
    if found is None:
        return
    address = re.findall(rb'"([^"]*)"|htons\((\d+)\)', found["rest"])
    host = next((a.decode(errors="replace") for a, _ in address if a), "?")
    port = next((p.decode() for _, p in address if p), "?")
    seen.connected[f"{host}:{port}"] = None


def _made(seen: _Seen, args: bytes, match: re.Match[bytes]) -> None:
    """A path the program made without opening it is its own, as one it wrote. One named relative
    to a directory the trace does not say stays unknown, and so stays missing if it was looked
    for: a footprint that then never holds, which costs a run and never a wrong reuse."""
    if match["ret"] != b"0":
        return
    names = list(_NAMED.finditer(args))
    if not names:
        return
    named = names[-1]
    base = None if named.group(1) is None else _descriptor(named.group(1))
    path = _resolved(seen, _unescape(named.group(2)), base, _here(named))
    if path is not None:
        directory, name = os.path.split(os.path.normpath(path))
        # also as realpath names it, where its directory is reached through a link
        at = (directory, os.path.realpath(directory))
        for each in (path, *(os.path.join(way, name) for way in at)):
            seen.written.add(each)
            seen.mine.add(each)


def _looked(seen: _Seen, call: bytes, args: bytes, match: re.Match[bytes]) -> None:
    """A path the program looked for without opening it: found, missing or refused, as an open of
    it would be. One looked at through a descriptor (``fstat``: an empty path) is that
    descriptor's file, which its open said."""
    plain = call in (b"stat", b"lstat", b"access", b"readlink")  # the path alone, no directory
    found = _PATH.match(args) if plain else _DIRFD.match(args)
    if found is None:
        seen.unread += 1
        return
    if plain:
        base, given = None, _unescape(found.group(1))
    else:
        base = None if found.group(1) is None else _descriptor(found.group(1))
        given = _unescape(found.group(2))
    if not given:
        return
    path = _resolved(seen, given, base, _here(found))
    if path is None:  # relative to a directory no one knows
        seen.unread += 1
        return
    link = call.startswith(b"readlink")
    rest = b"" if link else args[found.end() :]  # what a link says is nothing the call asked
    # the link a path is, itself, or where it leads: what decides whether it is there
    named = link or call == b"lstat" or b"AT_SYMLINK_NOFOLLOW" in rest
    if link and match["errno"] is None and match["ret"] != b"?":
        seen.links[path] = None
    elif link and match["errno"] == b"EINVAL":  # it is there, and is no link
        seen.looked.setdefault(path, {})[NAMED] = None
    elif match["ret"] == b"0":  # what it was granted, which may not be so later: kept as asked
        seen.looked.setdefault(path, {})[_access_asked(rest) or (NAMED if named else THERE)] = None
    elif match["errno"] in _MISSING and named:
        seen.looked.setdefault(path, {})[ABSENT] = None
    elif match["errno"] in _MISSING:
        seen.missing[path] = None
    elif match["errno"] in _DENIED:  # what the call asked decides what would let it through
        # a stat refused: a directory on its way that cannot be searched
        seen.denied.setdefault(path, {})[_access_asked(rest) or READ] = None


def _access_asked(rest: bytes) -> str | None:
    """What an ``access`` call asked of a path (the arguments after it), all of it as one
    (:data:`_ACCESS`), ``None`` for nothing but that it is there (``F_OK``, or a ``stat``)."""
    bits = ((b"R_OK", os.R_OK), (b"W_OK", os.W_OK), (b"X_OK", os.X_OK))
    mask = sum(bit for name, bit in bits if re.search(rb"\b" + name + rb"\b", rest))
    return _BY_MASK.get(mask)


def _socket(seen: _Seen, args: bytes, match: re.Match[bytes]) -> None:
    """A network socket is network use, connected or not: a datagram needs no ``connect``. The
    programs of the stack make none; those they do make are local."""
    found = _SOCKET.match(args)
    if found is not None and match["ret"] not in (b"-1", b"?"):
        seen.connected[f"{found['family'].decode()} socket"] = None


def _lines(trace: Path, prefix: str) -> Iterator[bytes]:
    for path in sorted(trace.glob(f"{prefix}.*")):
        with path.open("rb") as handle:
            yield from handle


def _calls(lines: Iterable[bytes]) -> Iterator[tuple[bytes, bool]]:
    """The calls in the ``lines`` of one process's trace, each with whether it is its last."""
    held = None
    for line in lines:
        line = line.rstrip(b"\n")
        if not line or line.startswith((b"+++", b"---")):
            continue
        if held is not None:
            yield held, False
        held = line
    if held is not None:
        yield held, True


def _killed_looking(line: bytes) -> bool:
    """Whether ``line``, the last of its process, is an open or a look at a path that the process
    was killed in: it never had the answer, so nothing the run did came of it. Not for a call that
    may have done something all the same (a file made or emptied, a rename, a connection, a
    program started)."""
    found = _KILLED.match(line)
    if found is None:
        return False
    call = found["call"]
    if call.startswith(b"open"):
        return not (_WRITES.search(line) or _CREATES[0].search(line))
    return call.startswith(b"?") or call in _LOOKS


def _traced(trace: Path, cwd: Path | None = None) -> _Seen:
    """What the strace traces in ``trace`` say: each file is one process (``-ff``), whose calls
    are in the order it made them; those of two processes are in no known order. A path relative
    to the working directory of a process, where the trace does not say it, is taken from ``cwd``,
    where the program started (:func:`_resolved`): every process is there while none changes its
    directory. If one did, none is known to be there, and each such path is a line that could not
    be read."""
    seen = _Seen(cwd=None if cwd is None else os.path.abspath(cwd))
    for path in sorted(trace.glob("t.*")):
        seen.mine = set()  # what this process wrote: what another did may have come later
        with path.open("rb") as handle:
            for line, last in _calls(handle):
                if last and _killed_looking(line):
                    continue
                before, assumed = seen.unread, seen.assumed
                _line(seen, line)
                if seen.unread > before and len(seen.unreadable) < _UNREADABLE:
                    seen.unreadable.append(line[:500].decode(errors="replace"))
                if seen.assumed > assumed and len(seen.assumptions) < _UNREADABLE:
                    seen.assumptions.append(line[:500].decode(errors="replace"))
    if seen.moved and seen.assumed:  # where those paths were from is not known
        seen.unread += seen.assumed
        room = max(0, _UNREADABLE - len(seen.unreadable))
        seen.unreadable.extend(
            f"from a directory a process left: {each}" for each in seen.assumptions[:room]
        )
    return seen


def _line(seen: _Seen, line: bytes) -> None:
    """What one line of a trace says, into ``seen``."""
    # split at the last " = ", after which strace writes what the call returned, at column 40 at
    # least, with spaces before it for a short call; a path with that in it fails the result,
    # never misleads
    head, said, result = line.rpartition(b" = ")
    head = head.rstrip(b" ")
    call, _, args = head[:-1].partition(b"(")
    match = _RESULT.match(result) if said and head.endswith(b")") and call in _CALLS else None
    if match is None:
        seen.unread += 1
        return
    if (at := _AT.match(args)) is not None:
        seen.places.add(at.group(1))
    if call.startswith(b"open"):
        _opened(seen, call, args, match)
    elif call.startswith(b"execve"):
        _started(seen, args, match)
    elif call == b"socket":
        _socket(seen, args, match)
    elif call in _MAKES:
        _made(seen, args, match)
    elif call in _LOOKS:
        _looked(seen, call, args, match)
    elif call in _MOVES:
        seen.moved |= match["errno"] is None  # moved, or killed while it may have
        found = _PATH.match(args)
        if found is not None and match["ret"] == b"0":
            seen.entered[_unescape(found.group(1))] = None
    else:  # a connection, or a datagram that says where it goes
        _connected(seen, args, match)


def _loaded(trace: Path) -> _Seen:
    """What the loader's traces in ``trace`` say: the libraries it loaded."""
    seen = _Seen()
    for line in _lines(trace, "ld"):
        found = _LOADED.match(line)
        if found is not None:
            seen.read[os.path.realpath(os.fsdecode(found["path"]))] = None
    return seen


def footprint(
    trace: Path,
    level: Observation,
    own: Sequence[Path],
    since: int | None = None,
    cwd: Path | None = None,
) -> Footprint:
    """The footprint of the run whose raw traces are in ``trace``, observed at ``level``
    (``files`` or ``libraries``): what it read, found missing and started outside ``own`` (the
    stage's directory, the candidate's, and the files it was given or that the problem names) and
    :data:`IGNORED`, each file identified now, unless it changed at or after ``since``, when the
    run began (:func:`identity`). A file reached through a link is kept under the path it was
    opened by too, with no identity if that path leads elsewhere now or a link on its way changed
    since the run began. A path it wrote or made (by a rename, a link, a directory) is none of
    these, wherever it is, unless a process read it before that process wrote it: then it was
    there before the run, which changed it, and is read with no identity. A path it failed to
    find stays missing though it exists now, unless it made it: another process may have, while
    it ran. Only what Python keeps of the modules it compiled (:func:`_compiled`) is never missing:
    it checks what it finds there against the source, whoever wrote it.
    Traces in which no program started are incomplete, whatever they say: every run starts one,
    so they are what a tracer that died or a full disk left. A path relative to the working
    directory of a process, which the trace does not place (``access("name")``), is taken from
    ``cwd``, where the program started, while no process changed its directory; otherwise it is
    a line that could not be read."""
    return _footprint(trace, level, own, since, cwd)[0]


def _compiled(path: str) -> str | None:
    """Where ``path``, which Python keeps of what it compiled, would be beside the modules: without
    its ``__pycache__``, or the directory ``PYTHONPYCACHEPREFIX`` names, which holds the
    directories of all modules; ``None`` for any other path, also a file in that directory that
    Python did not compile."""
    prefix = sys.pycache_prefix or os.environ.get("PYTHONPYCACHEPREFIX")
    for root in () if not prefix else (os.path.abspath(prefix), os.path.realpath(prefix)):
        if _under(path, [root]):
            beside = path.removeprefix(root.rstrip("/")) or "/"
            if _BYTECODE.search(beside) or os.path.isdir(beside):
                return beside
    parts = path.split("/")
    if "__pycache__" not in parts:
        return None
    return "/".join(part for part in parts if part != "__pycache__")


def source_of(path: str) -> str:
    """The module that ``path`` is the compiled file of (``__pycache__/x.cpython-314.pyc``), if it
    is there, else ``path``: Python compiles an edited module at its next import, so until then the
    compiled file says nothing of the edit."""
    beside = _compiled(path)
    if beside is None or not _COMPILED.search(beside):
        return path
    source = _COMPILED.sub(r"/\1.py", beside)
    return source if os.path.exists(source) else path


def _identified_by(path: str) -> tuple[str, ...]:
    """The files that say what a stage that read ``path`` read: the source, of a compiled module
    (:func:`source_of`), and the compiled file too if it may be of an earlier source."""
    source = source_of(path)
    return (source, path) if source != path and _outdated(path, source) else (source,)


def _outdated(path: str, source: str) -> bool:
    """Whether Python takes the compiled file ``path`` for that of ``source`` though the source
    changed after it was compiled. Python compares the time of the source in whole seconds and its
    size, so an edit that keeps both goes unnoticed, or nothing at all (``unchecked-hash``). Files
    copied with their times look the same: the compiled file is then one more file to compare."""
    if not _undeclared(path):  # the stack's or the system's, which nobody edits
        return False
    try:
        made, of = os.stat(path), os.stat(source)
        with open(path, "rb") as file:
            head = file.read(16)
    except OSError as exc:
        if is_io_failure(exc):
            raise
        return False
    flags, seconds, size = (int.from_bytes(head[at : at + 4], "little") for at in (4, 8, 12))
    if len(head) < 16 or flags:
        return flags == 1  # by a hash, not checked; 3: checked at each import
    if max(of.st_mtime_ns, of.st_ctime_ns) < made.st_mtime_ns:
        return False
    return (seconds, size) == (int(of.st_mtime) & 0xFFFFFFFF, of.st_size & 0xFFFFFFFF)


def _footprint(
    trace: Path, level: Observation, own: Sequence[Path], since: int | None, cwd: Path | None
) -> tuple[Footprint, _Seen]:
    """The :func:`footprint`, and everything its traces said, the stage's own files included."""
    seen = _traced(trace, cwd) if level == "files" else _loaded(trace)
    if level == "files" and not seen.ran:
        seen.unread += 1
        seen.unreadable.append("no program started")
    skipped = [*IGNORED, *(os.fspath(path) for path in own)]
    skipped += [os.path.realpath(path) for path in own]

    def kept(paths: Iterable[str]) -> list[str]:
        return [p for p in paths if p not in seen.written and not _under(p, skipped)]

    # a relative path that led into what the stage made or was given is none of its inputs
    for path in kept(seen.unresolved):
        seen.unread += 1
        if len(seen.unreadable) < _UNREADABLE:
            seen.unreadable.append(f"opened by a path relative to an unknown directory: {path}")

    inputs = (each for path in kept(seen.read) for each in _identified_by(path))
    read = {path: identity(path, since) for path in inputs}
    # read before the process that read it wrote it, by it or another: what it held before the
    # run cannot be told now, so the footprint never holds (Python checks what it compiled)
    for path in seen.early:
        exempt = _under(path, skipped) or _compiled(path) is not None
        if path in seen.written and not exempt:
            read[path] = None
    for path in kept(seen.ran):  # a program started through a link retargeted since: not known
        if path in read and not _steady(path, None, since):
            read[path] = None
    for name in kept(seen.aliases):  # /etc/mtab leads into /proc: not an input either
        reached = seen.aliases[name]
        if reached in seen.written or _under(reached, IGNORED) or name in read:
            continue
        for path in _identified_by(name):
            then = identity(path, since) if _steady(name, reached, since) else None
            if then is None or path not in read:  # what is not known by one name stays unknown
                read[path] = then
    absent = [path for path in kept(seen.missing) if _compiled(path) is None]
    absent += [path for path in seen.sockets if path not in seen.written and path not in absent]
    made = [path for path in sorted(seen.written) if not _under(path, skipped)]
    # found by looking, not opened: the file read, if it was, says more than that it is there
    # what a call was granted holds apart from what the file read holds: reading it says it is
    # there, not that it may be written or run
    there = {
        path: tuple(how for how in seen.looked[path] if how not in _FOUND or path not in read)
        for path in sorted(kept(seen.looked))
        if _compiled(path) is None
    }
    there = {path: asked for path, asked in there.items() if asked}
    # the links it read, and those to a directory, below which it names files without them; but not
    # one in a directory it made. Each as it is now, unless it was made anew since the run began
    ways = {*_entered(seen), *(name for name, at in seen.aliases.items() if os.path.isdir(at))}
    said: dict[str, str | None] = {}
    # those on the way to the stage's own directories are no inputs, but those on the way out of
    # one are: a link the job made there (own/data -> /data/current), or a .. after one
    ways = {way for way in ways if not _under(way, IGNORED)}
    ways = {way for way in ways if not _under(os.path.realpath(way), skipped)}
    links = {*seen.links, *(each for way in ways for each in _links_to(way, said))}
    for path in sorted(kept(links)):
        if any(parent in seen.written for parent in _above(path)):
            continue
        says = _link(path) if _steady(path, None, since) else None
        if says is None:
            read[path] = None
        else:
            there[path] = (*there.get(path, ()), _LINK + says)
    found = Footprint(
        level,
        read,
        tuple(sorted(absent)),
        {path: tuple(seen.denied[path]) for path in sorted(kept(seen.denied))},
        tuple(sorted(kept(seen.ran))),
        tuple(sorted(seen.connected)),
        seen.unread,
        tuple(seen.unreadable),
        tuple(made),
        there,
    )
    return found, seen


def _read_of(seen: _Seen, paths: Sequence[Path]) -> frozenset[str]:
    """Those of ``paths`` that a process opened to read, by the path given or where it leads."""
    read = {*seen.read, *seen.aliases}
    return frozenset(
        str(path) for path in paths if str(path) in read or os.path.realpath(path) in read
    )


def _steady(name: str, reached: str | None, since: int | None) -> bool:
    """Whether the path ``name`` still leads to the file ``reached`` (if it is known), and no link
    on its way changed at or after ``since``: one retargeted while the run ran, even if back
    since."""
    if reached is not None and os.path.realpath(name) != reached:
        return False
    if since is None:
        return True
    prefix = ""
    for part in name.split("/")[1:]:
        prefix += f"/{part}"
        try:
            status = os.lstat(prefix)
        except OSError as exc:
            if is_io_failure(exc):  # the filesystem cannot say: no link that changed
                raise
            return False
        if stat.S_ISLNK(status.st_mode) and max(status.st_mtime_ns, status.st_ctime_ns) >= since:
            return False
    return True


def _above(path: str) -> Iterator[str]:
    """The directories ``path`` lies in, by its own words, from the innermost."""
    while (up := os.path.dirname(path)) != path:
        yield up
        path = up


def _entered(seen: _Seen) -> set[str]:
    """The directories the processes changed to, a ``..`` after a link kept (:func:`_named`). A
    relative one is taken from every directory a process was in, where it is one: the trace does
    not say from which. A link more than the run followed only makes a stage run again."""
    found = {str(_named(given, None)) for given in seen.entered if os.path.isabs(given)}
    relative = [given for given in seen.entered if not os.path.isabs(given)]
    places = {_descriptor(each) for each in seen.places} | ({seen.cwd} if seen.cwd else set())
    todo = [*places, *map(os.path.realpath, found)] if relative else []
    places.update(todo)
    while todo:
        place = todo.pop()
        for given in relative:
            way = os.path.join(place, given)
            if not os.path.isdir(way):
                continue
            found.add(str(_named(given, place)))
            real = os.path.realpath(way)
            if real not in places:  # the next may be from here, also by the same name
                places.add(real)
                todo.append(real)
    return found


def _links_to(path: str, said: dict[str, str | None]) -> list[str]:
    """The links the system follows from ``path`` to where it leads, also those another link leads
    to (``current -> stable -> v1``), each by the name of the directory it lies in. ``said`` keeps
    what each path says (:func:`_link`), from one call to the next."""
    found: list[str] = []
    at, todo = "/", path.split("/")[::-1]
    while todo and len(found) < _MOST_LINKS:
        part = todo.pop()
        if part in ("", "."):
            continue
        if part == "..":
            at = os.path.dirname(at)
            continue
        each = os.path.join(at, part)
        if each not in said:
            said[each] = _link(each)
        says = said[each]
        if says is None:
            at = each
            continue
        found.append(each)
        at = "/" if says.startswith("/") else at
        todo += says.split("/")[::-1]
    return found


_MOST_LINKS = 40
"""How many links Linux follows on the way to one file, before it takes them for a loop."""


def _link(path: str) -> str | None:
    """What the link ``path`` says, ``None`` if there is none; raises the :class:`OSError` of a
    filesystem that cannot say (:func:`_unanswered`)."""
    try:
        return os.readlink(path)
    except OSError as exc:
        if exc.errno != errno.EINVAL and _unanswered(exc):  # EINVAL: there, and no link
            raise
        return None


def observe(
    run_trace: Path | None,
    level: Observation,
    *,
    directory: Path,
    own: Sequence[Path],
    local: Sequence[Local] = (),
    since: int | None = None,
    watched: Sequence[Path] = (),
    cwd: Path | None = None,
) -> tuple[dict[str, Json], Path | None, frozenset[str] | None]:
    """What a stage's record says of how the run whose raw traces are in ``run_trace`` was
    observed (:meth:`Footprint.summary`, of the ``local`` entries, with the size and SHA-256 of
    its ``footprint``), its footprint file: written into ``directory`` as :data:`FOOTPRINT`,
    the traces removed; ``since`` is when the run began and ``cwd`` where (:func:`footprint`),
    and which of the files ``watched`` (the stage's own, which no footprint holds: a file k4opt
    prepared for it) a process opened to read, ``None`` unless its footprint is complete: then it
    is not known. Unobserved (``run_trace`` ``None``), the record says only its ``level``,
    ``none``; traces that cannot be read make no footprint, and the record says why
    (``problem``): a stage runs whether or not it can be observed. Raises the :class:`OSError` of a
    filesystem that fails to give the traces, what they name or the stage's directory
    (:func:`k4opt.errors.is_io_failure`): what the stage read is then not known for the machine's
    reasons, never for the stage's."""
    if run_trace is None or level == "none":
        return {"level": "none", "complete": False}, None, None
    try:
        found, seen = _footprint(run_trace, level, own, since, cwd)
    except OSError as exc:
        if exc.errno is not None and is_io_failure(exc):  # the filesystem's, not the traces'
            raise
        problem = f"traces unreadable: {exc}"
        return {"level": level, "complete": False, "problem": problem}, None, None
    finally:
        shutil.rmtree(run_trace, ignore_errors=True)
    opened = _read_of(seen, watched) if found.complete else None
    # ASCII: a path need not be text, and comes back as it was
    data = json.dumps(found.to_dict(), separators=(",", ":")).encode()
    compressed = gzip.compress(data, mtime=0)
    path = directory / FOOTPRINT
    summary = found.summary(local)
    try:
        # on disk before it is there under its name: the coordinator reads it as soon as the
        # stage's outcome names it, from another machine, where bytes not synced read as none
        replace(path, compressed)
    except OSError as exc:
        if is_io_failure(exc):  # the stage's own directory cannot be written: the machine's
            raise
        problem = f"footprint not kept: {exc}"
        return {**summary, "complete": False, "problem": problem}, None, opened
    sha256 = hashlib.sha256(compressed).hexdigest()
    return {**summary, "footprint": {"bytes": len(compressed), "sha256": sha256}}, path, opened


def load(path: Path) -> Footprint:
    """The footprint in the file ``path`` (:data:`FOOTPRINT`); raises :class:`SoftwareError` if it
    is not there or is none, and the :class:`OSError` of a filesystem that cannot give it
    (:func:`k4opt.errors.is_io_failure`): that says nothing of the footprint."""
    try:
        held = path.read_bytes()
    except OSError as exc:
        if is_io_failure(exc):  # there or not, the filesystem cannot say: no wrong footprint
            raise
        raise SoftwareError(f"{path}: no footprint ({exc})") from exc
    try:
        data = json.loads(gzip.decompress(held))
    except (OSError, ValueError, EOFError, zlib.error) as exc:  # gzip's BadGzipFile is an OSError
        raise SoftwareError(f"{path}: no footprint ({exc})") from exc
    return Footprint.from_dict(data)


def differing(looked: Iterable[tuple[str, str]], made: Collection[str] = ()) -> list[str]:
    """Each of the paths ``looked`` for (path and how, :meth:`Footprint.looked`) that a stage
    would find otherwise now, in order: one that was missing exists, one that was refused grants
    what the call asked (to read it, write it, run it, or several of these), one that was found
    is gone, leads elsewhere or no longer grants what the call asked. A path in ``made``, which the
    stages of a study made themselves (a cache), may be found where it was not, never lost where it
    was."""
    return sorted(
        {
            path
            for path, how in looked
            if _differs(path, how)
            and (path not in made or how in _FOUND or _granted(how) or how.startswith(_LINK))
        }
    )


def changes(
    looked: Iterable[tuple[str, str]], made: Collection[str] = (), most: int = 5
) -> list[str]:
    """Each path of ``looked`` a stage would find otherwise now (:func:`differing`), said for a
    person, one a line: ``/opt/x: was not there, is there now``; at most ``most`` of them, and
    how many more."""
    otherwise = differing(looked, made)
    lines = []
    for path in otherwise[:most]:
        ways = sorted(how for each, how in looked if each == path and _differs(each, how))
        how = ways[0] if ways else MISSING
        if how in (MISSING, ABSENT):
            lines.append(f"{path}: was not there, is there now")
        elif how in _FOUND or (
            (_granted(how) or how.startswith(_LINK)) and not os.path.lexists(path)
        ):
            lines.append(f"{path}: was there, is gone now")
        elif how.startswith(_LINK):
            lines.append(f"{path}: was a {how}, is not now")
        elif _granted(how):
            done = _ACCESS[how.removeprefix(_GRANTED)][1]
            lines.append(f"{path}: could be {done}, cannot be now")
        else:
            lines.append(f"{path}: could not be {_ACCESS[how][1]}, can be now")
    if len(otherwise) > most:
        lines.append(f"and {len(otherwise) - most} more")
    return lines


def _granted(how: str) -> bool:
    """Whether a way a path was looked for (:meth:`Footprint.looked`) says it was found."""
    return how.startswith(_GRANTED)


def _differs(path: str, how: str) -> bool:
    """Whether a call that looked for ``path`` as ``how`` says (:meth:`Footprint.looked`) would
    have another answer now."""
    if how == MISSING:  # an open, or a stat, follows a link: one that leads nowhere is not there
        return _there(path)
    if how == THERE:
        return not _there(path)
    if how == NAMED:
        return not _there(path, follow=False)
    if how == ABSENT:
        return _there(path, follow=False)
    if how.startswith(_LINK):
        return _link(path) != how.removeprefix(_LINK)
    if how.startswith(_GRANTED):
        return not _allows(path, _ACCESS[how.removeprefix(_GRANTED)][0])
    return _allows(path, _ACCESS[how][0])


def _unanswered(error: OSError) -> bool:
    """Whether ``error``, raised looking for a path, leaves unsaid what a stage looking for it
    would find. Not a path that is not there, nor one refused: a trace records a refusal
    (``EACCES``, ``EPERM``) as the answer a call got, which a stage gets again where it is still
    refused (the directories of other people that a loader or Python looks through). Anything
    else (an I/O error, a stale handle) is the filesystem failing to say
    (:func:`k4opt.errors.is_io_failure`)."""
    return is_io_failure(error) and error.errno not in (errno.EACCES, errno.EPERM)


def _there(path: str, *, follow: bool = True) -> bool:
    """Whether something is at ``path`` (``follow``: what a link there leads to), as
    :func:`os.path.exists` (:func:`os.path.lexists`) says; raises the :class:`OSError` of a
    filesystem that cannot say (:func:`_unanswered`), which those take for nothing there."""
    try:
        os.stat(path) if follow else os.lstat(path)
    except OSError as exc:
        if _unanswered(exc):
            raise
        return False
    except ValueError:  # a path with a NUL byte: none a call could name
        return False
    return True


def _allows(path: str, mode: int) -> bool:
    """Whether :func:`os.access` grants ``mode`` on ``path``; raises the :class:`OSError` of a
    filesystem that cannot say (:func:`_unanswered`), which :func:`os.access` takes for a
    refusal."""
    if os.access(path, mode):
        return True
    _there(path)  # refused, not there, or the filesystem failing to say: which raises
    return False


def changed_inputs(undeclared: Mapping[str, Json]) -> list[str]:
    """Each of ``undeclared`` (path: identity, as :meth:`Footprint.summary` keeps them) that is
    not what it was, by its path."""
    return [path for path, then in undeclared.items() if identity(path) != then]


__all__ = [
    "ABSENT",
    "EXECUTE",
    "FOOTPRINT",
    "IGNORED",
    "MISSING",
    "NAMED",
    "READ",
    "READ_WRITE",
    "SCHEMA",
    "SERVICES",
    "STACK",
    "SYSTEM",
    "THERE",
    "WRITE",
    "Footprint",
    "changed_inputs",
    "covered",
    "differing",
    "footprint",
    "identity",
    "load",
    "observe",
]
