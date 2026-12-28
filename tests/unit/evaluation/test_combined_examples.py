"""Known distributions check the example physics arithmetic and its histogram boundaries."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from k4opt.evaluation import (
    Artifact,
    Efficiency,
    EvaluationInvalid,
    EvaluationRequest,
    RoleInput,
    conclude,
    load_evaluator,
)
from tests.support import simulation
from tests.support.given import given

EXAMPLES = Path(__file__).resolve().parents[3] / "examples" / "workspace" / "evaluators"


def example(file: str, name: str, **settings: Any) -> Any:
    return load_evaluator(f"{EXAMPLES / file}:{name}")(**settings)


def all_passed(events: int) -> float | None:
    """The uncertainty k4opt gives the efficiency of a cut that ``events`` of ``events`` pass."""
    (measurement,) = conclude({"passed": Efficiency([True] * events)}, {"passed": "1"}).measurements
    return measurement.uncertainty


def histogram(tmp_path: Path, name: str, counts: list[int], overflow: int = 0) -> RoleInput:
    path = tmp_path / f"{name}.json"
    path.write_text(
        json.dumps(
            {
                "edges": list(range(len(counts) + 1)),
                "counts": counts,
                "underflow": 0,
                "overflow": overflow,
            }
        )
    )
    return RoleInput(
        name,
        binding="shape",
        artifacts={
            "histogram": Artifact(f"{name}/shape#histogram", path, path.stat().st_size, None)
        },
    )


def test_separation_uses_whole_bins_and_includes_background_overflow(tmp_path: Path) -> None:
    evaluator = example("separation.py", "Separation", signal_efficiency=0.9)
    request = EvaluationRequest(
        roles={
            "signal": (histogram(tmp_path, "gamma", [8, 2, 0]),),
            "background": (histogram(tmp_path, "pi0", [1, 2, 2], overflow=5),),
        },
    )
    given(evaluator, request, running=False).check()
    measured = given(evaluator, request).evaluate()
    assert {name: m.value for name, m in measured.items()} == {
        "background_rejection": pytest.approx(0.7),
        "signal_efficiency": 1.0,
        "cut": 2,
    }


def test_the_uncertainty_of_the_separation_is_the_spread_of_repeated_measurements(
    tmp_path: Path,
) -> None:
    """Also that of the cut, which is chosen on the same events: a binomial uncertainty of the
    rejection alone would be too small."""
    truth = {"gamma": [0.6, 0.25, 0.15], "pi0": [0.2, 0.3, 0.5]}
    rng, evaluator = (
        np.random.default_rng(7),
        example("separation.py", "Separation", signal_efficiency=0.85),
    )
    rejections = []
    for _ in range(300):
        items = {
            name: (histogram(tmp_path, name, rng.multinomial(400, shares).tolist()),)
            for name, shares in truth.items()
        }
        request = EvaluationRequest(
            roles={"signal": items["gamma"], "background": items["pi0"]},
        )
        rejections.append(given(evaluator, request).evaluate()["background_rejection"])
    spread = np.std([m.value for m in rejections])
    said = np.mean([m.uncertainty for m in rejections])
    assert said == pytest.approx(spread, rel=0.25)
    assert said > 3 * math.sqrt(0.5 * 0.5 / 400)  # the binomial one


def test_the_uncertainty_of_the_signal_efficiency_is_that_of_the_cut_on_other_events(
    tmp_path: Path,
) -> None:
    """With many bins, the cut always keeps the wanted share of the events it is chosen on: how
    much that differs says nothing of how many it keeps of others."""
    falling = np.exp(-np.linspace(0, 5, 100))
    shares = falling / sum(falling)
    rng, evaluator = (
        np.random.default_rng(7),
        example("separation.py", "Separation", signal_efficiency=0.8),
    )
    background = (histogram(tmp_path, "pi0", [10] * 100),)
    off, said = [], []
    for _ in range(300):
        signal = histogram(tmp_path, "gamma", rng.multinomial(400, shares).tolist())
        request = EvaluationRequest(
            roles={"signal": (signal,), "background": background},
        )
        _, kept, cut = given(evaluator, request).evaluate().values()
        off.append(kept.value - sum(shares[: int(cut.value)]))
        said.append(kept.uncertainty)
    assert np.mean(said) == pytest.approx(np.sqrt(np.mean(np.square(off))), rel=0.15)


@pytest.mark.parametrize(
    ("signal", "background"),
    [
        ([10, 0, 0], [0, 5, 5]),
        ([500, 500, 0], [0, 0, 10]),
        ([1, 0, 0], [0, 1, 0]),
        ([10**8, 0, 0], [0, 10**8, 0]),
    ],
)
def test_a_perfect_separation_of_few_events_is_not_certain(
    tmp_path: Path, signal: list[int], background: list[int]
) -> None:
    request = EvaluationRequest(
        roles={
            "signal": (histogram(tmp_path, "gamma", signal),),
            "background": (histogram(tmp_path, "pi0", background),),
        },
    )
    rejection, kept, _ = (
        given(example("separation.py", "Separation", signal_efficiency=0.9), request)
        .evaluate()
        .values()
    )
    for measured, events in ((rejection, sum(background)), (kept, sum(signal))):
        assert measured.value == 1  # and as uncertain as k4opt says of any efficiency
        assert measured.uncertainty == pytest.approx(all_passed(events))


@pytest.mark.parametrize(
    ("counts", "overflow", "message"),
    [
        ([0, 0, 0], 0, "empty histogram"),
        ([1, 0, 0], 9, "needs overflow events"),
        # it is reached, but not by some events drawn like these: their cut, and what they reject,
        # is beyond the last edge
        ([300, 400, 205], 95, "increase the last bin edge"),
    ],
)
def test_separation_refuses_empty_or_unresolved_signal(
    tmp_path: Path, counts: list[int], overflow: int, message: str
) -> None:
    request = EvaluationRequest(
        roles={
            "signal": (histogram(tmp_path, "gamma", counts, overflow),),
            "background": (histogram(tmp_path, "pi0", [1, 2, 3]),),
        },
    )
    with pytest.raises(EvaluationInvalid, match=message):
        given(example("separation.py", "Separation", signal_efficiency=0.9), request).evaluate()


def test_an_overflow_that_no_cut_could_need_changes_nothing(tmp_path: Path) -> None:
    def rejection(signal: list[int], overflow: int) -> Any:
        request = EvaluationRequest(
            roles={
                "signal": (histogram(tmp_path, "gamma", signal, overflow),),
                "background": (histogram(tmp_path, "pi0", [5, 20, 75], 900),),
            },
        )
        return given(
            example("separation.py", "Separation", signal_efficiency=0.9), request
        ).evaluate()["background_rejection"]

    some, none = rejection([300, 400, 250], 50), rejection([300, 400, 300], 0)
    assert some.value == none.value == pytest.approx(0.9)
    assert some.uncertainty == pytest.approx(math.sqrt(0.9 * 0.1 / 1000), rel=0.15)


def test_halo_fraction_is_the_energy_beyond_the_radius_transverse_to_the_axis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the center is (100, 0, 0), so the axis is x: the hits are 3 and 20 mm from it, and the
    # one along the axis, 50 mm deeper, is on it
    hits = [
        simulation.Hit(1, 2, (100, -3, 0)),
        simulation.Hit(2, 2, (100, 3, 0)),
        simulation.Hit(3, 1, (100, 0, -20)),
        simulation.Hit(4, 1, (100, 0, 20)),
        simulation.Hit(5, 1, (150, 0, 0)),
        simulation.Hit(6, 1, (50, 0, 0)),
    ]
    simulation.install_events(monkeypatch, [simulation.Event(hits=simulation.Hits(hits))])
    request = EvaluationRequest(
        inputs={"simulation": tmp_path / "events.root"},
        collections={"hits": "hits"},
        workdir=tmp_path,
    )
    evaluator = example(
        "shower_shape.py", "ShowerShape", threshold=0.0, radius=10.0, low=0.0, high=1.0, bins=4
    )
    given(evaluator, request, running=False).check()
    result = conclude(given(evaluator, request).evaluate(), {"ecal_barrel.halo_fraction": "1"})
    assert result.measurements[0].value == pytest.approx(2 / 8)
    assert json.loads(result.artifacts["histogram"].read_text()) == {
        "edges": [0, 0.25, 0.5, 0.75, 1],
        "counts": [0, 1, 0, 0],
        "underflow": 0,
        "overflow": 0,
    }


def test_channel_cost_scales_with_inverse_cell_area() -> None:
    values = []
    for cell in (5.0, 10.0):
        evaluator = example(
            "ecal_channels.py", "EcalChannels", layers=40, radius=2150, length=4420, cell_size=cell
        )
        values.append(given(evaluator).evaluate()["ecal_barrel.channels"])
    assert values[0] == pytest.approx(2 * math.pi * 2150 * 4420 * 40 / 25)
    assert values[0] == pytest.approx(4 * values[1])
