"""Tests for the top-level ``k4opt`` command (dispatch, version, exit codes)."""

from __future__ import annotations

import io
import subprocess
import sys
from pathlib import Path

import pytest

from k4opt import __version__
from k4opt.cli import build_parser, main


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


def test_unexpected_errors_are_not_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("a genuine bug")

    monkeypatch.setattr("k4opt.geometry.cli.GeometrySource", boom)
    with pytest.raises(RuntimeError, match="a genuine bug"):
        main(["geometry", "inspect", "x.xml"], stdout=io.StringIO(), stderr=io.StringIO())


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
