"""``k4opt auth``, with the system's programs played by scripts: a keytab is a text file that holds
its account and its password, and :data:`PASSWORD` is the one Kerberos accepts."""

from __future__ import annotations

import errno
import fcntl
import io
import os
import pty
import pwd
import re
import stat
import subprocess
import sys
import termios
from pathlib import Path
from typing import Any

import pytest

from k4opt.auth import AuthError, Key, saved
from k4opt.auth import key as keys
from k4opt.cli import main
from k4opt.credentials import kerberos_directory

ACCOUNT = "jdoe@CERN.CH"
PASSWORD = "correct horse"

K5START = """\
args = sys.argv[1:]
account, _, password = open(args[args.index("-f") + 1]).read().partition(":")
cache = args[args.index("-k") + 1].removeprefix("FILE:")
said = os.environ.get("FAKE_SAYS")
if said or password != os.environ["FAKE_PASSWORD"]:
    sys.exit(f"k5start: error getting credentials: {said or 'Preauthentication failed'}")
assert args[-1] == account
open(cache, "w").write("a ticket")
"""

KLIST = """\
accounts = open(sys.argv[-1]).read().partition(":")[0]
print(f"Keytab name: FILE:{sys.argv[-1]}\\nKVNO Principal\\n---- ---------")
for account in accounts.split("+"):
    print(f"   1 {account}\\n   1 {account}") if "@" in account else None
"""

# as CERN's does: it may fail after it made the key, and says nothing of a wrong password
MAKER = """\
args = sys.argv[1:]
typed = os.environ["FAKE_TYPED"]
if not typed:
    print("Error: A password needs to be entered :)")
    sys.exit(1)
if typed != "wrong":
    open(args[args.index("--keytab") + 1], "w").write(f"jdoe@CERN.CH:{typed}")
    print("Keytab file saved")
sys.exit(1)
"""


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture
def system(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The directory of the programs, with an account and a configuration directory of its own."""
    programs = tmp_path / "bin"
    programs.mkdir()
    for name, body in (("k5start", K5START), ("klist", KLIST), (keys.MAKER, MAKER)):
        program = programs / name
        program.write_text(f"#!{sys.executable}\nimport os, sys\n{body}")
        program.chmod(0o755)
    monkeypatch.setenv("PATH", str(programs))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("FAKE_PASSWORD", PASSWORD)
    monkeypatch.setenv("FAKE_TYPED", PASSWORD)
    monkeypatch.setattr(
        keys,
        "system_environment",
        lambda: {k: v for k, v in os.environ.items() if k == "PATH" or k.startswith("FAKE_")},
    )
    return programs


def _auth(*words: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), Terminal()
    code = main(["auth", *words], stdout=out, stderr=err)
    said = re.sub(r"\x1b\[[0-9;]*m", "", err.getvalue())
    return code, out.getvalue(), " ".join(said.split())  # as it is wrapped or not


def _keytab(tmp_path: Path, password: str = PASSWORD, account: str = ACCOUNT) -> Path:
    path = tmp_path / "mine.keytab"
    path.write_text(f"{account}:{password}")
    return path


def test_setup_keeps_a_key_that_the_user_alone_can_read(system: Path) -> None:
    assert saved() is None
    code, out, err = _auth("setup")
    assert code == 0 and f"Key set up for {ACCOUNT}" in out
    assert "your CERN password" in err and "Ctrl-C to cancel" in err
    key = saved()
    assert key == Key(ACCOUNT, kerberos_directory() / f"{ACCOUNT}.keytab")
    assert stat.S_IMODE(key.path.stat().st_mode) == 0o600
    assert stat.S_IMODE(kerberos_directory().stat().st_mode) == 0o700
    assert os.listdir(kerberos_directory()) == [key.path.name]  # nothing else is left of it
    code, out, _ = _auth("status")
    assert code == 0 and f"{ACCOUNT}: Kerberos accepts the key" in out


@pytest.mark.parametrize(
    ("typed", "said"),
    [
        ("wrong", "no key was made; the password was probably wrong"),
        ("", "no key was made: Error: A password needs to be entered"),
        ("outdated", "Kerberos makes no ticket with the new key"),
    ],
)
def test_a_setup_that_fails_says_why_and_leaves_the_key_there_was(
    system: Path, monkeypatch: pytest.MonkeyPatch, typed: str, said: str
) -> None:
    assert _auth("setup")[0] == 0
    key = saved()
    assert key is not None
    before = key.path.read_text()
    monkeypatch.setenv("FAKE_TYPED", typed)
    code, _, err = _auth("setup")
    assert code == 1 and said in err
    assert saved() == key and key.path.read_text() == before
    assert os.listdir(kerberos_directory()) == [key.path.name]


def test_a_setup_cancelled_at_the_prompt_changes_nothing(
    system: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def cancelled(new: Path) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(keys, "_asked", cancelled)
    code, _, err = _auth("setup")
    assert code == 1 and "cancelled" in err
    assert saved() is None and os.listdir(kerberos_directory()) == []


def test_ctrl_c_at_the_prompt_leaves_the_terminal_as_it_was(system: Path) -> None:
    """The program that asks turned its echo off, and is given the time to turn it on again: it
    was killed at once, and what the person typed from then on was not shown."""
    (system / keys.MAKER).write_text(
        f"#!{sys.executable}\n"
        "import sys, termios, time\n"
        "before = termios.tcgetattr(0)\n"
        "quiet = termios.tcgetattr(0)\n"
        "quiet[3] &= ~termios.ECHO\n"
        "termios.tcsetattr(0, termios.TCSANOW, quiet)\n"
        "try:\n"
        "    print('Password:', file=sys.stderr, flush=True)\n"
        "    time.sleep(30)\n"
        "except KeyboardInterrupt:\n"
        "    time.sleep(0.1)  # a busy machine\n"
        "    termios.tcsetattr(0, termios.TCSANOW, before)\n"
    )
    ours, theirs = pty.openpty()
    child = os.fork()
    if child == 0:  # pragma: no cover - another process
        os.setsid()
        fcntl.ioctl(theirs, termios.TIOCSCTTY, 0)
        for descriptor in (0, 1, 2):
            os.dup2(theirs, descriptor)
        status = 99
        try:
            status = main(["auth", "setup"], stdout=sys.__stdout__, stderr=os.fdopen(2, "w"))
        finally:
            os._exit(status)
    shown = b""
    while b"Password:" not in shown:
        shown += os.read(ours, 4096)
    assert not termios.tcgetattr(theirs)[3] & termios.ECHO
    os.write(ours, b"\x03")
    _, status = os.waitpid(child, 0)
    assert os.waitstatus_to_exitcode(status) == 1
    assert termios.tcgetattr(theirs)[3] & termios.ECHO
    os.close(ours)
    os.close(theirs)


def test_a_keytab_there_is_can_be_kept_instead(
    system: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (system / keys.MAKER).unlink()  # a site without CERN's program
    monkeypatch.setattr(keys, "maker", lambda: None)
    code, _, err = _auth("setup")
    assert code == 1 and "--keytab FILE" in err
    out, err_ = io.StringIO(), io.StringIO()  # nothing is asked: no terminal is needed
    given = _keytab(tmp_path)
    assert main(["auth", "setup", "--keytab", str(given)], stdout=out, stderr=err_) == 0
    key = saved()
    assert key is not None and key.principal == ACCOUNT and given.exists()
    # another account's takes its place
    _keytab(tmp_path, account="service@CERN.CH")
    assert main(["auth", "setup", "--keytab", str(given)], stdout=out, stderr=err_) == 0
    assert os.listdir(kerberos_directory()) == ["service@CERN.CH.keytab"]


@pytest.mark.parametrize(
    "content", ["", "host/a@CERN.CH:x", "-x@CERN.CH:x", "host/a@CERN.CH+host/b@ELSE.ORG:x"]
)
def test_a_file_that_is_no_person_s_keytab_is_refused(
    system: Path, tmp_path: Path, content: str
) -> None:
    path = tmp_path / "other"
    path.write_text(content)
    code, _, err = _auth("setup", "--keytab", str(path))
    assert code == 1 and "no keytab of a person's account" in err
    code, _, err = _auth("setup", "--keytab", str(tmp_path / "not-there"))
    assert code == 1 and "cannot be read" in err


def test_a_keytab_that_names_the_account_twice_is_the_login_s(
    system: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CERN's does: the login, and the long name. It was refused as one of several accounts."""
    monkeypatch.setattr(keys, "_user", lambda: "jdoe")
    maker = system / keys.MAKER
    maker.write_text(maker.read_text().replace("jdoe@CERN.CH:", "jane.doe@CERN.CH+jdoe@CERN.CH:"))
    k5start = system / "k5start"  # a key of both names makes a ticket for the one asked for
    k5start.write_text(k5start.read_text().replace("== account", "in account.split('+')"))
    code, out, _ = _auth("setup")
    assert code == 0 and f"Key set up for {ACCOUNT}" in out
    key = saved()
    assert key is not None and key.principal == ACCOUNT
    assert _auth("status")[0] == 0


def test_a_keytab_of_several_other_accounts_is_refused(
    system: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(keys, "_user", lambda: "jdoe")
    given = _keytab(tmp_path, account="a@CERN.CH+service@CERN.CH")
    code, _, err = _auth("setup", "--keytab", str(given))
    assert code == 1 and "several accounts, none of them yours (a@CERN.CH, service@CERN.CH)" in err
    assert saved() is None


@pytest.mark.parametrize("other", ["jdoe@ANOTHER.ORG", "else@ANOTHER.ORG", "host/a@ANOTHER.ORG"])
def test_a_keytab_of_several_sites_is_refused(
    system: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, other: str
) -> None:
    """All of it would be kept: what is of another site is no other name of the account."""
    monkeypatch.setattr(keys, "_user", lambda: "jdoe")
    given = _keytab(tmp_path, account=f"jdoe@CERN.CH+{other}")
    code, _, err = _auth("setup", "--keytab", str(given))
    assert code == 1 and "accounts of several sites" in err and other in err
    assert saved() is None


@pytest.mark.parametrize(
    ("number", "afs", "hint"),
    [(errno.EACCES, True, True), (errno.EDQUOT, True, False), (errno.EACCES, False, False)],
)
def test_a_new_login_is_advised_only_where_afs_denied_the_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, number: int, afs: bool, hint: bool
) -> None:
    def mkdir(*args: Any, **more: Any) -> None:
        raise OSError(number, os.strerror(number))

    monkeypatch.setattr(Path, "mkdir", mkdir)
    monkeypatch.setattr(keys, "_on_afs", lambda path: afs)
    with pytest.raises(AuthError, match="cannot be made") as raised:
        keys._private(tmp_path / "kerberos")
    assert os.strerror(number) in str(raised.value)
    assert ("log in again" in str(raised.value)) == hint


def test_a_keytab_of_a_service_too_is_refused(
    system: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(keys, "_user", lambda: "jdoe")
    given = _keytab(tmp_path, account="jdoe@CERN.CH+host/a.cern.ch@CERN.CH")
    code, _, err = _auth("setup", "--keytab", str(given))
    assert code == 1 and "more than a person's account (host/a.cern.ch@CERN.CH)" in err
    assert saved() is None


@pytest.mark.parametrize("errors", ["strict", "surrogateescape"])  # the latter: the C locale's
def test_what_was_done_is_said_where_the_output_takes_ascii_alone(
    system: Path, tmp_path: Path, errors: str
) -> None:
    """The key was removed, and the command then failed at the mark it says so with."""
    assert _auth("setup", "--keytab", str(_keytab(tmp_path)))[0] == 0
    out = io.TextIOWrapper(io.BytesIO(), encoding="ascii", errors=errors)
    assert main(["auth", "disable"], stdout=out, stderr=io.StringIO()) == 0
    out.seek(0)
    assert f"? Key of {ACCOUNT} removed" in out.read()
    assert saved() is None


def test_a_key_that_is_on_eos_since_is_not_used(
    system: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The home, or the configuration directory, moved there: its modes say nothing."""
    assert _auth("setup")[0] == 0
    key = saved()
    assert key is not None and key.exposed() is None
    monkeypatch.setattr(keys.os.path, "realpath", lambda path: f"/eos/user/j/jdoe{path}")
    assert "is on EOS" in (key.exposed() or "")


def test_setup_needs_a_terminal_and_k5start(
    system: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    err = io.StringIO()
    assert main(["auth", "setup"], stdout=io.StringIO(), stderr=err) == 1
    assert "run it in a terminal" in err.getvalue()
    monkeypatch.setattr(keys, "k5start", lambda: None)
    code, _, said = _auth("setup")
    assert code == 1 and "use lxplus" in said
    assert "password" not in said  # nothing is announced that will not be asked
    assert not kerberos_directory().exists()


def test_status_says_why_a_key_makes_no_ticket(
    system: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    code, out, _ = _auth("status")
    assert code == 0 and "No key is set up" in out
    assert _auth("setup")[0] == 0
    monkeypatch.setenv("FAKE_PASSWORD", "changed since")
    code, _, err = _auth("status")
    assert code == 1 and "Preauthentication failed" in err and "run: k4opt auth setup" in err


def test_a_key_that_cannot_be_looked_at_is_neither_none_nor_removed(
    system: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AFS without a token: 'no key is set up' was said, also by disable, with the key there."""
    assert _auth("setup")[0] == 0
    key = saved()
    assert key is not None

    def denied(path: Any) -> list[str]:
        raise PermissionError(13, "Permission denied")

    with monkeypatch.context() as patched:
        patched.setattr(keys.os, "listdir", denied)
        for command in ("status", "disable"):
            code, out, err = _auth(command)
            assert code == 1 and out == "" and "cannot be seen" in err and "aklog" in err
        assert not keys.offered()
    assert saved() == key


@pytest.mark.parametrize("which", ["key", "directory"])
def test_status_refuses_a_key_others_may_have_read_and_changes_nothing(
    system: Path, which: str
) -> None:
    assert _auth("setup")[0] == 0
    key = saved()
    assert key is not None and key.exposed() is None
    opened, mode = (key.path, 0o644) if which == "key" else (key.path.parent, 0o755)
    opened.chmod(mode)
    code, _, err = _auth("status")
    assert code == 1 and "others may read" in err and "change your password" in err
    assert stat.S_IMODE(opened.stat().st_mode) == mode and key.path.exists()


def test_a_link_in_place_of_a_key_is_not_used(system: Path, tmp_path: Path) -> None:
    assert _auth("setup")[0] == 0
    key = saved()
    assert key is not None
    key.path.rename(tmp_path / "elsewhere")
    key.path.symlink_to(tmp_path / "elsewhere")
    assert "is a link" in (key.exposed() or "")


def test_checking_a_key_leaves_the_user_s_ticket_alone(
    system: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ticket = tmp_path / "krb5cc"
    ticket.write_text("the user's")
    monkeypatch.setenv("KRB5CCNAME", f"FILE:{ticket}")
    assert _auth("setup")[0] == 0 and _auth("status")[0] == 0
    monkeypatch.setenv("FAKE_TYPED", "outdated")
    assert _auth("setup")[0] == 1
    assert ticket.read_text() == "the user's"


def test_disable_removes_the_key_and_what_a_killed_setup_left(system: Path) -> None:
    assert _auth("setup")[0] == 0
    left = kerberos_directory() / "new-abc"
    left.mkdir()
    (left / "key").write_text("half made")
    code, out, _ = _auth("disable")
    assert code == 0 and ACCOUNT in out
    assert saved() is None and os.listdir(kerberos_directory()) == []
    assert "No key is set up" in _auth("disable")[1]


def test_a_kerberos_that_does_not_answer_is_said(
    system: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def slow(*args: Any, **kwargs: Any) -> Any:
        raise subprocess.TimeoutExpired("k5start", 60)

    monkeypatch.setattr(keys.subprocess, "run", slow)
    assert Key(ACCOUNT, Path("key")).refused() == "Kerberos did not answer within 60 s"


# --- where it is kept


def test_a_directory_others_can_read_is_closed(system: Path) -> None:
    kerberos_directory().mkdir(parents=True)
    kerberos_directory().chmod(0o755)
    assert _auth("setup")[0] == 0
    assert stat.S_IMODE(kerberos_directory().stat().st_mode) == 0o700


def test_a_place_that_is_not_the_user_s_alone_is_refused_before_the_password(
    system: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(keys, "_asked", lambda new: pytest.fail("the password was asked for"))
    kerberos_directory().parent.mkdir(parents=True)
    kerberos_directory().symlink_to(tmp_path)  # a link: what it leads to may be anyone's
    with pytest.raises(AuthError, match="is a link"):
        keys.made()
    kerberos_directory().unlink()
    real = os.path.realpath
    monkeypatch.setattr(keys.os.path, "realpath", lambda path: f"/eos/user/j/jdoe{path}")
    with pytest.raises(AuthError, match="is on EOS"):
        keys.made()
    monkeypatch.setattr(keys.os.path, "realpath", real)


@pytest.mark.parametrize("wrong", ["link", "another's"])
@pytest.mark.parametrize("afs", [False, True], ids=["local", "afs"])
def test_nothing_is_changed_or_removed_in_a_directory_that_is_not_the_user_s_own(
    system: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wrong: str, afs: bool
) -> None:
    """What a link led to had its access list on AFS cleared by setup, and its keys removed by
    disable, before it was looked at."""
    there = tmp_path / "shared"
    (there / "new-abc").mkdir(parents=True)
    (there / f"{ACCOUNT}.keytab").write_text("another user's")
    there.chmod(0o755)
    place = kerberos_directory()
    place.parent.mkdir(parents=True)
    if wrong == "link":
        place.symlink_to(there)
    else:
        there.rename(place)
        there = place
        monkeypatch.setattr(keys.os, "getuid", lambda: there.stat().st_uid + 1)
    monkeypatch.setattr(keys, "_asked", lambda new: pytest.fail("the password was asked for"))
    monkeypatch.setattr(keys, "_fs", lambda *words: pytest.fail(f"fs was run: {words}"))
    monkeypatch.setattr(keys, "_on_afs", lambda path: afs)
    for command in ("setup", "disable"):
        code, out, err = _auth(command)
        assert code == 1 and out == "" and "is a link, or not a directory of yours" in err
    assert sorted(os.listdir(there)) == [f"{ACCOUNT}.keytab", "new-abc"]
    assert stat.S_IMODE(there.stat().st_mode) == 0o755


def test_on_afs_the_access_list_says_who_reads_the_key(
    system: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = pwd.getpwuid(os.getuid()).pw_name
    listed = [f"Access list for X is\nNormal rights:\n  {user} rlidwka\n"]
    ran: list[tuple[str, ...]] = []

    def fs(*words: str) -> str:
        ran.append(words)
        return listed[0] if words[0] == "listacl" else ""

    monkeypatch.setattr(keys, "_fs", fs)
    monkeypatch.setattr(keys.os.path, "realpath", lambda path: f"/afs/cern.ch/user/j/jdoe{path}")
    assert keys.made().principal == ACCOUNT
    assert ran[0][0] == "setacl" and ran[0][-2:] == (user, "all") and "-clear" in ran[0]
    listed[0] += "  system:administrators rlidwka\nNegative rights:\n  someone rl\n"
    key = saved()
    assert key is not None
    # opened since: not used, and left as it is
    ran.clear()
    assert "system:administrators" in (key.exposed() or "") and "password" in (key.exposed() or "")
    assert {words[0] for words in ran} == {"listacl"}
    with pytest.raises(AuthError, match=r"others may read .*: system:administrators"):
        keys.made()
    listed[0] = ""  # not read: not known to be the user's alone, nor to have been read
    with pytest.raises(AuthError, match="is not known"):
        keys.made()
    assert "aklog" in (key.exposed() or "") and "password" not in (key.exposed() or "")


def test_the_system_s_programs_see_nothing_of_a_software_stack(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # the stack's PYTHONHOME makes cern-get-keytab, a script of the system's Python, crash
    for name in ("PYTHONHOME", "PYTHONPATH", "LD_LIBRARY_PATH"):
        monkeypatch.setenv(name, "/cvmfs/stack")
    given = keys.system_environment()
    assert not any("/cvmfs" in value for value in given.values())
    assert given["PATH"].startswith("/usr/sbin:")
