"""Whether a generation file holds the events a study reads of it, before anything runs."""

from __future__ import annotations

import bz2
import gzip
import lzma
import shutil
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from pathlib import Path

import pytest
import yaml

from k4opt.event_files import held
from k4opt.execution import EvaluationSession
from k4opt.optimization import OptimizationError, evaluate, load_study, optimize
from k4opt.optimization._evaluate import preview
from k4opt.optimization._events import find_events
from k4opt.problem import CandidateError
from k4opt.problem.statistics import REPLICATES
from tests.support import simulation
from tests.support.evaluators import by_name, candidate_check, cell_count
from tests.support.studies import write_study
from tests.unit.optimization.test_nested import nested_problem

CLASSES = by_name(cell_count(), candidate_check())


def hepmc(count: int) -> bytes:
    """The text of a HepMC file of ``count`` events."""
    event = "E {} 1 1\nU GEV MM\nP 1 0 22 1 0 0 1 0 1\n"
    events = "".join(event.format(number) for number in range(count))
    return f"HepMC::Asciiv3-START_EVENT_LISTING\n{events}".encode()


@pytest.mark.parametrize(
    ("name", "pack"),
    [
        ("a.hepmc", bytes),
        ("a.hepmc3", bytes),
        ("a.hepmc.gz", gzip.compress),
        ("a.hepmc3.xz", lzma.compress),
        ("a.hepmc.bz2", bz2.compress),
    ],
)
def test_the_events_of_a_text_file_are_counted_as_far_as_needed(
    tmp_path: Path, name: str, pack: Callable[[bytes], bytes]
) -> None:
    path = tmp_path / name
    path.write_bytes(pack(hepmc(5)))
    assert (held(path, 9), held(path, 5), held(path, 2)) == (5, 5, 2)


def test_what_cannot_be_counted_is_left_to_ddsim(tmp_path: Path) -> None:
    (tmp_path / "a.stdhep").write_bytes(hepmc(5))
    (tmp_path / "none.hepmc").write_bytes(b"HepMC::Version 3\n")
    (tmp_path / "torn.hepmc.gz").write_bytes(gzip.compress(hepmc(5))[:40])
    (tmp_path / "wrong.hepmc.gz").write_bytes(hepmc(5))
    (tmp_path / "bad.hepmc.gz").write_bytes(gzip.compress(hepmc(5))[:10] + b"\xff" * 40)
    names = (
        "a.stdhep",
        "none.hepmc",
        "torn.hepmc.gz",
        "wrong.hepmc.gz",
        "bad.hepmc.gz",
        "gone.hepmc",
    )
    for name in names:
        assert held(tmp_path / name, 3) is None


def study_of(write_problem: Callable[..., Path], events: int) -> Path:
    """The nested study of :mod:`test_nested` of 2 events, on a file that holds ``events``."""
    problem = nested_problem(write_problem)
    document = yaml.safe_load(problem.read_text())
    document["samples"]["gamma"]["generation"] = {"file": "zh.hepmc"}
    problem.write_text(yaml.safe_dump(document))
    (problem.parent / "zh.hepmc").write_bytes(hepmc(events))
    grid = {"radius": [200.0], "x": [1.0]}
    names = {name: grid["x" if name == "x" else "radius"] for name in document["parameters"]}
    return write_study(problem, strategy="grid", grid=names, events=2)


def test_a_nested_study_needs_events_for_each_level(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    study = load_study(study_of(write_problem, 3))
    with pytest.raises(OptimizationError) as refused:
        optimize(study, tmp_path / "s")
    said = str(refused.value)
    assert said.startswith("events.gamma: the study needs 4 events of ")
    assert "(2 times 2, each time others), which holds 3: ask for at most 1, or" in said
    assert fake.calls == [] and not (tmp_path / "s").exists()


def test_a_candidate_needs_the_events_of_its_replicate(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    path = study_of(write_problem, 5)
    document = yaml.safe_load(path.read_text())
    del document["optimization"]
    path.write_text(yaml.safe_dump(document))
    with pytest.raises(OptimizationError, match=r"needs 6 events of .*, which holds 5"):
        evaluate(load_study(path), tmp_path / "e", replicate=2)
    with pytest.raises(OptimizationError, match=r"which holds 5: give a larger file$"):
        evaluate(load_study(path), tmp_path / "e", replicate=5)
    for wrong in (-1, True, "1", REPLICATES):
        for look in (preview, partial(evaluate, output=tmp_path / "e")):
            with pytest.raises(CandidateError, match="replicate must be an integer from 0"):
                look(load_study(path), replicate=wrong)


def shared(
    write_problem: Callable[..., Path], events: int, file: str, optimized: bool = False
) -> Path:
    """The study of :func:`study_of` with a second sample, of 4 events, that reads ``file``."""
    path = study_of(write_problem, events)
    document = yaml.safe_load(path.read_text())
    problem = path.parent / document["problem"]
    stated = yaml.safe_load(problem.read_text())
    stated["samples"]["more"] = {**stated["samples"]["gamma"], "generation": {"file": file}}
    stated["evaluators"]["test.cell_count"]["samples"] = ["gamma", "more"]
    problem.write_text(yaml.safe_dump(stated, sort_keys=False))
    document["events"]["more"] = 4
    if optimized:  # by the cells of one sample
        for judged in document["optimization"]["objectives"]:
            if judged["evaluator"] == "test.cell_count":
                judged["sample"] = "gamma"
    else:
        del document["optimization"]
    path.write_text(yaml.safe_dump(document, sort_keys=False))
    return path


def test_samples_that_read_one_file_set_the_same_events_aside(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    study = load_study(shared(write_problem, 5, "zh.hepmc"))
    find_events(study, 0)
    with pytest.raises(OptimizationError) as refused:
        find_events(study, 1)
    said = str(refused.value)
    assert said.startswith("events.gamma: the study needs 6 events of ")  # after the 4 of more
    assert "(2 after 1 times 4, which another sample reads of it), which holds 5" in said


@pytest.mark.parametrize("made", ["symlink_to", "hardlink_to", "copy"])
def test_one_file_by_two_names_is_refused_where_replicates_would_share_events(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch, made: str
) -> None:
    fake = simulation.install(monkeypatch)
    path = shared(write_problem, 20, "other.hepmc")
    file, other = path.parent / "zh.hepmc", path.parent / "other.hepmc"
    if made == "copy":
        shutil.copy(file, other)
    else:
        getattr(other, made)(file)
    study, values = load_study(path), {"radius": 200.0, "x": 1.0}
    with pytest.raises(CandidateError, match="name one file differently, or copies of it"):
        evaluate(study, tmp_path / "e", values=values, replicate=1, implementations=CLASSES)
    # whoever opens the session, and only where there is another replicate to share with
    assert study.problem_path is not None
    with EvaluationSession.open(study.problem_path, CLASSES, root=study.problem_root) as session:
        with pytest.raises(CandidateError, match=r"samples\.more\.generation\.file"):
            session.evaluate(
                {"radius": 200.0, "x": 1.0}, tmp_path / "s", study.statistics, replicate=1
            )
        session.check_events(study.statistics, 0)
        session.check_events(replace(study.statistics, events={"gamma": 4, "more": 4}), 1)
    assert fake.calls == []


def test_a_nested_study_whose_levels_would_share_events_does_not_start(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    path = shared(write_problem, 20, "other.hepmc", optimized=True)
    (path.parent / "other.hepmc").hardlink_to(path.parent / "zh.hepmc")
    with pytest.raises(CandidateError, match="name one file differently"):
        optimize(load_study(path), tmp_path / "s", implementations=CLASSES)
    assert fake.calls == [] and not (tmp_path / "s").exists()
