"""What a person sees in a terminal while a command starts, and when it fails."""

from __future__ import annotations

import io
import re
from pathlib import Path

import pytest

from k4opt.terminal import STEP_WIDTH, Steps, elapsed, error_text


class Terminal(io.StringIO):
    """A terminal 80 columns wide, without color."""

    def isatty(self) -> bool:
        return True


@pytest.fixture(autouse=True)
def plain(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.setattr("k4opt.terminal.width", lambda stream: 80)


def screen(text: str) -> list[str]:
    """What is left on the screen: each line as its last redraw left it."""
    lines = [line.split("\r\x1b[2K")[-1] for line in text.split("\n")]
    return [line for line in lines if line]


def test_each_step_is_one_line_redrawn_while_it_lasts_and_marked_with_its_time() -> None:
    now = [0.0]
    stream = Terminal()
    steps = Steps(stream, clock=lambda: now[0])
    steps("opening the study: its problem, its geometry, the software it runs on")
    now[0] = 41.0
    steps("checking where jobs run: job 1.0, queued 0:00")
    now[0] = 100.0
    steps("checking where jobs run: job 1.0, running 1:00")  # the same step, redrawn
    now[0] = 282.0
    steps.done()
    assert screen(stream.getvalue()) == [
        "  ✔ " + "opening the study".ljust(STEP_WIDTH) + " 41 s",
        "  ✔ " + "checking where jobs run".ljust(STEP_WIDTH) + " 4:01",
    ]
    assert "running 1:00" in stream.getvalue()  # how far it got, while it lasted


def test_a_failed_step_is_marked_and_a_warning_said_above_the_step_under_way() -> None:
    stream = Terminal()
    steps = Steps(stream, clock=lambda: 3.0)
    steps("checking where jobs run: job 1.0, queued 0:00")
    steps.warn("this command ends when you log out")
    steps.done(ok=False)
    assert screen(stream.getvalue()) == [
        "  ! this command ends when you log out",
        "  ✘ " + "checking where jobs run".ljust(STEP_WIDTH) + " 0 s",
    ]


def test_piped_every_message_is_a_plain_line() -> None:
    stream = io.StringIO()
    steps = Steps(stream)
    steps("opening the study: its problem")
    steps.warn("careful")
    steps.done()
    assert stream.getvalue() == "k4opt: opening the study: its problem\nk4opt: warning: careful\n"


def test_an_error_is_a_headline_and_its_details_below_with_the_home_as_a_tilde() -> None:
    log = Path.home() / ".cache" / "k4opt" / "preflight-1.log"
    message = (
        "jobs cannot run on b9g02p5012.cern.ch, where job 13832057.0 checked\n"
        "It found:\n  - its software differs\n"
        f"Its log: {log}"
    )
    shown = error_text(message, Terminal())
    assert shown.splitlines() == [
        "",
        "  ✘ jobs cannot run on b9g02p5012.cern.ch, where job 13832057.0 checked",
        "",
        "    It found:",
        "      - its software differs",
        "    Its log: ~/.cache/k4opt/preflight-1.log",
    ]
    assert error_text(message, io.StringIO()) == f"k4opt: error: {message}"  # piped: as it is


def test_a_duration_reads_as_a_person_says_it() -> None:
    assert [elapsed(s) for s in (0.4, 41, 241, 3723)] == ["0 s", "41 s", "4:01", "1:02:03"]


def test_a_step_is_cut_to_the_terminal_before_it_is_colored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # cut after its colors were added, a line lost the end of one, and every later redraw went
    # to a new line
    monkeypatch.delenv("NO_COLOR")
    monkeypatch.setattr("k4opt.terminal.width", lambda stream: 40)
    stream = Terminal()
    steps = Steps(stream, clock=lambda: 0.0)
    steps("checking where jobs run: job 13832119.0, running 3:30")
    drawn = stream.getvalue().split("\r\x1b[2K")[-1]
    plain = re.sub(r"\x1b\[[0-9;]*m", "", drawn)
    assert len(plain) <= 39 and plain.endswith("…")
    assert drawn.endswith("\x1b[0m")  # every color closed


def test_a_path_in_an_error_is_never_cut_at_a_hyphen(monkeypatch: pytest.MonkeyPatch) -> None:
    path = "/eos/user/j/jdoe/k4opt-runs/.k4opt/snapshots/workspace-a561dce2964d4228/check.yaml"
    shown = error_text(f"{path}: no such study file", Terminal())
    assert path in shown.replace("\n    ", " ") or path in shown
    assert not any(line.rstrip().endswith("-") for line in shown.splitlines())


def test_a_warning_with_a_command_is_a_block_of_its_own() -> None:
    said = "The study stops when you log out\nTo keep it running, use tmux:\ntmux new -s study"
    stream = Terminal()
    steps = Steps(stream, clock=lambda: 0.0)
    steps.apart()
    steps.warn(said)
    steps.apart()
    steps.warn(said)
    steps("copying")
    block = [
        "",
        "  ! The study stops when you log out",
        "    To keep it running, use tmux:",
        "      tmux new -s study",
    ]
    shown = re.sub(r"\x1b\[[0-9;]*[mK]|\r", "", stream.getvalue()).split("\n")
    assert shown == [*block, *block, "", "  … copying"]  # one blank line around each
    piped = io.StringIO()
    Steps(piped).apart()
    Steps(piped).warn(said)
    assert piped.getvalue() == (
        "k4opt: warning: The study stops when you log out. To keep it running, use tmux: "
        "tmux new -s study\n"
    )


def test_kinit_is_a_command_to_type_like_k4opt_s() -> None:
    shown = error_text("No ticket\nGet one, then start k4opt again:\nkinit", Terminal())
    plain = re.sub(r"\x1b\[[0-9;]*m", "", shown)
    assert "\n    Get one, then start k4opt again:\n      kinit\n" in plain


def test_what_is_the_matter_is_wrapped_below_its_mark(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("k4opt.terminal.width", lambda stream: 50)
    stream = Terminal()
    Steps(stream).warn("The study stops when your Kerberos ticket ends: 17 Dec 09:00\nRun:\nkinit")
    plain = re.sub(r"\x1b\[[0-9;]*[mK]|\r", "", stream.getvalue())
    assert "\n  ! The study stops when your Kerberos ticket\n    ends: 17 Dec 09:00\n" in plain


def test_a_command_to_copy_is_never_wrapped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COLUMNS", "60")
    stream = Terminal()
    command = "loginctl enable-linger && systemd-run --scope --user tmux -L k4opt new -A -s study"
    Steps(stream).warn(f"It stops\nTo keep it running:\n{command}")
    assert command in stream.getvalue()


def test_a_deeply_indented_line_of_an_error_is_still_said(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("k4opt.terminal.width", lambda stream: 40)
    shown = error_text(
        "failed\n" + " " * 60 + "a line far to the right of a narrow terminal", Terminal()
    )
    said = " ".join(shown.split())  # every word of it, however it is wrapped
    assert "a line far to the right of a narrow terminal" in said
