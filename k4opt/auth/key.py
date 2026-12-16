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
from k4opt.credentials import KEYTAB, kerberos_directory
from k4opt.terminal import homed

MAKER = "cern-get-keytab"
"""CERN's program that asks for an account's password and makes its key."""

# never one that starts as an option of k5start does
_PRINCIPAL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*@[A-Za-z0-9][A-Za-z0-9.-]*")
_TIMEOUT = 60.0  # seconds one of the system's programs may take


@dataclass(frozen=True, slots=True)
class Key:
    """The key of ``principal`` (``jdoe@CERN.CH``), in the file ``path``."""

    principal: str
    path: Path

    def exposed(self) -> str | None:
        """Why this key is not to be used, others than the user having perhaps read it, and what
        to do; ``None`` if they cannot have. Only looked at: made private now, it may have been
        read before."""
        for path in (self.path.parent, self.path):
            why, known = _readers(path, directory=path != self.path)
            if why is not None:
                todo = (
                    "it may have been read, so change your password, then run k4opt auth setup"
                    if known
                    else "on AFS, run kinit and then aklog"
                )
                return f"the key of {self.principal} is not used: {why} ({todo})"
        return None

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


def saved() -> Key | None:
    """The key that was set up, ``None`` if none was. Raises :class:`AuthError` where that cannot
    be looked at (AFS without a token, say): never taken for none."""
    try:
        names = sorted(os.listdir(kerberos_directory()))
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise AuthError(
            f"whether a key is set up cannot be seen: {homed(str(kerberos_directory()))}: "
            f"{exc.strerror or exc} (on AFS, run kinit and then aklog)"
        ) from None
    for name in names:
        principal = name.removesuffix(KEYTAB)
        if principal != name and _PRINCIPAL.fullmatch(principal):
            return Key(principal, kerberos_directory() / name)
    return None


def k5start() -> str | None:
    """The program that makes tickets from a key and keeps them new, if it is installed."""
    return shutil.which("k5start", path=os.environ.get("PATH", "") + os.pathsep + "/usr/bin")


def maker() -> str | None:
    """:data:`MAKER`, if it is installed."""
    return shutil.which(MAKER, path=os.environ.get("PATH", "") + os.pathsep + "/usr/sbin")


def offered() -> bool:
    """Whether ``k4opt auth setup`` would work here as it is, and was not done."""
    try:
        return saved() is None and k5start() is not None and maker() is not None
    except AuthError:
        return False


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
    return _private(kerberos_directory())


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
        kept = Key(key.principal, place / f"{key.principal}{KEYTAB}")
        os.replace(new, kept.path)
    for other in place.glob(f"*{KEYTAB}"):
        if other != kept.path:
            other.unlink()
    return kept


def removed() -> Key | None:
    """Remove the key that was set up; which it was, ``None`` if there was none. Raises
    :class:`AuthError`, with nothing removed, where its directory is not the user's own."""
    with contextlib.suppress(OSError):  # none there, or what saved() says of it
        _own(kerberos_directory())
    found = None
    while (key := saved()) is not None:
        found = key
        try:
            key.path.unlink()
        except OSError as exc:
            raise AuthError(f"{key.path} cannot be removed: {exc.strerror or exc}") from None
    for left in kerberos_directory().glob("new-*"):  # of a setup that was killed
        shutil.rmtree(left, ignore_errors=True)
    return found


@contextlib.contextmanager
def _scratch(place: Path) -> Iterator[Path]:
    """A name in ``place`` for a key being made, gone afterwards unless it was renamed."""
    with tempfile.TemporaryDirectory(dir=place, prefix="new-") as scratch:
        yield Path(scratch) / f"new{KEYTAB}"  # never copied with a workspace


def _asked(new: Path) -> None:
    """Have :data:`MAKER` ask for the password and write its key into ``new``."""
    program = maker() or MAKER
    try:
        # it asks at the terminal, whatever its output is; its exit status says little (it may
        # fail after it made the key, and say nothing of a wrong password): the file does
        # not run(), which kills it at once on Ctrl-C, before it turns the terminal's echo on
        with subprocess.Popen(
            [program, "--user", "--login", _user(), "--keytab", str(new)],
            env=system_environment(),
            stdout=subprocess.PIPE,
            text=True,
        ) as asking:
            assert asking.stdout is not None
            said = asking.stdout.read().strip()
    except OSError as exc:
        raise AuthError(f"{program} does not run: {exc.strerror or exc}") from None
    if not new.is_file():
        raise AuthError(
            "no key was made"
            + (f": {said}" if said else "; the password was probably wrong, so try again")
            + (f" ({MAKER} takes none with a ' in it)" if not said else "")
        )


def _principal(keytab: Path) -> str:
    """The account ``keytab`` is the key of. One may be there under several names: CERN's holds
    the login and the long one (``jdoe``, ``jane.doe``), so the login of who runs this is
    taken. Of several others none is guessed, and one that holds accounts of several sites, or a
    service's too, is refused: those are no names of one account, and all of it would be kept."""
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
    rows = [line.split() for line in done.stdout.splitlines()]
    names = {row[1] for row in rows if len(row) == 2 and row[0].isdigit()}
    found = sorted(name for name in names if _PRINCIPAL.fullmatch(name))
    if not found:
        raise AuthError("that file is no keytab of a person's account")
    own = [name for name in found if name.partition("@")[0] == _user()]
    if len({name.partition("@")[2] for name in names}) > 1:
        raise AuthError(
            f"that keytab holds accounts of several sites ({', '.join(sorted(names))}): give one "
            "of a single site"
        )
    if len(found) < len(names):
        services = ", ".join(sorted(names.difference(found)))
        raise AuthError(
            f"that keytab holds more than a person's account ({services}): give one of your "
            "account alone"
        )
    if own or len(found) == 1:
        return (own or found)[0]
    raise AuthError(
        f"that keytab is of several accounts, none of them yours ({', '.join(found)}): give one of "
        "a single account"
    )


# --- the user's alone


def _private(place: Path) -> Path:
    """Make ``place`` if it is not there, and let the user alone read it; :class:`AuthError` if
    that cannot be made sure of."""
    shown = homed(str(place))
    if os.path.realpath(place).startswith("/eos/"):
        raise AuthError(f"{shown} is on EOS, where others may read a key: set XDG_CONFIG_HOME")
    try:
        place.mkdir(parents=True, exist_ok=True, mode=0o700)
        _own(place)  # first: what a link leads to is never changed
        os.chmod(place, 0o700)
    except OSError as exc:
        denied = isinstance(exc, PermissionError) and _on_afs(place)  # not a full quota
        hint = " (on AFS, log in again, or run kinit and then aklog)" if denied else ""
        raise AuthError(f"{shown} cannot be made: {exc.strerror or exc}{hint}") from None
    if _on_afs(place):
        _fs("setacl", "-dir", str(place), "-clear", "-acl", _user(), "all")
    why, _ = _readers(place, directory=True)
    if why is not None:
        raise AuthError(f"a key cannot be kept safely: {why}")
    return place


def _own(place: Path) -> None:
    """Raise :class:`AuthError` unless ``place`` is a directory of the user's itself, no link to
    one: nothing is changed or removed in another. ``OSError`` if it cannot be looked at."""
    found = os.lstat(place)
    if not stat.S_ISDIR(found.st_mode) or found.st_uid != os.getuid():
        raise AuthError(
            f"{homed(str(place))} is a link, or not a directory of yours: nothing in it is "
            "changed. Remove it, then run k4opt auth setup"
        )


def _readers(path: Path, *, directory: bool) -> tuple[str | None, bool]:
    """Why others than the user may read ``path``, a key or the ``directory`` of one, ``None`` if
    they cannot; and whether that is known, or could not be looked at."""
    shown = homed(str(path))
    try:
        found = os.lstat(path)
    except OSError as exc:
        return f"{shown} cannot be looked at: {exc.strerror or exc}", False
    if not (stat.S_ISDIR if directory else stat.S_ISREG)(found.st_mode):
        return f"{shown} is a link, or no {'directory' if directory else 'file'}", True
    if os.path.realpath(path).startswith("/eos/"):  # whatever its modes say
        return f"{shown} is on EOS, where others may read it", True
    if found.st_uid != os.getuid():
        return f"{shown} is not yours", True
    if not _on_afs(path):
        return (f"others may read {shown}" if found.st_mode & 0o077 else None), True
    if not directory:
        return None, True  # modes protect nothing on AFS: the access list of its directory does
    granted = []
    for line in _fs("listacl", str(path)).splitlines():
        if line.startswith("Negative rights"):  # what is denied: no reader
            break
        words = line.split()
        if line.startswith("  ") and len(words) == 2:
            granted.append(words[0])
    if granted == [_user()]:
        return None, True
    others = ", ".join(each for each in granted if each != _user())
    if others:
        return f"others may read {shown}: {others}", True
    return f"who may read {shown} is not known", False


def _on_afs(path: Path) -> bool:
    return os.path.realpath(path).startswith("/afs/")


def _user() -> str:
    return pwd.getpwuid(os.getuid()).pw_name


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
