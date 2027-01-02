"""Tests for the top-level ``k4opt`` command (dispatch, version, exit codes)."""

from __future__ import annotations

import io
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from k4opt import __version__
from k4opt.cli import build_parser, main
from k4opt.execution import cli as execution_cli


def test_help_lists_component_command_groups() -> None:
    help_text = build_parser().format_help()
    assert "geometry" in help_text


def test_no_command_is_a_usage_error() -> None:
    with pytest.raises(SystemExit) as info:
        main([], stdout=io.StringIO(), stderr=io.StringIO())
    assert info.value.code == 2


def test_expected_errors_exit_1_with_a_prefixed_message() -> None:
    err = io.StringIO()
    code = main(["geometry", "inspect", "/does/not/exist.xml"], stdout=io.StringIO(), stderr=err)
    assert code == 1
    assert err.getvalue().startswith("k4opt: error: ")


def test_ctrl_c_ends_without_a_traceback(monkeypatch: pytest.MonkeyPatch) -> None:
    def stopped(*_args: object, **_kwargs: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("k4opt.geometry.cli.GeometrySource", stopped)
    err = io.StringIO()
    assert main(["geometry", "inspect", "x.xml"], stdout=io.StringIO(), stderr=err) == 1
    assert err.getvalue() == "k4opt: interrupted\n"


def test_unexpected_errors_are_not_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("a genuine bug")

    monkeypatch.setattr("k4opt.geometry.cli.GeometrySource", boom)
    with pytest.raises(RuntimeError, match="a genuine bug"):
        main(["geometry", "inspect", "x.xml"], stdout=io.StringIO(), stderr=io.StringIO())


@pytest.mark.parametrize("unbuffered", ["", "1"])
@pytest.mark.parametrize(
    "output",
    [
        "for n in range(100_000): print('a line of the output', n, file=out)",
        "print('a line of the output 0\\n' + 'x' * 10_000_000, file=out)",
    ],
    ids=["lines", "at-once"],
)
def test_a_reader_that_ends_before_the_output_does_is_no_error(
    output: str, unbuffered: str
) -> None:
    """``k4opt ... | head``: no traceback, neither from the command nor as Python exits, however
    much of the output is still in Python's buffers when writing it fails."""
    code = (
        "import sys\n"
        "from k4opt import cli, geometry\n"
        "def many(args, out, err):\n"
        f"    {output}\n"
        "geometry.cli.cmd_inspect = many\n"
        "sys.exit(cli.main(['geometry', 'inspect', 'x.xml']))\n"
    )
    command = '"$0" -c "$1" | head -n 1; echo "${PIPESTATUS[0]}"'
    done = subprocess.run(
        ["bash", "-c", command, sys.executable, code],
        env={**os.environ, "PYTHONUNBUFFERED": unbuffered},
        capture_output=True,
        text=True,
        check=False,
    )
    assert (done.stdout, done.stderr) == ("a line of the output 0\n1\n", "")


def test_a_broken_pipe_elsewhere_is_an_error_while_the_output_is_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(*_args: object, **_kwargs: object) -> None:
        raise BrokenPipeError("a program k4opt talks to")

    monkeypatch.setattr("k4opt.geometry.cli.GeometrySource", broken)
    reads, writes = os.pipe()
    with open(reads), open(writes, "w") as out, pytest.raises(BrokenPipeError, match="talks to"):
        main(["geometry", "inspect", "x.xml"], stdout=out, stderr=io.StringIO())


def test_module_entry_point_and_version() -> None:
    help_run = subprocess.run(
        [sys.executable, "-m", "k4opt", "--help"], capture_output=True, text=True, check=False
    )
    assert help_run.returncode == 0
    assert "geometry" in help_run.stdout
    version_run = subprocess.run(
        [sys.executable, "-m", "k4opt", "--version"], capture_output=True, text=True, check=False
    )
    assert version_run.returncode == 0
    assert version_run.stdout.strip() == f"k4opt {__version__}"


def test_a_k4opt_installed_for_the_account_that_shadows_the_environment_s_is_said(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # k4Opt's setup.sh, with a virtual environment made elsewhere, installed k4opt into ~/.local:
    # every command then ran that copy, as it was installed, in place of the checkout's
    import os
    import sys

    import k4opt
    from k4opt.cli import shadowing_install

    user = tmp_path / ".local" / "lib" / "site-packages"
    monkeypatch.setattr(k4opt, "__file__", str(user / "k4opt" / "__init__.py"))
    monkeypatch.setattr("site.getusersitepackages", lambda: str(user))
    monkeypatch.setattr(sys, "prefix", "/home/me/hub/py-venv")
    monkeypatch.setattr(sys, "base_prefix", "/cvmfs/stack")
    said = shadowing_install()
    assert said is not None and str(user / "k4opt") in said and "pip uninstall k4opt" in said
    monkeypatch.setattr(sys, "base_prefix", sys.prefix)  # no environment active: nothing to say
    assert shadowing_install() is None
    monkeypatch.setattr(sys, "base_prefix", "/cvmfs/stack")
    monkeypatch.setattr(k4opt, "__file__", os.path.join(str(tmp_path), "k4Opt", "k4opt", "x.py"))
    assert shadowing_install() is None  # the environment's own, or a checkout's


@pytest.fixture(scope="module")
def shared_by_the_module() -> object:
    start: Callable[..., object] = execution_cli._started_here
    return start(None, 3)


def test_a_command_given_by_a_shared_fixture_does_not_end_the_tests_either(
    shared_by_the_module: object,
) -> None:
    """The integration tests evaluate once for a module: without ``from_copies``
    (tests/conftest.py), k4opt restarts from copies there, in place of pytest."""
    assert shared_by_the_module == 3
