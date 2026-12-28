"""What a problem's ``geometry.set`` writes reaches every candidate's geometry, is recorded apart
from what the parameters change, and is part of what a simulation is made from: another value is
simulated again, never taken from a simulation of the old one."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.execution import EvaluationSession
from k4opt.record import SUMMARY_NAME, CheckedRecord, RecordError
from k4opt.terminal import printable
from tests.support import simulation
from tests.support.evaluators import cell_count
from tests.support.problems import statistics
from tests.unit.execution.session.conftest import RADIUS

SET = {"world_side": "2*InnerTracker_Barrel_radius_1 + 1*m"}


def with_set(problem_file: Path, values: dict[str, str], title: str | None = None) -> Path:
    """``problem_file`` with its geometry and ``values`` as its ``geometry.set``, or explained by a
    ``title`` in ``geometry.changes``, in a file of its own beside it."""
    doc: dict[str, Any] = yaml.safe_load(problem_file.read_text())
    written = {"set": values} if title is None else {"changes": [{"title": title, "set": values}]}
    doc["geometry"] = {"file": doc["geometry"], **written}
    path = problem_file.with_name(f"problem-{len(list(problem_file.parent.iterdir()))}.yaml")
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return path


def summary(run: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((run / SUMMARY_NAME).read_text())
    return data


def test_the_record_says_what_set_wrote_apart_from_the_parameters(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    path = with_set(problem_file, SET)
    with EvaluationSession.open(path, {"test.cell_count": cell_count()}) as session:
        outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
        CheckedRecord.from_summary(session.spec, dict(outcome.summary))  # the record holds up
    geometry = summary(tmp_path / "a")["geometry"]
    assert [(c["parameter"], c["target"], c["new_value"]) for c in geometry["changes"]] == [
        (RADIUS, "constants.InnerTracker_Barrel_radius_1", "450.0*mm")
    ]
    assert geometry["set"] == [
        {
            "target": "constants.world_side",
            "file": "compact/det_v1/det_v1.xml",
            "locator": geometry["set"][0]["locator"],
            "attribute": "value",
            "old_value": "6100*mm",
            "new_value": SET["world_side"],
        }
    ]
    # the geometry the stages read holds the expression as written, for DD4hep to evaluate
    compact = (tmp_path / "a" / geometry["compact"]).read_text()
    assert 'value="2*InnerTracker_Barrel_radius_1 + 1*m"' in compact


def test_a_problem_without_set_records_none(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
    assert "set" not in summary(tmp_path / "a")["geometry"]


@pytest.mark.parametrize(
    ("other", "title", "simulations"),
    [
        (SET, None, 1),  # the same problem: its simulation is reused
        (SET, "World size", 1),  # also when its author explains it
        ({"world_side": "2*InnerTracker_Barrel_radius_1 + 2*m"}, None, 2),  # another geometry
    ],
)
def test_a_simulation_is_reused_only_for_the_same_set(
    tmp_path: Path,
    problem_file: Path,
    fake: simulation.FakeDdsim,
    other: dict[str, str],
    title: str | None,
    simulations: int,
) -> None:
    first = with_set(problem_file, SET)
    with EvaluationSession.open(first, {"test.cell_count": cell_count()}) as session:
        session.evaluate({RADIUS: 450.0}, tmp_path / "runs" / "a", statistics(session.spec))
    second = with_set(problem_file, other, title)
    with EvaluationSession.open(second, {"test.cell_count": cell_count()}) as session:
        session.reuse([tmp_path / "runs"])
        session.evaluate({RADIUS: 450.0}, tmp_path / "b", statistics(session.spec))
    assert len(fake.calls) == simulations
    made = summary(tmp_path / "runs" / "a")["samples"]["gamma"]["stages"]["simulation"]
    then = summary(tmp_path / "b")["samples"]["gamma"]["stages"]["simulation"]
    assert ("reused" in then) == (simulations == 1)
    assert (then["signature"] == made["signature"]) == (simulations == 1)


@pytest.mark.parametrize(
    ("tamper", "message"),
    [
        (lambda g: g["set"][0].update(new_value="7*m"), r"geometry: set\[0\] is"),
        (lambda g: g.pop("set"), r"geometry: set must be a list, got NoneType"),
        (
            lambda g: g["set"].append(dict(g["set"][0])),
            r"set holds 2 value\(s\), but the problem writes 1",
        ),
    ],
    ids=["another value", "none recorded", "one too many"],
)
def test_a_record_whose_set_is_not_the_problem_s_is_refused(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim, tamper: Any, message: str
) -> None:
    path = with_set(problem_file, SET)
    with EvaluationSession.open(path, {"test.cell_count": cell_count()}) as session:
        outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
        record = json.loads(json.dumps(outcome.summary))
        tamper(record["geometry"])
        with pytest.raises(RecordError, match=message):
            CheckedRecord.from_summary(session.spec, record)


def test_a_record_of_a_problem_without_set_may_not_claim_one(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    with EvaluationSession.open(problem_file, {"test.cell_count": cell_count()}) as session:
        outcome = session.evaluate({RADIUS: 450.0}, tmp_path / "a", statistics(session.spec))
        record = json.loads(json.dumps(outcome.summary))
        record["geometry"]["set"] = []
        with pytest.raises(RecordError, match=r"the problem writes nothing itself"):
            CheckedRecord.from_summary(session.spec, record)


@pytest.mark.parametrize("title", [None, "World size", "World\x1b[31m"])
def test_a_dry_run_shows_what_is_written(
    problem_file: Path, fake: simulation.FakeDdsim, title: str | None
) -> None:
    import io

    from k4opt.optimization import load_study
    from k4opt.optimization._evaluate import preview
    from k4opt.optimization._report import render_preview
    from tests.support.studies import evaluation_study

    study = load_study(evaluation_study(with_set(problem_file, SET, title)))
    out = io.StringIO()
    render_preview(
        preview(study, {RADIUS: 450.0}, implementations={"test.cell_count": cell_count()}), out
    )
    text = out.getvalue()
    assert "\x1b" not in text
    assert (
        "Written into the geometry of every candidate\n\n"
        f"{printable(title or 'geometry.set')}\n"
        "  constants.world_side (compact/det_v1/det_v1.xml)\n"
        "    6100*mm -> 2*InnerTracker_Barrel_radius_1 + 1*m"
    ) in text
    assert not fake.calls  # a dry run simulates nothing


def test_a_dry_run_shows_each_value_below_its_change(
    problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    import io

    from k4opt.optimization import load_study
    from k4opt.optimization._evaluate import preview
    from k4opt.optimization._report import render_preview
    from tests.support.studies import evaluation_study

    doc: dict[str, Any] = yaml.safe_load(problem_file.read_text())
    changes = [  # not in the order of their references
        {"title": "World size", "set": SET},
        {"title": "Idle", "set": {"ExtraConstant": "3*mm"}},
    ]
    doc["geometry"] = {"file": doc["geometry"], "changes": changes}
    path = problem_file.with_name("two.yaml")
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    out = io.StringIO()
    shown = preview(
        load_study(evaluation_study(path)),
        {RADIUS: 450.0},
        implementations={"test.cell_count": cell_count()},
    )
    render_preview(shown, out)
    lines = out.getvalue().splitlines()
    world, idle = lines.index("World size"), lines.index("Idle")
    assert world < idle
    assert lines[world + 1].startswith("  constants.world_side (")
    assert lines[world + 2] == f"    6100*mm -> {SET['world_side']}"
    assert lines[idle + 1].startswith("  constants.ExtraConstant (")
    assert lines[idle + 2].endswith(" -> 3*mm")
    with EvaluationSession.open(path, {"test.cell_count": cell_count()}) as session:
        warnings = "\n".join(session.warnings)
    assert "geometry.changes[1].set sets constants.ExtraConstant, which no XML file" in warnings


def test_a_constant_that_nothing_uses_is_warned_about(
    tmp_path: Path, problem_file: Path, fake: simulation.FakeDdsim
) -> None:
    doc: dict[str, Any] = yaml.safe_load(problem_file.read_text())
    doc["parameters"]["idle"] = {
        "type": "continuous",
        "unit": "mm",
        "default": 1.0,
        "targets": {"geometry": "ExtraConstant"},
    }
    path = problem_file.with_name("idle.yaml")
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")

    def warned(problem: Path) -> list[str]:
        with EvaluationSession.open(problem, {"test.cell_count": cell_count()}) as session:
            return [w for w in session.warnings if "no XML file of the geometry uses" in w]

    (warning,) = warned(path)
    assert warning.startswith("parameter 'idle' sets constants.ExtraConstant, which no XML file")
    assert warned(problem_file) == []  # its parameter sets a constant the tracker uses
    # a constant that only geometry.set uses is used
    assert (
        warned(
            with_set(path, {"InnerTrackerBarrelModule_01.module_envelope.width": "ExtraConstant"})
        )
        == []
    )
