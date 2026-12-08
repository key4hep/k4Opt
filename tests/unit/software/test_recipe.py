"""The recipe of a session's software, as a job's launcher runs it (no Key4hep): each line as a
person's shell would run it, and a job that ends before anything of it ran whenever the recipe
did not run to its last line."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from k4opt.software import SoftwareError
from k4opt.software.recipe import RECIPE_FAILED, Recipe, launcher

SHOW = (
    "/bin/bash",
    "-c",
    'echo "ran EXAMPLE=${EXAMPLE-} EARLY=${EARLY-} LATE=${LATE-} '
    'line=${k4opt_recipe_line-unset} in=$PWD"; exit 7',
)
"""The command a recipe is tried with: it says what the recipe made, and ends with a status of
its own, which a launcher that ran it gives back."""


def run(tmp_path: Path, *commands: str) -> subprocess.CompletedProcess[str]:
    """Run :data:`SHOW` in ``tmp_path`` in the environment the recipe ``commands`` makes."""
    recipe = Recipe(commands).write(tmp_path / "batch")
    return subprocess.run(
        launcher(recipe, tmp_path, SHOW),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )


def script(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text)
    return path


def test_a_recipe_makes_the_environment_its_command_runs_in(tmp_path: Path) -> None:
    done = run(tmp_path, "export EXAMPLE=ok", "cd /", "if true; then\n  export EARLY=1\nfi")
    assert done.returncode == 7, done.stderr  # the command's own status
    # in the directory it was given, whatever the recipe cd'd to, without the launcher's own
    assert done.stdout.strip() == f"ran EXAMPLE=ok EARLY=1 LATE= line=unset in={tmp_path}"
    assert done.stderr == ""


@pytest.mark.parametrize(
    ("commands", "line"),
    [
        (("false",), 1),
        (("true", "false", "export EXAMPLE=ok"), 2),
        (("true\nfalse",), 1),  # a block ends as its last command does
        (("source /no/such/setup.sh",), 1),
        (("return 0", "export EXAMPLE=ok"), 1),  # the lines after it would not run
    ],
)
def test_a_line_that_fails_ends_the_job_before_anything_runs(
    tmp_path: Path, commands: tuple[str, ...], line: int
) -> None:
    done = run(tmp_path, *commands)
    assert done.returncode == RECIPE_FAILED and done.stdout == ""
    assert done.stderr.strip().splitlines()[-1] == f"k4opt: line {line} of the recipe failed"


def test_a_sourced_script_that_sets_errexit_ends_at_its_first_failing_command(
    tmp_path: Path,
) -> None:
    # as when a person sources it. Run as part of a `||` list, bash ignores `set -e`: the script
    # went on past the command that failed, and the job ran in half an environment, with status 0
    strict = script(tmp_path, "strict.sh", "set -e\nfalse\nexport EXAMPLE=ok\n")
    done = run(tmp_path, f"source {strict}", "export LATE=1")
    assert done.returncode == RECIPE_FAILED and done.stdout == ""
    assert done.stderr.strip() == "k4opt: line 1 of the recipe failed"
    # one that succeeds may leave -e (and -u) set: the lines after it run under them, and so
    # does nothing of k4opt's own
    fine = script(tmp_path, "fine.sh", "set -eu\nexport EXAMPLE=ok\n")
    done = run(tmp_path, f"source {fine}", "export LATE=1")
    assert done.returncode == 7 and "ran EXAMPLE=ok EARLY= LATE=1" in done.stdout
    done = run(tmp_path, f"source {fine}", "false", "export LATE=1")
    assert done.returncode == RECIPE_FAILED and done.stdout == ""
    assert done.stderr.strip() == "k4opt: line 2 of the recipe failed"


def test_a_sourced_script_that_ends_the_shell_ends_the_job_as_failed(tmp_path: Path) -> None:
    # even with status 0: the command would never run, and the job would seem to have succeeded
    leaves = script(tmp_path, "leaves.sh", "export EARLY=1\nexit 0\n")
    done = run(tmp_path, f"source {leaves}", "export LATE=1")
    assert done.returncode == RECIPE_FAILED and done.stdout == ""
    assert done.stderr.strip() == "k4opt: line 1 of the recipe failed"
    # a return ends the sourced script alone, as it is meant to
    returns = script(tmp_path, "returns.sh", "export EARLY=1\nreturn 0\nexport LATE=1\n")
    done = run(tmp_path, f"source {returns}")
    assert done.returncode == 7 and "ran EXAMPLE= EARLY=1 LATE= " in done.stdout


def test_a_recipe_is_named_by_its_hash_and_holds_no_secret(tmp_path: Path) -> None:
    recipe = Recipe(("export EXAMPLE=ok",))
    path = recipe.write(tmp_path / "batch")
    assert (
        path.name == f"recipe-{recipe.sha256[:16]}.sh" and recipe.write(tmp_path / "batch") == path
    )
    assert path.stat().st_mode & 0o077 == 0  # its owner's alone
    with pytest.raises(SoftwareError, match="none of them empty"):
        Recipe(("true", " "))
    with pytest.raises(SoftwareError, match="looks like a secret"):
        Recipe(("export GITHUB_TOKEN=ghp_" + "a1B2" * 9,))


def test_a_sourced_script_sees_no_argument_of_the_launcher(tmp_path: Path) -> None:
    # a setup script that parses its options (the Key4hep one reads -r RELEASE from "$@") must
    # see what it sees when a person sources it: nothing. It used to see the recipe's file, the
    # working directory and the job's command
    strict = script(
        tmp_path,
        "options.sh",
        'if [ "$#" -ne 0 ]; then echo "unexpected arguments: $*" >&2; return 1; fi\n'
        "export EXAMPLE=ok\n",
    )
    done = run(tmp_path, f"source {strict}", '[ "$#" -eq 0 ]')
    assert done.returncode == 7, done.stderr
    assert "ran EXAMPLE=ok" in done.stdout and done.stderr == ""
    # and the job still gets its own command and arguments, in its own directory
    echoed = launcher(
        Recipe(("true",)).write(tmp_path / "batch"), tmp_path, ("/bin/echo", "a b", "c")
    )
    shown = subprocess.run(echoed, capture_output=True, text=True, check=False)
    assert shown.returncode == 0 and shown.stdout == "a b c\n"


def test_a_recipe_reads_its_relative_paths_from_the_session_s_directory_wherever_a_job_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a batch system starts a job in a scratch directory of its own. The recipe was sourced
    # there, before the launcher entered the session's directory: "source ./setup.sh" passed the
    # coordinator's probe, and failed in every job, which no retry mended
    session = tmp_path / "session"
    session.mkdir()
    script(session, "setup.sh", "export EXAMPLE=ok\n")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.chdir(session)  # where the coordinator runs: the batch directory named as it is
    recipe = Recipe(("source ./setup.sh", "cd /", "export LATE=ok")).write(Path("batch"))
    command = launcher(recipe, Path("."), SHOW)  # what the coordinator hands its batch system
    assert Path(command[4]).is_absolute() and Path(command[5]) == session
    done = subprocess.run(
        command, cwd=scratch, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False
    )
    assert done.returncode == 7, done.stderr
    # sourced in the session's directory, and the job runs there, though the recipe left it
    assert f"ran EXAMPLE=ok EARLY= LATE=ok line=unset in={session}" in done.stdout
    missing = launcher(recipe, tmp_path / "gone", SHOW)
    failed = subprocess.run(missing, cwd=scratch, capture_output=True, text=True, check=False)
    assert failed.returncode == RECIPE_FAILED and "cannot enter" in failed.stderr


def test_the_launcher_is_a_file_and_no_argument_of_it_has_more_than_one_line(
    tmp_path: Path,
) -> None:
    # a batch system's job arguments hold no program of several lines (HTCondor's cannot)
    recipe = Recipe(("export EXAMPLE=ok",)).write(tmp_path / "batch")
    command = launcher(recipe, tmp_path, SHOW)
    program = Path(command[3])
    assert program.parent == recipe.parent and program.name.startswith("launcher-")
    assert program.stat().st_mode & 0o077 == 0
    assert not any("\n" in arg for arg in command[:8])  # the launcher's own; SHOW is the test's
    assert launcher(recipe, tmp_path, SHOW)[3] == command[3]  # written once


def test_a_job_s_output_goes_to_its_log_and_a_log_that_cannot_be_opened_ends_it(
    tmp_path: Path,
) -> None:
    from k4opt.software.recipe import LOG_UNWRITABLE

    recipe = Recipe(("export EXAMPLE=ok", "echo from-the-recipe")).write(tmp_path / "batch")
    log = tmp_path / "attempt.log"
    done = subprocess.run(
        launcher(recipe, tmp_path, SHOW, log), capture_output=True, text=True, check=False
    )
    assert done.returncode == 7 and done.stdout == "" and done.stderr == ""
    said = log.read_text()
    assert "from-the-recipe" in said and "ran EXAMPLE=ok" in said
    assert log.stat().st_mode & 0o077 == 0
    # the run directory is not there where the job runs: said where the job was started, and
    # no failure of the recipe (which says nothing of the software)
    gone = subprocess.run(
        launcher(recipe, tmp_path, SHOW, tmp_path / "gone" / "attempt.log"),
        capture_output=True,
        text=True,
        check=False,
    )
    assert gone.returncode == LOG_UNWRITABLE != RECIPE_FAILED
    assert "cannot open the job's log" in gone.stderr and "ran" not in gone.stdout


def test_the_launcher_s_file_is_looked_at_once_by_a_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # every job's command names it: no write, link or read of it on the shared filesystem for
    # each, which a busy one may fail. It used to be published again for every job
    from k4opt.software import recipe as module

    recipe = Recipe(("true",)).write(tmp_path / "batch")
    first = launcher(recipe, tmp_path, SHOW)
    published: list[Path] = []
    monkeypatch.setattr(module, "publish", lambda path, *a, **k: published.append(path))
    monkeypatch.setattr(Path, "read_text", lambda *a, **k: pytest.fail("read again"))
    assert launcher(recipe, tmp_path, SHOW)[3] == first[3] and published == []


def test_what_a_job_writes_to_its_errors_goes_to_its_log_too(tmp_path: Path) -> None:
    recipe = Recipe(("echo to-errors >&2",)).write(tmp_path / "batch")
    log = tmp_path / "attempt.log"
    command = launcher(recipe, tmp_path, ["/bin/sh", "-c", "echo out; echo err >&2"], log)
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    assert done.returncode == 0 and done.stdout == "" and done.stderr == ""
    assert log.read_text().splitlines() == ["to-errors", "out", "err"]
    # started with its output closed (a batch system that gives it none): the log all the same
    closed = subprocess.run(
        ["/bin/sh", "-c", 'exec "$@" >&- 2>&-', "sh", *command], capture_output=True, check=False
    )
    assert closed.returncode == 0
    assert log.read_text().splitlines()[3:] == ["to-errors", "out", "err"]


def test_a_launcher_whose_directory_was_made_again_is_written_again(tmp_path: Path) -> None:
    # the same path, emptied and made again (a later session of the process, a test's
    # directory): the file is not there, whatever this process remembers of it
    import shutil

    recipe = Recipe(("true",)).write(tmp_path / "batch")
    program = Path(launcher(recipe, tmp_path, SHOW)[3])
    shutil.rmtree(tmp_path / "batch")
    recipe = Recipe(("true",)).write(tmp_path / "batch")
    again = launcher(recipe, tmp_path, SHOW)
    assert Path(again[3]) == program and program.is_file()
    done = subprocess.run(again, capture_output=True, text=True, check=False)
    assert done.returncode == 7, done.stderr
