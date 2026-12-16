"""The study's Kerberos ticket (:mod:`k4opt.execution._kerberos`), with Kerberos played by
programs on ``PATH`` that keep a ticket as JSON: who it is of, until when it is valid and until
when it may be renewed. The password they accept is :data:`PASSWORD`."""

from __future__ import annotations

import errno
import io
import json
import os
import stat
import sys
import textwrap
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from k4opt.execution import _kerberos

KEEP = _kerberos.keep  # the tests of other modules run without it (tests/conftest.py)
PASSWORD = "correct horse"
PRINCIPAL = "jdoe@CERN.CH"

_COMMON = """\
import json, os, sys, time
log = os.environ["FAKE_KRB_LOG"]
with open(log, "a") as out:
    out.write(json.dumps([os.path.basename(sys.argv[0]), *sys.argv[1:]]) + "\\n")
def path_of(name):
    return name.split(":", 1)[1] if name.startswith("FILE:") else name
def default():
    return os.environ.get("KRB5CCNAME", "FILE:/nonexistent")
def ticket(principal, renewable=True):
    now = time.time()
    return {"principal": principal, "expires": now + 25 * 3600,
            "renew": now + (5 * 86400 if renewable else 0)}
"""

_KLIST = """\
args = [a for a in sys.argv[1:] if not a.startswith("-")]
name = args[0] if args else default()
if name.startswith("KEYRING:"):
    held = json.load(open(os.environ["FAKE_KRB_KEYRING"]))
else:
    try:
        held = json.load(open(path_of(name)))
    except OSError:
        sys.exit(1)
if "-s" in sys.argv:
    sys.exit(0 if held["expires"] > time.time() else 1)
print(f"Ticket cache: {name}")
print(f"Default principal: {held['principal']}")
print()
start = time.strftime("%m/%d/%Y %H:%M:%S")
end = time.strftime("%m/%d/%Y %H:%M:%S", time.localtime(held["expires"]))
print(f"{start}  {end}  krbtgt/CERN.CH@CERN.CH")
if held["renew"] > time.time():
    print("\\trenew until " + time.strftime("%m/%d/%Y %H:%M:%S", time.localtime(held["renew"])))
"""

_KINIT = """\
argv = sys.argv[1:]
cache = path_of(argv[argv.index("-c") + 1]) if "-c" in argv else None
if "-k" in argv:
    keytab = argv[argv.index("-t") + 1]
    if os.environ.get("FAKE_KRB_DOWN"):
        print("kinit: Cannot contact any KDC for realm 'CERN.CH'", file=sys.stderr)
        sys.exit(1)
    if open(keytab).read() != os.environ["FAKE_KRB_PASSWORD"]:
        print("kinit: Preauthentication failed while getting initial credentials",
              file=sys.stderr)
        sys.exit(1)
    json.dump(ticket(argv[-1]), open(cache, "w"))
    sys.exit(0)
if "-R" in argv:
    name = cache or default()
    where = os.environ["FAKE_KRB_KEYRING"] if name.startswith("KEYRING:") else path_of(name)
    held = json.load(open(where))
    if held["renew"] <= time.time():
        sys.exit(1)
    held["expires"] = time.time() + 25 * 3600
    json.dump(held, open(where, "w"))
    sys.exit(0)
sys.exit(2)
"""

_KTUTIL = """\
lines = sys.stdin.read().splitlines()
for index, line in enumerate(lines):
    if line.startswith("wkt "):
        if os.environ.get("FAKE_KRB_DOWN"):
            sys.exit(0)
        with open(line[4:], "w") as out:
            out.write(lines[index - 1])
"""


@pytest.fixture
def krb(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    """Kerberos as fake programs, the user's ticket at ``user``, and the directories of k4opt in
    ``tmp_path``."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for name, body in (("klist", _KLIST), ("kinit", _KINIT), ("ktutil", _KTUTIL)):
        program = bin_ / name
        program.write_text(f"#!{sys.executable}\n{_COMMON}{body}")
        program.chmod(0o755)
    aklog = bin_ / "aklog"
    aklog.write_text(f"#!{sys.executable}\n{_COMMON}")
    aklog.chmod(0o755)
    log = tmp_path / "calls.jsonl"
    user = tmp_path / "run" / "krb5cc"
    user.parent.mkdir()
    user.write_text(json.dumps(_ticket()))
    monkeypatch.setenv("PATH", f"{bin_}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_KRB_LOG", str(log))
    monkeypatch.setenv("FAKE_KRB_PASSWORD", PASSWORD)
    monkeypatch.setenv("FAKE_KRB_KEYRING", str(tmp_path / "keyring.json"))
    monkeypatch.delenv("FAKE_KRB_DOWN", raising=False)
    monkeypatch.setenv("KRB5CCNAME", f"FILE:{user}")
    monkeypatch.delenv(_kerberos.SOURCE, raising=False)
    monkeypatch.delenv(_kerberos.KEY, raising=False)
    monkeypatch.setattr(_kerberos, "_EXPOSED", [False])
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    caches = tmp_path / "tmp" / "k4opt-credentials"
    caches.parent.mkdir()
    monkeypatch.setattr(_kerberos, "caches", lambda: caches)
    tickets: list[_kerberos.StudyTicket] = []
    shell = os.environ["KRB5CCNAME"]
    yield {"user": user, "log": log, "caches": caches, "tickets": tickets, "shell": shell}
    for each in tickets:
        each.removed()


def _ticket(renewable: bool = True, principal: str = PRINCIPAL) -> dict[str, Any]:
    now = time.time()
    return {
        "principal": principal,
        "expires": now + 25 * 3600,
        "renew": now + (5 * 86400 if renewable else 0),
    }


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def _calls(krb: dict[str, Any]) -> list[list[str]]:
    if not krb["log"].exists():
        return []
    return [json.loads(line) for line in krb["log"].read_text().splitlines()]


def _kept(
    krb: dict[str, Any], *, terminal: bool = True, ask: bool = True, again: bool = False
) -> Any:
    """A study started at a terminal (``terminal``), from the user's shell; ``again``: the k4opt
    a study's k4opt becomes, which has its ticket."""
    if not again:
        os.environ["KRB5CCNAME"] = krb["shell"]
        os.environ.pop(_kerberos.SOURCE, None)
        os.environ.pop(_kerberos.KEY, None)
    stream = _Terminal() if terminal else io.StringIO()
    ticket = KEEP(stream, stream, ask=ask)
    if ticket is not None:
        krb["tickets"].append(ticket)
    krb["said"] = stream.getvalue()
    return ticket


def _typed(monkeypatch: pytest.MonkeyPatch, *answers: str) -> list[str]:
    asked: list[str] = []
    given = iter(answers)

    def read(prompt: str, stream: Any) -> str:
        asked.append(prompt)
        return next(given)

    monkeypatch.setattr(_kerberos, "_password", read)
    return asked


def _key(principal: str = PRINCIPAL) -> Path:
    return _kerberos.keys() / f"{principal}.keytab"


def test_no_kerberos_here_nothing_is_done(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "nowhere"))  # no klist
    before = os.environ["KRB5CCNAME"]
    assert _kept(krb) is None
    assert os.environ["KRB5CCNAME"] == before
    assert not krb["caches"].exists()


def test_asked_once_then_tickets_come_from_the_key(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = _typed(monkeypatch, "wrong", PASSWORD)
    ticket = _kept(krb)
    assert ticket is not None and ticket.key == _key()
    assert len(asked) == 2 and PRINCIPAL in asked[0]
    assert "Kerberos did not accept that password" in krb["said"]
    assert "kept" in krb["said"]
    # the key and its directory: the user's alone
    assert stat.S_IMODE(_key().stat().st_mode) == 0o600
    assert stat.S_IMODE(_kerberos.keys().stat().st_mode) == 0o700
    assert not list(_kerberos.keys().glob(".*"))  # no trial left behind
    # the study's ticket, made from the key, is what this process and all it starts use
    cache = Path(os.environ["KRB5CCNAME"].removeprefix("FILE:"))
    assert cache.parent == krb["caches"] and cache == ticket.cache
    assert json.loads(cache.read_text())["principal"] == PRINCIPAL
    assert stat.S_IMODE(cache.stat().st_mode) == 0o600
    assert stat.S_IMODE(krb["caches"].stat().st_mode) == 0o700
    assert os.environ[_kerberos.SOURCE] == f"FILE:{krb['user']}"
    assert ["aklog"] in _calls(krb)
    # the next study asks nothing
    asked.clear()
    assert _kept(krb).key == _key()
    assert asked == [] and krb["said"] == ""


def test_the_key_makes_tickets_for_as_long_as_the_study_runs(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _typed(monkeypatch, PASSWORD)
    ticket = _kept(krb)
    krb["user"].write_text(json.dumps(_ticket(renewable=False)))  # the user's may end: not used
    cache = ticket.cache
    for _day in range(8):  # a week and more
        cache.write_text(json.dumps({**_ticket(renewable=False), "expires": 0}))
        assert ticket.refreshed(now=ticket._made + _kerberos.RENEW)
        assert json.loads(cache.read_text())["expires"] > time.time()
    # made beside the study's ticket and put in its place: nothing else left there
    assert [path.name for path in krb["caches"].iterdir()] == [cache.name]
    assert not ticket.refreshed(now=ticket._made + 60)  # not due


def test_skipped_is_remembered_and_the_users_ticket_is_copied(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = _typed(monkeypatch, "")
    ticket = _kept(krb)
    assert ticket is not None and ticket.key is None
    assert "skipped" in krb["said"] and not _key().exists()
    copied, users = json.loads(ticket.cache.read_text()), json.loads(krb["user"].read_text())
    assert copied["principal"] == users["principal"] and copied["renew"] == users["renew"]
    asked.clear()
    assert _kept(krb) is not None
    assert asked == []  # not asked again


def test_no_terminal_no_question(krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _typed(monkeypatch)
    ticket = _kept(krb, terminal=False)
    assert ticket is not None and ticket.key is None and asked == []
    assert not _kerberos.keys().exists() or not any(_kerberos.keys().iterdir())


def test_a_changed_password_is_asked_for_again(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _typed(monkeypatch, PASSWORD)
    _kept(krb)
    _kerberos._declined().touch()  # said no on another machine since: a change is asked for
    monkeypatch.setenv("FAKE_KRB_PASSWORD", "new password")  # the key is the old password's
    asked = _typed(monkeypatch, "new password")
    ticket = _kept(krb)
    assert len(asked) == 1 and "Your password changed" in krb["said"]
    assert ticket.key == _key() and _key().read_text() == "new password"
    assert not _kerberos._declined().exists()


def test_kerberos_out_of_reach_keeps_the_key(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _typed(monkeypatch, PASSWORD)
    _kept(krb)
    monkeypatch.setenv("FAKE_KRB_DOWN", "1")
    asked = _typed(monkeypatch)
    ticket = _kept(krb)
    assert asked == [] and _key().exists()  # no password change: nothing asked, nothing lost
    assert ticket is not None and ticket.key == _key()  # its ticket copied, the key used later


def test_the_users_new_ticket_is_taken_and_the_end_is_said(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _typed(monkeypatch, "")
    ticket = _kept(krb)
    warned: list[str] = []
    ticket._warn = warned.append
    assert not ticket.refreshed(now=ticket._made + 60)
    # the user runs kinit: a new ticket, taken at once
    fresh = {**_ticket(), "expires": time.time() + 99_999}
    krb["user"].write_text(json.dumps(fresh))
    assert ticket.refreshed(now=ticket._made + 60)
    assert json.loads(ticket.cache.read_text()) == fresh
    # another principal's ticket is not taken
    krb["user"].write_text(json.dumps(_ticket(principal="other@CERN.CH")))
    assert not ticket.refreshed(now=ticket._made + 60)
    # due: renewed; a day before it can be renewed no more, said once
    held = json.loads(ticket.cache.read_text())
    ticket.cache.write_text(json.dumps({**held, "renew": time.time() + 3600}))
    assert ticket.refreshed(now=ticket._made + _kerberos.RENEW)
    ticket.refreshed(now=ticket._made + _kerberos.RENEW)
    assert len(warned) == 1 and "run kinit before then" in warned[0]
    # the user runs kinit again, but that ticket too ends within a day: said again
    later = {**_ticket(), "expires": time.time() + 200_000, "renew": time.time() + 7200}
    krb["user"].write_text(json.dumps(later))
    assert ticket.refreshed(now=ticket._made + 60)
    assert len(warned) == 2
    # said: the minutes that follow, with nothing made new, ask klist nothing more
    before = [call for call in _calls(krb) if call[0] == "klist"]
    assert not ticket.refreshed(now=ticket._made + 60)
    after = [call for call in _calls(krb) if call[0] == "klist"]
    assert len(after) == len(before)


def test_a_key_refused_while_the_study_runs_is_said_and_renewal_goes_on(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _typed(monkeypatch, PASSWORD)
    ticket = _kept(krb)
    warned: list[str] = []
    ticket._warn = warned.append
    monkeypatch.setenv("FAKE_KRB_PASSWORD", "changed")
    assert ticket.refreshed(now=ticket._made + _kerberos.RENEW)  # renewed instead
    assert ticket.key is None and "your password changed" in warned[0]


def test_the_k4opt_it_becomes_keeps_the_same_ticket(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _typed(monkeypatch, PASSWORD)
    first = _kept(krb)
    asked = _typed(monkeypatch)
    again = _kept(
        krb, ask=False, again=True
    )  # started again (exec): KRB5CCNAME names the study's ticket
    assert asked == [] and again.cache == first.cache and again.key == _key()
    assert again.source == f"FILE:{krb['user']}"
    assert _kerberos.current() == first.cache
    # started under a recipe: no XDG_CONFIG_HOME, and another HOME; the key is still used
    key = _key()
    monkeypatch.delenv("XDG_CONFIG_HOME")
    monkeypatch.setenv("HOME", str(tmp_path / "other-home"))
    assert _kerberos.keys() != key.parent  # not where it was made
    again = _kept(krb, ask=False, again=True)
    assert again.key == key


def test_a_ticket_in_a_keyring_is_renewed_where_it_is(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "keyring.json").write_text(json.dumps(_ticket()))
    krb["shell"] = "KEYRING:persistent:1000"
    ticket = _kept(krb, terminal=False)
    assert ticket is not None and ticket.cache is None
    assert os.environ["KRB5CCNAME"] == "KEYRING:persistent:1000"
    assert _calls(krb).count(["kinit", "-R"]) == 1  # renewed at once, as it is taken
    assert ["aklog"] in _calls(krb)  # and its AFS token made with the time it now has
    assert ticket.refreshed(now=ticket._made + _kerberos.RENEW)
    assert _calls(krb).count(["kinit", "-R"]) == 2


def test_no_valid_ticket_and_no_key_gives_none(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    krb["user"].write_text(json.dumps({**_ticket(), "expires": 0}))
    assert _kept(krb, terminal=False) is None
    assert os.environ["KRB5CCNAME"] == f"FILE:{krb['user']}"


def test_an_expired_ticket_is_made_anew_from_the_key(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _typed(monkeypatch, PASSWORD)
    _kept(krb)
    krb["user"].write_text(json.dumps({**_ticket(), "expires": 0}))  # a week later
    ticket = _kept(krb, terminal=False)
    assert ticket is not None and json.loads(ticket.cache.read_text())["expires"] > time.time()


def test_tickets_of_studies_that_ended_unseen_are_swept(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    krb["caches"].mkdir(mode=0o700)
    old, recent = krb["caches"] / "krb5cc-old", krb["caches"] / "krb5cc-recent"
    for path in (old, recent):
        path.write_text("{}")
    os.utime(old, (time.time() - 3 * 86400,) * 2)
    _kept(krb, terminal=False)
    assert not old.exists() and recent.exists()


def test_removed_at_the_end(krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    ticket = _kept(krb, terminal=False)
    ticket.removed()
    assert not ticket.cache.exists()


def test_a_directory_others_can_read_is_not_used(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    other = tmp_path / "elsewhere"
    other.mkdir()
    krb["caches"].symlink_to(other)  # not a directory of the user's alone
    assert _kept(krb, terminal=False) is None
    assert "your Kerberos ticket is used as it is" in krb["said"]


def test_a_ticket_near_its_end_is_renewed_as_it_is_copied(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    # kinit a day ago: two hours left, less than the time to the first renewal
    krb["user"].write_text(json.dumps({**_ticket(), "expires": time.time() + 7200}))
    ticket = _kept(krb, terminal=False)
    assert ticket is not None and ticket.key is None
    assert json.loads(ticket.cache.read_text())["expires"] > time.time() + 20 * 3600


def test_a_ticket_that_cannot_be_renewed_says_its_end(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    # a forwarded ticket (ssh) that cannot be renewed: no "renew until", it ends as it expires
    ends = time.time() + 20 * 3600
    krb["user"].write_text(json.dumps({**_ticket(renewable=False), "expires": ends}))
    ticket = _kept(krb, terminal=False)
    warned: list[str] = []
    ticket._warn = warned.append
    left = _kerberos.seconds_left(f"FILE:{ticket.cache}")
    assert left is not None and abs(left - (ends - time.time())) < 5
    # renewed in vain as it was taken: tried again a while later, not at every look
    start = ticket._tried
    tries = lambda: sum(call[0] == "kinit" and "-R" in call for call in _calls(krb))  # noqa: E731
    before = tries()
    assert not ticket.refreshed(now=start + 60)
    assert len(warned) == 1 and "run kinit before then" in warned[0]
    assert tries() == before
    assert not ticket.refreshed(now=start + _kerberos.RETRY)
    assert tries() == before + 1
    assert not ticket.refreshed(now=start + _kerberos.RETRY + 60)
    assert tries() == before + 1
    assert not ticket.refreshed(now=start + 2 * _kerberos.RETRY)
    assert tries() == before + 2


def test_a_principal_with_an_instance_has_its_key_in_the_directory(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    principal = "jdoe/cron@CERN.CH"
    krb["user"].write_text(json.dumps(_ticket(principal=principal)))
    _typed(monkeypatch, PASSWORD)
    ticket = _kept(krb)
    assert ticket is not None and ticket.key is not None
    assert ticket.key.parent == _kerberos.keys() and ticket.key.is_file()
    assert _kerberos._key_of("../x@CERN.CH").parent == _kerberos.keys()


def test_a_key_is_made_in_a_home_whose_path_has_spaces(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "my config"))
    _typed(monkeypatch, PASSWORD)
    ticket = _kept(krb)
    assert ticket is not None and ticket.key == _key() and _key().is_file()


def test_end_of_input_at_the_question_skips(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    def ended(prompt: str, stream: Any) -> str:
        raise EOFError

    monkeypatch.setattr(_kerberos.getpass, "getpass", ended)
    ticket = _kept(krb)  # Ctrl-D: as Enter
    assert ticket is not None and ticket.key is None and "skipped" in krb["said"]


def test_a_home_where_no_key_can_be_made_is_said(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config = tmp_path / "config"
    config.mkdir(mode=0o500)  # cannot be written in
    try:
        asked = _typed(monkeypatch)
        ticket = _kept(krb)
        assert asked == [] and ticket is not None and ticket.key is None
        assert "cannot be made (Permission denied)" in krb["said"]
    finally:
        config.chmod(0o700)


@pytest.mark.parametrize(
    ("acl", "why"),
    [
        ("  {user} rlidwka\n", None),
        ("  {user} rlidwka\n  system:anyuser rl\n", "others than"),
        ("", "cannot be read"),  # nothing read of it: no sign that others may read it
    ],
)
def test_on_afs_the_access_list_says_who_reads_the_keys(
    krb: dict[str, Any], tmp_path: Path, acl: str, why: str | None
) -> None:
    import pwd

    user = pwd.getpwuid(os.getuid()).pw_name
    fs = tmp_path / "bin" / "fs"
    listed = f"Access list for x is\nNormal rights:\n{acl.format(user=user)}"
    fs.write_text(
        f"#!{sys.executable}\n{_COMMON}if sys.argv[1] == 'listacl':\n    print({listed!r})\n"
    )
    fs.chmod(0o755)
    said = _kerberos._afs_private(tmp_path)
    assert (said is None) if why is None else (said is not None and why in said)
    assert isinstance(said, _kerberos._Unsure) == (why == "cannot be read")
    assert ["fs", "setacl", "-dir", str(tmp_path), "-clear", "-acl", user, "all"] in _calls(krb)


def test_the_end_of_a_study_does_not_wait_on_a_slow_kerberos(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    ticket = _kept(krb, terminal=False)
    monkeypatch.setattr(_kerberos, "CLOSE_WAIT", 0.1)
    making, done = threading.Event(), threading.Event()

    def make() -> None:  # as the thread holds the lock while kinit runs
        with ticket._lock:
            making.set()
            done.wait(10)

    maker = threading.Thread(target=make, daemon=True)
    maker.start()
    assert making.wait(5)
    started = time.monotonic()
    try:
        ticket.removed()
        assert time.monotonic() - started < 5
        assert not ticket.cache.exists()
    finally:
        done.set()
        maker.join(5)


def test_a_study_started_by_another_s_command_uses_that_ticket_and_never_removes_it(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    krb["caches"].mkdir(mode=0o700)
    theirs = krb["caches"] / f"krb5cc-{os.getpid() + 1}-0123456789abcdef"  # another process's
    theirs.write_text(json.dumps(_ticket()))
    os.environ["KRB5CCNAME"] = f"FILE:{theirs}"
    assert _kept(krb, again=True) is None
    assert theirs.exists() and os.environ["KRB5CCNAME"] == f"FILE:{theirs}"


def test_where_the_ticket_is_made_from_goes_to_the_k4opt_it_becomes_alone(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.execution import _restart
    from k4opt.software.identity import IGNORED, is_credential

    _typed(monkeypatch, PASSWORD)
    _kept(krb)
    kept = _restart.kept()
    assert f"{_kerberos.SOURCE}=FILE:{krb['user']}" in kept
    assert any(word.startswith(f"{_kerberos.KEY}=") for word in kept)
    # never a job's (a recipe gives jobs credentials alone), and never compared
    for name in (_kerberos.SOURCE, _kerberos.KEY):
        assert not is_credential(name) and name in IGNORED


def test_when_renewal_ends_is_read_from_the_ticket_that_grants_the_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A service ticket listed after it, with or without a / in its name, says nothing of it."""
    said = textwrap.dedent(
        """\
        Ticket cache: FILE:/tmp/krb5cc
        Default principal: jdoe@CERN.CH

        Valid starting       Expires              Service principal
        12/16/2026 08:00:00  12/17/2026 09:00:00  krbtgt/CERN.CH@CERN.CH
        12/16/2026 08:01:00  12/17/2026 09:00:00  afs@CERN.CH
        \trenew until 12/21/2026 08:00:00
        """
    )
    monkeypatch.setattr(_kerberos, "_ran", lambda command, **_: (0, said))
    monkeypatch.setattr(_kerberos, "_seconds_to", lambda text: text)
    assert _kerberos.seconds_left() == "12/17/2026 09:00:00"  # its expiry: it is not renewable


def test_a_cache_written_to_without_a_longer_ticket_does_not_replace_the_study_s(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A service's ticket added to the user's cache changes it: the study's, renewed, stays."""
    ticket = _kept(krb, terminal=False)
    held = json.loads(ticket.cache.read_text())
    krb["user"].write_text(json.dumps({**_ticket(), "expires": time.time() + 3600}))
    assert not ticket.refreshed(now=ticket._made + 60)
    assert json.loads(ticket.cache.read_text()) == held


def test_a_first_renewal_that_failed_is_tried_again_soon(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    krb["user"].write_text(json.dumps(_ticket(renewable=False)))  # it cannot be renewed now
    ticket = _kept(krb, terminal=False)
    tries = lambda: sum(call[0] == "kinit" and "-R" in call for call in _calls(krb))  # noqa: E731
    assert tries() == 1  # at once, as it was taken, and in vain
    assert not ticket.refreshed(now=ticket._tried + 60)
    assert tries() == 1
    ticket.refreshed(now=ticket._tried + _kerberos.RETRY)  # not four hours later
    assert tries() == 2


def test_a_key_that_makes_no_ticket_for_a_while_leaves_the_users_new_one_taken(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _typed(monkeypatch, PASSWORD)
    ticket = _kept(krb)
    monkeypatch.setenv("FAKE_KRB_DOWN", "1")  # the key makes none: Kerberos out of reach
    fresh = {**_ticket(), "expires": time.time() + 99_999}
    krb["user"].write_text(json.dumps(fresh))  # the user ran kinit
    assert ticket.refreshed(now=ticket._made + _kerberos.RENEW)
    assert json.loads(ticket.cache.read_text()) == fresh
    assert ticket.key == _key()  # kept, tried again later


def test_the_k4opt_a_study_becomes_takes_the_users_ticket_made_meanwhile(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """kinit run while the software was set up: taken at once, not missed for good."""
    first = _kept(krb, terminal=False)
    fresh = {**_ticket(), "expires": time.time() + 200_000}
    krb["user"].write_text(json.dumps(fresh))
    again = _kept(krb, ask=False, again=True)
    assert again.cache == first.cache
    assert json.loads(again.cache.read_text()) == fresh


def test_while_the_key_makes_none_the_users_new_ticket_is_taken_at_the_next_look(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _typed(monkeypatch, PASSWORD)
    ticket = _kept(krb)
    monkeypatch.setenv("FAKE_KRB_DOWN", "1")
    start = ticket._made + _kerberos.RENEW
    ticket.refreshed(now=start)  # the key made none: Kerberos out of reach
    fresh = {**_ticket(), "expires": time.time() + 200_000}
    krb["user"].write_text(json.dumps(fresh))
    assert ticket.refreshed(now=start + 60)  # a minute later, not at the key's next try
    assert json.loads(ticket.cache.read_text()) == fresh


def test_a_ticket_near_its_end_is_tried_for_at_every_look(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    krb["user"].write_text(
        json.dumps({**_ticket(renewable=False), "expires": time.time() + 1200})  # 20 min left
    )
    ticket = _kept(krb, terminal=False)
    tries = lambda: sum(call[0] == "kinit" and "-R" in call for call in _calls(krb))  # noqa: E731
    before = tries()
    ticket.refreshed(now=ticket._tried + 60)
    ticket.refreshed(now=ticket._tried + 120)
    assert tries() == before + 2  # not fifteen minutes apart


def test_a_key_others_may_read_is_not_used(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _typed(monkeypatch, PASSWORD)
    _kept(krb)
    _key().chmod(0o644)
    ticket = _kept(krb, terminal=False)
    assert ticket is not None and ticket.key is None
    assert "others may read" in krb["said"] and "Change your password" in krb["said"]
    assert not _key().exists()


def test_a_kinit_that_renews_for_longer_is_taken_though_it_expires_as_late(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The study's ticket, just renewed, at the end of its renewals: the user's kinit expires as
    late, and renews for days more."""
    ticket = _kept(krb, terminal=False)
    held = json.loads(ticket.cache.read_text())
    ticket.cache.write_text(json.dumps({**held, "renew": time.time() + 3600}))
    fresh = {**held, "renew": time.time() + 5 * 86400}
    krb["user"].write_text(json.dumps(fresh))
    assert ticket.refreshed(now=ticket._made + 60)
    assert json.loads(ticket.cache.read_text()) == fresh


def test_a_key_that_made_none_as_the_study_started_leaves_the_users_new_ticket_taken(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _typed(monkeypatch, PASSWORD)
    _kept(krb)
    monkeypatch.setenv("FAKE_KRB_DOWN", "1")  # Kerberos out of reach as the next study starts
    ticket = _kept(krb, terminal=False)
    assert ticket.key == _key()  # kept, tried again later
    fresh = {**_ticket(), "expires": time.time() + 200_000}
    krb["user"].write_text(json.dumps(fresh))
    assert ticket.refreshed(now=ticket._made + 60)
    assert json.loads(ticket.cache.read_text()) == fresh


def test_a_key_given_to_the_k4opt_a_study_becomes_is_checked_where_it_is(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Its HOME may be another: the key's own directory is checked, not the one found there."""
    _typed(monkeypatch, PASSWORD)
    _kept(krb)
    real = tmp_path / "elsewhere"
    real.mkdir(mode=0o700)
    (tmp_path / "linked").symlink_to(real)  # a directory that is a link: not one of the user's
    moved = tmp_path / "linked" / _key().name
    moved.write_bytes(_key().read_bytes())
    moved.chmod(0o600)
    os.environ[_kerberos.KEY] = str(moved)
    _key().unlink()  # only the one it was given is there
    ticket = _kept(krb, ask=False, again=True)
    assert ticket.key is None
    assert "k4opt removed the key of your password kept there" in krb["said"]
    assert not moved.exists()  # never trusted again


def test_a_new_ticket_klist_could_not_read_at_once_is_looked_at_again(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    ticket = _kept(krb, terminal=False)
    fresh = {**_ticket(), "expires": time.time() + 200_000}
    krb["user"].write_text(json.dumps(fresh))
    real = _kerberos._ran
    monkeypatch.setattr(_kerberos, "_ran", lambda command, **kw: (None, ""))  # klist did not run
    assert not ticket.refreshed(now=ticket._made + 60)
    monkeypatch.setattr(_kerberos, "_ran", real)
    assert ticket.refreshed(now=ticket._made + 120)  # the next look takes it
    assert json.loads(ticket.cache.read_text()) == fresh


def test_the_k4opt_a_study_becomes_says_no_end_before_its_key_was_tried(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A site whose tickets last less than a day and are not renewed: a key that works makes new
    ones, which the k4opt started again does not know before it tried it."""
    _typed(monkeypatch, PASSWORD)
    first = _kept(krb)
    first.cache.write_text(json.dumps({**_ticket(renewable=False), "expires": time.time() + 7200}))
    again = _kept(krb, ask=False, again=True)
    assert "run kinit before then" not in krb["said"]
    warned: list[str] = []
    again._warn = warned.append
    assert again.refreshed(now=again._made + _kerberos.RENEW)  # tried: it makes them
    assert again._key_tried and not again._failing and warned == []


def test_a_ticket_that_renews_for_longer_but_expires_at_once_is_not_taken(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    ticket = _kept(krb, terminal=False)
    held = json.loads(ticket.cache.read_text())
    soon = {**_ticket(), "expires": time.time() + 30, "renew": time.time() + 6 * 86400}
    krb["user"].write_text(json.dumps(soon))
    assert not ticket.refreshed(now=ticket._made + 60)
    assert json.loads(ticket.cache.read_text()) == held


def test_a_read_of_a_cache_that_failed_is_made_again(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A klist that fails at any of its reads leaves the user's new ticket to the next look."""
    ticket = _kept(krb, terminal=False)
    fresh = {**_ticket(), "expires": time.time() + 200_000}
    krb["user"].write_text(json.dumps(fresh))
    real, reads = _kerberos._ran, [0]

    def second_read_fails(command: Any, **kw: Any) -> Any:
        if command[0] == "klist":
            reads[0] += 1
            if reads[0] == 2:
                return None, ""
        return real(command, **kw)

    monkeypatch.setattr(_kerberos, "_ran", second_read_fails)
    assert not ticket.refreshed(now=ticket._made + 60)
    monkeypatch.setattr(_kerberos, "_ran", real)
    assert ticket.refreshed(now=ticket._made + 120)
    assert json.loads(ticket.cache.read_text()) == fresh


def test_a_ticket_that_could_not_be_renewed_says_its_expiry_however_long_it_might_be(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """30 minutes left, renewable for days, and the renewal failed: said, by its expiry."""
    ticket = _kept(krb, terminal=False)
    warned: list[str] = []
    ticket._warn = warned.append
    held = json.loads(ticket.cache.read_text())
    ticket.cache.write_text(json.dumps({**held, "expires": time.time() + 1800}))
    monkeypatch.setattr(_kerberos, "_renewed", lambda cache: False)  # Kerberos out of reach
    assert not ticket.refreshed(now=ticket._made + _kerberos.RENEW)
    assert len(warned) == 1 and "could not be made new, and expires at" in warned[0]
    ticket.refreshed(now=ticket._made + _kerberos.RENEW + _kerberos.RETRY)
    assert len(warned) == 1  # said once


def test_the_k4opt_a_study_becomes_reads_its_ticket_again_if_klist_failed(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _kept(krb, terminal=False)
    monkeypatch.setattr(_kerberos, "ADOPT_WAIT", 0.0)
    real, fails = _kerberos._listed, [1]

    def flaky(cache: str | None = None) -> Any:
        if fails[0]:
            fails[0] -= 1
            return None, None
        return real(cache)

    monkeypatch.setattr(_kerberos, "_listed", flaky)
    again = _kept(krb, ask=False, again=True)
    assert again is not None and again.cache == first.cache  # kept new all the same
    # klist never reads it: said, not silently given up
    monkeypatch.setattr(_kerberos, "_listed", lambda cache=None: (None, None))
    assert _kept(krb, ask=False, again=True) is None
    assert "klist could not read this study's Kerberos ticket" in krb["said"]


def test_a_key_others_could_have_read_is_said_and_not_made_private_unseen(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _typed(monkeypatch, PASSWORD)
    _kept(krb)
    _kerberos.keys().chmod(0o755)  # opened to others since
    ticket = _kept(krb, terminal=False)
    assert ticket.key is None and "others can read" in krb["said"]
    assert stat.S_IMODE(_kerberos.keys().stat().st_mode) == 0o755  # as it was found: said


def test_the_k4opt_a_study_becomes_tries_its_key_at_once(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _typed(monkeypatch, PASSWORD)
    _kept(krb)
    made = lambda: sum(call[0] == "kinit" and "-k" in call for call in _calls(krb))  # noqa: E731
    before = made()
    again = _kept(krb, ask=False, again=True)
    assert made() == before + 1 and again._key_tried and not again._failing


def test_kerberos_programs_run_without_a_stack_s_libraries(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[dict[str, str]] = []
    monkeypatch.setenv("LD_LIBRARY_PATH", "/cvmfs/some/stack/lib")
    monkeypatch.setattr(
        _kerberos.subprocess, "run", lambda *a, **kw: seen.append(kw["env"]) or _Done()
    )
    _kerberos._ran(["klist"])
    assert "LD_LIBRARY_PATH" not in seen[0] and seen[0]["LC_ALL"] == "C"


class _Done:
    returncode, stdout, stderr = 0, "", ""


def test_an_expiry_not_read_as_the_ticket_was_taken_is_read_later(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    ticket = _kept(krb, terminal=False)
    ticket._ends_at = None  # klist failed as it was taken
    held = json.loads(ticket.cache.read_text())
    ticket.cache.write_text(json.dumps({**held, "expires": time.time() + 1800}))
    tries = lambda: sum(call[0] == "kinit" and "-R" in call for call in _calls(krb))  # noqa: E731
    before = tries()
    ticket.refreshed(now=ticket._made + 60)  # read now: it ends soon, renewed at once
    assert ticket._ends_at is not None and tries() == before + 1


def test_a_study_s_ticket_that_is_gone_is_made_again_from_the_users(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    ticket = _kept(krb, terminal=False)
    ticket.cache.unlink()  # removed by something else
    fresh = {**_ticket(), "expires": time.time() + 99_999}
    krb["user"].write_text(json.dumps(fresh))
    assert ticket.refreshed(now=ticket._made + 60)
    assert json.loads(ticket.cache.read_text()) == fresh


def test_a_key_on_afs_that_cannot_be_read_without_a_ticket_is_said_and_not_asked_again(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _typed(monkeypatch, PASSWORD)
    _kept(krb)
    real = Path.stat

    def refused(self: Path, *a: Any, **kw: Any) -> Any:
        if self == _key():
            raise PermissionError(13, "Permission denied")
        return real(self, *a, **kw)

    monkeypatch.setattr(Path, "stat", refused)
    asked = _typed(monkeypatch)
    _kept(krb)
    assert asked == [] and "cannot be read (Permission denied)" in krb["said"]
    assert "Run kinit once" in krb["said"] or "is yours and readable" in krb["said"]


def test_a_key_others_could_read_is_removed_and_no_password_is_asked_in_that_study(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """At a terminal too: the directory as it was found, the key gone, nothing asked."""
    _typed(monkeypatch, PASSWORD)
    _kept(krb)
    _kerberos.keys().chmod(0o755)
    asked = _typed(monkeypatch)
    ticket = _kept(krb)  # at a terminal
    assert asked == [] and ticket.key is None and not _key().exists()
    assert stat.S_IMODE(_kerberos.keys().stat().st_mode) == 0o755
    again = _kept(krb, ask=False, again=True)  # nor trusted by the k4opt it becomes
    assert again.key is None


def test_what_is_taken_of_the_users_ticket_is_the_copy_that_was_looked_at(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replaced as it is read (another principal's): what was looked at is what is taken."""
    ticket = _kept(krb, terminal=False)
    held = json.loads(ticket.cache.read_text())
    krb["user"].write_text(json.dumps({**_ticket(), "expires": time.time() + 200_000}))
    real = _kerberos._copied

    def replaced(source: Path, cache: Path) -> None:
        real(source, cache)
        if cache.name.endswith(".user"):  # it changed just as it was copied
            cache.write_text(json.dumps(_ticket(principal="other@CERN.CH")))

    monkeypatch.setattr(_kerberos, "_copied", replaced)
    assert not ticket.refreshed(now=ticket._made + 60)
    assert json.loads(ticket.cache.read_text()) == held
    assert sorted(path.name for path in krb["caches"].iterdir()) == [ticket.cache.name]


def test_a_study_s_ticket_removed_is_made_again_though_the_users_did_not_change(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    ticket = _kept(krb, terminal=False)
    ticket.cache.unlink()  # a cleaning of /tmp
    assert ticket.refreshed(now=ticket._made + 60)
    assert json.loads(ticket.cache.read_text()) == json.loads(krb["user"].read_text())


def test_a_ticket_that_cannot_be_copied_is_said_and_used_as_it_is(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(source: Path, cache: Path) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(_kerberos, "_copied", full)
    assert _kept(krb, terminal=False) is None
    assert "could not be copied (No space left on device)" in krb["said"]


def test_a_ticket_replaced_as_it_is_first_copied_is_not_taken_for_the_one_looked_at(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another principal's kinit just as the study copies the user's ticket: not the study's."""
    real = _kerberos._copied

    def replaced(source: Path, cache: Path) -> None:
        source.write_text(json.dumps(_ticket(principal="other@CERN.CH")))
        real(source, cache)

    monkeypatch.setattr(_kerberos, "_copied", replaced)
    assert _kept(krb, terminal=False) is None
    assert "changed as k4opt copied it" in krb["said"]
    assert os.environ["KRB5CCNAME"] == krb["shell"]
    assert not list(krb["caches"].iterdir())


def test_a_kinit_as_the_study_starts_is_taken_at_the_first_look(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ticket that cannot be renewed is copied; the user runs kinit as it is renewed in vain:
    the new one is not taken for the one already seen."""
    krb["user"].write_text(json.dumps(_ticket(renewable=False)))
    real = _kerberos._renewed
    fresh = {**_ticket(), "expires": time.time() + 99_999}

    def kinit_meanwhile(cache: Path) -> bool:
        krb["user"].write_text(json.dumps(fresh))
        monkeypatch.setattr(_kerberos, "_renewed", real)
        return real(cache)

    monkeypatch.setattr(_kerberos, "_renewed", kinit_meanwhile)
    ticket = _kept(krb, terminal=False)
    assert ticket is not None
    assert ticket.refreshed(now=time.monotonic() + 60)
    assert json.loads(ticket.cache.read_text()) == fresh


def test_a_kinit_in_a_keyring_whose_ticket_cannot_be_renewed_makes_a_new_afs_token(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    keyring = tmp_path / "keyring.json"
    keyring.write_text(json.dumps(_ticket(renewable=False)))
    krb["shell"] = "KEYRING:persistent:1000"
    ticket = _kept(krb, terminal=False)
    assert ticket is not None and ticket.cache is None
    tokens = lambda: _calls(krb).count(["aklog"])  # noqa: E731
    start, before = ticket._tried, tokens()
    assert not ticket.refreshed(now=start + _kerberos.RETRY)  # renewed in vain, nothing new
    assert tokens() == before
    # another principal's kinit: not the study's
    keyring.write_text(json.dumps(_ticket(renewable=False, principal="other@CERN.CH")))
    assert not ticket.refreshed(now=start + 2 * _kerberos.RETRY)
    assert tokens() == before
    # the user's kinit, which cannot be renewed either: an AFS token from it
    keyring.write_text(json.dumps({**_ticket(renewable=False), "expires": time.time() + 99_999}))
    assert ticket.refreshed(now=start + 3 * _kerberos.RETRY)
    assert tokens() == before + 1
    # and only once
    assert not ticket.refreshed(now=start + 4 * _kerberos.RETRY)
    assert tokens() == before + 1


def test_a_key_whose_directory_cannot_be_looked_at_is_kept_and_no_password_is_asked(
    krb: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A filesystem error is no sign that others could read the key: not removed, not said so."""
    _typed(monkeypatch, PASSWORD)
    _kept(krb)
    real = os.lstat

    def failing(path: Any, *args: Any, **kwargs: Any) -> Any:
        if Path(path) == _kerberos.keys():
            raise OSError(errno.EIO, "Input/output error")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", failing)
    asked = _typed(monkeypatch)
    ticket = _kept(krb)  # at a terminal
    monkeypatch.setattr(os, "lstat", real)
    assert asked == [] and ticket is not None and ticket.key is None
    assert "cannot be looked at (Input/output error)" in krb["said"]
    assert "Change your password" not in krb["said"] and _key().exists()


def test_why_ktutil_made_no_key_is_said_without_the_password(
    krb: dict[str, Any], tmp_path: Path
) -> None:
    """ktutil writes its error after its prompt, on the same line."""
    ktutil = tmp_path / "bin" / "ktutil"
    said = (
        "Password for jdoe@CERN.CH: addent: Cannot find KDC for requested realm while adding "
        "new entry\r"
    )
    ktutil.write_text(
        f"#!{sys.executable}\n{_COMMON}sys.stdin.read()\nprint({said!r})\n"
        f"print('ktutil:  ' + {PASSWORD!r})\n"
    )
    why = _kerberos.made_key(PRINCIPAL, PASSWORD)
    assert why is not None and "(addent: Cannot find KDC for requested realm" in why
    assert PASSWORD not in why
