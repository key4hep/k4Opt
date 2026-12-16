"""The key Kerberos tickets are made from: where it is kept, how it is made, whether it works.

It is one file, ``PRINCIPAL.keytab``, in a directory that the user alone can read. It is as good
as their password for as long as that does not change, so nothing of it is ever printed, recorded
or copied elsewhere.
"""

from __future__ import annotations

import contextlib
import os
import pwd
import re
import shutil
import stat
import subprocess
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from k4opt.auth.errors import AuthError
from k4opt.terminal import homed

MAKER = "cern-get-keytab"
"""CERN's program that asks for an account's password and makes its key."""

_PRINCIPAL = re.compile(r"[A-Za-z0-9._-]+@[A-Za-z0-9.-]+")
_TIMEOUT = 60.0  # seconds one of the system's programs may take


@dataclass(frozen=True, slots=True)
class Key:
    """The key of ``principal`` (``jdoe@CERN.CH``), in the file ``path``."""

    principal: str
    path: Path

    def refused(self) -> str | None:
        """Why Kerberos makes no ticket from this key now, as ``k5start`` says it; ``None`` if it
        does. The ticket is made in a place of its own and removed: the user's is not touched."""
        program = k5start()
        if program is None:
            return "k5start is not installed here"
        with tempfile.TemporaryDirectory(prefix="k4opt-kerberos-") as place:
            command = [program, "-q", "-f", str(self.path), "-k", f"FILE:{place}/ticket"]
            try:
                done = subprocess.run(
                    [*command, self.principal],
                    env=system_environment(),
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=_TIMEOUT,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                return f"Kerberos did not answer within {_TIMEOUT:g} s"
            except OSError as exc:
                return f"{program} does not run: {exc.strerror or exc}"
        if done.returncode == 0:
            return None
        said = (done.stderr.strip() or done.stdout.strip()).splitlines()
        return said[-1] if said else f"k5start ended with status {done.returncode}"


def directory() -> Path:
    """Where the key is kept: in the user's configuration directory, beside the profiles."""
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(os.path.abspath(base)) / "k4opt" / "kerberos"


def saved() -> Key | None:
    """The key that was set up, ``None`` if none was."""
    try:
        names = sorted(os.listdir(directory()))
    except OSError:
        return None
    for name in names:
        principal, dot, kind = name.rpartition(".")
        if dot and kind == "keytab" and _PRINCIPAL.fullmatch(principal):
            return Key(principal, directory() / name)
    return None


def k5start() -> str | None:
    """The program that makes tickets from a key and keeps them new, if it is installed."""
    return shutil.which("k5start", path=os.environ.get("PATH", "") + os.pathsep + "/usr/bin")


def maker() -> str | None:
    """:data:`MAKER`, if it is installed."""
    return shutil.which(MAKER, path=os.environ.get("PATH", "") + os.pathsep + "/usr/sbin")


def offered() -> bool:
    """Whether ``k4opt auth setup`` would work here as it is, and was not done."""
    return saved() is None and k5start() is not None and maker() is not None


def system_environment() -> dict[str, str]:
    """The environment of the system's own programs: nothing of a software stack set up in this
    shell, whose Python and libraries they would take for theirs."""
    kept = ("HOME", "USER", "LOGNAME", "TERM", "LANG", "LC_ALL", "KRB5_CONFIG")
    found = {name: os.environ[name] for name in kept if name in os.environ}
    return {**found, "PATH": "/usr/sbin:/usr/bin:/sbin:/bin"}


# --- making one


def prepared(making: bool) -> Path:
    """The directory a key goes to, the user's alone. Raises :class:`AuthError` for what would
    keep a key from being kept here, or made (``making``): before a password is asked for."""
    if k5start() is None:
        raise AuthError(
            "k5start, which keeps Kerberos tickets valid, is not installed on this machine "
            "(at CERN: use lxplus)"
        )
    if making and maker() is None:
        raise AuthError(
            f"{MAKER}, which makes a key at CERN, is not installed on this machine: use lxplus, "
            "or give a keytab you have with --keytab FILE"
        )
    return _private(directory())


def made(keytab: Path | None = None) -> Key:
    """Keep a key, in place of the one there was: a copy of ``keytab`` if given, else one that
    :data:`MAKER` makes, which asks for the password itself at the terminal. Raises
    :class:`AuthError`, with what was there left as it was, unless Kerberos makes a ticket from
    it."""
    place = prepared(making=keytab is None)
    with _scratch(place) as new:
        if keytab is None:
            _asked(new)
        else:
            try:
                shutil.copyfile(keytab, new)
            except OSError as exc:
                raise AuthError(f"{keytab} cannot be read: {exc.strerror or exc}") from None
        os.chmod(new, 0o600)
        key = Key(_principal(new), new)
        refused = key.refused()
        if refused is not None:
            raise AuthError(f"Kerberos makes no ticket with the new key: {refused}")
        kept = Key(key.principal, place / f"{key.principal}.keytab")
        os.replace(new, kept.path)
    for other in place.glob("*.keytab"):
        if other != kept.path:
            other.unlink()
    return kept


def removed() -> Key | None:
    """Remove the key that was set up; which it was, ``None`` if there was none."""
    found = None
    while (key := saved()) is not None:
        found = key
        try:
            key.path.unlink()
        except OSError as exc:
            raise AuthError(f"{key.path} cannot be removed: {exc.strerror or exc}") from None
    for left in directory().glob("new-*"):  # of a setup that was killed
        shutil.rmtree(left, ignore_errors=True)
    return found


@contextlib.contextmanager
def _scratch(place: Path) -> Iterator[Path]:
    """A name in ``place`` for a key being made, gone afterwards unless it was renamed."""
    with tempfile.TemporaryDirectory(dir=place, prefix="new-") as scratch:
        yield Path(scratch) / "key"


def _asked(new: Path) -> None:
    """Have :data:`MAKER` ask for the password and write its key into ``new``."""
    program = maker() or MAKER
    login = pwd.getpwuid(os.getuid()).pw_name
    try:
        # it asks at the terminal, whatever its output is; its exit status says little (it may
        # fail after it made the key, and say nothing of a wrong password): the file does
        done = subprocess.run(
            [program, "--user", "--login", login, "--keytab", str(new)],
            env=system_environment(),
            stdout=subprocess.PIPE,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise AuthError(f"{program} does not run: {exc.strerror or exc}") from None
    if not new.is_file():
        said = done.stdout.strip()
        raise AuthError(
            "no key was made"
            + (f": {said}" if said else "; the password was probably wrong, so try again")
        )


def _principal(keytab: Path) -> str:
    """The account ``keytab`` is the key of."""
    try:
        done = subprocess.run(
            ["klist", "-k", str(keytab)],
            env=system_environment(),
            capture_output=True,
            text=True,
            timeout=_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AuthError(f"klist, which reads a key, does not run: {exc}") from None
    for line in done.stdout.splitlines():
        words = line.split()
        if len(words) == 2 and words[0].isdigit() and _PRINCIPAL.fullmatch(words[1]):
            return words[1]
    raise AuthError("that file is no keytab of a person's account")


# --- the user's alone


def _private(place: Path) -> Path:
    """Make ``place`` if it is not there, and let the user alone read it; :class:`AuthError` if
    that cannot be made sure of."""
    shown = homed(str(place))
    try:
        place.mkdir(parents=True, exist_ok=True, mode=0o700)
        found = os.lstat(place)
        if not stat.S_ISDIR(found.st_mode) or found.st_uid != os.getuid():
            raise AuthError(f"{shown} is not a directory of yours")
        os.chmod(place, 0o700)
    except OSError as exc:
        raise AuthError(f"{shown} cannot be made: {exc.strerror or exc}") from None
    real = os.path.realpath(place)
    if real.startswith("/eos/"):
        raise AuthError(f"{shown} is on EOS, where others may read a key: set XDG_CONFIG_HOME")
    if real.startswith("/afs/"):  # where file modes protect nothing: its access list does
        _private_on_afs(place, shown)
    return place


def _private_on_afs(place: Path, shown: str) -> None:
    user = pwd.getpwuid(os.getuid()).pw_name
    _fs("setacl", "-dir", str(place), "-clear", "-acl", user, "all")
    granted = []
    for line in _fs("listacl", str(place)).splitlines():
        if line.startswith("Negative rights"):  # what is denied: no reader
            break
        words = line.split()
        if line.startswith("  ") and len(words) == 2:
            granted.append(words[0])
    if granted != [user]:
        others = ", ".join(each for each in granted if each != user) or "its access list is unread"
        raise AuthError(f"{shown} cannot be made yours alone on AFS ({others})")


def _fs(*words: str) -> str:
    """What AFS's ``fs`` says, nothing if it cannot."""
    try:
        done = subprocess.run(
            ["fs", *words],
            env=system_environment(),
            capture_output=True,
            text=True,
            timeout=_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout
