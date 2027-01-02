"""Running a k4run job from a copy of its directory, and its dry run (the fake k4run of
``tests/support/fake_stack``, a real process)."""

from __future__ import annotations

import json
import stat
import sys
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from k4opt.k4run import K4runError, dry_run, job_files, reconstruct
from k4opt.k4run.run import _key_options, _stage
from k4opt.xmlio import Edit, identity
from tests.support.stack import install_k4run


@pytest.fixture
def job(tmp_path: Path) -> Iterator[Path]:
    """A job's directory, read-only as on CVMFS: its options file and a settings file it reads
    relative to where it runs."""
    directory = tmp_path / "CLDConfig"
    (directory / "PandoraSettingsCLD").mkdir(parents=True)
    (directory / "CLDReconstruction.py").write_text("# the job\n")
    (directory / "PandoraSettingsCLD" / "Likelihood.xml").write_text("<data/>\n")
    for path in (directory / "PandoraSettingsCLD", directory):
        for file in path.iterdir():
            if file.is_file():
                file.chmod(stat.S_IRUSR)
        path.chmod(stat.S_IRUSR | stat.S_IXUSR)
    yield directory
    for path in (directory, directory / "PandoraSettingsCLD"):
        path.chmod(stat.S_IRWXU)


@pytest.fixture
def sim(tmp_path: Path) -> Path:
    path = tmp_path / "sim.edm4hep.root"
    path.write_text(json.dumps({"events": [[1], [2], [3]]}))
    return path


def run(job: Path, sim: Path, workdir: Path, seed: int | None = None, **options: Any) -> Any:
    return reconstruct(
        files=[job / "CLDReconstruction.py"],
        directory=job,
        compact=Path("/geo/CLD.xml"),
        input_file=sim,
        workdir=workdir,
        options={"options": "CLDReconstruction.py", "directory": str(job), **options},
        seed=seed,
    )


def test_the_job_runs_from_a_writable_copy_of_its_directory_and_keeps_its_files(
    monkeypatch: pytest.MonkeyPatch, job: Path, sim: Path, tmp_path: Path
) -> None:
    install_k4run(monkeypatch, write={"histograms.root": "h"})
    workdir = tmp_path / "reconstruction"
    done = run(job, sim, workdir, cms=91)
    assert done.error is None
    assert done.cwd == workdir / "job"
    assert (workdir / "job" / "PandoraSettingsCLD" / "Likelihood.xml").read_text() == "<data/>\n"
    assert (workdir / "job" / "histograms.root").is_file()  # what the job writes stays there
    assert sorted(done.files) == [
        "command",
        "edm4hep",
        "joboptions",
        "options",
        "stderr",
        "stdout",
    ]
    assert done.output.read_text() == sim.read_text()
    assert done.argv[1:3] == ("CLDReconstruction.py", str(workdir / "k4opt.opts.py"))
    assert "--cms=91" in done.argv
    command = json.loads((workdir / "k4run.json").read_text())
    assert command["cwd"] == str(workdir / "job") and command["returncode"] == 0
    assert "DUMPFILE" in (workdir / "k4opt.opts.py").read_text()


def test_a_job_without_a_directory_runs_its_files_by_their_absolute_path(
    monkeypatch: pytest.MonkeyPatch, sim: Path, tmp_path: Path
) -> None:
    install_k4run(monkeypatch)
    options = tmp_path / "job.py"
    options.write_text("# the job\n")
    done = reconstruct(
        files=[options],
        directory=None,
        compact=Path("/geo/CLD.xml"),
        input_file=sim,
        workdir=tmp_path / "reco",
        options={"options": "job.py"},
    )
    assert done.error is None
    assert done.argv[1] == str(options)
    assert list((tmp_path / "reco" / "job").iterdir()) == []


def test_a_job_that_read_another_geometry_fails_saying_what_it_read(
    monkeypatch: pytest.MonkeyPatch, job: Path, sim: Path, tmp_path: Path
) -> None:
    install_k4run(monkeypatch)
    # the job's own --compactFile is not given: its default is what it read
    done = run(job, sim, tmp_path / "reco", geometry="outputBasename")
    assert done.error is not None
    assert "GeoSvc.detectors is ['/default/CLD_o2_v07.xml']" in done.error
    assert "that k4opt passed as --outputBasename" in done.error
    assert run(job, sim, tmp_path / "reco2", geometry="compactFile").error is None


@pytest.mark.parametrize(
    ("told", "message"),
    [
        ({"exit": 3, "stderr": "Pandora: cannot open settings\n"}, "k4run exited with status 3"),
        ({"no_output": True}, "k4run finished but wrote no events.edm4hep.root"),
        ({"no_dump": True}, "k4run finished but its resolved options cannot be read"),
        ({"input": ["/elsewhere.root"]}, "IOSvc.Input is ['/elsewhere.root']"),
    ],
)
def test_a_job_that_fails_says_why(
    monkeypatch: pytest.MonkeyPatch,
    job: Path,
    sim: Path,
    tmp_path: Path,
    told: dict[str, Any],
    message: str,
) -> None:
    install_k4run(monkeypatch, **told)
    done = run(job, sim, tmp_path / "reco")
    assert done.error is not None and message in done.error
    assert not done.infrastructure  # the job's, as it would be again: never evaluated again
    if "stderr" in told:
        assert "Pandora: cannot open settings" in done.error
    assert "stdout" in done.files and "command" in done.files


def test_the_error_of_an_algorithm_is_told_and_not_what_root_misses(
    monkeypatch: pytest.MonkeyPatch, job: Path, sim: Path, tmp_path: Path
) -> None:
    noise = (
        "Error in cling::AutoLoadingVisitor::InsertIntoAutoLoadingState:\n   Missing a.h\n   x\n"
    )
    said = "Digitiser            ERROR Cannot open a.root: podio threw an exception\n"
    follows = (
        "Digitiser            FATAL UNKNOWN Exception is caught\n"
        "Digitiser            ERROR Standard std::exception is caught\n"
        "ApplicationMgr       ERROR Application Manager Terminated with error code 1\n"
    )
    install_k4run(monkeypatch, exit=1, stderr=f"{noise * 9}a warning\n", stdout=said + follows)
    done = run(job, sim, tmp_path / "reco")
    assert done.error is not None and done.error.startswith("k4run exited with status 1 (logs in ")
    assert done.error.splitlines()[1:] == ["a warning", said.strip()]


def test_a_job_that_runs_too_long_is_killed(
    monkeypatch: pytest.MonkeyPatch, job: Path, sim: Path, tmp_path: Path
) -> None:
    install_k4run(monkeypatch, sleep=30)
    done = reconstruct(
        files=[job / "CLDReconstruction.py"],
        directory=job,
        compact=Path("/geo/CLD.xml"),
        input_file=sim,
        workdir=tmp_path / "reco",
        options={"options": "CLDReconstruction.py", "directory": str(job)},
        timeout=0.5,
    )
    assert done.returncode is None
    assert (
        done.error is not None and "k4run ran longer than the reconstruction's 0.5 s" in done.error
    )


def test_an_existing_directory_or_a_bad_timeout_is_refused(
    monkeypatch: pytest.MonkeyPatch, job: Path, sim: Path, tmp_path: Path
) -> None:
    install_k4run(monkeypatch)
    (tmp_path / "reco").mkdir()
    with pytest.raises(K4runError, match="already exists; use a new directory"):
        run(job, sim, tmp_path / "reco")
    with pytest.raises(K4runError, match="timeout must be a positive number"):
        reconstruct(
            files=[job / "CLDReconstruction.py"],
            directory=job,
            compact=Path("/g.xml"),
            input_file=sim,
            workdir=tmp_path / "other",
            options={"options": "CLDReconstruction.py", "directory": str(job)},
            timeout=0,
        )


def test_a_dry_run_says_which_argument_the_job_does_not_take(
    monkeypatch: pytest.MonkeyPatch, job: Path, tmp_path: Path
) -> None:
    options = {"options": "CLDReconstruction.py", "directory": str(job), "cms": 92}
    install_k4run(monkeypatch)
    files = [job / "CLDReconstruction.py"]
    common = {"files": files, "directory": job, "compact": Path("/g.xml"), "options": options}
    assert dry_run(workdir=tmp_path / "a", **common) is None
    install_k4run(monkeypatch, refuse="argument --cms: invalid choice: '92'")
    assert dry_run(workdir=tmp_path / "b", **common) == (
        "the job does not take its arguments: k4run: error: argument --cms: invalid choice: '92'"
    )
    install_k4run(monkeypatch, refuse="unrecognized arguments: --IOSvc.Output=/x")
    said = dry_run(workdir=tmp_path / "c", **common)
    assert said is not None and "the job does not use k4FWCore's IOSvc" in said


@pytest.mark.parametrize(
    ("ending", "answer"),
    [
        ("kill -KILL $$", None),  # killed from outside (the kernel, out of memory): no answer
        ("kill -TERM $$", None),
        ("exec sleep 30", None),  # out of its time: no answer either
        ("kill -SEGV $$", "fail to run"),  # it crashed on what it was given: its own
        ("exit 1", "fail to run"),
    ],
)
def test_a_dry_run_ended_from_outside_is_no_answer_of_the_job(
    job: Path, tmp_path: Path, ending: str, answer: str | None
) -> None:
    # a job's options that fail reject the candidate, and are kept for every candidate that sets
    # the same: a dry run the machine ended said nothing, and is raised, kept nowhere
    k4run = tmp_path / "k4run"
    k4run.write_text(f"#!/bin/sh\n{ending}\n")
    k4run.chmod(0o755)
    options = {"options": "CLDReconstruction.py", "directory": str(job)}
    common = {
        "files": [job / "CLDReconstruction.py"],
        "directory": job,
        "compact": Path("/g.xml"),
        "options": options,
        "executable": k4run,
        "timeout": 2,
    }
    if answer is None:
        with pytest.raises(OSError, match=r"SIG|longer than"):
            dry_run(workdir=tmp_path / "a", **common)
    else:
        said = dry_run(workdir=tmp_path / "a", **common)
        assert said is not None and answer in said


def test_dry_runs_that_share_a_placeholder_write_it_once(tmp_path: Path, job: Path) -> None:
    from k4opt.k4run.run import _placeholder_options

    placeholder = tmp_path / "placeholder.edm4hep.root"
    assert "root_io.Writer" in _placeholder_options(placeholder)
    placeholder.write_text("written")
    assert "root_io" not in _placeholder_options(placeholder)


def test_a_key_of_a_map_is_set_by_k4opt_s_options_file_and_must_be_held(
    monkeypatch: pytest.MonkeyPatch, job: Path, sim: Path, tmp_path: Path
) -> None:
    key = {"Pandora.Parameters[Cut]": 2.0}
    install_k4run(monkeypatch)
    done = run(job, sim, tmp_path / "a", **key)
    assert done.error is None, done.error
    assert not any("Cut" in argument for argument in done.argv)  # no argument of the job
    written = done.files["options"].read_text()
    assert "_set('Pandora', 'Parameters', 'Cut', 2.0)" in written
    assert "DUMPFILE" in written
    install_k4run(monkeypatch, keep_maps=True)  # a job that sets its map again
    said = run(job, sim, tmp_path / "b", **key).error
    assert said is not None and "Pandora.Parameters[Cut] is nothing, not 2.0" in said


def test_the_stage_s_seed_is_given_to_the_job_s_random_numbers_and_must_be_held(
    monkeypatch: pytest.MonkeyPatch, job: Path, sim: Path, tmp_path: Path
) -> None:
    install_k4run(monkeypatch)
    done = run(job, sim, tmp_path / "a", seed=7)
    assert done.error is None, done.error
    written = done.files["options"].read_text()
    assert '("RndmGenSvc.Engine").Seeds = [7]' in written  # whichever engine the job has
    assert "UniqueIDGenSvc().Seed = 7" in written and "DUMPFILE" in written
    assert not any("Seed" in argument for argument in done.argv)  # no argument of the job
    assert "Seed" not in run(job, sim, tmp_path / "b").files["options"].read_text()  # its own
    install_k4run(monkeypatch, keep_seed=True)  # a job that seeds its random numbers itself
    said = run(job, sim, tmp_path / "c", seed=7).error
    assert (
        said is not None and "RndmGenSvc.Engine.Seeds is nothing, not the stage's seed [7]" in said
    )
    files = [job / "CLDReconstruction.py"]
    options = {"options": "CLDReconstruction.py", "directory": str(job)}
    workdir = tmp_path / "dry"
    assert (
        dry_run(
            files=files,
            directory=job,
            compact=Path("/g.xml"),
            options=options,
            workdir=workdir,
            seed=7,
        )
        is None
    )
    assert "UniqueIDGenSvc().Seed = 7" in (workdir / "k4opt.opts.py").read_text()


def test_a_dry_run_sets_the_keys_of_maps_too(
    monkeypatch: pytest.MonkeyPatch, job: Path, tmp_path: Path
) -> None:
    options = {
        "options": "CLDReconstruction.py",
        "directory": str(job),
        "Pandora.Parameters[Cut]": 2.0,
    }
    install_k4run(monkeypatch)
    files = [job / "CLDReconstruction.py"]
    workdir = tmp_path / "a"
    said = dry_run(
        files=files, directory=job, compact=Path("/g.xml"), options=options, workdir=workdir
    )
    assert said is None
    assert "_set('Pandora', 'Parameters', 'Cut'" in (workdir / "k4opt.opts.py").read_text()


def test_two_keys_of_one_map_are_both_set_and_checked(
    monkeypatch: pytest.MonkeyPatch, job: Path, sim: Path, tmp_path: Path
) -> None:
    install_k4run(monkeypatch)
    keys = {"Pandora.Parameters[Cut]": 2.0, "Pandora.Parameters[Layers]": [41, 100]}
    done = run(job, sim, tmp_path / "a", **keys)
    assert done.error is None, done.error


class Component:
    """A configured component of a job, as Gaudi's ``allConfigurables`` holds it."""

    def __init__(self, **properties: Any) -> None:
        self.__dict__.update(properties)

    def getProperties(self) -> dict[str, Any]:  # noqa: N802  # as Gaudi names it
        return self.__dict__

    def getType(self) -> str:  # noqa: N802
        return "Processor"


def configure(
    monkeypatch: pytest.MonkeyPatch, component: Component, declares: str = "", **options: Any
) -> None:
    """Run what k4opt's options file adds for ``options`` in a job that has ``component``,
    ``Pandora``, whose ``Map`` is of the C++ type ``declares``, if Gaudi says it."""
    database = types.ModuleType("GaudiConfig2._db")
    entry = {"properties": {"Map": (declares, {})}} if declares else {"properties": {}}
    database._DB = {"Processor": entry}  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "GaudiConfig2", types.ModuleType("GaudiConfig2"))
    monkeypatch.setitem(sys.modules, "GaudiConfig2._db", database)
    gaudi = types.ModuleType("Gaudi")
    configuration = types.ModuleType("Gaudi.Configuration")
    configuration.allConfigurables = {"Pandora": component}  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "Gaudi", gaudi)
    monkeypatch.setitem(sys.modules, "Gaudi.Configuration", configuration)
    exec(_key_options(options), {})


def test_k4opt_s_options_file_changes_the_keys_it_sets_and_no_other(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    held = {"Cut": ["0.5"], "Layers": ["1"], "Other": ["x"]}
    configure(
        monkeypatch,
        Component(Parameters=held),
        **{"Pandora.Parameters[Cut]": 2.0, "Pandora.Parameters[Layers]": [41, 100]},
    )
    assert held == {"Cut": ["2.0"], "Layers": ["41", "100"], "Other": ["x"]}


@pytest.mark.parametrize(
    ("option", "properties", "says"),
    [
        ("Other.Parameters[Cut]", {}, "the job has no component Other; close: []"),
        (
            "Pandora.ParameterMap[Cut]",
            {"Parameters": {"Cut": ["1"]}, "OutputLevel": 3},
            "Pandora has no map property ParameterMap; close: ['Parameters']",
        ),
        ("Pandora.OutputLevel[Cut]", {"OutputLevel": 3}, "no map property OutputLevel"),
        (
            "Pandora.Parameters[Cutt]",
            {"Parameters": {"Cut": ["1"]}},
            "Pandora.Parameters has no key Cutt; close: ['Cut']",
        ),
        ("Pandora.Map[Cut]", {"Map": {"Cut": "text"}}, "holds 'text', and Gaudi does not say"),
        ("Pandora.Map[Cut]", {"Map": {"Cut": True}}, "holds True, and Gaudi does not say"),
        ("Pandora.Map[Cut]", {"Map": {"Cut": 1.5}}, "holds 1.5, and Gaudi does not say"),
        ("Pandora.Map[Cut]", {"Map": {"Cut": [1, 2]}}, "holds [1, 2], and Gaudi does not say"),
    ],
)
def test_what_k4opt_s_options_file_cannot_set_stops_the_job_saying_why(
    monkeypatch: pytest.MonkeyPatch, option: str, properties: dict[str, Any], says: str
) -> None:
    before = repr(properties)
    with pytest.raises(SystemExit) as stopped:
        configure(monkeypatch, Component(**properties), **{option: "2"})
    assert says in str(stopped.value)
    assert repr(properties) == before  # nothing was coerced


def of(held: str) -> str:
    """The type of a map of ``held`` as Gaudi's database writes it."""
    pairs = f"std::allocator<std::pair<std::string const,{held}> >"
    return f"std::map<std::string,{held},std::less<std::string>,{pairs} >"


NUMBERS = "std::vector<float,std::allocator<float> >"


@pytest.mark.parametrize(
    ("held", "old", "value", "new"),
    [
        ("double", 1, 0.5, 0.5),  # the type decides, not that the job wrote 1
        ("double", 1.5, 2, 2.0),
        ("int", 1, 3, 3),
        ("unsigned int", 1, 3.0, 3),
        ("int", 1, -(2**31), -(2**31)),
        ("long long", 1, 2**63 - 1, 2**63 - 1),
        ("std::uint8_t", 1, 255, 255),
        ("float", 1.0, 0.1, 0.1),
        ("float", 1.0, 1e30, 1e30),
        ("float", 1.0, 0.0, 0.0),
        ("double", 1.0, 1e-50, 1e-50),
        ("bool", True, False, False),
        ("std::string", "a", "b", "b"),
        ("std::string", "0.5", 0.25, "0.25"),
        (NUMBERS, [-1, 2.5], [-0.5, 10], [-0.5, 10.0]),
        (NUMBERS, [], 3, [3.0]),
        ("std::vector<std::string,std::allocator<std::string> >", ["1"], [41, 0.5], ["41", "0.5"]),
    ],
)
def test_a_key_is_set_to_what_the_type_of_its_map_holds(
    monkeypatch: pytest.MonkeyPatch, held: str, old: Any, value: Any, new: Any
) -> None:
    entries = {"Key": old, "Other": old}
    configure(monkeypatch, Component(Map=entries), of(held), **{"Pandora.Map[Key]": value})
    assert repr(entries) == repr({"Key": new, "Other": old})


@pytest.mark.parametrize(
    ("held", "value", "says"),
    [
        ("int", 2.5, "Pandora.Map[Key] takes one int, not 2.5"),
        ("int", "2", "takes one int, not '2'"),
        ("unsigned int", -1, "takes one unsigned int, not -1"),
        ("double", True, "takes one double, not True"),
        ("double", 2**53 + 1, "takes one double, not 9007199254740993"),
        ("float", 2**24 + 1, "takes one float, not 16777217"),
        ("float", 2.0**24 + 1, "takes one float, not 16777217.0"),
        ("float", 1e100, "takes one float, not 1e+100"),
        ("float", 1e-50, "takes one float, not 1e-50"),
        ("float", 1e-42, "takes one float, not 1e-42"),  # held, but not to its precision
        ("double", 10**400, "takes one double, not 1000"),
        ("short", 2**15, "takes one short, not 32768"),
        ("unsigned short", 2**16, "not 65536"),
        ("int", 2**31, "not 2147483648"),
        ("int", -(2**31) - 1, "not -2147483649"),
        ("long unsigned int", 2**64, "not 18446744073709551616"),
        ("std::uint8_t", 256, "takes one std::uint8_t, not 256"),
        ("std::int32_t", 2**31, "not 2147483648"),
        ("std::size_t", -1, "takes one std::size_t, not -1"),
        ("double", [1.0], "takes one double, not [1.0]"),
        ("bool", "false", "takes one bool, not 'false'"),
        ("bool", 0, "takes one bool, not 0"),
        ("std::string", True, "not True (write a boolean as the text"),
        (NUMBERS, [1.0, "2"], "takes a list of float, not [1.0, '2']"),
        ("Gaudi::Histo1DDef", 1, "takes one Gaudi::Histo1DDef, not 1"),
    ],
)
def test_a_value_the_type_of_a_map_does_not_hold_exactly_stops_the_job(
    monkeypatch: pytest.MonkeyPatch, held: str, value: Any, says: str
) -> None:
    entries = {"Key": "old"}
    with pytest.raises(SystemExit) as stopped:
        configure(monkeypatch, Component(Map=entries), of(held), **{"Pandora.Map[Key]": value})
    assert says in str(stopped.value)
    assert entries == {"Key": "old"}


def test_an_empty_list_of_a_type_k4opt_does_not_know_is_not_taken_for_texts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    held = "std::vector<std::pair<float,float>,std::allocator<std::pair<float,float> > >"
    entries: dict[str, Any] = {"Key": []}
    with pytest.raises(SystemExit) as stopped:
        configure(monkeypatch, Component(Map=entries), of(held), **{"Pandora.Map[Key]": 1})
    assert "holds [], and k4opt does not know its type" in str(stopped.value)
    assert entries == {"Key": []}


def test_the_files_of_a_job_s_directory_are_listed_by_their_relative_path(job: Path) -> None:
    assert list(job_files(job)) == ["CLDReconstruction.py", "PandoraSettingsCLD/Likelihood.xml"]


def test_directories_that_hold_only_what_python_leaves(tmp_path: Path) -> None:
    config = tmp_path / "config"
    for name in ("reco.py", "tools/old/__pycache__/a.pyc", "__pycache__/reco.pyc", "maps/a.txt"):
        (config / name).parent.mkdir(parents=True, exist_ok=True)
        (config / name).touch()
    assert list(job_files(config)) == ["maps/a.txt", "reco.py"]
    copy = _stage(tmp_path / "work", config)
    assert sorted(path.name for path in copy.iterdir()) == ["maps", "reco.py"]


def test_a_link_to_a_directory_it_lies_in_is_refused_and_one_elsewhere_is_followed(
    tmp_path: Path,
) -> None:
    config, elsewhere = tmp_path / "config", tmp_path / "elsewhere"
    config.mkdir()
    elsewhere.mkdir()
    (config / "reco.py").write_text("# the job\n")
    (elsewhere / "map.root").write_text("map")
    (config / "maps").symlink_to(elsewhere)  # a directory outside the job's: its files count
    assert list(job_files(config)) == ["maps/map.root", "reco.py"]
    (config / "loop").symlink_to(".")
    with pytest.raises(K4runError, match="is a link to a directory it lies in"):
        job_files(config)
    (config / "loop").unlink()
    (elsewhere / "back").symlink_to(config)  # a cycle through the directory outside
    with pytest.raises(K4runError, match="maps/back is a link to a directory it lies in"):
        job_files(config)


def test_a_link_that_leads_nowhere_is_refused_as_a_copy_could_not_follow_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, sim: Path
) -> None:
    config = tmp_path / "config"
    config.mkdir()
    (config / "reco.py").write_text("# the job\n")
    (config / "gone").symlink_to(tmp_path / "nothing")
    with pytest.raises(K4runError, match=r"gone is a link to .*nothing, which does not exist"):
        job_files(config)
    (config / "gone").unlink()
    install_k4run(monkeypatch)
    # without it, the directory the listing accepts is the one the run copies
    done = reconstruct(
        files=[config / "reco.py"],
        directory=config,
        compact=Path("/g.xml"),
        input_file=sim,
        workdir=tmp_path / "reco",
        options={"options": "reco.py", "directory": str(config)},
    )
    assert done.error is None and sorted(job_files(done.cwd)) == ["reco.py"]


SETTINGS = "PandoraSettingsCLD/Settings.xml"
CUT = "/pandora/algorithm/Cut"


@pytest.fixture
def settled(tmp_path: Path) -> Iterator[Path]:
    """A job's directory, read-only as on CVMFS, holding XML settings that the job reads."""
    directory = tmp_path / "Settled"
    (directory / "PandoraSettingsCLD").mkdir(parents=True)
    (directory / "CLDReconstruction.py").write_text("# the job\n")
    xml = '<pandora>\n  <algorithm type = "A">\n    <Cut>1.5</Cut>\n  </algorithm>\n</pandora>\n'
    (directory / SETTINGS).write_text(xml)
    for path in (directory / "PandoraSettingsCLD", directory):
        for file in path.iterdir():
            if file.is_file():
                file.chmod(stat.S_IRUSR)
        path.chmod(stat.S_IRUSR | stat.S_IXUSR)
    yield directory
    for path in (directory, directory / "PandoraSettingsCLD"):
        path.chmod(stat.S_IRWXU)


def run_edited(job: Path, sim: Path, workdir: Path, edits: list[Edit], **sources: Any) -> Any:
    return reconstruct(
        files=[job / "CLDReconstruction.py"],
        directory=job,
        compact=Path("/geo/CLD.xml"),
        input_file=sim,
        workdir=workdir,
        options={"options": "CLDReconstruction.py", "directory": str(job)},
        edits=edits,
        sources=sources.get("sources"),
    )


def test_the_job_reads_its_values_from_its_edited_copy_and_the_source_stays(
    monkeypatch: pytest.MonkeyPatch, settled: Path, sim: Path, tmp_path: Path
) -> None:
    install_k4run(monkeypatch, read=[SETTINGS])
    before = (settled / SETTINGS).read_bytes()
    first = run_edited(settled, sim, tmp_path / "a", [Edit(SETTINGS, CUT, "2.75")])
    second = run_edited(settled, sim, tmp_path / "b", [Edit(SETTINGS, CUT, "0.5")])
    assert first.error is None and second.error is None
    assert (settled / SETTINGS).read_bytes() == before  # never written, though writable for none
    assert "<Cut>2.75</Cut>" in (tmp_path / "a" / "job" / SETTINGS).read_text()
    assert "<Cut>0.5</Cut>" in (tmp_path / "b" / "job" / SETTINGS).read_text()  # each its own
    assert "<Cut>2.75</Cut>" in (tmp_path / "a" / "k4run.stdout.log").read_text()  # as it ran
    (edit,) = first.edits
    assert edit.to_dict() == {
        "file": SETTINGS,
        "xpath": CUT,
        "location": "/pandora/algorithm/Cut",
        "attribute": None,
        "line": 3,
        "old_value": "1.5",
        "new_value": "2.75",
    }
    prepared = (tmp_path / "a" / "job" / SETTINGS).read_bytes()
    assert first.edited == {SETTINGS: {"source": identity(before), "prepared": identity(prepared)}}


def test_an_edit_that_cannot_be_made_fails_the_run_before_k4run_starts(
    monkeypatch: pytest.MonkeyPatch, settled: Path, sim: Path, tmp_path: Path
) -> None:
    install_k4run(monkeypatch)
    found = run_edited(settled, sim, tmp_path / "a", [Edit(SETTINGS, "//Nope", "1")])
    assert found.argv == () and found.edits == () and found.edited == {}
    assert "cannot prepare the reconstruction" in str(found.error)
    assert "'//Nope' selects nothing" in str(found.error)
    other = {SETTINGS: {"bytes": 1, "sha256": "0" * 64}}
    found = run_edited(settled, sim, tmp_path / "b", [Edit(SETTINGS, CUT, "1")], sources=other)
    assert "the copy is not the file that was identified" in str(found.error)
    assert found.argv == ()


def test_a_job_that_changes_a_file_k4opt_prepared_for_it_fails(
    monkeypatch: pytest.MonkeyPatch, settled: Path, sim: Path, tmp_path: Path
) -> None:
    install_k4run(monkeypatch, write={SETTINGS: "<pandora/>"})
    found = run_edited(settled, sim, tmp_path / "a", [Edit(SETTINGS, CUT, "2")])
    assert found.returncode == 0 and found.edits  # it ran, prepared as it should
    assert f"the job changed {SETTINGS}, which k4opt prepared for it" in str(found.error)


def test_a_dry_run_prepares_the_job_as_its_run_does(
    monkeypatch: pytest.MonkeyPatch, settled: Path, sim: Path, tmp_path: Path
) -> None:
    install_k4run(monkeypatch)
    options = {"options": "CLDReconstruction.py", "directory": str(settled)}
    edits = [Edit(SETTINGS, CUT, "3.0")]
    said = dry_run(
        files=[settled / "CLDReconstruction.py"],
        directory=settled,
        compact=Path("/geo/CLD.xml"),
        workdir=tmp_path / "dry",
        options=options,
        edits=edits,
    )
    assert said is None
    run_edited(settled, sim, tmp_path / "run", edits)
    for name in ("job/" + SETTINGS, "job/CLDReconstruction.py"):
        assert (tmp_path / "dry" / name).read_bytes() == (tmp_path / "run" / name).read_bytes()
    said = dry_run(
        files=[settled / "CLDReconstruction.py"],
        directory=settled,
        compact=Path("/geo/CLD.xml"),
        workdir=tmp_path / "bad",
        options=options,
        edits=[Edit(SETTINGS, "//Cut/@x", "1")],
    )
    assert said is not None and "cannot prepare the dry run" in said


def test_an_empty_directory_a_copy_would_hold_and_no_file_identifies_is_refused(
    tmp_path: Path,
) -> None:
    config = tmp_path / "config"
    (config / "output").mkdir(parents=True)
    (config / "reco.py").write_text("# the job\n")
    with pytest.raises(K4runError, match=r"output is an empty directory: a copy of .* holds it"):
        job_files(config)
    (config / "output" / ".keep").write_text("")
    assert list(job_files(config)) == ["output/.keep", "reco.py"]
    assert job_files(tmp_path / "config" / "output") == {".keep": config / "output" / ".keep"}
