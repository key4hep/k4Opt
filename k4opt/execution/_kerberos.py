"""Internal: the Kerberos ticket of a study, valid for as long as the study runs, however long.

Where Kerberos is used (``klist`` names the user), a study runs with a ticket of its own: a cache
in :func:`caches` that this process and all it starts use (``KRB5CCNAME``): the programs it
runs, HTCondor's credential service (given it hourly), the k4opt it starts in a container, and
the k4opt it becomes once its software is set up. It is made new every :data:`RENEW` seconds,
with nothing for the person to do, from a key of the user's password (a keytab), which k4opt
asks for once, at the first study, and keeps where only the user can read it (:func:`keys`).
Until the password changes, no study asks again.

Without one (the person said no, or there is no terminal to ask at), the study's ticket is a
copy of the user's, renewed for as long as Kerberos lets it (lxplus: five days) and copied anew
when the user runs ``kinit``; k4opt says a day before it can be renewed no more.

A ticket the user keeps where it cannot be copied (a keyring, a KCM) is renewed where it is,
without a key: the study's own ticket is a file.
"""

from __future__ import annotations

import atexit
import contextlib
import getpass
import os
import pwd
import re
import secrets
import stat
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from k4opt.terminal import Style, color, homed

RENEW = 4 * 3600.0
"""Seconds between two new tickets of a running study."""

REFRESH = 60.0
"""Seconds between two looks at the user's ticket, which ``kinit`` may have made new."""

SOURCE = "K4OPT_KRB5CCNAME"
"""The environment variable that says where the user's own ticket is, for the k4opt this one
becomes (its ``KRB5CCNAME`` names the study's ticket): given to that k4opt alone, never to a
job (:func:`~k4opt.execution._restart.kept`), and never compared."""

KEY = "K4OPT_KRB5_KEYTAB"
"""The environment variable that names the key the study's ticket is made from, for the k4opt
this one becomes: its environment, made by a recipe, may have another ``HOME`` and has no
``XDG_CONFIG_HOME``, so it would not find it in :func:`keys`. Given to that k4opt alone, never
to a job, and never compared."""

STALE = 2 * 86400.0
"""Seconds after which a study's ticket that was not made new is removed (its study ended
without removing it): a ticket lasts a day."""

RETRY = 900.0
"""Seconds before a new ticket that could not be made (Kerberos out of reach, a ticket that
cannot be renewed) is tried for again: not every look."""

SOON = 3600.0
"""Seconds before its end within which a ticket is due to be made new whenever it is looked at
(every :data:`REFRESH`), whatever :data:`RENEW` and :data:`RETRY` say."""

CLOSE_WAIT = 2.0
"""Seconds the end of a study waits for a new ticket still being made (a slow Kerberos), before
it removes the ticket all the same."""

ATTEMPTS = 3
"""Passwords asked for, at most, before the study goes on without a key."""

ADOPT_ATTEMPTS = 3
"""Reads of the study's ticket by the k4opt the study becomes, at most, :data:`ADOPT_WAIT`
seconds apart, before it goes on without keeping it new."""

ADOPT_WAIT = 1.0

_PRINCIPAL = re.compile(r"[^\s@/]+(?:/[^\s@/]+)?@[^\s@]+")
# what kinit says when the key is no longer the password's (it changed), not when Kerberos is
# out of reach
_PROMPT = re.compile(r"^(?:ktutil:\s*|Password for [^:]*:\s*)+")
"""What ktutil writes before what it says (its prompts): on the same line, without a newline."""

_REFUSED = re.compile(
    r"preauthentication failed|password incorrect|decrypt integrity|key table entry not found"
    r"|credentials have been revoked|key version",
    re.IGNORECASE,
)


def caches() -> Path:
    """The directory of the study's tickets: this machine's ``/tmp``, where Kerberos keeps
    tickets by default and containers see it; never on AFS, where file modes protect nothing."""
    return Path("/tmp") / f"k4opt-credentials-{os.getuid()}"


def keys() -> Path:
    """The directory of the keys of the user's password: in the home, so that every machine of
    it has them, readable by the user alone (on AFS: by its access list)."""
    config = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(config) / "k4opt" / "kerberos"


# --- what Kerberos says


def _ran(
    command: Sequence[str],
    *,
    given: str | None = None,
    cwd: Path | None = None,
    timeout: float = 60,
) -> tuple[int | None, str]:
    """The exit status of ``command`` run in ``cwd`` and what it said (``None``: not there, or
    not done in time), with ``given`` as its input. Without the terminal (a session of its own):
    nothing it runs can ask the person anything there."""
    try:
        done = subprocess.run(
            list(command),
            input=given,
            stdin=None if given is not None else subprocess.DEVNULL,
            capture_output=True,
            text=True,
            cwd=cwd,
            timeout=timeout,
            check=False,
            start_new_session=True,
            # what it says, as it is read below; the system's programs, without the libraries
            # of a software stack set up (the k4opt a study becomes runs under its recipe)
            env={
                **{
                    k: v
                    for k, v in os.environ.items()
                    if k not in ("LD_LIBRARY_PATH", "LD_PRELOAD")
                },
                "LC_ALL": "C",
            },
        )
    except (OSError, subprocess.TimeoutExpired):
        return None, ""
    return done.returncode, done.stdout + done.stderr


def _listed(cache: str | None = None) -> tuple[str | None, str | None]:
    """The principal of the user's ticket (``cache``: the default), and where it is
    (``FILE:/run/user/UID/krb5cc``), as ``klist`` says, valid or not; ``None`` for each it does
    not say (no Kerberos here, or no ticket ever made)."""
    _, said = _ran(["klist", *([cache] if cache else [])])
    principal = place = None
    for line in said.splitlines():
        if line.startswith("Default principal:"):
            found = line.split(":", 1)[1].strip()
            principal = found if _PRINCIPAL.fullmatch(found) else None
        elif line.startswith("Ticket cache:"):
            place = line.split(":", 1)[1].strip()
    return principal, place


def _valid(cache: str) -> bool:
    status, _ = _ran(["klist", "-s", cache])
    return status == 0


def _file(cache: str | None) -> Path | None:
    """The file of the ticket cache ``cache`` names, if it is one (``FILE:``, or a path)."""
    if not cache:
        return None
    kind, colon, place = cache.partition(":")
    if colon and kind != "FILE":  # a keyring, a KCM, a directory of tickets
        return None
    path = Path(place if colon else cache)
    return path if path.is_file() else None


def _in_place(cache: Path, kinit: Sequence[str], *, copy: bool) -> tuple[int | None, str]:
    """Run ``kinit`` with ``-c`` naming a new file next to ``cache`` (``copy``: a copy of it), put
    in place of ``cache`` at once if it made a ticket there: what reads ``cache`` meanwhile (the
    programs of the study, HTCondor's credential service) never sees half of one. As
    :func:`_ran` says."""
    new = cache.with_name(cache.name + ".new")
    try:
        if copy:
            _copied(cache, new)
        status, said = _ran([kinit[0], "-c", f"FILE:{new}", *kinit[1:]])  # options first
        if status == 0:
            os.chmod(new, 0o600)
            os.replace(new, cache)
        return status, said
    except OSError:
        return None, ""
    finally:
        with contextlib.suppress(OSError):
            new.unlink()


def _from_key(key: Path, principal: str, cache: Path) -> str:
    """A ticket of ``principal`` made in ``cache`` from its ``key``: ``"made"``, ``"refused"``
    (the key is no longer the password's) or ``"failed"`` (Kerberos out of reach)."""
    status, said = _in_place(cache, ["kinit", "-k", "-t", str(key), principal], copy=False)
    if status == 0:
        return "made"
    return "refused" if _REFUSED.search(said) else "failed"


def _renewed(cache: Path) -> bool:
    status, _ = _in_place(cache, ["kinit", "-R"], copy=True)
    return status == 0


def _tokens() -> None:
    """An AFS token from the study's ticket, where AFS is used: nothing to type."""
    _ran(["aklog"])


@dataclass(frozen=True)
class _Held:
    """What a ticket cache holds, as ``klist`` read it once: whose it is, and in seconds from
    now when the ticket that grants the others expires and until when it may be renewed (each
    ``None`` where it does not say)."""

    principal: str | None
    expires: float | None
    renews: float | None

    @property
    def valid(self) -> bool:
        return self.expires is not None and self.expires > 0

    def lasts_longer_than(self, other: _Held) -> bool:
        """Longer: it expires later, or as late and may be renewed for longer (a kinit just
        after the study's renewal); never one that expires sooner, whatever its renewals."""
        if self.expires is None:
            return False
        if other.expires is None or self.expires > other.expires + 60:
            return True
        if self.expires < other.expires - 60:
            return False
        return self.renews is not None and (other.renews is None or self.renews > other.renews + 60)


def _held(cache: str | None = None) -> _Held | None:
    """What ``cache`` (the default: the user's) holds, read once; ``None`` where ``klist`` could
    not say (it did not run, or not in time, or the cache could not be read as it was being
    written): to be looked at again, not taken as no ticket."""
    status, said = _ran(["klist", *([cache] if cache else [])])
    if status is None:
        return None
    principal = expires = renews = None
    granting = False  # whether the ticket the lines are of is the one that grants the others
    for line in said.splitlines():
        words = line.split()
        if line.startswith("Default principal:"):
            principal = line.split(":", 1)[1].strip()
        elif len(words) >= 5 and "@" in words[4]:  # a ticket's own line (afs@CERN.CH too)
            granting = words[4].startswith("krbtgt/")
            if granting and expires is None:
                expires = _seconds_to(f"{words[2]} {words[3]}")
        elif "renew until" in line and granting and renews is None:
            renews = _seconds_to(line.split("renew until", 1)[1].strip())
    if principal is None:
        return None
    return _Held(principal, expires, renews)


def seconds_left(cache: str | None = None) -> float | None:
    """Seconds until the ticket in ``cache`` (the default: the user's) ends for good, if
    ``klist`` says: until it can be renewed no more, or, one that cannot be renewed (a ticket
    forwarded by ``ssh`` may not), until it expires."""
    held = _held(cache)
    if held is None:
        return None
    return held.renews if held.renews is not None else held.expires


def _ends(cache: str) -> float | None:
    """Seconds until the ticket that grants the others, in ``cache``, expires, if ``klist``
    says."""
    held = _held(cache)
    return None if held is None else held.expires


def _seconds_to(text: str) -> float | None:
    """Seconds until the time ``klist`` writes as ``text``."""
    for form in ("%m/%d/%Y %H:%M:%S", "%m/%d/%y %H:%M:%S"):
        with contextlib.suppress(ValueError):
            return time.mktime(time.strptime(text, form)) - time.time()
    return None


# --- the directories, the user's alone


class _Unsure(str):
    """Why a directory or a key is not known to be the user's alone, where nothing was found
    that others could read: it could not be looked at (a filesystem error, an access list not
    read). A key there is kept, and not used now."""


def _private(directory: Path, *, fix: bool = True) -> str | None:
    """Make ``directory`` (and its parents) unless it is there, readable by the user alone; why
    it is not, if it cannot be. ``fix`` false: only checked, nothing made or changed (a key kept
    there is not used if others could have read it: making it private now would hide that);
    what could not be looked at is then :class:`_Unsure`."""
    if fix:
        try:
            directory.parent.mkdir(parents=True, exist_ok=True)
            os.mkdir(directory, 0o700)
        except FileExistsError:
            pass
        except OSError as exc:
            return f"{homed(str(directory))} cannot be made ({exc.strerror})"
    try:
        found = os.lstat(directory)
    except OSError as exc:
        return _Unsure(f"{homed(str(directory))} cannot be looked at ({exc.strerror})")
    if not stat.S_ISDIR(found.st_mode) or found.st_uid != os.getuid():
        return f"{homed(str(directory))} is not a directory of yours"
    if found.st_mode & 0o077:
        if not fix:
            return f"others can read {homed(str(directory))}"
        try:
            os.chmod(directory, 0o700)
            opened = os.lstat(directory).st_mode & 0o077
        except OSError:
            opened = True
        if opened:
            return f"others can read {homed(str(directory))}"
    if os.path.realpath(directory).startswith("/afs/"):  # file modes protect nothing there
        return _afs_private(directory, fix=fix)
    return None


def _afs_private(directory: Path, *, fix: bool = True) -> str | None:
    """Give the user alone access to ``directory`` on AFS (its access list); why not, if not.
    ``fix`` false: only checked."""
    user = pwd.getpwuid(os.getuid()).pw_name
    if fix:
        _ran(["fs", "setacl", "-dir", str(directory), "-clear", "-acl", user, "all"])
    status, said = _ran(["fs", "listacl", str(directory)])
    if status != 0:
        return _Unsure(f"the access list of {homed(str(directory))} cannot be read (fs listacl)")
    granted = []
    for line in said.splitlines():
        if line.startswith("Negative rights"):  # what is denied: no reader
            break
        if line.startswith("  ") and len(line.split()) == 2:
            granted.append(line.split()[0])
    if not granted:  # nothing read of it: not what fs listacl says of a directory
        return _Unsure(f"the access list of {homed(str(directory))} cannot be read (fs listacl)")
    if granted != [user]:
        return f"others than you may read {homed(str(directory))} ({', '.join(granted)})"
    return None


# --- the key of the user's password


def _key_of(principal: str) -> Path:
    """The key of ``principal``, one file in :func:`keys` (the ``/`` of an instance,
    ``jdoe/cron@CERN.CH``, would name a directory)."""
    return keys() / f"{principal.replace('/', '%')}.keytab"


def _declined() -> Path:
    return keys() / "declined"


def made_key(principal: str, password: str) -> str | None:
    """Keep a key of ``principal``'s ``password``, checked by a ticket made with it; why not, if
    not (a password Kerberos does not accept, or Kerberos out of reach)."""
    why = _private(keys())
    if why is not None:
        return why
    key = _key_of(principal)
    new = key.with_name(f".{key.name}.{secrets.token_hex(4)}")
    trial = caches() / f"krb5cc-{secrets.token_hex(8)}"
    try:
        if _private(caches()) is not None:
            return "the key cannot be written there"
        # wkt takes a word: the file's name, in its directory, whatever the home's path holds
        given = f"addent -password -p {principal} -k 1 -f\n{password}\nwkt {new.name}\nquit\n"
        status, said = _ran(["ktutil"], given=given, cwd=new.parent)
        if status is None:
            return "ktutil, which makes the key, is not there"
        if not new.is_file():
            why = next(  # what ktutil said, without the password it was given
                (
                    line
                    for line in (_PROMPT.sub("", each).strip() for each in said.splitlines())
                    if line and password not in line
                ),
                "",
            )
            return "the key could not be made" + (f" ({why})" if why else "")
        try:
            os.chmod(new, 0o600)
            made = _from_key(new, principal, trial)
            if made == "refused":
                return "Kerberos did not accept that password"
            if made == "failed":
                return "Kerberos could not be reached to check the password"
            os.replace(new, key)
        except OSError as exc:  # a full quota, a directory that refuses it
            return f"the key cannot be written in {homed(str(key.parent))} ({exc.strerror})"
        with contextlib.suppress(OSError):
            _declined().unlink()
        return None
    finally:
        for path in (new, trial):
            with contextlib.suppress(OSError):
                path.unlink()


def _password(prompt: str, stream: TextIO) -> str:
    """A password read at the terminal, without showing it; none at an end of input (Ctrl-D)."""
    try:
        return getpass.getpass(prompt, stream)
    except EOFError:
        print(file=stream)
        return ""


def asked_key(principal: str, err: TextIO, *, changed: bool) -> Path | None:
    """The key of ``principal``'s password, as the person at the terminal gives it, ``None`` if
    they say no (remembered: not asked again) or no password is accepted."""
    style = Style(color(err))
    question = (
        "Your password changed: keep your Kerberos ticket valid again?"
        if changed
        else "Keep your Kerberos ticket valid for as long as studies run?"
    )
    lines = [
        "",
        f"  {style.cyan('?')} {style.bold(question)}",
        style.dim("    k4opt asks for your password once and keeps a key made from it, readable"),
        style.dim("    by you alone, to get new tickets itself: no study stops because a ticket"),
        style.dim("    expired. It asks again only when your password changes."),
        style.dim("    The key gets tickets as your password does, for as long as it is kept:"),
        style.dim(f"    in {homed(str(keys()))}; remove that directory to forget it."),
        "",
    ]
    print("\n".join(lines), file=err)
    for _ in range(ATTEMPTS):
        password = _password(f"  {style.cyan('>')} Password for {principal} (Enter to skip): ", err)
        if not password:
            with contextlib.suppress(OSError):
                if _private(keys()) is None:
                    _declined().touch(0o600)
            print(
                f"  {style.green('✔')} {style.bold('skipped')}   "
                + style.dim(
                    "your ticket is renewed as long as Kerberos lets it; not asked again "
                    f"(to be asked: rm {homed(str(_declined()))})"
                )
                + "\n",
                file=err,
            )
            return None
        why = made_key(principal, password)
        if why is None:
            print(
                f"  {style.green('✔')} {style.bold('kept')}   "
                + style.dim("k4opt gets new tickets itself from now on")
                + "\n",
                file=err,
            )
            return _key_of(principal)
        print(f"  {style.red('✘')} {why}", file=err)
        if "accept" not in why:
            break
    print(style.dim("  going on without: k4opt asks again at the next study") + "\n", file=err)
    return None


# --- the study's ticket


class StudyTicket:
    """The study's own ticket in ``cache``, made new while this process runs: from ``key`` if
    there is one, else copied from the user's (``source``) when ``kinit`` made it new, else
    renewed. ``cache`` ``None``: the user's ticket, renewed where it is (it is no file)."""

    def __init__(
        self,
        cache: Path | None,
        principal: str,
        key: Path | None,
        source: str | None,
        warn: Callable[[str], None],
        *,
        fresh: bool = True,
        seen: bool = True,
        stamp: tuple[int, int, int] | None = None,
        failing: bool = False,
    ) -> None:
        """``fresh``: whether the ticket was made new as it was taken (else tried for again
        soon, after :data:`RETRY`, not after :data:`RENEW`). ``seen``: whether the user's ticket
        is the one it was taken from (else looked at, at the first look: the k4opt this one was
        before took it, and the user may have run kinit since). ``stamp``: the user's ticket's,
        read before it was taken (a kinit as it was taken is then seen); else read now."""
        self.cache = cache
        self.principal = principal
        self.key = key
        self.source = source
        self._warn = warn
        self._warned = False
        self._warned_failing = False  # said that it could not be made new and expires soon
        self._made = time.monotonic() if fresh else float("-inf")
        # when a new ticket was last tried for, and none made
        self._tried = float("-inf") if fresh else time.monotonic()
        self._seen = (stamp if stamp is not None else self._stamp()) if seen else None
        # whether the key made no ticket the last time it was tried (as the study started too)
        self._failing = failing
        # whether the key was tried by this process: until then, a key that may well work is
        # no reason to say the ticket ends (the k4opt a study becomes does not know)
        # (a study's own k4opt tried it as it started: seen)
        self._key_tried = key is None or seen
        # when the ticket expires, on the clock (a kinit in a keyring is compared to it)
        self._expires: float | None = None
        self._ends_at = self._end()  # when the ticket ends, on the monotonic clock
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def _end(self, now: float | None = None) -> float | None:
        """When the ticket ends, on the monotonic clock (``now`` on it, if given)."""
        left = _ends(f"FILE:{self.cache}" if self.cache is not None else self.source or "")
        if left is None:
            return None
        self._expires = time.time() + left
        return (time.monotonic() if now is None else now) + left

    def _stamp(self) -> tuple[int, int, int] | None:
        return _stamp(self.source)

    def kept(self) -> StudyTicket:
        """Made new from now on, until this process ends; removed then. Looked at once at once
        where the user's ticket was not seen (:meth:`__init__`)."""
        if self._seen is None and (self.source is not None or self.key is not None):
            with contextlib.suppress(OSError):
                self.refreshed()
        threading.Thread(target=self._keep, name="k4opt-kerberos", daemon=True).start()
        atexit.register(self.removed)
        return self

    def removed(self) -> None:
        """Stop making it new, and remove it: without waiting long for a new one still being
        made (a slow Kerberos), which removes it itself once made."""
        self._stop.set()
        held = self._lock.acquire(timeout=CLOSE_WAIT)
        try:
            self._unlinked()
        finally:
            if held:
                self._lock.release()

    def _unlinked(self) -> None:
        if self.cache is not None:
            for path in (self.cache, self.cache.with_name(self.cache.name + ".new")):
                with contextlib.suppress(OSError):
                    path.unlink()

    def _keep(self) -> None:
        while not self._stop.wait(REFRESH):
            with self._lock:
                if self._stop.is_set():
                    return
                with contextlib.suppress(OSError):
                    self.refreshed()
                if self._stop.is_set():  # removed while it was made: not left behind
                    self._unlinked()
                    return

    def refreshed(self, now: float | None = None) -> bool:
        """Make the ticket new where it is due; whether it was."""
        now = time.monotonic() if now is None else now
        made = False
        if self._ends_at is None:  # not read as it was taken (klist failed then): read now
            self._ends_at = self._end(now)
        # due every RENEW, a failed try again after RETRY; at every look once it ends SOON (as
        # deadlines: a time just at one is past it, however it was summed)
        # a study ticket removed by another (a cleaning of /tmp) is made again at once too
        ending = (self._ends_at is not None and now >= self._ends_at - SOON) or (
            self.cache is not None and not self.cache.exists()
        )
        due = (now >= self._made + RENEW or ending) and (ending or now >= self._tried + RETRY)
        if self.key is not None and self.cache is not None and due:
            result = _from_key(self.key, self.principal, self.cache)
            made = result == "made"
            self._failing = result == "failed"
            self._key_tried = True
            if result == "refused":
                self.key = None
                self._warn(
                    "your password changed since k4opt kept a key of it: this study's Kerberos "
                    "ticket is renewed as long as Kerberos lets it, and the next study asks for "
                    "the new password"
                )
        # the user's new ticket, at every look, with a key or without (it may make none for a
        # while: Kerberos out of reach); a renewal when due, without a key, or with one that
        # made none the last time it was tried
        fallback = self.key is None or self._failing
        if self.cache is not None or fallback:
            stamp = self._stamp()
            source = _file(self.source)
            gone = self.cache is not None and not self.cache.exists()  # removed by another
            if self.cache is not None and source is not None and (stamp != self._seen or gone):
                newer = self._adopted(source)
                if newer:  # the user ran kinit: the study goes on with the new ticket
                    self._seen, made, self._warned = stamp, True, False  # its end, said anew
                elif newer is False:  # changed, by no new ticket (a service's added): kept
                    self._seen = stamp
                # None: klist said nothing (it did not run, or not in time): looked at again
            if not made and due and fallback:
                if self.cache is not None:
                    made = _renewed(self.cache)
                else:  # one that cannot be renewed may have been replaced by the user's kinit
                    made = _renewed_own() or self._replaced()
            if fallback:
                self._said_end(made)
        if made:
            self._made = now
            self._ends_at = self._end(now)
            self._warned_failing = False
            _tokens()
        elif due:  # tried, and none made: tried again later, not at every look
            self._tried = now
            self._said_failing()
        return made

    def _replaced(self) -> bool:
        """Whether the user's ticket, renewed where it is (a keyring, a KCM: no file to see
        written), is now a valid one of the study's principal that expires later than the one
        the study had: the user ran kinit, and its AFS token is to be made anew."""
        held = _held(self.source)
        if held is None or held.principal != self.principal or not held.valid:
            return False
        assert held.expires is not None
        return self._expires is None or time.time() + held.expires > self._expires + 60

    def _said_failing(self) -> None:
        """Warn once that the ticket could not be made new and expires within :data:`SOON`
        twice over, by its own expiry: however long it might be renewed, it was not."""
        if self._warned_failing:
            return
        held = _held(f"FILE:{self.cache}" if self.cache is not None else self.source)
        if held is None or held.expires is None or held.expires >= 2 * SOON:
            return
        self._warned_failing = True
        when = time.strftime("%d %b %H:%M", time.localtime(time.time() + held.expires))
        self._warn(
            f"your Kerberos ticket could not be made new, and expires at {when}: run kinit "
            "before then, and the study goes on with the new ticket"
        )

    def _adopted(self, source: Path) -> bool | None:
        """Take the user's ticket in ``source`` as the study's if it is newer (:meth:`_newer`):
        copied first, beside the study's, and that copy looked at and put in place, so that
        what is looked at is what is taken (``source`` may change meanwhile). As
        :meth:`_newer` says."""
        assert self.cache is not None
        trial = self.cache.with_name(self.cache.name + ".user")
        try:
            _copied(source, trial)
        except OSError:  # gone, or being written, as it was read: looked at again
            return None
        try:
            newer = self._newer(f"FILE:{self.cache}", f"FILE:{trial}")
            if newer:
                os.replace(trial, self.cache)
            return newer
        except OSError:
            return None
        finally:
            with contextlib.suppress(OSError):
                trial.unlink()

    def _newer(self, than: str, candidate: str | None = None) -> bool | None:
        """Whether the user's ticket is a valid one of the study's principal that lasts longer
        than the one in ``than`` (:meth:`_Held.lasts_longer_than`), each cache read once;
        ``None`` where klist could not say: looked at again, never taken as no newer."""
        assert self.source is not None
        theirs = _held(candidate or self.source)
        if theirs is None:
            return None
        if theirs.principal != self.principal or not theirs.valid:
            return False
        if self.cache is not None and not self.cache.exists():  # gone: any valid one is newer
            return True
        ours = _held(than)
        return None if ours is None else theirs.lasts_longer_than(ours)

    def _said_end(self, made: bool) -> None:
        """Warn once, a day before the ticket can be kept valid no more; looked at again only
        for a ticket made new (a ticket renewed in a keyring after the user's kinit may end
        later than the one warned of)."""
        if self._warned and not made:
            return
        if self.key is not None and not self._key_tried:
            return
        left = seconds_left(None if self.cache is None else f"FILE:{self.cache}")
        if left is not None and left >= 86400:
            self._warned = False
        if left is not None and left < 86400 and not self._warned:
            self._warned = True
            when = time.strftime("%d %b %H:%M", time.localtime(time.time() + left))
            self._warn(
                f"your Kerberos ticket can be kept valid only until {when}: run kinit before "
                "then, and the study goes on with the new ticket"
            )


def _stamp(cache: str | None) -> tuple[int, int, int] | None:
    """What tells whether the ticket cache file ``cache`` names was written since: its inode,
    time and size; ``None`` where it is no file (a keyring, a KCM) or cannot be read."""
    path = _file(cache)
    if path is None:
        return None
    with contextlib.suppress(OSError):
        found = path.stat()
        return (found.st_ino, found.st_mtime_ns, found.st_size)
    return None


def _renewed_own() -> bool:
    status, _ = _ran(["kinit", "-R"])
    return status == 0


def _copied(source: Path, cache: Path) -> None:
    data = source.read_bytes()  # first: nothing is written of what cannot be read
    new = cache.with_name(cache.name + ".new")
    descriptor = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as written:
            written.write(data)
        os.replace(new, cache)
    except BaseException:
        with contextlib.suppress(OSError):
            new.unlink()
        raise


def _swept(directory: Path) -> None:
    """Remove the tickets of studies that ended without removing them."""
    with contextlib.suppress(OSError):
        for path in directory.glob("krb5cc-*"):
            with contextlib.suppress(OSError):
                if time.time() - path.lstat().st_mtime > STALE:
                    path.unlink()


def _safe(key: Path | None, warn: Callable[[str], None]) -> tuple[Path | None, bool]:
    """``key``, if it is still where only the user can read it: a file of the user's, which no
    one else may read, in :func:`keys` as :func:`_private` keeps it (its access list, on AFS);
    ``None``, said, if not: its tickets are then renewed without it. And whether it is kept,
    though not used now (it could not be looked at): no password is asked for then."""
    if key is None:
        return None, False
    # where it is (a k4opt started again may have another HOME), as it is: not made private
    why = _private(key.parent, fix=False)
    if why is None:
        try:
            found = os.lstat(key)
        except OSError as exc:
            why = _Unsure(f"{homed(str(key))} cannot be read ({exc.strerror})")
        else:
            if not stat.S_ISREG(found.st_mode) or found.st_uid != os.getuid():
                why = f"{homed(str(key))} is not a file of yours"
            elif found.st_mode & 0o077:
                why = f"others may read {homed(str(key))}"
    if why is None:
        return key, False
    if isinstance(why, _Unsure):  # nothing found that others could read: kept, not used now
        warn(f"{why}: k4opt renews your Kerberos ticket without the key of your password")
        return None, True
    # others could read it: never trusted again, whatever its directory is made later
    with contextlib.suppress(OSError):
        key.unlink()
    warn(
        f"{why}: k4opt removed the key of your password kept there, which others could read. "
        "Change your password if they may have; the next study asks for it again, and this "
        "one renews your Kerberos ticket without a key"
    )
    _EXPOSED[0] = True
    return None, False


_EXPOSED = [False]
"""Whether a key was found that others could read, in this process: no password is asked for
in the study that found it (a key made now of the same password would be the same key)."""


def current() -> Path | None:
    """The study's ticket this process runs with, if it has one."""
    path = _file(os.environ.get("KRB5CCNAME"))
    return path if path is not None and path.parent == caches() else None


def _owned(cache: Path) -> bool:
    """Whether ``cache`` is this process's own study's ticket: made by it, or by the k4opt it
    was before an ``exec`` (the same process), not by one that started it (a study's command
    that runs k4opt), whose ticket it uses, and must never remove."""
    return cache.name.startswith(f"krb5cc-{os.getpid()}-")


def keep(err: TextIO, stdin: TextIO, *, ask: bool = True) -> StudyTicket | None:
    """Give this process, and all it starts, the study's ticket, made new until it ends; asked
    for the key once (``ask``, at a terminal). ``None`` where Kerberos is not used, or there is
    no valid ticket to start from and no key (what needs one says it then)."""

    def warn(message: str) -> None:
        print(f"k4opt: warning: {message}", file=err)

    inherited = current()
    if inherited is not None and not _owned(inherited):  # another study's: used as it is
        return None
    if inherited is not None:  # the k4opt this one was before made it: kept on
        principal = None
        for attempt in range(ADOPT_ATTEMPTS):  # klist may fail for a moment
            principal, _ = _listed(f"FILE:{inherited}")
            if principal is not None:
                break
            if attempt + 1 < ADOPT_ATTEMPTS:
                time.sleep(ADOPT_WAIT)
        if principal is None:
            warn(
                "klist could not read this study's Kerberos ticket: it is used as it is, and "
                "not made new while the study runs; if it runs for longer than a day, start it "
                "again"
            )
            return None
        told = os.environ.get(KEY)
        found = [Path(told)] if told else []
        kept = next((path for path in [*found, _key_of(principal)] if path.is_file()), None)
        kept, _ = _safe(kept, warn)
        source = os.environ.get(SOURCE)
        ticket = StudyTicket(inherited, principal, kept, source, warn, seen=False)
        if kept is not None:  # whether its key makes tickets is not known here: tried at once
            ticket._made = ticket._tried = float("-inf")
        return ticket.kept()
    principal, source = _listed()
    if principal is None:  # no Kerberos here, or no ticket ever made
        return None
    stamp = _stamp(source)  # before it is taken: a kinit meanwhile is seen at the first look
    if source is not None and _valid(source):  # an AFS token first: the keys may be on AFS
        _tokens()
    stored: Path | None = _key_of(principal)
    unreadable = False
    try:
        _key_of(principal).stat()
    except FileNotFoundError:
        stored = None
    except OSError as exc:  # on AFS without a token: its ticket expired, and with it the token
        stored, unreadable = None, True
        warn(
            f"{homed(str(keys()))}, where k4opt keeps what it needs for your Kerberos "
            f"ticket, cannot be read ({exc.strerror})"
            + (
                ": it is on AFS, which needs a valid Kerberos ticket. Run kinit once, then the "
                "same command again"
                if os.path.realpath(keys()).startswith("/afs/")
                else f": see that {homed(str(keys()))} is yours and readable by you"
            )
        )
    key, unsure = _safe(stored, warn)
    unreadable = unreadable or unsure
    why = _private(caches())
    if why is not None:
        warn(f"{why}: your Kerberos ticket is used as it is")
        return None
    _swept(caches())
    cache = caches() / f"krb5cc-{os.getpid()}-{secrets.token_hex(8)}"
    made, changed, fresh = False, False, True
    failing = False
    if key is not None:
        result = _from_key(key, principal, cache)
        made = result == "made"
        failing = result == "failed"
        if result == "refused":  # the password changed since
            with contextlib.suppress(OSError):
                key.unlink()
            key, changed = None, True
    terminal = stdin.isatty() and err.isatty()
    # a key Kerberos could not be reached with is kept, not asked for again
    wanted = (
        key is None
        and not unreadable  # kept already, where it cannot be read now: not asked for again
        and not _EXPOSED[0]  # one others could read was removed: the password may change
        and ask
        and terminal
        and (changed or not _declined().exists())
    )
    if not made and wanted:
        why = _private(keys())
        if why is None:
            key = asked_key(principal, err, changed=changed)
            made = key is not None and _from_key(key, principal, cache) == "made"
        else:  # no key can be kept privately: none asked for
            warn(f"{why}: k4opt cannot keep your Kerberos ticket valid beyond its renewals")
    if not made and source is not None and _valid(source):
        path = _file(source)
        # renewed at once, as it is copied: a ticket with less left than RENEW would expire
        # before its first renewal
        if path is not None:
            try:
                _copied(path, cache)
            except OSError as exc:  # gone, or /tmp full, since it was found
                warn(
                    f"your Kerberos ticket could not be copied ({exc.strerror}): it is used as "
                    "it is"
                )
                return None
            # the copy, not what was looked at before: a kinit may have replaced it meanwhile
            for attempt in range(ADOPT_ATTEMPTS):  # klist may fail for a moment
                copied = _held(f"FILE:{cache}")
                if copied is not None:
                    break
                if attempt + 1 < ADOPT_ATTEMPTS:
                    time.sleep(ADOPT_WAIT)
            if copied is None or copied.principal != principal or not copied.valid:
                with contextlib.suppress(OSError):
                    cache.unlink()
                warn(
                    "klist could not read the copy of your Kerberos ticket: it is used as it is"
                    if copied is None
                    else "your Kerberos ticket changed as k4opt copied it: it is used as it is"
                )
                return None
            made, fresh = True, _renewed(cache)
        else:  # in a keyring or a KCM: renewed where it is
            renewed = _renewed_own()
            if renewed:
                _tokens()  # with the time the ticket now has
            return StudyTicket(None, principal, None, source, warn, fresh=renewed).kept()
    if not made:
        return None
    os.environ["KRB5CCNAME"] = f"FILE:{cache}"
    if source is not None:
        os.environ[SOURCE] = source
    if key is not None:
        os.environ[KEY] = str(key)
    else:
        os.environ.pop(KEY, None)
    _tokens()
    return StudyTicket(
        cache, principal, key, source, warn, fresh=fresh, stamp=stamp, failing=failing
    ).kept()
