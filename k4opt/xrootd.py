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
import tempfile
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

SCHEME = "root://"

type Place = Path | str
"""Where a file is: a path, or the URL of one an XRootD server holds, which no ``Path`` can hold
(it would make one slash of two)."""

_URL = re.compile(
    r"root://(?P<server>(?!-)[^/\s@?#\x00-\x1f\x7f]+)/(?P<path>/[^\s?#\x00-\x1f\x7f]*)"
)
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
    # none quotes the URL, which may hold a password or a token
    if "@" in url.removeprefix(SCHEME).partition("/")[0]:
        return f"a {SCHEME} URL takes no user name; log in before you start k4opt, as with kinit"
    if re.search(r"[\s?#\x00-\x1f\x7f]", url):
        return f"a {SCHEME} URL takes no space, ? or #"
    return f"a {SCHEME} URL must be {SCHEME}SERVER//PATH, with two slashes before the path"


def environment() -> dict[str, str]:
    """The environment of a program that reads from a server."""
    return {**_PATIENCE, **os.environ}


def version(url: str) -> tuple[int, int, int, int]:
    """What tells the file at ``url`` apart from a rewritten one: its size, the time its content
    changed, the time anything of it did, and its number on the server, the last two 0 if the
    server does not say."""
    server, path = _split(url)
    said = _run("xrdfs", server, "stat", path, url=url)
    held = dict(re.findall(r"^(\w+):\s+(.*?)\s*$", said, re.MULTILINE))
    if "IsDir" in held.get("Flags", ""):
        raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), url)
    number = held.get("Id", "")
    try:
        return (
            int(held["Size"]),
            _seconds(held["MTime"]),
            _seconds(held["CTime"]) if "CTime" in held else 0,
            int(number) if number.isdecimal() else 0,
        )
    except (KeyError, ValueError):
        raise OSError(errno.EIO, "xrdfs did not say its size and time", url) from None


def _seconds(said: str) -> int:
    return int(datetime.strptime(said, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC).timestamp())


def names(url: str) -> list[str]:
    """The names of what the directory at ``url`` holds."""
    server, path = _split(url)
    listed = _run("xrdfs", server, "ls", path, url=url)
    return [os.path.basename(line) for line in listed.splitlines() if line]


def sha256(url: str) -> str:
    """The SHA-256 of the file at ``url``, which is read whole and kept nowhere."""
    _split(url)
    digest = hashlib.sha256()
    for block in _said("xrdcp", "--silent", url, "-", url=url):
        digest.update(block)
    return digest.hexdigest()


def _split(url: str) -> tuple[str, str]:
    found = _URL.fullmatch(url)
    if found is None:
        raise FileNotFoundError(errno.ENOENT, wrong(url))  # without the URL, as wrong() says
    return found["server"], found["path"]


def _run(*argv: str, url: str) -> str:
    return b"".join(_said(*argv, url=url)).decode(errors="replace")  # a name may be no UTF-8


def _said(*argv: str, url: str) -> Iterator[bytes]:
    """What the program ``argv`` writes, in blocks. Raises the :class:`OSError` that its failure
    over ``url`` stands for, once it ended."""
    with tempfile.TemporaryFile() as errors:  # no pipe: one nobody reads yet would stop it
        try:
            process = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,  # nobody would see that it asks for a password
                stdout=subprocess.PIPE,
                stderr=errors,
                env=environment(),
            )
        except OSError as exc:
            missing = (
                f"{argv[0]} cannot be started ({exc.strerror}); is the Key4hep environment set up?"
            )
            raise OSError(errno.EIO, missing, url) from None
        with process:
            assert process.stdout is not None
            try:
                while block := process.stdout.read(1 << 20):
                    yield block
            except BaseException:  # Ctrl-C, SIGTERM: not once the server answers
                process.kill()
                raise
        if process.returncode == 0:
            return
        errors.seek(0)
        lines = errors.read().decode(errors="replace").split("\n")
    said = " ".join(line.strip() for line in lines if line.strip())
    code = _CODE.search(said)
    number = _ERRORS.get(code[1]) if code else None
    if number is not None:
        raise OSError(number, os.strerror(number), url)
    raise OSError(errno.EIO, said or "the server gave no reason", url)
