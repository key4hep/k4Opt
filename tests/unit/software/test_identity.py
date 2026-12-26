"""What candidates run on: one build whatever place holds it, and every variable compared unless
it is known to be irrelevant."""

from __future__ import annotations

import json
import os
import pickle
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from k4opt.software import IGNORED, Build, Software, SoftwareError, System, compared_variables
from k4opt.software.identity import ELSEWHERE, PLACE, carried_variables, release_setups
from tests.support.software import (
    PLATFORM,
    RELEASE_PLATFORM,
    lcg_view,
    manifest,
    release_setup,
    republish,
)


def software(stack: Path | str | None = None, **variables: str) -> Software:
    """What a shell with only ``variables`` and ``KEY4HEP_STACK`` runs on."""
    return Software.now({**variables, **({} if stack is None else {"KEY4HEP_STACK": str(stack)})})


def test_an_lcg_view_is_identified_by_its_time_and_its_manifests(tmp_path: Path) -> None:
    view = lcg_view(tmp_path)
    build = Build.of(str(view))
    assert (build.kind, build.release, build.platform) == ("lcg", "devkey-head", PLATFORM)
    assert build.built == "Sat Nov  7 04:17:32 2026"
    assert build.label == "LCG devkey-head, built Sat Nov 7 04:17:32 2026"
    assert sorted(build.digests) == ["LCG_contrib", "LCG_externals", "setup"]
    assert all(build.digests.values())


def test_the_same_path_with_another_build_is_another_build(tmp_path: Path) -> None:
    view = lcg_view(tmp_path)
    before = software(view)
    republish(view)
    after = software(view)
    assert before.id != after.id
    assert before.differences(after) == [
        "the Key4hep build is LCG devkey-head, built Sat Nov 14 04:17:32 2026, not LCG "
        "devkey-head, built Sat Nov 7 04:17:32 2026"
    ]


@pytest.mark.parametrize("name", ["externals", "contrib"])
def test_a_manifest_alone_tells_two_builds_apart(tmp_path: Path, name: str) -> None:
    view = lcg_view(tmp_path)
    before = software(view)
    manifest(view, name).write_text("another build\n")
    (said,) = before.differences(software(view))
    assert said.endswith(f"is another one (other LCG_{name})")


def test_a_manifest_that_went_is_no_longer_the_same_build(tmp_path: Path) -> None:
    view = lcg_view(tmp_path)
    before = software(view)
    manifest(view).unlink()
    assert Build.of(str(view)).digests["LCG_externals"] is None
    assert before.id != software(view).id


def test_latest_is_the_weekday_it_points_to(tmp_path: Path) -> None:
    view = lcg_view(tmp_path)
    latest = view.parents[2] / "latest" / PLATFORM / "setup.sh"
    assert latest.is_file()
    assert Build.of(str(latest)) == Build.of(str(view))
    assert software(latest).id == software(view).id


def test_a_build_is_the_same_wherever_it_is(tmp_path: Path) -> None:
    here, there = lcg_view(tmp_path / "a"), lcg_view(tmp_path / "b")
    assert software(here).id == software(there).id


def test_a_stable_release_is_identified_by_its_date_and_its_setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup = release_setup(tmp_path / "releases", monkeypatch)
    build = Build.of(str(setup))
    # its own date, not the one its installation is named by
    assert (build.kind, build.release, build.platform) == (
        "release",
        "2026-04-08",
        RELEASE_PLATFORM,
    )
    assert (build.label, build.built) == ("release 2026-04-08", None)
    assert Build.from_dict(build.to_dict()) == build
    elsewhere = tmp_path / "setup.sh"  # the same file outside the releases is none
    elsewhere.write_bytes(setup.read_bytes())
    assert Build.of(str(elsewhere)).kind == "unrecognized"


def test_a_release_is_looked_for_among_the_releases_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup = release_setup(tmp_path / "releases", monkeypatch)
    release = Build.of(str(setup))
    assert release_setups(release) == [setup]
    for elsewhere in ("..", "../releases/2026-04-08", str(setup.parents[3]), "*", "", None):
        assert release_setups(replace(release, release=elsewhere)) == []
    assert release_setups(replace(release, platform="*")) == []


def test_any_other_stack_is_identified_by_the_content_of_its_setup(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    here, there = tmp_path / "a" / "setup.sh", tmp_path / "b" / "setup.sh"
    here.write_text("export A=1\n")
    there.write_text("export A=1\n")
    build = Build.of(str(here))
    assert (build.kind, build.label) == ("unrecognized", "unrecognized stack")
    assert build == Build.of(str(there))
    there.write_text("export A=2\n")
    assert build != Build.of(str(there))


def test_a_view_without_its_time_is_not_taken_for_one(tmp_path: Path) -> None:
    view = lcg_view(tmp_path)
    view.write_text("export A=1\n")
    assert Build.of(str(view)).kind == "unrecognized"


def test_a_stack_that_is_no_file_is_identified_by_its_text() -> None:
    first, second = Build.of("/stack/2026-10-20"), Build.of("/stack/2026-11-01")
    assert first.kind == "unrecognized" and list(first.digests) == ["text"]
    assert first != second


def test_no_stack_is_an_unrecognized_build_with_nothing_to_identify_it() -> None:
    assert Build.of(None) == Build.of("") == Build("unrecognized", None, None, None, {})


@pytest.mark.parametrize(
    "name",
    [
        "MARLIN_DLL",
        "GAUDI_PLUGIN_PATH",
        "LD_PRELOAD",
        "G4LEDATA",
        "MY_SCALE",
        "HOME",
        "TZ",
        "PATH",  # ROOT runs g++ through it, an evaluator any program
        "XDG_CONFIG_HOME",  # where matplotlib and others read their settings
        "GIT_DIR",
    ],
)
def test_every_variable_is_compared_by_its_digest_known_or_not(name: str) -> None:
    first, second = software(**{name: "one"}), software(**{name: "two"})
    assert first.id != second.id != software().id
    assert first.differences(second) == [f"the environment differs in {name}"]
    assert first.differences(software()) == [f"the environment differs in {name}"]
    assert "one" not in json.dumps(first.to_dict())  # kept as a digest: a value can be private


@pytest.mark.parametrize(
    "name",
    [
        "_",
        "OLDPWD",
        "COLUMNS",
        "SSH_CONNECTION",
        "XDG_RUNTIME_DIR",
        "INVOCATION_ID",
        "JOURNAL_STREAM",
        "PYTEST_CURRENT_TEST",
        "CPPYY_API_PATH",
        "CPPYY_NO_ROOT_FILTER",
        "XDG_SESSION_ID",
        "GIT_PAGER",
        "K4GEO",
        "TMUX",
        "TMUX_PANE",
        "TERM_PROGRAM_VERSION",
        "KITTY_WINDOW_ID",
        "EDITOR",
    ],
)
def test_a_variable_known_to_be_irrelevant_is_not_compared(name: str) -> None:
    assert software(**{name: "one"}).id == software(**{name: "two"}).id == software().id


@pytest.mark.parametrize(
    "name",
    [
        "ANTHROPIC_API_KEY",
        "HF_TOKEN",
        "DB_PASSWORD",
        "GITHUB_TOKEN",
        "client_secret",
        # where a machine keeps its own: a Kerberos cache, a grid proxy, a token's file
        "KRB5CCNAME",
        "X509_USER_PROXY",
        "X509_USER_CERT",
        "X509_USER_KEY",
        "BEARER_TOKEN_FILE",
    ],
)
def test_a_credential_is_not_compared_so_a_rotated_key_is_the_same_software(name: str) -> None:
    assert software(**{name: "sk-one-1234"}).id == software(**{name: "sk-two-5678"}).id
    assert software(**{name: "sk-one-1234"}).id == software().id


@pytest.mark.parametrize("name", ["TOKENIZER", "MAX_TOKENS", "PUBLIC_KEY", "KEY_PATH"])
def test_a_variable_whose_last_word_names_no_credential_is_compared(name: str) -> None:
    assert software(**{name: "one"}).id != software(**{name: "two"}).id


@pytest.mark.parametrize("name", ["OMP_NUM_THREADS", "MKL_NUM_THREADS", "PYTHON_CPU_COUNT"])
def test_how_many_threads_a_program_is_told_to_use_is_compared(name: str) -> None:
    assert software(**{name: "1"}).id != software(**{name: "4"}).id


def test_what_is_not_compared_is_carried_only_where_its_content_is() -> None:
    """Every list has its place here: a variable added to one is neither lost nor carried by
    accident."""
    irrelevant = {name.replace("*", "X"): "1" for name in IGNORED}
    of_the_place = {name.replace("*", "X"): "1" for name in PLACE}
    elsewhere = dict.fromkeys(ELSEWHERE, "/nowhere")
    secret = {"KRB5CCNAME": "FILE:/tmp/x", "HF_TOKEN": "x"}
    compared = {"MY_SCALE": "1.2", "LD_LIBRARY_PATH": "/lib"}
    shell = {**irrelevant, **of_the_place, **elsewhere, **secret, **compared}
    assert {"SLURM_X", "_CONDOR_X", "APPTAINER_X", "SINGULARITY_X"} == set(of_the_place)
    assert compared_variables(shell) == compared
    assert carried_variables(shell) == {**compared, **elsewhere}


def test_an_exported_shell_function_is_code_and_compared() -> None:
    # bash -c myhelper prints first in one, second in the other
    first = software(**{"BASH_FUNC_myhelper%%": "() {  printf first\n}"})
    second = software(**{"BASH_FUNC_myhelper%%": "() {  printf second\n}"})
    assert first.differences(second) == ["the environment differs in BASH_FUNC_myhelper%%"]


@pytest.mark.parametrize("name", ["USER", "LOGNAME", "HOSTNAME", "TMPDIR"])
def test_who_and_where_a_job_runs_is_not_compared(name: str) -> None:
    # a batch slot runs as a login of its own, or none: the same software all the same
    assert software(**{name: "one"}).id == software(**{name: "two"}).id == software().id


def test_what_a_listed_prefix_leaves_out_is_only_what_it_starts() -> None:
    assert "SSH_*" in IGNORED
    assert software(SSHFS_OPTIONS="one").id != software(SSHFS_OPTIONS="two").id


def test_a_value_that_is_no_text_is_still_a_value() -> None:
    undecodable = os.fsdecode(b"\xff")
    assert software(MY_SCALE=undecodable).id != software(MY_SCALE="?").id


def test_another_system_is_another_software(monkeypatch: pytest.MonkeyPatch) -> None:
    before = software()
    monkeypatch.setattr(
        "k4opt.software.identity.platform.libc_ver", lambda: ("glibc", "2.99"), raising=True
    )
    (said,) = before.differences(software())
    assert said.startswith("the system is ") and "glibc 2.99" in said


def test_the_system_says_only_what_it_knows(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing() -> dict[str, str]:
        raise OSError("no os-release")

    monkeypatch.setattr("k4opt.software.identity.platform.freedesktop_os_release", missing)
    monkeypatch.setattr("k4opt.software.identity.platform.libc_ver", lambda: ("", ""))
    monkeypatch.setattr("k4opt.software.identity.platform.machine", lambda: "")
    assert System.now() == System(None, None, None)
    assert System.now().label == "unknown"


def test_the_major_version_of_the_system_is_what_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    release = {"ID": "ubuntu", "VERSION_ID": "24.04"}
    monkeypatch.setattr("k4opt.software.identity.platform.freedesktop_os_release", lambda: release)
    assert System.now().os == "ubuntu 24"


def test_systems_of_one_platform_are_one_system(monkeypatch: pytest.MonkeyPatch) -> None:
    # lxplus runs RHEL 9, CERN's batch machines AlmaLinux 9: the same builds run on both (the
    # Key4hep build is named el9 by it), and every job was refused as on another system
    found = []
    for name, version in (("rhel", "9.9"), ("almalinux", "9.6"), ("rocky", "9.5")):
        release = {"ID": name, "VERSION_ID": version, "PLATFORM_ID": "platform:el9"}
        monkeypatch.setattr(
            "k4opt.software.identity.platform.freedesktop_os_release", lambda r=release: r
        )
        found.append(System.now().os)
    assert found == ["el9", "el9", "el9"]
    release = {"ID": "almalinux", "VERSION_ID": "10.0", "PLATFORM_ID": "platform:el10"}
    monkeypatch.setattr("k4opt.software.identity.platform.freedesktop_os_release", lambda: release)
    assert System.now().os == "el10"  # another major version: another system


def test_the_same_shell_has_no_differences_and_one_id(tmp_path: Path) -> None:
    view = lcg_view(tmp_path)
    first, second = software(view, A="1"), software(view, A="1")
    assert first.id == second.id and first.differences(second) == []


def test_it_reads_back_from_what_it_writes_and_crosses_to_a_worker(tmp_path: Path) -> None:
    written = software(lcg_view(tmp_path), MY_SCALE="1")
    data = json.loads(json.dumps(written.to_dict()))
    assert Software.from_dict(data) == written
    assert pickle.loads(pickle.dumps(written)) == written


def _tampered(key: str, value: Any, tmp_path: Path) -> dict[str, Any]:
    data = software(lcg_view(tmp_path), MY_SCALE="1").to_dict()
    return {**data, key: value}


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("id", "0" * 64, "is not that of its parts"),
        ("variables", {}, "is not that of its parts"),
        ("variables", {"MY_SCALE": "1"}, "neither digests by name nor one"),
        ("variables", [], "neither digests by name nor one"),
        ("build", None, "the build is not an object"),
        ("build", {"kind": "lcg"}, "the build is not an object"),
        ("system", {}, "the system is not an object"),
    ],
)
def test_what_is_not_software_is_refused(
    tmp_path: Path, key: str, value: Any, message: str
) -> None:
    with pytest.raises(SoftwareError, match=message):
        Software.from_dict(_tampered(key, value, tmp_path))


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("kind", "conda", "no kind of build"),
        ("release", 1, "is 1, not text"),
        ("digests", [], "not an object"),
        ("digests", {"setup": 1}, "is 1, not text"),
    ],
)
def test_what_is_not_a_build_is_refused(key: str, value: Any, message: str) -> None:
    data = {**Build.of(None).to_dict(), key: value}
    with pytest.raises(SoftwareError, match=message):
        Build.from_dict(data)


def test_a_path_into_the_copies_of_a_study_is_compared_without_where_they_are() -> None:
    def digests(output: str = "/eos/runs", **variables: str) -> dict[str, str]:
        given = {n: v.replace("@", f"{output}/.k4opt/snapshots/") for n, v in variables.items()}
        return dict(Software.now(given, []).variables)

    one, two, new = (f"@build-{digit * 16}" for digit in "012")
    given = {"PATH": f"{one}/bin:{two}/bin", "MINE": f"a={one}/x", "CLDCONFIG": f"{new}/CLDConfig"}
    first = digests(**given)
    assert digests("/tmp/other/runs", **given) == first
    # which build a variable leads to, and which comes first
    assert digests(**given | {"MINE": f"a={two}/x"})["MINE"] != first["MINE"]
    assert digests(**given | {"PATH": f"{two}/bin:{one}/bin"})["PATH"] != first["PATH"]
    # an edit in the workspace, or in a CLDConfig nothing else leads to: the files read say it
    edited = digests(**given | {"CLDCONFIG": f"@build-{'3' * 16}/CLDConfig"})
    assert edited == first != digests(**given | {"CLDCONFIG": f"{one}/CLDConfig"})
    before, after = (digests(MINE=f"@workspace-{digit * 16}/x") for digit in "01")
    assert before == after
