"""``measure``: an evaluator called without a problem, checked as in a study."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from k4opt.evaluation import (
    CandidateRejected,
    Efficiency,
    EvaluationContractError,
    Evaluator,
    Event,
    Events,
    Geometry,
    Mean,
    Result,
    Results,
    Setting,
    Value,
    measure,
)
from tests.support import simulation


class Cells(Evaluator):
    name, version = "demo.cells", "1"
    events = Events("simulation", hits="SimCalorimeterHit")
    cut: float = Setting(1.0, unit="MeV", min=0)
    metrics = {"cells": "1"}

    def check(self) -> None:
        if self.cut > 10:
            self.reject("the cut is above every cell")

    def extra_metrics(self) -> dict[str, str]:
        return {f"above_{self.cut:g}": "1"}

    def evaluate(self) -> Any:
        counts = [len(event.hits) for event in self.events]
        if not any(counts):
            self.invalid("no cell fired", {"cells": 0})
        if max(counts) > 5:
            self.fail("too many cells")
        return {"cells": Mean(counts), f"above_{self.cut:g}": Efficiency([c > 1 for c in counts])}


MADE = [Event(hits=[1, 2]), Event(hits=[3])]


def test_events_made_up_for_a_test_are_measured() -> None:
    result = measure(Cells, inputs={"events": MADE}, settings={"cut": {"value": 5, "unit": "keV"}})
    assert result.status == "valid"
    assert (result["cells"].value, result["cells"].uncertainty) == (1.5, 0.5)
    assert result["above_0.005"].value == 0.5
    with pytest.raises(KeyError, match="no measurement of 'cell'"):
        result["cell"]


def test_a_file_is_read_with_the_collections_the_caller_names(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (file := tmp_path / "events.edm4hep.root").touch()
    simulation.install_events(monkeypatch, simulation.events_with([1, 2], [3]))
    names = {"hits": simulation.COLLECTION}
    for given in (file, str(file)):
        assert measure(Cells, inputs={"events": given}, collections=names)["cells"].value == 1.5
    with pytest.raises(EvaluationContractError, match=r"missing \['hits'\]"):
        measure(Cells, inputs={"events": file})
    with pytest.raises(EvaluationContractError, match=r"away\.root does not exist"):
        measure(Cells, inputs={"events": "away.root"}, collections=names)


def test_a_verdict_is_a_result_and_a_rejection_or_a_mistake_is_raised() -> None:
    empty = measure(Cells, inputs={"events": [Event(hits=[])]})
    assert (empty.status, empty.message, empty["cells"].value) == ("invalid", "no cell fired", 0)
    failed = measure(Cells, inputs={"events": [Event(hits=[1] * 6)]})
    assert (failed.status, failed.message) == ("failed", "too many cells")
    with pytest.raises(CandidateRejected, match="above every cell"):
        measure(Cells, inputs={"events": MADE}, settings={"cut": {"value": 1, "unit": "GeV"}})
    with pytest.raises(AttributeError, match="no collection 'hits'"):
        measure(Cells, inputs={"events": [Event(cells=[])]})


@pytest.mark.parametrize(
    ("given", "message"),
    [
        ({"inputs": {}}, "Cells reads events, but nothing is given"),
        ({"inputs": {"event": MADE}}, "Cells reads events, but event is given"),
        ({"settings": {"cat": 1}}, "Cells has no setting 'cat'; did you mean 'cut'"),
        ({"settings": {"cut": {"value": -1, "unit": "MeV"}}}, "cut must be at least 0"),
        ({"collections": {"hit": "X"}}, "collections: expected"),
    ],
)
def test_what_is_given_is_checked_as_in_a_study(given: dict[str, Any], message: str) -> None:
    with pytest.raises(EvaluationContractError, match=message):
        measure(Cells, **({"inputs": {"events": MADE}} | given))


class Score(Evaluator):
    name, version = "demo.score", "1"
    points = Events("simulation", many=True)
    widths = Results(metrics={"width": "mm"}, artifacts=("shape",), many=True)
    cost = Results(metrics={"price": "1"})
    geometry = Geometry()
    table: Path
    metrics = {"score": "1"}
    artifacts = {"summary": "what was read"}

    def evaluate(self) -> Any:
        assert self.geometry.name == "det.xml" and self.table.is_absolute()
        assert [point.name for point in self.points] == ["low", "high"]
        (width,) = self.widths
        (summary := self.workdir / "summary.txt").write_text(width.artifacts["shape"].read_text())
        assert self.seed == 3 and width.evaluator == "near" and width["width"].uncertainty == 0.1
        score = width["width"].value / self.cost["price"].value
        return Result({"score": score}, artifacts={"summary": summary})


def test_every_kind_of_input_can_be_given(tmp_path: Path) -> None:
    for name in ("det.xml", "table.csv", "shape.txt", "low.root", "high.root"):
        (tmp_path / name).write_text(name)
    width = Result({"width": Value(4, 0.1)}, artifacts={"shape": tmp_path / "shape.txt"})
    inputs = {
        "points": {name: tmp_path / f"{name}.root" for name in ("low", "high")},
        "widths": {"near": width},
        "cost": {"price": 2},
        "geometry": tmp_path / "det.xml",
    }
    settings = {"table": tmp_path / "table.csv"}

    def score(**changes: Any) -> Any:
        return measure(Score, inputs=inputs | changes, settings=settings, seed=3, workdir=tmp_path)

    result = score()
    assert result["score"].value == 2
    assert result.artifacts["summary"].read_text() == "shape.txt"
    with pytest.raises(EvaluationContractError, match=r"cost reads the metrics \['price'\]"):
        score(cost={"cost": 2})
    with pytest.raises(EvaluationContractError, match=r"inputs\.points reads one or more"):
        score(points=tmp_path / "low.root")


def test_the_files_of_a_result_are_those_the_class_declares(tmp_path: Path) -> None:
    class Lost(Evaluator):
        name, version = "demo.lost", "1"
        kind: str
        metrics = {"n": "1"}
        artifacts = {"table": "a table"}

        def evaluate(self) -> Any:
            return Result({"n": 1}, artifacts={self.kind: self.workdir / "table"})

    with pytest.raises(EvaluationContractError, match=r"artifacts \['other'\], but .* \['table'\]"):
        measure(Lost, settings={"kind": "other"}, workdir=tmp_path)
    with pytest.raises(EvaluationContractError, match=r"the artifact table: .* does not exist"):
        measure(Lost, settings={"kind": "table"}, workdir=tmp_path)
    with pytest.raises(EvaluationContractError, match="no directory to write in"):
        measure(Lost, settings={"kind": "table"})


def test_the_test_shown_in_the_guide_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    root = Path(__file__).resolve().parents[3]
    guide = (root / "docs" / "guides" / "write-an-evaluator.md").read_text()
    shown = guide.split("## Test it", 1)[1].split("```python\n", 1)[1].split("```", 1)[0]
    monkeypatch.chdir(root / "examples" / "workspace")
    names: dict[str, Any] = {}
    exec(shown, names)
    names["test_the_hottest_of_two_cells"]()
