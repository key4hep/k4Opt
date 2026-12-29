"""Files of an XRootD server (``root://eospublic.cern.ch//eos/...``): whether one is there, which
version of it, its content and what its directory holds, asked with ``xrdfs`` and ``xrdcp``, which
come with ROOT. podio reads the events of such a file itself.

What goes wrong is an :class:`OSError`, as for a mounted file: a :class:`FileNotFoundError` for a
file that is not there, a :class:`PermissionError` for one the user may not read, else an ``EIO``,
which says nothing about the file (no server, no network)."""

from __future__ import annotations

import errno
import hashlib
import os
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path

SCHEME = "root://"

type Place = Path | str
"""Where a file is: a path, or the URL of one an XRootD server holds, which no ``Path`` can hold
(it would make one slash of two)."""

_URL = re.compile(r"root://(?P<server>[^/\s@]+)/(?P<path>/[^\s?#]*)")
_CODE = re.compile(r"\[(\d{4})\]")
# the server's codes that say what is there; an OSError of the number is of the right class
_ERRORS = {"3011": errno.ENOENT, "3010": errno.EACCES, "3016": errno.EISDIR}
# a server that does not answer is told within seconds, not after many minutes of trying again
_PATIENCE = {"XRD_CONNECTIONWINDOW": "15", "XRD_CONNECTIONRETRY": "2"}


def is_url(location: Place) -> bool:
    return isinstance(location, str) and location.startswith(SCHEME)


def wrong(url: str) -> str | None:
    """Why ``url`` names no file of a server, ``None`` if it may."""
    if _URL.fullmatch(url):
        return None
    return f"{url!r} must be root://SERVER//PATH, with two slashes before the path, no ? or #"


def version(url: str) -> tuple[int, int]:
    """The size and the time of the last change of the file at ``url``."""
    server, path = _split(url)
    said = _run("xrdfs", server, "stat", path, url=url).decode()
    held = dict(re.findall(r"^(\w+):\s+(.*?)\s*$", said, re.MULTILINE))
    if "IsDir" in held.get("Flags", ""):
        raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), url)
    changed = datetime.strptime(held["MTime"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    return int(held["Size"]), int(changed.timestamp())


def names(url: str) -> list[str]:
    """The names of what the directory at ``url`` holds."""
    server, path = _split(url)
    listed = _run("xrdfs", server, "ls", path, url=url).decode()
    return [os.path.basename(line) for line in listed.splitlines() if line]


def sha256(url: str) -> str:
    """The SHA-256 of the file at ``url``, which is read whole and kept nowhere."""
    digest = hashlib.sha256()
    with _started("xrdcp", "--silent", url, "-", url=url) as process:
        assert process.stdout is not None
        while block := process.stdout.read(1 << 20):
            digest.update(block)
        _finish(process, url)
    return digest.hexdigest()


def _split(url: str) -> tuple[str, str]:
    found = _URL.fullmatch(url)
    if found is None:
        raise FileNotFoundError(errno.ENOENT, wrong(url), url)
    return found["server"], found["path"]


def _run(*argv: str, url: str) -> bytes:
    with _started(*argv, url=url) as process:
        assert process.stdout is not None
        said = process.stdout.read()
        _finish(process, url)
    return said


def _started(*argv: str, url: str) -> subprocess.Popen[bytes]:
    environment = {**_PATIENCE, **os.environ}
    try:
        return subprocess.Popen(
            argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=environment
        )
    except OSError as exc:
        missing = (
            f"{argv[0]} cannot be started ({exc.strerror}); is the Key4hep environment set up?"
        )
        raise OSError(errno.EIO, missing, url) from None


def _finish(process: subprocess.Popen[bytes], url: str) -> None:
    """Raise the :class:`OSError` that a ``process`` that failed over ``url`` stands for."""
    assert process.stderr is not None
    lines = process.stderr.read().decode(errors="replace").split("\n")
    if process.wait() == 0:
        return
    said = " ".join(line.strip() for line in lines if line.strip())
    code = _CODE.search(said)
    number = _ERRORS.get(code[1]) if code else None
    if number is not None:
        raise OSError(number, os.strerror(number), url)
    raise OSError(errno.EIO, said or "the server gave no reason", url)
