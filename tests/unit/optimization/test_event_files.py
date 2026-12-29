"""Studies of events that exist already (``simulation: {files: ...}``): every candidate of one level
reads the same events, each level and each check others, and nothing reads an event twice.

The files are the fake podio's. Each event holds one hit, whose cell is the event's number in the
whole dataset, so the lowest and the highest cell say which events an evaluator read."""

from __future__ import annotations

import io
import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt import event_files, xrootd
from k4opt.cli import main
from k4opt.execution import RunError, _where
from k4opt.optimization import (
    OptimizationError,
    _events,
    evaluate,
    load_results,
    load_study,
    optimize,
)
from k4opt.optimization._evaluate import preview
from k4opt.problem import CandidateError, parse_problem
from k4opt.record import RecordError
from k4opt.record.read import check_summary
from k4opt.software import readiness
from k4opt.software.readiness import requirements
from tests.support import stack
from tests.support.geometry import MINI_COMPACT, MINI_GEO

EVALUATOR = """
from k4opt.evaluation import Evaluator, Events, Setting

class Which(Evaluator):
    events = Events("simulation", hits="SimCalorimeterHit")
    metrics = {"first": "1", "last": "1", "count": "1", "score": "1"}
    outer: float = Setting(0.0)
    inner: float = Setting(0.0)

    def evaluate(self):
        cells = [hit.getCellID() for event in self.events for hit in event.hits]
        score = (self.outer - 1) ** 2 + (self.inner - 1) ** 2
        return {"first": min(cells), "last": max(cells), "count": len(set(cells)), "score": score}
"""
SCORE = {"evaluator": "which", "metric": "score", "direction": "minimize"}
OPTIMIZATION = {"parameters": {"outer": {"values": [1, 2, 3]}}, "strategy": {"name": "grid"}}
INNER = {
    "parameters": {"inner": {"values": [1, 2]}},
    "strategy": {"name": "grid"},
    "trials": 2,
    "objective": SCORE,
}


def write(path: Path, first: int, count: int, **more: Any) -> None:
    path.write_text(
        json.dumps({"events": [[cell] for cell in range(first, first + count)], **more})
    )


@pytest.fixture(autouse=True)
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A workspace that reads three files of four events."""
    stack.install(monkeypatch)
    monkeypatch.setenv("K4GEO", str(MINI_GEO))
    root = tmp_path / "w"
    (root / "events").mkdir(parents=True)
    (root / ".k4opt-root").touch()
    for number in range(3):
        write(root / "events" / f"zbb_{number}.root", 4 * number, 4, compact=MINI_COMPACT)
    (root / "which.py").write_text(EVALUATOR)
    problem = {
        "schema_version": "k4opt.problem/v1alpha1",
        "geometry": MINI_COMPACT,
        "parameters": {
            name: {"type": "continuous", "default": 1, "targets": {"evaluators": {"which": name}}}
            for name in ("outer", "inner")
        },
        "samples": {"zbb": {"simulation": {"files": "events/zbb_*.root"}}},
        "evaluators": {
            "which": {
                "implementation": "which.py:Which",
                "collections": {"hits": "ECalBarrelCollection"},
            }
        },
    }
    (root / "problem.yaml").write_text(yaml.safe_dump(problem, sort_keys=False))
    return root


def study(
    root: Path, events: Any = 3, inner: bool = False, sample: Any = None, **more: Any
) -> Path:
    """The file of a study of ``events``, with a level below or none, or of one candidate."""
    document = {
        "schema_version": "k4opt.study/v1alpha1",
        "title": "Which events",
        "description": "Which events are read.",
        "topics": ["test"],
        "problem": "problem.yaml",
        "events": events,
        **more,
    }
    if inner and "optimization" in more:
        document["optimization"] = {**more["optimization"], "inner": INNER}
    path = root / "study.yaml"
    path.write_text(yaml.safe_dump(document, sort_keys=False))
    return path


def edit(root: Path, **samples: Any) -> None:
    """Give the problem the ``samples``, each by its simulation, all measured by ``which``."""
    problem = yaml.safe_load((root / "problem.yaml").read_text())
    problem["samples"] = {name: {"simulation": stage} for name, stage in samples.items()}
    problem["evaluators"]["which"]["samples"] = list(samples)
    (root / "problem.yaml").write_text(yaml.safe_dump(problem, sort_keys=False))


def measured(summary: Any, sample: str = "zbb") -> tuple[int, int, int]:
    """The first and the last event a record says ``which`` read, and how many."""
    measurements = summary["samples"][sample]["evaluations"]["which"]["measurements"]
    found = {each["metric"]: int(each["value"]) for each in measurements}
    return found["first"], found["last"], found["count"]


def summary(directory: Path) -> Any:
    return json.loads((directory / "summary.json").read_text())


def test_each_replicate_reads_the_events_after_those_of_the_one_before(
    workspace: Path, tmp_path: Path
) -> None:
    one = load_study(study(workspace))
    read = []
    for replicate in range(4):
        out = tmp_path / str(replicate)
        assert evaluate(one, out, replicate=replicate).candidate.status == "valid"  # type: ignore[union-attr]
        read.append(measured(summary(out)))
    assert read == [(0, 2, 3), (3, 5, 3), (6, 8, 3), (9, 11, 3)]
    stage = summary(tmp_path / "1")["samples"]["zbb"]["stages"]["simulation"]
    files = {key: (Path(f["path"]).name, f["events"]) for key, f in stage["files"].items()}
    assert files == {"files[0]": ("zbb_0.root", [3, 4]), "files[1]": ("zbb_1.root", [0, 2])}
    assert stage["events_read"] == 3 and "seed" not in stage["definition"]
    with pytest.raises(
        OptimizationError,
        match=r"^events\.zbb: the study needs 15 events of its files \(5 times 3, each time "
        r"others\), which hold 12: ask for at most 2, or give more files$",
    ):
        evaluate(one, tmp_path / "4", replicate=4)


@pytest.mark.parametrize(
    ("workers", "stage"), [("inline", "simulation"), (2, "simulation"), (2, "reconstruction")]
)
def test_the_levels_of_a_study_and_its_check_read_other_events(
    workspace: Path, tmp_path: Path, workers: Any, stage: str
) -> None:
    if stage == "reconstruction":
        reconstructed(workspace)
    path = study(workspace, inner=True, optimization=OPTIMIZATION | {"objectives": [SCORE]})
    output = tmp_path / "s"
    results = optimize(load_study(path), output, workers=workers)
    assert [trial.status for trial in results.trials] == ["valid"] * 3
    for number in range(3):
        assert measured(summary(output / f"trial-{number:06d}")) == (3, 5, 3)
        assert measured(summary(output / f"inner/trial-{number:06d}/trial-000001")) == (0, 2, 3)
    # the events of a level are copied once, whatever reads them
    assert len(list(output.glob(f"**/{stage}/attempts/*/events.edm4hep.root"))) == 2
    load_results(output)  # each record holds up

    said, err, check = io.StringIO(), io.StringIO(), workspace / "check.yaml"
    argv = ["study", "check", str(output), "0", "--output", str(check)]
    assert main(argv, stdout=said, stderr=err) == 0, err.getvalue()
    stated = yaml.safe_load(check.read_text())["check"]
    assert (stated["events"], stated["files"]) == ({"zbb": 3}, {"zbb": 2})
    evaluate(load_study(check), tmp_path / "c")
    assert measured(summary(tmp_path / "c")) == (6, 8, 3)
    # nothing in check: that would let it read events of the study
    for changed, fewer in (({"replicate": 1}, 3), ({"events": {"zbb": 1}}, 1), ({"events": {}}, 1)):
        edited = yaml.safe_load(check.read_text()) | {"events": {"zbb": fewer}}
        (workspace / "edited.yaml").write_text(
            yaml.safe_dump(edited | {"check": edited["check"] | changed})
        )
        with pytest.raises(OptimizationError, match=r"what is in check:, .* changed since"):
            evaluate(load_study(workspace / "edited.yaml"), tmp_path / "edited")
    # with more events, it reads on in files the study never opened
    larger = yaml.safe_load(check.read_text()) | {"events": {"zbb": 4}}
    check.write_text(yaml.safe_dump(larger))
    evaluate(load_study(check), tmp_path / "d")
    assert measured(summary(tmp_path / "d")) == (8, 11, 4)
    # a file the study read is another one now
    write(workspace / "events" / "zbb_1.root", 100, 4, compact=MINI_COMPACT)
    with pytest.raises(OptimizationError, match="would not check the trial"):
        evaluate(load_study(check), tmp_path / "e")
    check.write_text(yaml.safe_dump(larger | {"events": {"zbb": 5}}))
    with pytest.raises(OptimizationError, match="needs 15 events of its files"):
        preview(load_study(check))


def test_a_study_resumes_with_the_files_it_read(workspace: Path, tmp_path: Path) -> None:
    path = study(workspace, optimization=OPTIMIZATION | {"objectives": [SCORE]})
    output = tmp_path / "s"
    optimize(load_study(path), output, trials=1)
    write(workspace / "events" / "zbb_9.root", 90, 4)  # after those it reads: nothing to it
    optimize(load_study(path), output, trials=2, resume=True)
    assert measured(summary(output / "trial-000001")) == (0, 2, 3)
    write(workspace / "events" / "zbb_.root", 50, 4, compact=MINI_COMPACT)  # before them
    with pytest.raises(OptimizationError, match=r"files\[0\]: .*zbb_\.root is not the file"):
        optimize(load_study(path), output, trials=3, resume=True)


def test_a_study_does_not_start_with_the_events_of_another_detector(
    workspace: Path, tmp_path: Path
) -> None:
    write(workspace / "events" / "zbb_1.root", 4, 4, compact="/x/CLD_o2_v07.xml")
    preview(load_study(study(workspace)))  # it does not read that file
    with pytest.raises(Exception, match=r"zbb_1\.root was simulated with /x/CLD_o2_v07\.xml, but"):
        preview(load_study(study(workspace, events=5)))
    said: list[str] = []
    write(workspace / "events" / "zbb_0.root", 0, 4)
    preview(load_study(study(workspace)), warn=said.append)
    assert "the files of zbb do not all say which detector they were simulated with" in str(said)


@pytest.mark.parametrize("first", [MINI_COMPACT, None])
def test_the_detector_of_every_run_of_a_file_is_looked_at(
    workspace: Path, first: str | None
) -> None:
    # as a file merged from the files of several simulations has them
    file, cvmfs = workspace / "events" / "zbb_0.root", f"/cvmfs/release/{MINI_COMPACT}"
    write(file, 0, 4, runs=[first, cvmfs, "/x/ALLEGRO_o1_v03.xml"])
    with pytest.raises(RunError, match=r"zbb_0\.root was simulated with /x/ALLEGRO_o1_v03\.xml"):
        preview(load_study(study(workspace)))
    for other, warned in (
        (None, "do not all say which detector"),
        (f"/s/geometry/{MINI_COMPACT}", "was simulated with /s/geometry/"),
    ):
        said: list[str] = []
        write(file, 0, 4, runs=[cvmfs, other])
        preview(load_study(study(workspace)), warn=said.append)
        assert warned in str(said)


def test_events_of_a_detector_that_may_be_a_changed_copy_are_warned_of(workspace: Path) -> None:
    # a trial's geometry has the name of the detector it changed
    for root, warned in (("/s/trial-000003/geometry", True), ("/cvmfs/release", False)):
        write(workspace / "events" / "zbb_0.root", 0, 4, compact=f"{root}/{MINI_COMPACT}")
        said: list[str] = []
        preview(load_study(study(workspace)), warn=said.append)
        assert ("may be a changed copy of det_v1.xml" in str(said)) is warned


def test_a_run_that_does_not_say_its_detector_hides_no_other_warning(workspace: Path) -> None:
    write(workspace / "events" / "zbb_0.root", 0, 4, runs=[None, f"/s/geometry/{MINI_COMPACT}"])
    said: list[str] = []
    preview(load_study(study(workspace)), warn=said.append)
    assert "do not all say which detector" in str(said)
    assert "was simulated with /s/geometry/" in str(said)


def test_the_files_of_events_are_identified_and_not_kept(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = study(workspace, optimization=OPTIMIZATION | {"objectives": [SCORE]})
    said: list[str] = []
    optimize(load_study(path), tmp_path / "s", trials=1, warn=said.append)
    assert not [warning for warning in said if "not kept" in warning]
    identity = json.loads((tmp_path / "s/study.json").read_text())
    file = workspace / "events" / "zbb_0.root"

    def check() -> tuple[str, str]:
        needed = requirements(tmp_path / "s", identity).requirements
        (found,) = [c for each in needed for c in each.checks if "holds events" in c.how]
        return found.state, found.how

    monkeypatch.setattr(readiness, "identity", lambda path: pytest.fail(f"{path} was read"))
    assert check()[0] == "not-checked" and "was not read again" in check()[1]
    file.write_text(file.read_text() + " ")
    assert check()[0] == "gone" and "changed" in check()[1]
    file.unlink()
    assert check()[0] == "gone" and "went" in check()[1]


def test_a_file_that_cannot_be_read_stops_a_study_before_it_starts(
    workspace: Path, tmp_path: Path
) -> None:
    write(workspace / "events" / "zbb_0.root", 0, 4, crash=True)
    path = study(workspace, optimization=OPTIMIZATION | {"objectives": [SCORE]})
    with pytest.raises(OptimizationError, match=r"zbb\.simulation\.files: .*zbb_0\.root cannot be"):
        optimize(load_study(path), tmp_path / "s")
    assert not (tmp_path / "s").exists()


def test_a_file_replaced_after_its_events_were_counted_stops_the_study(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    find = _events.find

    def late(*asked: Any) -> Any:
        found = find(*asked)
        write(workspace / "events" / "zbb_0.root", 50, 6, compact=MINI_COMPACT)
        return found

    monkeypatch.setattr(_events, "find", late)
    # replicate 1 would read events 0 to 3 of the next file, and a check of it, which counts six
    # events in this one, 2 to 5 of that
    with pytest.raises(RunError, match=r"zbb_0\.root changed while the session opened"):
        evaluate(load_study(study(workspace, events=4)), tmp_path / "a", replicate=1)


def test_samples_that_share_files_share_no_events_of_different_replicates(
    workspace: Path, tmp_path: Path
) -> None:
    files = "events/zbb_*.root"
    edit(workspace, few={"files": files}, many={"files": [files]})
    one = load_study(study(workspace, events={"few": 1, "many": 4}))
    evaluate(one, tmp_path / "a", replicate=1)
    read = summary(tmp_path / "a")
    assert (measured(read, "few"), measured(read, "many")) == ((4, 4, 1), (4, 7, 4))
    # one file, but not the same files: what one replicate sets aside is unknown to the other
    edit(workspace, few={"files": files}, many={"files": ["events/zbb_1.root", files]})
    one = load_study(study(workspace, events={"few": 2, "many": 2}))
    evaluate(one, tmp_path / "b")
    with pytest.raises(
        CandidateError, match=r"few and many both .* write the same `files` in both"
    ):
        evaluate(one, tmp_path / "c", replicate=2)


@pytest.mark.parametrize("other", ["events/zbb_*.root", "./events/zbb_*.root"])
def test_a_file_added_while_the_files_are_listed_is_in_all_samples_or_in_none(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, other: str
) -> None:
    find = _events.find

    def late(*asked: Any) -> Any:
        write(workspace / "events" / "zbb_.root", 50, 4, compact=MINI_COMPACT)  # before the others
        return find(*asked)

    monkeypatch.setattr(_events, "find", late)
    edit(workspace, one={"files": "events/zbb_*.root"}, two={"files": [other]})
    evaluate(load_study(study(workspace, events=4)), tmp_path / "a", replicate=1)
    read = summary(tmp_path / "a")
    assert measured(read, "one") == measured(read, "two") == (4, 7, 4)


def test_a_file_the_caller_supplies_wins(workspace: Path, tmp_path: Path) -> None:
    shutil.rmtree(workspace / "events")
    write(tmp_path / "mine.root", 70, 3)
    given = {"zbb/simulation": tmp_path / "mine.root"}
    evaluate(load_study(study(workspace)), tmp_path / "a", inputs=given)
    assert measured(summary(tmp_path / "a")) == (70, 72, 3)


def test_levels_that_read_one_file_read_other_events_of_it(workspace: Path, tmp_path: Path) -> None:
    path = study(
        workspace, events=2, inner=True, optimization=OPTIMIZATION | {"objectives": [SCORE]}
    )
    optimize(load_study(path), tmp_path / "s")
    assert measured(summary(tmp_path / "s/inner/trial-000000/trial-000000")) == (0, 1, 2)
    assert measured(summary(tmp_path / "s/trial-000000")) == (2, 3, 2)


def test_copying_events_counts_as_no_program_of_the_stack(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_where, "usable_memory", lambda: 1 << 30)
    said: list[str] = []
    evaluate(load_study(study(workspace)), tmp_path / "a", workers=2, warn=said.append)
    assert not [warning for warning in said if "programs of the stack" in warning]


def simulation(directory: Path) -> Any:
    return summary(directory)["samples"]["zbb"]["stages"]["simulation"]


def test_another_study_reuses_the_events_only_if_they_are_the_same(
    workspace: Path, tmp_path: Path
) -> None:
    path = study(workspace, events=2)
    evaluate(load_study(path), tmp_path / "a", replicate=2)
    said: list[str] = []
    evaluate(
        load_study(path), tmp_path / "b", replicate=2, reuse=[tmp_path / "a"], warn=said.append
    )
    assert simulation(tmp_path / "b")["reused"]["run_dir"] == str(tmp_path / "a")
    assert not [each for each in said if "reused" in each]
    # one event fewer before them: the same replicate reads others of the same file
    write(workspace / "events" / "zbb_0.root", 0, 3, compact=MINI_COMPACT)
    evaluate(load_study(path), tmp_path / "c", replicate=2, reuse=[tmp_path / "a"])
    assert "reused" not in simulation(tmp_path / "c")
    before, now = (simulation(tmp_path / name)["files"]["files[1]"] for name in "ac")
    assert before["sha256"] == now["sha256"]
    assert (before["events"], now["events"]) == ([0, 2], [1, 3])
    assert (measured(summary(tmp_path / "a")), measured(summary(tmp_path / "c"))) == (
        (4, 5, 2),
        (5, 6, 2),
    )


@pytest.mark.parametrize("copy", [shutil.copy, os.symlink])
def test_a_file_that_a_dataset_holds_twice_is_refused(
    workspace: Path, tmp_path: Path, copy: Any
) -> None:
    copy(workspace / "events" / "zbb_0.root", workspace / "events" / "zbb_0_copy.root")
    evaluate(load_study(study(workspace, events=4)), tmp_path / "a")  # it needs only the first
    with pytest.raises(RunError, match=r"zbb_0_copy\.root holds the same as .*zbb_0\.root"):
        evaluate(load_study(study(workspace, events=4)), tmp_path / "b", replicate=1)


def test_events_are_read_unless_what_is_supplied_replaces_them(
    workspace: Path, tmp_path: Path
) -> None:
    problem = yaml.safe_load((workspace / "problem.yaml").read_text())
    (workspace / "reco.py").write_text(EVALUATOR.replace('"simulation"', '"reconstruction"'))
    (workspace / "options.py").touch()
    problem["samples"]["zbb"]["reconstruction"] = {"options": "options.py"}
    both = problem["evaluators"]
    both["reco"] = {**both["which"], "implementation": "reco.py:Which"}
    (workspace / "problem.yaml").write_text(yaml.safe_dump(problem, sort_keys=False))
    write(tmp_path / "mine.root", 70, 3)
    given = {"zbb/reconstruction": tmp_path / "mine.root"}
    evaluate(load_study(study(workspace, seed=1)), tmp_path / "a", inputs=given)
    assert measured(summary(tmp_path / "a")) == (0, 2, 3)  # which reads the simulation
    del both["which"]
    for name in ("outer", "inner"):
        problem["parameters"][name]["targets"] = {"evaluators": {"reco": name}}
    (workspace / "problem.yaml").write_text(yaml.safe_dump(problem, sort_keys=False))
    shutil.rmtree(workspace / "events")  # now nothing reads them
    evaluate(load_study(study(workspace, seed=1)), tmp_path / "b", inputs=given)
    assert summary(tmp_path / "b")["status"] == "valid"


def test_a_record_that_names_other_events_than_it_was_made_from_is_refused(
    workspace: Path, tmp_path: Path
) -> None:
    evaluate(load_study(study(workspace)), tmp_path / "a", replicate=1)
    record = summary(tmp_path / "a")
    spec = parse_problem(record["problem"]["definition"])
    check_summary(spec, record)
    record["samples"]["zbb"]["stages"]["simulation"]["files"]["files[0]"]["events"] = [0, 1]
    with pytest.raises(RecordError, match="made from other files than the record does"):
        check_summary(spec, record)


def reconstructed(workspace: Path) -> None:
    """Have the problem read the files as reconstructed: nothing is simulated, and no job of k4run
    is named."""
    problem = yaml.safe_load((workspace / "problem.yaml").read_text())
    problem["samples"] = {"zbb": {"reconstruction": {"files": "events/zbb_*.root"}}}
    (workspace / "problem.yaml").write_text(yaml.safe_dump(problem, sort_keys=False))
    (workspace / "which.py").write_text(EVALUATOR.replace('"simulation"', '"reconstruction"'))


@pytest.mark.parametrize("stage", ["simulation", "reconstruction"])
def test_the_command_line_finds_the_events_and_names_a_file_that_is_not_there(
    workspace: Path, tmp_path: Path, stage: str
) -> None:
    if stage == "reconstruction":
        reconstructed(workspace)
    said = io.StringIO()
    argv = ["evaluate", str(study(workspace)), "--replicate", "1", "--output"]
    assert main([*argv, str(tmp_path / "a")], stdout=said, stderr=said) == 0, said.getvalue()
    assert measured(summary(tmp_path / "a")) == (3, 5, 3)
    assert "events:      zbb: 3 of 3" in said.getvalue()
    shutil.rmtree(workspace / "events")
    assert main([*argv, str(tmp_path / "b")], stdout=said, stderr=said) == 1
    assert f"samples.zbb.{stage}.files: " in said.getvalue()
    assert "events/: No such file or directory" in said.getvalue()


def test_events_of_a_server_are_those_of_its_files(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYTEST_FAKE_XRDCP", str(tmp_path / "read"))
    edit(workspace, zbb={"files": f"root://there/{workspace}/events/zbb_*.root"})
    path = study(workspace, inner=True, optimization=OPTIMIZATION | {"objectives": [SCORE]})
    output = tmp_path / "s"
    optimize(load_study(path), output, workers=2)
    assert measured(summary(output / "trial-000002")) == (3, 5, 3)
    assert measured(summary(output / "inner/trial-000002/trial-000001")) == (0, 2, 3)
    # each file is read whole once to identify it and once after each copy of its events, of which
    # each level makes one, however many candidates and workers there are
    names = sorted(Path(url).name for url in (tmp_path / "read").read_text().split())
    assert names == ["zbb_0.root"] * 3 + ["zbb_1.root"] * 2
    write(workspace / "events" / "zbb_0.root", 50, 4, compact=MINI_COMPACT)
    with pytest.raises(OptimizationError, match=r"zbb_0\.root is not the file"):
        optimize(load_study(path), output, resume=True)


def test_a_file_of_a_server_is_read_again_for_the_next_study_of_a_process(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = workspace / "events" / "zbb_0.root"
    files = {"files": f"root://there/{file}"}
    edit(workspace, zbb=files, same=files)
    one = load_study(study(workspace, events={"zbb": 3, "same": 3}))
    evaluate(one, tmp_path / "a")
    before, said = file.stat(), xrootd.version(files["files"])
    write(file, 4, 4, compact=MINI_COMPACT)
    os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert xrootd.version(files["files"]) == said  # the server says the same of both
    monkeypatch.setenv("PYTEST_FAKE_XRDCP", str(tmp_path / "read"))
    evaluate(one, tmp_path / "b", reuse=[tmp_path / "a"])
    assert measured(summary(tmp_path / "b")) == (4, 6, 3)
    # once to identify it and once after its events are copied, for both samples together
    assert len((tmp_path / "read").read_text().split()) == 2


def test_a_file_of_a_server_replaced_after_its_events_were_counted_stops_the_study(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file, find = workspace / "events" / "zbb_0.root", _events.find

    def rewrite(cells: list[list[int]]) -> None:
        text = json.dumps({"events": cells, "compact": MINI_COMPACT})
        file.write_text(text.ljust(200))  # as many bytes, however many events
        os.utime(file, ns=(0, 0))

    def late(*asked: Any) -> Any:
        found = find(*asked)
        said = xrootd.version(str(found[0].path))
        rewrite([[cell] for cell in range(50, 56)])
        assert xrootd.version(str(found[0].path)) == said  # the server says the same of both
        return found

    rewrite([[cell] for cell in range(4)])
    monkeypatch.setattr(_events, "find", late)
    edit(workspace, zbb={"files": f"root://there/{workspace}/events/zbb_*.root"})
    # replicate 1 would read events 0 to 3 of the next file, and a check of it, which counts six
    # events in this one, 2 to 5 of that
    with pytest.raises(RunError, match=r"zbb_0\.root changed while the session opened"):
        evaluate(load_study(study(workspace, events=4)), tmp_path / "a", replicate=1)


def test_trials_need_no_server_once_their_events_are_copied(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    down = tmp_path / "down"
    monkeypatch.setenv("PYTEST_FAKE_XRDFS_DOWN", str(down))
    # the first trial's evaluator takes the server down
    stop = f"        open({str(down)!r}, 'w').close()\n"
    text = EVALUATOR.replace("        cells", stop + "        cells")
    (workspace / "which.py").write_text(text)
    edit(workspace, zbb={"files": f"root://there/{workspace}/events/zbb_*.root"})
    path = study(workspace, optimization=OPTIMIZATION | {"objectives": [SCORE]})
    said: list[str] = []
    optimize(load_study(path), tmp_path / "s", warn=said.append)
    assert down.exists()
    assert [measured(summary(tmp_path / f"s/trial-00000{i}")) for i in range(3)] == [(0, 2, 3)] * 3
    # its files are not copied for a rerun, which is no reason to warn, nor are they gone
    assert not [warning for warning in said if "not kept" in warning]
    identity = json.loads((tmp_path / "s/study.json").read_text())
    needed = requirements(tmp_path / "s", identity).requirements
    states = {check.state for each in needed for check in each.checks if "root:" in check.how}
    assert states == {"not-checked"}


@pytest.mark.parametrize("first", [50, 4])
def test_a_file_of_a_server_that_changes_before_its_events_are_copied_stops_the_study(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: int
) -> None:
    copy = event_files.copy_events

    def late(files: Any, output: Path) -> Any:
        file = workspace / "events" / "zbb_0.root"
        url, before = f"root://there/{file}", file.stat()
        said = xrootd.version(url)
        write(file, first, 4, compact=MINI_COMPACT)
        os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns))
        # events 4 to 7 take as many bytes as 0 to 3: the server says the same of both files
        assert (xrootd.version(url) == said) == (first == 4)
        return copy(files, output)

    monkeypatch.setattr(event_files, "copy_events", late)
    edit(workspace, zbb={"files": f"root://there/{workspace}/events/zbb_*.root"})
    with pytest.raises(RunError, match=r"files\[0\]: root://.* changed after the session opened"):
        evaluate(load_study(study(workspace)), tmp_path / "a")
