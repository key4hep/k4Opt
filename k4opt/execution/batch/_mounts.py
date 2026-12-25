"""Internal: whether a path lies on a filesystem of this machine's own, which the machines of a
batch system do not see.

A job reads and writes where the coordinator does, at the same paths: its Python, k4opt, the
session's files and its run directories must lie on a filesystem every machine mounts (AFS, EOS,
CVMFS, NFS), never on a disk of this machine (``/home`` of a machine with local homes, ``/tmp``).
This is a quick check of the mounts this machine has, made before anything is submitted; a mount
of a network filesystem does not prove that the batch system's machines mount it at the same path,
which the session's first job checks where it runs.
"""

from __future__ import annotations

import os
import re
from collections.abc import Collection, Iterable
from pathlib import Path

LOCAL = frozenset({"ext2", "ext3", "ext4", "xfs", "btrfs", "tmpfs", "overlay", "zfs", "ramfs"})
"""The types of filesystem that are this machine's own."""

_ESCAPE = re.compile(r"\\([0-7]{3})")


def _unescaped(field: str) -> str:
    """A path field of ``mountinfo``, whose spaces and the like are octal escapes (``\\040``)."""
    return _ESCAPE.sub(lambda match: chr(int(match.group(1), 8)), field)


def mounts(text: str) -> dict[str, str]:
    """The type of each mount point of a ``/proc/self/mountinfo`` text: the last mount of a point
    is the one that shows."""
    found: dict[str, str] = {}
    for line in text.splitlines():
        before, separator, after = line.partition(" - ")
        if not separator or len(before.split()) < 5 or not after.split():
            continue
        point, kind = _unescaped(before.split()[4]), after.split()[0]
        found[point] = kind
    return found


def mount_of(path: str, points: dict[str, str]) -> tuple[str, str]:
    """The mount point ``path`` (absolute) lies under, the longest that holds it, and its type."""
    best = "/"
    for point in points:
        if (path == point or path.startswith(point.rstrip("/") + "/")) and len(point) > len(best):
            best = point
    return best, points.get(best, "")


def local_paths(paths: Collection[Path], mountinfo: str | None = None) -> list[str]:
    """Why each of ``paths`` that lies on a filesystem of this machine's own cannot be seen where
    a batch system's jobs run: every place the path passes through, each checked: where each
    link on the way lies (a virtual environment's ``python`` is a link into CVMFS, but lies where
    the environment does) and what the path resolves to. Nothing for a mount this machine's
    ``mountinfo`` does not list."""
    if mountinfo is None:
        try:
            mountinfo = Path("/proc/self/mountinfo").read_text(encoding="utf-8")
        except OSError:
            return []
    points = mounts(mountinfo)
    why: list[str] = []
    for path in paths:
        # as it is written: a ".." after a link is taken where the link leads
        given = os.fspath(path) if os.path.isabs(path) else os.path.join(os.getcwd(), path)
        for looked in _forms(given):
            point, kind = mount_of(looked, points)
            if kind in LOCAL:
                why.append(
                    f"{path} lies on {point} ({kind}), a disk of this machine that the batch "
                    "system's machines do not see; put it on a filesystem they share (at "
                    "CERN: EOS, AFS)"
                )
                break
    return why


def of_the_image(path: Path) -> bool:
    """Whether ``path`` lies, in a container, on its image: the root filesystem, on which every
    other one is mounted."""
    try:
        points = mounts(Path("/proc/self/mountinfo").read_text(encoding="utf-8"))
    except OSError:
        return False
    return mount_of(os.path.realpath(path), points)[0] == "/"


def _forms(path: str, hops: int = 40) -> Iterable[str]:
    """The places ``path`` (absolute) passes through: where each link on its way lies, then
    what it resolves to. A job follows the same links, and must find each of them."""
    seen, pending = "/", [part for part in path.split("/") if part]
    while pending and hops:
        part = pending.pop(0)
        if part == ".":
            continue
        if part == "..":
            seen = os.path.dirname(seen)
            continue
        here = os.path.join(seen, part)
        if os.path.islink(here):
            hops -= 1
            yield here  # the link itself lies here, whatever it names
            target = os.readlink(here)
            pending = [each for each in target.split("/") if each] + pending
            seen = "/" if target.startswith("/") else seen
        else:
            seen = here
    yield os.path.realpath(path)


def on_eos(directory: Path) -> bool:
    """Whether ``directory`` is on EOS, as written or where its links lead."""
    return any(
        form == "/eos" or form.startswith("/eos/")
        for form in (str(directory), os.path.realpath(directory))
    )
