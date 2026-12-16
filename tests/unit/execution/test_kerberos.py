"""A study run under ``k5start`` (:mod:`k4opt.execution._kerberos`), on a terminal of its own, with
a ``k5start`` that does what the real one does to its command: it passes on the signals it gets,
and complains on its standard error."""

from __future__ import annotations

import argparse
import io
import json
import os
import pty
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from k4opt.auth import AuthError, Key
from k4opt.execution import RunError, _kerberos, _placement
from k4opt.software.identity import compared_variables, is_credential

KEEP = _kerberos.keep  # the other tests run without it (tests/conftest.py)
ACCOUNT = "jdoe@CERN.CH"

K5START = """\
import json, os, signal, subprocess, sys, time
args = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps({"k5start": args, "stack": os.environ.get("LD_LIBRARY_PATH")}) + "\\n")
if os.environ.get("FAKE_HANGS"):
    time.sleep(60)
if open(args[args.index("-f") + 1]).read() != "good":
    sys.exit("k5start: error getting credentials: Preauthentication failed")
env = {**os.environ, "KRB5CCNAME": "FILE:/tmp/krb5cc_of_the_study"}
child = subprocess.Popen(args[args.index("--") + 1:], env=env, close_fds=False)
for each in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
    signal.signal(each, lambda number, frame: child.send_signal(number))
complaints = json.loads(os.environ.get("FAKE_COMPLAINS", "[]"))
while child.poll() is None:
    if complaints:
        print(complaints.pop(0), file=sys.stderr, flush=True)
    time.sleep(0.1)
sys.exit(128 - child.returncode if child.returncode < 0 else child.returncode)
"""

# what a person starts: the study is what keep() returns in
STUDY = """\
import argparse, json, os, signal, sys, time
from k4opt.errors import K4OptError
from k4opt.execution import _kerberos

args = argparse.Namespace(argv=sys.argv[1:])
try:
    _kerberos.keep(args, sys.stderr)
except K4OptError as exc:
    print("k4opt: error:", exc, file=sys.stderr)
    sys.exit(1)
_kerberos.keep(args, sys.stderr)  # a command it starts: not once more
if "container" in sys.argv:  # the host of one: the study runs below its supervisor
    from k4opt.execution._supervise import supervise

    inside = [word for word in sys.argv if word != "container"]
    sys.exit(supervise([sys.executable, *inside, "inside"], sys.stderr))
found = {"managed": _kerberos.managed(), "terminal": os.isatty(2), "argv": sys.argv[1:],
         "stack": os.environ.get("LD_LIBRARY_PATH"), "interrupts": 0, "stops": 0}


def stopped(signum, frame):
    found["stops"] += 1


if "counts" in sys.argv:
    signal.signal(signal.SIGTERM, stopped)
print("how long? ", end="", file=sys.stderr, flush=True)
if "ask" in sys.argv:
    found["answer"] = input()
until = time.monotonic() + 1.5
while time.monotonic() < until:
    try:
        time.sleep(0.05)
    except KeyboardInterrupt:
        found["interrupts"] += 1
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps(found) + "\\n")
print("progress", file=sys.stderr)
sys.exit(7)
"""


@pytest.fixture
def started(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The study, with a key set up and a ``k5start`` to run it under."""
    programs = tmp_path / "bin"
    programs.mkdir()
    for name, body in (("k5start", K5START), ("klist", "import sys; sys.exit(1)\n")):
        # the system's Python, as it needs nothing of a stack, whose libraries k5start is not given
        (programs / name).write_text(f"#!/usr/bin/python3 -I\n{body}")
        (programs / name).chmod(0o755)
    key = tmp_path / "config" / "k4opt" / "kerberos" / f"{ACCOUNT}.keytab"
    key.parent.mkdir(parents=True)
    key.parent.chmod(0o700)
    key.write_text("good")
    key.chmod(0o600)
    root = str(Path(_kerberos.__file__).resolve().parents[2])
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([root, *filter(None, sys.path)]))
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "log"))
    for name in (_kerberos.MANAGED, *_kerberos.AGAIN, *_kerberos.IN_A_JOB, "FAKE_HANGS"):
        monkeypatch.delenv(name, raising=False)
    script = tmp_path / "study.py"
    script.write_text(STUDY)
    return script


def _ran(
    study: Path, *words: str, typed: bytes = b"", sent: int | None = None, group: bool = False
) -> tuple[int, str, list[dict[str, Any]]]:
    """The exit status of ``study`` run on a terminal of its own, what that showed, and what it
    and ``k5start`` logged; ``typed``, or the signal ``sent`` to the process the person started
    (its ``group``: to each process of it), once the study, or ``k5start`` where it hangs, runs."""
    log = Path(os.environ["FAKE_LOG"])
    child, terminal = pty.fork()
    if child == 0:  # pragma: no cover - another process
        os.execv(sys.executable, [sys.executable, str(study), *words])
    shown = bytearray()

    def read() -> None:
        try:
            while data := os.read(terminal, 4096):
                shown.extend(data)
        except OSError:  # the end of a terminal
            pass

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    deadline = time.monotonic() + 60
    hangs = bool(os.environ.get("FAKE_HANGS"))
    while time.monotonic() < deadline and not (
        log.exists() if hangs else b"how long?" in shown or b"error" in shown
    ):
        time.sleep(0.02)
    if hangs:
        time.sleep(0.3)  # the one that waits for it is ready for a signal
    if typed:
        os.write(terminal, typed)
    if sent is not None:
        (os.killpg if group else os.kill)(child, sent)
    _, status = os.waitpid(child, 0)
    reader.join(10)
    os.close(terminal)
    logged = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    return os.waitstatus_to_exitcode(status), shown.decode(), logged


def test_a_study_runs_under_k5start_once_with_its_terminal_and_its_status(
    started: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stack = f"{os.environ.get('LD_LIBRARY_PATH', '')}:/cvmfs/stack/lib"
    monkeypatch.setenv("LD_LIBRARY_PATH", stack)
    code, shown, logged = _ran(started, "ask", typed=b"20m\n")
    assert code == 7
    assert len(logged) == 2  # one k5start, one study
    k5start, study = logged
    assert k5start["stack"] is None  # the system's program, with the system's libraries
    assert study == {
        "managed": True,
        "terminal": True,
        "argv": ["ask"],
        "stack": stack,
        "interrupts": 0,
        "stops": 0,
        "answer": "20m",
    }
    options = k5start["k5start"]
    # a key Kerberos refuses is not tried forever, and a refresh that fails ends nothing
    assert "-K" not in options and "-x" not in options[: options.index("--")]
    assert f"{ACCOUNT}, renewed automatically" in shown and "progress" in shown
    assert "k4opt-started" not in shown


def test_ctrl_c_reaches_the_study_once(started: Path) -> None:
    code, _, logged = _ran(started, typed=b"\x03")
    assert code == 7 and logged[-1]["interrupts"] == 1


def test_a_signal_sent_to_the_command_a_person_started_reaches_the_study(started: Path) -> None:
    code, _, logged = _ran(started, sent=signal.SIGTERM)
    assert code == 128 + signal.SIGTERM and len(logged) == 1  # it ended before it logged


@pytest.mark.parametrize("group", [False, True], ids=["alone", "group"])
@pytest.mark.parametrize("sent", [signal.SIGINT, signal.SIGTERM])
@pytest.mark.parametrize("where", ["here", "container"])
def test_a_signal_stops_the_study_once_however_it_is_sent(
    started: Path, sent: int, group: bool, where: str
) -> None:
    """Sent to the process the person started (a program that cancels it), or to each process of
    its group (a terminal, ``timeout``): a second one would stop the study as it cleans up. Also
    with the host of a container between, which passes on no ``SIGINT``."""
    if where == "container" and group and sent == signal.SIGTERM:
        pytest.skip("the container's host passes that on again, with or without k5start")
    code, _, logged = _ran(started, "counts", where, sent=sent, group=group)
    assert code == 7
    assert logged[-1]["interrupts"] + logged[-1]["stops"] == 1


def test_a_study_whose_k5start_is_killed_goes_on_and_is_waited_for(
    started: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    programs = tmp_path / "bin"
    text = (programs / "k5start").read_text()
    (programs / "k5start").write_text(
        text.replace("complaints = ", "time.sleep(0.5); os.kill(os.getpid(), 9)\ncomplaints = ")
    )
    code, shown, logged = _ran(started)
    assert code == 128 + signal.SIGKILL and "k5start was killed" in shown
    assert len(logged) == 2 and "progress" in shown  # to its end


def test_ctrl_c_ends_a_start_that_kerberos_does_not_answer(
    started: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_HANGS", "1")
    code, shown, logged = _ran(started, typed=b"\x03")
    assert code == 128 + signal.SIGINT and "interrupted before it started" in shown
    assert len(logged) == 1  # no study


def test_a_key_that_kerberos_refuses_starts_nothing(started: Path, tmp_path: Path) -> None:
    (tmp_path / "config" / "k4opt" / "kerberos" / f"{ACCOUNT}.keytab").write_text("bad")
    code, shown, logged = _ran(started)
    assert code == 1 and len(logged) == 1
    assert f"no ticket with the key of {ACCOUNT}" in shown and "Preauthentication failed" in shown
    assert "run k4opt auth setup" in shown


def test_an_outage_is_said_once_and_an_afs_complaint_does_not_hide_it(
    started: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    down = "k5start: error getting credentials: Cannot contact any KDC"
    monkeypatch.setenv("FAKE_COMPLAINS", json.dumps(["", "aklog: no tokens", down, down, down]))
    code, shown, _ = _ran(started)
    assert code == 7
    assert shown.count("could not be renewed") == 1 and "Cannot contact any KDC" in shown
    assert shown.count("no new AFS token (aklog: no tokens)") == 1
    assert shown.count("no new AFS token") == 1  # an empty line says nothing


def test_another_outage_is_said_again(monkeypatch: pytest.MonkeyPatch, started: Path) -> None:
    text = started.read_text().replace(
        "args = argparse", "_kerberos.OUTAGE = 0.0\nargs = argparse", 1
    )
    started.write_text(text)
    monkeypatch.setenv("FAKE_COMPLAINS", json.dumps(["k5start: one", "k5start: two"]))
    assert _ran(started)[1].count("could not be renewed") == 2


def test_a_terminal_that_is_gone_does_not_end_what_k5start_is_listened_to_by() -> None:
    class Gone(io.StringIO):
        def write(self, text: str) -> int:
            raise OSError(5, "Input/output error")

    _kerberos._said_failing("k5start", "k5start: no", Gone())
    _kerberos._said_kept(Key(ACCOUNT, Path("key")), Gone())


# --- where it does not run under k5start


def _kept(monkeypatch: pytest.MonkeyPatch, command: str = "optimize") -> tuple[bool, str]:
    """Whether a command is run under ``k5start``, and what is said."""
    ran: list[Any] = []
    monkeypatch.setattr(_kerberos, "_run", lambda *given: ran.append(given) or 0)
    err = io.StringIO()
    try:
        KEEP(argparse.Namespace(command=command, argv=[command, "s.yaml"]), err)
    except SystemExit:
        assert ran
    return bool(ran), err.getvalue()


@pytest.fixture
def key(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Key:
    kept = Key(ACCOUNT, tmp_path / "kerberos" / "key")
    kept.path.parent.mkdir(mode=0o700)
    kept.path.touch(mode=0o600)
    monkeypatch.setattr(_kerberos, "saved", lambda: kept)
    monkeypatch.setattr(_kerberos, "k5start", lambda: "/usr/bin/k5start")
    monkeypatch.setattr(_kerberos, "_principal", lambda: None)
    for name in (_kerberos.MANAGED, *_kerberos.AGAIN, *_kerberos.IN_A_JOB):
        monkeypatch.delenv(name, raising=False)
    return kept


@pytest.mark.parametrize("name", [*_kerberos.AGAIN, *_kerberos.IN_A_JOB])
def test_not_for_a_k4opt_started_by_another_nor_in_a_batch_job(
    key: Key, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    assert _kept(monkeypatch) == (True, "")
    monkeypatch.setenv(name, "set")
    assert _kept(monkeypatch) == (False, "")


def test_not_below_a_k5start_unless_the_ticket_is_another(
    key: Key, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(_kerberos.MANAGED, "FILE:/tmp/krb5cc_1")
    monkeypatch.setenv("KRB5CCNAME", "FILE:/tmp/krb5cc_1")
    assert _kerberos.managed() and not _kept(monkeypatch)[0]
    # nor does k4opt renew that ticket itself
    monkeypatch.setattr(_placement, "kerberos", lambda: pytest.fail("looked for a ticket"))
    assert _placement.keep_credentials(lambda message: None) is None
    monkeypatch.setenv("KRB5CCNAME", "FILE:/run/user/1/krb5cc")
    assert not _kerberos.managed() and _kept(monkeypatch)[0]


def test_without_a_key_nothing_is_looked_for(monkeypatch: pytest.MonkeyPatch, key: Key) -> None:
    monkeypatch.setattr(_kerberos, "saved", lambda: None)
    monkeypatch.setattr(_kerberos, "k5start", lambda: pytest.fail("looked for k5start"))
    assert _kept(monkeypatch) == (False, "")


def test_where_there_is_no_k5start_a_study_does_not_start_and_one_candidate_does(
    key: Key, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_kerberos, "k5start", lambda: None)
    with pytest.raises(RunError, match=r"would stop when your ticket ends.*k4opt auth disable"):
        _kept(monkeypatch)
    ran, said = _kept(monkeypatch, "evaluate")
    assert not ran and "k5start" in said and "on the ticket you have" in said


def test_a_key_others_may_have_read_is_not_used_and_left_as_it_is(
    key: Key, monkeypatch: pytest.MonkeyPatch
) -> None:
    key.path.chmod(0o640)
    for command in ("optimize", "evaluate"):
        with pytest.raises(RunError, match=r"others may read .*change your password"):
            _kept(monkeypatch, command)
    assert key.path.stat().st_mode & 0o777 == 0o640


def test_a_key_that_cannot_be_looked_at_is_not_taken_for_none(
    key: Key, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unseen() -> Key:
        raise AuthError("whether a key is set up cannot be seen")

    monkeypatch.setattr(_kerberos, "saved", unseen)
    with pytest.raises(AuthError, match="cannot be seen"):
        _kept(monkeypatch)


def test_a_study_never_runs_as_another_account_than_the_shell_s(
    key: Key, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_kerberos, "_principal", lambda: ACCOUNT)
    assert _kept(monkeypatch)[0]
    monkeypatch.setattr(_kerberos, "_principal", lambda: "service@CERN.CH")
    with pytest.raises(RunError, match=rf"that of service@CERN\.CH, and studies run as {ACCOUNT}"):
        _kept(monkeypatch)


def test_whose_ticket_it_is_is_asked_without_a_stack_s_libraries(
    started: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: Any
) -> None:
    """With them, klist may fail, and a study ran as another account than the shell's."""
    (tmp_path / "bin" / "klist").write_text(
        "#!/bin/sh\n"
        '[ -z "$LD_LIBRARY_PATH" ] || { echo "klist: symbol lookup error" >&2; exit 127; }\n'
        'echo "Default principal: service@CERN.CH"\n'
    )
    monkeypatch.setenv("LD_LIBRARY_PATH", "/cvmfs/stack/lib")
    assert _kerberos._principal() == "service@CERN.CH"
    assert capfd.readouterr() == ("", "")


@pytest.mark.parametrize(("sent", "passed"), [(signal.SIGINT, []), (signal.SIGTERM, [15])])
def test_once_k5start_is_gone_its_process_id_is_not_asked(
    monkeypatch: pytest.MonkeyPatch, sent: int, passed: list[int]
) -> None:
    """It may be another process's by then; a terminal's Ctrl-C reached the study already."""

    class Gone:
        pid, returncode = 1, -9

    study = _kerberos._Study()
    study.keeper, study.process = Gone(), 0  # type: ignore[assignment]
    sent_on: list[int] = []
    monkeypatch.setattr(study, "_send", sent_on.append)
    monkeypatch.setattr(_kerberos, "_pending", lambda *_: pytest.fail("its id was looked up"))
    study.stopped(sent, None)
    assert sent_on == passed


def test_the_command_is_run_again_as_it_was_given(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "orig_argv", ["python", "-X", "dev", "/bin/k4opt", "optimize", "s"])
    given = [sys.executable, "-X", "dev", "/bin/k4opt", "optimize", "s"]
    assert _kerberos._command(["optimize", "s"]) == given
    # k4opt's main() called with arguments of its own
    again = [sys.executable, "-P", "-m", "k4opt", "evaluate", "p"]
    assert _kerberos._command(["evaluate", "p"]) == again


def test_the_variable_that_names_the_ticket_is_never_compared_or_recorded() -> None:
    assert is_credential(_kerberos.MANAGED)
    assert compared_variables({_kerberos.MANAGED: "FILE:/tmp/krb5cc_1"}) == {}


def test_the_advice_names_the_setup_where_it_would_work(monkeypatch: pytest.MonkeyPatch) -> None:
    told: list[str] = []
    done = threading.Event()
    monkeypatch.setattr(_placement, "_run", lambda command: 0)
    monkeypatch.setattr(_placement, "offered", lambda: True)
    ends = _placement.TicketEnd(time.time() + 3600, False)
    monkeypatch.setattr(_placement, "_ticket_end", lambda: ends)
    monkeypatch.delenv(_kerberos.MANAGED, raising=False)
    _placement.keep_credentials(lambda message: (told.append(message), done.set()), every=3600.0)
    assert done.wait(10) and told[0].endswith("run k4opt auth setup once")
