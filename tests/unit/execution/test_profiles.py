"""Execution profiles: the file a user keeps them in, what each may say, and what a profile's
name and the command line's ``--workers`` / ``--jobs`` become (no Key4hep, no HTCondor)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.execution import _placement, _restart
from k4opt.execution.batch import Batch, htcondor
from k4opt.execution.batch.htcondor import HTCondorJobs
from k4opt.execution.errors import RunError
from k4opt.execution.profiles import (
    PROFILES,
    SCHEMA_VERSION,
    ProfileError,
    load_profiles,
    profile_named,
    profiles_file,
    resolve,
)
from k4opt.software.identity import compared_variables

CONDOR: dict[str, Any] = {
    "backend": "htcondor",
    "jobs": 60,
    "environment": ["source /cvmfs/key4hep/setup.sh", "source /shared/venv/bin/activate"],
    "resources": {"memory": "4GB", "disk": "10 GiB"},
    "htcondor": {"flavour": "workday", "directory": "/shared/k4opt-jobs"},
}


def written(tmp_path: Path, profiles: dict[str, Any], **top: Any) -> Path:
    path = tmp_path / "profiles.yaml"
    document = {"schema_version": SCHEMA_VERSION, "profiles": profiles} | top
    path.write_text(yaml.safe_dump(document))
    return path


@pytest.fixture(autouse=True)
def someone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(htcondor, "_user", lambda: "someone")
    monkeypatch.delenv(PROFILES, raising=False)
    monkeypatch.delenv(_restart.UNDER, raising=False)


# --- the file


def test_the_profiles_file_is_the_one_named_then_the_user_s_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    assert profiles_file() == tmp_path / "home" / ".config" / "k4opt" / "profiles.yaml"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    assert profiles_file() == tmp_path / "config" / "k4opt" / "profiles.yaml"
    # what a k4opt started under a recipe is told: before any directory of the user's
    monkeypatch.setenv(PROFILES, str(tmp_path / "told.yaml"))
    assert profiles_file() == tmp_path / "told.yaml"
    assert profiles_file(tmp_path / "given.yaml") == tmp_path / "given.yaml"


def test_local_is_always_there_and_no_file_defines_it(tmp_path: Path) -> None:
    assert list(load_profiles(tmp_path / "none.yaml")) == ["local", "condor", "slurm"]
    assert resolve(None, path=tmp_path / "none.yaml") == "inline"
    assert resolve("local", workers=4, path=tmp_path / "none.yaml") == 4
    assert resolve(None, default=1, path=tmp_path / "none.yaml") == 1
    path = written(tmp_path, {"local": {"backend": "local"}})
    with pytest.raises(ProfileError, match="'local' is this machine, always"):
        load_profiles(path)
    with pytest.raises(ProfileError, match=r"no execution profile 'pbs'; there is no .*none"):
        profile_named("pbs", tmp_path / "none.yaml")
    path = written(tmp_path, {"big": {"backend": "local", "workers": 32}})
    with pytest.raises(ProfileError, match=r"no execution profile 'pbs'; .* has big, condor,"):
        profile_named("pbs", path)


def test_a_local_profile_gives_its_workers_unless_the_command_line_does(tmp_path: Path) -> None:
    path = written(
        tmp_path,
        {
            "big": {"backend": "local", "workers": 32},
            "all": {"backend": "local", "workers": "auto"},
        },
    )
    assert resolve("big", path=path) == 32
    assert resolve("big", workers=2, path=path) == 2
    assert resolve("all", path=path) == "auto"
    with pytest.raises(ProfileError, match="--jobs is for a batch profile"):
        resolve("big", jobs=3, path=path)


def test_a_batch_profile_becomes_a_batch_of_its_jobs_recipe_and_requests(tmp_path: Path) -> None:
    path = written(tmp_path, {"condor": CONDOR | {"retries": 1, "poll": 10, "patience": 600}})
    batch = resolve("condor", path=path)
    assert isinstance(batch, Batch) and isinstance(batch.jobs, HTCondorJobs)
    assert (batch.capacity, batch.retries, batch.profile) == (60, 1, "condor")
    assert batch.recipe.commands == tuple(CONDOR["environment"])
    assert (batch.memory, batch.disk) == (4 * 10**9, 10 * 2**30)  # decimal and binary units
    assert (batch.timing.poll, batch.timing.patience, batch.timing.grace) == (10.0, 600.0, 60.0)
    # what its sessions give their jobs is named by its content: one directory for every study
    assert batch.directory == Path("/shared/k4opt-jobs/sessions")
    assert batch.jobs.settings.directory == Path("/shared/k4opt-jobs")
    assert batch.jobs.settings.flavour == "workday" and batch.jobs.runtime == 8 * 3600
    again = resolve("condor", jobs=5, path=path)
    assert isinstance(again, Batch) and again.capacity == 5
    with pytest.raises(ProfileError, match="--workers is for this machine"):
        resolve("condor", workers=4, path=path)
    without = written(tmp_path, {"condor": {k: v for k, v in CONDOR.items() if k != "jobs"}})
    with pytest.raises(ProfileError, match="does not say how many jobs"):
        resolve("condor", path=without)
    assert isinstance(resolve("condor", jobs=2, path=without), Batch)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"workers": 4}, "profiles.condor.workers: is a local profile's"),
        ({"jobs": 0}, "profiles.condor.jobs: must be >= 1"),
        ({"jobs": "many"}, "profiles.condor.jobs: must be an integer"),
        ({"environment": []}, "profiles.condor.environment: is empty"),
        ({"environment": "source setup.sh"}, "profiles.condor.environment: must be a list"),
        ({"environment": [""]}, r"profiles.condor.environment\[0\]: must be a non-empty string"),
        ({"resources": {"memory": 4}}, "resources.memory: must be a size with its unit"),
        ({"resources": {"memory": "4 gigs"}}, "resources.memory: must be a size with its unit"),
        ({"resources": {"cores": "4GB"}}, r"resources: unknown key\(s\) \['cores'\]"),
        ({"retries": -1}, "profiles.condor.retries: must be >= 0"),
        ({"patience": 0}, "profiles.condor.patience: must be a positive number of seconds"),
        ({"staging": "transfer"}, "staging: 'transfer' is not supported yet"),
        ({"htcondor": {"directory": "/a", "queue": "x"}}, r"htcondor: unknown key\(s\)"),
        ({"htcondor": {"directory": "/a", "credential": "yes"}}, "credential: must be true or"),
        ({"htcondor": {"directory": "/a", "max_runtime": 0}}, "max_runtime: must be >= 1"),
        ({"flavour": "workday"}, r"profiles.condor: unknown key\(s\) \['flavour'\]"),
        ({"backend": "pbs"}, "profiles.condor.backend: must be one of"),
        ({"slurm": {"qos": "shared"}}, "profiles.condor.slurm: is for a slurm profile"),
        ({"runtime": "soon"}, "profiles.condor.runtime: 'soon' is no run time"),
    ],
)
def test_a_profile_that_says_what_none_can_is_refused_where_it_says_it(
    tmp_path: Path, change: dict[str, Any], message: str
) -> None:
    path = written(tmp_path, {"condor": CONDOR | change})
    with pytest.raises(ProfileError, match=message) as raised:
        load_profiles(path)
    assert str(raised.value).startswith(f"{path}: ")


def test_a_yaml_boolean_is_no_slurm_setting(tmp_path: Path) -> None:
    # account: yes read as True: it used to become the account "True", never refused
    slurm = {"backend": "slurm", "environment": CONDOR["environment"], "runtime": "1h"}
    for value in (True, False):
        path = written(tmp_path, {"perlmutter": slurm | {"slurm": {"account": value}}})
        with pytest.raises(ProfileError, match=r"slurm.account: must be a non-empty string"):
            load_profiles(path)
    path = written(tmp_path, {"perlmutter": slurm | {"slurm": {"account": 1234}}})
    load_profiles(path)  # an account named by a number is one


def test_a_file_that_is_no_profiles_file_says_so(tmp_path: Path) -> None:
    path = tmp_path / "profiles.yaml"
    path.write_text("profiles: {a: {backend: local}, a: {backend: local}}\n")
    with pytest.raises(ProfileError, match="duplicate key 'a'"):
        load_profiles(path)
    path.write_text(yaml.safe_dump({"schema_version": "k4opt.profiles/v0", "profiles": {}}))
    with pytest.raises(ProfileError, match=r"schema_version: must be 'k4opt\.profiles/v1alpha1'"):
        load_profiles(path)
    path.write_text(yaml.safe_dump({"schema_version": SCHEMA_VERSION, "profiles": ["condor"]}))
    with pytest.raises(ProfileError, match="profiles: must be a mapping"):
        load_profiles(path)
    for name in ("a b", "-x", ""):
        bad = written(tmp_path, {name: {"backend": "local"}})
        with pytest.raises(ProfileError, match="a profile's name holds"):
            load_profiles(bad)
    with pytest.raises(ProfileError, match="a batch profile's; a local profile has workers"):
        load_profiles(written(tmp_path, {"big": {"backend": "local", "jobs": 3}}))


def test_condor_is_there_without_a_file_and_a_file_s_own_wins(tmp_path: Path) -> None:
    built_in = profile_named("condor", tmp_path / "none.yaml")
    assert (built_in.backend, built_in.jobs, built_in.source) == ("htcondor", 100, "built in")
    assert built_in.staging == "shared"
    # what it does not say is settled when it is used: it is no batch yet
    assert not built_in.environment and not built_in.limited and not built_in.complete
    path = written(tmp_path, {"condor": CONDOR})
    own = profile_named("condor", path)
    assert (own.jobs, own.source, own.complete) == (60, str(path), True)
    # a profile of a file may leave the same unsaid
    bare = written(tmp_path, {"mine": {"backend": "htcondor", "jobs": 5}})
    mine = profile_named("mine", bare)
    assert mine.jobs == 5 and not mine.environment and not mine.complete


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("20m", 1200),
        ("8h", 28800),
        ("2d", 172800),
        ("1w", 604800),
        ("90 min", 5400),
        ("3600", 3600),
        ("1.5h", 5400),
        ("workday", 28800),
        ("espresso", 1200),
    ],
)
def test_a_run_time_is_a_duration_or_a_flavour_s(text: str, seconds: int) -> None:
    from k4opt.execution.profiles import runtime_seconds

    assert runtime_seconds(text) == seconds


def test_a_run_time_that_is_none_is_refused_and_one_is_said_as_a_person_would() -> None:
    from k4opt.execution.profiles import duration, runtime_seconds

    for text in ("", "soon", "0", "-1h", "8 hours"):
        with pytest.raises(ValueError, match="is no run time"):
            runtime_seconds(text)
    said = [duration(seconds) for seconds in (1200, 3600, 28800, 86400, 259200, 604800, 90)]
    assert said == ["20 min", "1 h", "8 h", "1 day", "3 days", "1 week", "90 s"]


def test_the_directory_of_a_batch_profile_is_never_on_eos(tmp_path: Path) -> None:
    # CERN's schedds refuse a job's log there: said when the profile is read, before anything
    # is written into it. Also where a link leads there
    for directory in ("/eos/user/s/someone/k4opt-jobs", "/eos"):
        path = written(tmp_path, {"condor": CONDOR | {"htcondor": {"directory": directory}}})
        with pytest.raises(ProfileError, match="is on EOS, where CERN's schedds refuse"):
            load_profiles(path)
    link = tmp_path / "jobs"
    link.symlink_to("/eos/user/s/someone")
    path = written(tmp_path, {"condor": CONDOR | {"htcondor": {"directory": str(link)}}})
    with pytest.raises(ProfileError, match="is on EOS"):
        load_profiles(path)


def test_what_the_settings_of_htcondor_refuse_is_refused_as_the_profile_is_used(
    tmp_path: Path,
) -> None:
    both = {"directory": "/shared/jobs", "flavour": "workday", "max_runtime": 3600}
    path = written(tmp_path, {"condor": CONDOR | {"htcondor": both}})
    with pytest.raises(RunError, match="give a flavour or a max_runtime, not both"):
        resolve("condor", path=path)
    submit = {
        "directory": "/shared/jobs",
        "flavour": "workday",
        "submit": {"executable": "/bin/evil"},
    }
    path = written(tmp_path, {"condor": CONDOR | {"htcondor": submit}})
    with pytest.raises(RunError, match="is not for a profile to set"):
        resolve("condor", path=path)
    # nothing says how long a job may run: asked on the command line, required here
    timeless = written(tmp_path, {"condor": CONDOR | {"htcondor": {"directory": "/shared/jobs"}}})
    with pytest.raises(ProfileError, match="does not say how long a job may run"):
        resolve("condor", path=timeless)


# --- a k4opt started again under a profile's recipe


def profile(tmp_path: Path, *environment: str) -> Any:
    settings = {"directory": str(tmp_path / "ops")}
    path = written(
        tmp_path, {"condor": CONDOR | {"environment": list(environment), "htcondor": settings}}
    )
    return profile_named("condor", path), path


def test_what_a_restarted_k4opt_is_told_is_never_compared() -> None:
    told = {
        _restart.UNDER: "0" * 64,
        _placement.LAUNCH: "/a/launch.json",
        PROFILES: "/a/profiles.yaml",
        "NO_COLOR": "1",
    }
    assert compared_variables(told) == {}


def test_k4opt_is_started_again_under_the_recipe_with_its_arguments_to_the_letter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the launcher empties the environment and the recipe sets another HOME: what was settled
    # for the command is named to the new process, which also learns that it runs under the
    # recipe, after the recipe ran (a recipe changes neither)
    home = tmp_path / "afs-home"
    home.mkdir()
    made, path = profile(
        tmp_path,
        f"export HOME={home}",
        f"export {_restart.UNDER}=forged {_placement.LAUNCH}=forged MARKER=made",
    )
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("EDITOR", "vi")  # a login shell's, which no job has
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setattr(_restart, "PYTHON", sys.executable)
    argv = ["optimize", "a study.yaml", "--output", "runs/$(Cluster)", "--on", "condor"]
    command = _restart.command(made, argv, path, tmp_path)
    assert command[-len(argv) - 4 :] == [sys.executable, "-P", "-m", "k4opt", *argv]
    show = (
        "import json, os, sys; print(json.dumps([sys.argv[1:], "
        "{k: os.environ.get(k) for k in ('HOME', 'EDITOR', 'XDG_CONFIG_HOME', 'MARKER', 'TERM', "
        f"{_restart.UNDER!r}, {_placement.LAUNCH!r})}}, os.getcwd()]))"
    )
    index = command.index("-P")
    probe = [*command[:index], "-c", show, *argv]
    done = subprocess.run(probe, capture_output=True, text=True, check=True)
    arguments, environment, cwd = json.loads(done.stdout)
    assert arguments == argv and cwd == str(tmp_path)
    assert environment == {
        "HOME": str(home),
        "EDITOR": None,
        "XDG_CONFIG_HOME": None,
        "MARKER": "made",
        "TERM": "xterm-256color",
        _restart.UNDER: made.recipe.sha256,
        _placement.LAUNCH: str(path),
    }
    assert (tmp_path / "ops" / "sessions" / f"recipe-{made.recipe.sha256[:16]}.sh").is_file()


def test_a_k4opt_under_its_recipe_does_not_start_again_and_another_recipe_s_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    made, path = profile(tmp_path, "export MARKER=made")
    started: list[Any] = []
    monkeypatch.setattr(os, "execv", lambda program, argv: started.append(argv))
    monkeypatch.setattr(_restart, "PYTHON", sys.executable)
    monkeypatch.setenv(_restart.UNDER, made.recipe.sha256)
    _restart.restart(made, ["evaluate", "s.yaml"], path, tmp_path)
    assert not started
    # the profiles file changed since: a second restart would hide that, and never end
    monkeypatch.setenv(_restart.UNDER, "0" * 64)
    with pytest.raises(ProfileError, match="is not the one this k4opt was started under"):
        _restart.restart(made, ["evaluate", "s.yaml"], path, tmp_path)
    assert not started
    monkeypatch.delenv(_restart.UNDER)
    _restart.restart(made, ["evaluate", "s.yaml"], path, tmp_path)
    (argv,) = started
    assert argv[-2:] == ["evaluate", "s.yaml"]


def test_a_recipe_that_fails_or_has_no_k4opt_is_said_before_anything_is_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[Any] = []
    monkeypatch.setattr(os, "execv", lambda program, argv: started.append(argv))
    failing, path = profile(tmp_path, "true", "source /nowhere/setup.sh")
    with pytest.raises(RunError, match="cannot be set up here: line 2 of the recipe failed"):
        _restart.restart(failing, ["evaluate", "s.yaml"], path, tmp_path)
    # a python without k4opt: the system's own, which the recipe leaves first on its PATH
    lonely, path = profile(tmp_path, "true")
    monkeypatch.setattr(_restart, "PYTHON", "python3")
    with pytest.raises(RunError, match="gives a python that cannot run k4opt"):
        _restart.restart(lonely, ["evaluate", "s.yaml"], path, tmp_path)
    assert not started


def test_the_restarted_coordinator_talks_to_the_htcondor_its_shell_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the restart empties the environment: a CONDOR_CONFIG of the shell was lost, and the
    # coordinator could talk to another schedd than the one its submission was checked with
    from k4opt.software.identity import compared_variables

    made, path = profile(tmp_path, "export MARKER=made")
    monkeypatch.setenv("CONDOR_CONFIG", "/afs/cern.ch/my/condor_config")
    monkeypatch.setenv("_CONDOR_SCHEDD_HOST", "bigbird99.cern.ch")
    import json

    from k4opt.execution.batch import htcondor

    command = _restart.command(made, ["evaluate", "s.yaml"], path, tmp_path)
    (given,) = [each for each in command if each.startswith(f"{htcondor.CLIENT_SETTINGS}=")]
    settings = json.loads(given.partition("=")[2])
    assert settings == {
        "CONDOR_CONFIG": "/afs/cern.ch/my/condor_config",
        "_CONDOR_SCHEDD_HOST": "bigbird99.cern.ch",
    }
    # the restarted k4opt's helper is given them, and nothing compares them as software
    monkeypatch.delenv("CONDOR_CONFIG")
    monkeypatch.delenv("_CONDOR_SCHEDD_HOST")
    monkeypatch.setenv(htcondor.CLIENT_SETTINGS, json.dumps(settings))
    assert htcondor.helper_environment()["CONDOR_CONFIG"] == "/afs/cern.ch/my/condor_config"
    told = {htcondor.CLIENT_SETTINGS: json.dumps(settings), "MARKER": "made"}
    assert compared_variables(told) == {"MARKER": "made"}


def test_the_restarted_coordinator_still_reaches_the_slurm_a_study_left_jobs_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a study started on Slurm (its commands from a module, a site's SLURM_CONF) and resumed on
    # HTCondor: the restart kept HTCondor's client alone, and the jobs the study left on Slurm
    # could not be removed from the restarted coordinator, whose PATH has no Slurm
    import json
    import stat

    from k4opt.execution.batch import slurm

    bin_ = tmp_path / "modules" / "slurm" / "bin"
    bin_.mkdir(parents=True)
    (bin_ / "sbatch").write_text("#!/bin/sh\n")
    (bin_ / "sbatch").chmod(stat.S_IRWXU)
    monkeypatch.setenv("PATH", f"{bin_}:/usr/bin:/bin")
    monkeypatch.setenv("SLURM_CONF", "/etc/slurm/site.conf")
    monkeypatch.setenv("CONDOR_CONFIG", "/afs/cern.ch/my/condor_config")
    monkeypatch.delenv(slurm.CLIENT, raising=False)
    made, path = profile(tmp_path, "export MARKER=made")  # an HTCondor profile
    command = _restart.command(made, ["optimize", "s.yaml", "--resume"], path, tmp_path)
    (given,) = [each for each in command if each.startswith(f"{slurm.CLIENT}=")]
    assert json.loads(given.partition("=")[2]) == {
        "commands": os.path.realpath(bin_),
        "SLURM_CONF": "/etc/slurm/site.conf",
    }
    assert any(each.startswith("K4OPT_HTCONDOR_CLIENT=") for each in command)
