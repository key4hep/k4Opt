"""The averages of a study's parameters: exact where every combination was measured, a model's where
it predicts trials it was not fitted to, and the measurements alone, with the reason, everywhere
else. No study is refused, and nothing here can stop an export."""

from __future__ import annotations

import io
import itertools
import json
import math
import re
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from k4opt.cli import main
from k4opt.optimization import OptimizationError, StudyResults, effects
from k4opt.optimization import _export as exporting
from k4opt.optimization.effects import Axis, Samples, analyzed, cells_of, needs_model, plan
from k4opt.problem import Domain

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "studio" / "tests" / "fixtures"


def unit(count: int) -> tuple[Axis, ...]:
    return tuple(Axis(f"x{i}", Domain(range=(0.0, 1.0))) for i in range(count))


def of(
    axes: Sequence[Axis],
    points: Sequence[Sequence[Any]],
    function: Callable[..., float],
    uncertainty: float | None = None,
    invalid: Sequence[Sequence[Any]] = (),
) -> Samples:
    measured = [(tuple(p), function(*p), uncertainty) for p in points]
    return Samples.merged(axes, measured, [tuple(p) for p in invalid])


def scattered(count: int, wide: int, seed: int = 1) -> list[list[float]]:
    import numpy as np

    return np.random.default_rng(seed).random((count, wide)).tolist()


def averaged(samples: Samples) -> dict[str, Any]:
    found, problem = analyzed(samples, lambda: None, needs_model(samples))
    assert problem is None
    return found


def grid_study() -> StudyResults:
    """The 4 x 3 grid of cell sizes and thresholds of the CLD, two objectives."""
    return StudyResults.from_dict(json.loads((FIXTURES / "grid.json").read_text()))


# --- exact averages ----------------------------------------------------------------------------


def test_a_complete_grid_is_averaged_exactly() -> None:
    axes = (Axis("a", Domain(values=(1, 2))), Axis("b", Domain(values=("x", "y", "z")), True))
    values = {
        (1, "x"): 1.0,
        (1, "y"): 2.0,
        (1, "z"): 6.0,
        (2, "x"): 3.0,
        (2, "y"): 3.0,
        (2, "z"): 0,
    }
    found = averaged(of(axes, list(values), lambda *p: values[p]))
    assert (found["status"], found["skill"]) == ("exact", None)
    a, b = found["one"]
    assert (a["grid"], a["mean"]) == ([1, 2], [3.0, 2.0])
    assert (b["grid"], b["mean"]) == (["x", "y", "z"], [2.0, 2.5, 3.0])
    (surface,) = found["two"]
    assert surface["parameters"] == ["a", "b"]
    assert surface["mean"] == [1.0, 2.0, 6.0, 3.0, 3.0, 0.0]  # the first parameter's rows


def test_the_band_of_an_exact_average_holds_the_middle_two_thirds_of_the_others() -> None:
    axes = (Axis("a", Domain(values=(0, 1))), Axis("b", Domain(values=tuple(range(25)))))
    points = list(itertools.product((0, 1), range(25)))
    curve, other = averaged(of(axes, points, lambda a, b: 100 * a + (7 * b) % 25))["one"]
    assert (curve["low"], curve["high"]) == ([4, 104], [20, 120])  # 17 of 25
    # of two settings none is left out: the band is all there is
    assert (other["low"][0], other["high"][0]) == (0, 100)


def test_the_band_of_a_model_is_that_of_the_function() -> None:
    np = pytest.importorskip("numpy")
    pytest.importorskip("sklearn")
    axes = (*unit(2), Axis("c", Domain(values=("u", "v")), True))
    points = [(a, b, "uv"[i % 2]) for i, (a, b) in enumerate(scattered(200, 2))]
    found = averaged(of(axes, points, lambda a, b, c: 1 + a * b + 0.5 * (c == "v")))
    assert found["status"] == "predicted"
    b = (np.arange(4096) + 0.5) / 4096
    for value, low, high in zip(
        *(found["one"][0][key] for key in ("grid", "low", "high")), strict=True
    ):
        if low is None:
            continue
        true = np.sort(np.concatenate([1 + value * b, 1.5 + value * b]))
        assert low == pytest.approx(true[int(0.16 * 8192)], abs=0.02)
        assert high == pytest.approx(true[int(0.84 * 8192)], abs=0.02)


def test_a_range_of_integers_that_was_measured_whole_is_a_complete_grid() -> None:
    axes = (Axis("n", Domain(range=(1, 3)), integer=True), Axis("b", Domain(values=(0.5, 1.0))))
    samples = of(axes, list(itertools.product((1, 2, 3), (0.5, 1.0))), lambda n, b: n * b)
    assert averaged(samples)["status"] == "exact"
    assert not replace(samples, points=samples.points[:-1], values=samples.values[:-1]).complete


@pytest.mark.parametrize(
    "axes",
    [
        # more integers than are averaged one by one where a model is needed
        (
            Axis("n", Domain(range=(0, 1000)), integer=True),
            Axis("c", Domain(values=("u", "v")), True),
        ),
        # a parameter given a single value is no question left open
        (
            Axis("n", Domain(values=tuple(range(11)))),
            Axis("c", Domain(values=("u", "v")), True),
            Axis("fixed", Domain(values=(5,))),
        ),
    ],
)
def test_a_complete_grid_needs_no_model_however_long_or_partly_fixed(axes: Any) -> None:
    points = list(itertools.product(*(axis.every for axis in axes)))
    samples = of(axes, points, lambda n, *_: float(n % 7))
    assert not needs_model(samples)
    found = averaged(samples)
    assert (found["status"], found["held"], len(found["one"])) == ("exact", {}, 2)
    assert found["one"][0]["mean"] == [float(n % 7) for n in axes[0].every]


def test_a_range_of_billions_is_not_listed_to_see_whether_it_was_measured_whole() -> None:
    axes = (Axis("n", Domain(range=(0, 10**12)), integer=True), Axis("m", Domain(values=(1, 2))))
    assert not of(axes, [(n, m) for n in range(6) for m in (1, 2)], lambda n, m: n).complete


def test_the_averages_of_a_real_grid_study_are_the_means_of_its_measurements() -> None:
    results = grid_study()
    made = plan(results).run()
    (study,) = made["studies"]  # type: ignore[misc]
    assert study["id"] == results.id and [o["status"] for o in study["objectives"]] == ["exact"] * 2
    cell, threshold = study["objectives"][0]["one"]
    for shown, at in ((cell, "ecal_cell_size"), (threshold, "ecal_mip_threshold")):
        for value, mean in zip(shown["grid"], shown["mean"], strict=True):
            measured = [
                t.assessment.objectives[0].value
                for t in results.trials
                if t.assessment is not None and t.assessment.objectives and t.candidate[at] == value
            ]
            assert mean == pytest.approx(math.fsum(measured) / len(measured), rel=1e-15)


# --- the measurements alone, and why -----------------------------------------------------------


@pytest.mark.parametrize(
    ("points", "function", "reason"),
    [
        ([], lambda a, b: a, "few"),
        ([(0.1 * i, 0.09 * i) for i in range(9)], lambda a, b: a, "few"),
        ([(0.1, 0.2), (0.3, 0.4)] * 10, lambda a, b: a, "few"),  # two configurations
        ([(0.1, 0.2)] * 3, lambda a, b: a, "few"),  # one configuration: nothing varied
        ([(0.05 * i, 0.04 * i) for i in range(20)], lambda a, b: 4.0, "constant"),
        ([(0.05 * i, 0.04 * i) for i in range(20)], lambda a, b: 1e3 + 5e-10 * a, "constant"),
        ([(0.05 * i, 0.5) for i in range(20)], lambda a, b: a, "one"),  # b never varied
    ],
)
def test_a_study_that_cannot_be_averaged_says_why(points: Any, function: Any, reason: str) -> None:
    found = averaged(of(unit(2), points, function))
    assert (found["status"], found["reason"]) == ("measured", reason)
    assert found["one"] == found["two"] == []
    assert found["configurations"] == len(set(points))
    assert bool(found["held"]) == (reason == "one")


def test_a_parameter_that_never_varied_is_said_and_is_no_axis() -> None:
    axes = (
        *unit(1),
        Axis("n", Domain(values=(1, 2, 3))),
        Axis("m", Domain(values=("u", "v")), True),
    )
    points = [(0.05 * i, 2, "uv"[i % 2]) for i in range(5)]
    samples, held = of(
        axes, points, lambda a, n, m: a, invalid=[(0.5, 3, "u"), (0.5, 2, "u")]
    ).varied()
    assert held == {"n": 2} and [a.name for a in samples.axes] == ["x0", "m"]
    assert samples.invalid == ((0.5, "u"),)  # the other one has another n


def test_a_grid_that_leaves_a_parameter_at_one_value_is_exact_there_and_says_so() -> None:
    four = Domain(values=(1, 2, 3, 4))
    axes = (Axis("a", four), Axis("b", four), Axis("c", Domain(values=(0, 1, 2))))
    points = [(a, b, 1) for a in four.values or () for b in four.values or ()]
    samples = of(axes, points, lambda a, b, c: float(a**2 + b))
    assert not needs_model(samples)
    found = averaged(samples)
    assert (found["status"], found["held"]) == ("exact", {"c": 1})
    assert found["one"][0]["mean"] == [3.5, 6.5, 11.5, 18.5]


def test_a_model_of_a_study_that_leaves_a_parameter_at_one_value_is_limited(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("sklearn")
    from k4opt.optimization import _surrogate

    points = scattered(200, 2)
    found = averaged(of(unit(2), points, lambda a, b: a + b))
    assert (found["status"], found["supported"] > 0.5) == ("predicted", True)
    axes = (*unit(2), Axis("c", Domain(values=(0, 1))))
    monkeypatch.delattr(_surrogate._Model, "bands")  # not asked for: it would not be shown
    held = averaged(of(axes, [(*point, 1) for point in points], lambda a, b, c: a + b))
    assert (held["status"], held["held"]) == ("limited", {"c": 1})
    assert [c["mean"] for c in held["one"]] == [c["mean"] for c in found["one"]]
    assert None not in found["one"][0]["low"] and set(held["one"][0]["low"]) == {None}


def test_without_scikit_learn_the_measurements_stay(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    monkeypatch.setitem(sys.modules, "k4opt.optimization._surrogate", None)
    monkeypatch.delattr("k4opt.optimization._surrogate", raising=False)
    results = grid_study()
    said: list[str] = []
    planned = plan(replace(results, trials=results.trials[:-1]))
    made = planned.run(warn=said.append)
    assert planned.fits == 0
    assert [o["reason"] for o in made["studies"][0]["objectives"]] == ["unavailable"] * 2  # type: ignore[index]
    assert len(said) == 1 and said[0].endswith("pip install scikit-learn")
    assert plan(results).run()["studies"][0]["objectives"][0]["status"] == "exact"  # type: ignore[index]


def test_scikit_learn_that_does_not_work_is_not_said_to_be_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(effects, "_surrogate", lambda: None)
    monkeypatch.setattr(effects, "_broken", lambda: "ImportError: libgomp.so.1")
    said: list[str] = []
    results = grid_study()
    plan(replace(results, trials=results.trials[:-1])).run(warn=said.append)
    assert said == [
        "no predicted averages: scikit-learn does not work here (ImportError: libgomp.so.1)"
    ]


def test_averages_that_would_make_the_file_too_large_are_left_out() -> None:
    results = grid_study()
    whole = plan(results).run()
    assert whole is not None
    size = len(effects.compact(whole))
    said: list[str] = []
    assert plan(results).run(room=size, warn=said.append) == whole and said == []
    made = plan(results).run(room=size - 1, warn=said.append)
    assert made is not None and len(effects.compact(made)) < size
    first, second = made["studies"][0]["objectives"]  # type: ignore[index]
    assert first == whole["studies"][0]["objectives"][0]  # type: ignore[index]
    assert (second["status"], second["reason"], second["one"]) == ("measured", "size", [])
    assert said == ["no averages for 1 of 2 objectives: the file would be too large to open"]


def test_without_room_for_averages_no_model_is_fitted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(effects, "analyzed", lambda *args: pytest.fail("computed"))
    err = Terminal()
    results = grid_study()
    results = replace(results, trials=results.trials[:-1])  # one that needs the model
    assert effects.watched(results, err, room=-5) is None
    assert "fits" not in err.getvalue()  # no progress of what is not done
    assert "no averages: the file would be too large to open" in err.getvalue()
    assert "Parameter effects" not in err.getvalue()


# --- the model ---------------------------------------------------------------------------------


MIXED = (
    Axis("size", Domain(range=(2.0, 20.0))),
    Axis("layers", Domain(range=(10, 40)), integer=True),
    Axis("thick", Domain(values=(1.4, 1.9, 2.6))),
    Axis("kind", Domain(values=("W", "Pb", "Cu")), True),
)


def mixed(size: float, layers: int, thick: float, kind: str) -> float:
    return size / 20 + 30 / layers * thick + {"W": 1.0, "Pb": 0.6, "Cu": 0.3}[kind] * size / 10


def mixed_points(count: int) -> list[tuple[Any, ...]]:
    import numpy as np

    rng = np.random.default_rng(3)
    return [
        (
            float(rng.uniform(2, 20)),
            int(rng.integers(10, 41)),
            float(rng.choice([1.4, 1.9, 2.6])),
            str(rng.choice(["W", "Pb", "Cu"])),
        )
        for _ in range(count)
    ]


def test_the_averages_of_the_model_are_those_of_its_predictions() -> None:
    """For every kind of parameter, against the plain mean over many points of the domain."""
    pytest.importorskip("sklearn")
    import numpy as np

    from k4opt.optimization import _surrogate

    samples = of(MIXED, mixed_points(50), mixed)
    encoding = _surrogate._Encoding(MIXED)
    model = _surrogate._Model(
        encoding, encoding.all(samples.points), np.array(samples.values), np.zeros(50)
    )
    grids = [axis.shown(3, cells=True) for axis in MIXED]
    one, two = model.averages(grids, grids)
    size = np.linspace(2, 20, 2001)[:-1] + 0.0045  # the middles of 2000 cells
    domains = [size[::50] + 0.2205, range(10, 41), (1.4, 1.9, 2.6), ("W", "Pb", "Cu")]
    for i, grid in enumerate(grids):
        for at, value in enumerate(grid):
            points = list(
                itertools.product(*(d if k != i else [value] for k, d in enumerate(domains)))
            )
            assert one[i][at] == pytest.approx(model.predict(encoding.all(points)).mean(), abs=2e-4)
    points = list(itertools.product(domains[0], [grids[1][1]], domains[2], ["Pb"]))
    assert two[1, 3][1, 1] == pytest.approx(model.predict(encoding.all(points)).mean(), abs=2e-4)


def test_the_average_over_a_long_range_of_integers_is_that_over_each_of_them() -> None:
    """A range too long to go through one by one, and the same integers as a list."""
    pytest.importorskip("sklearn")
    points = [(round(1500 * a), b) for a, b in scattered(60, 2)]
    ways = (
        Axis("a", Domain(range=(0, 1500)), integer=True),
        Axis("a", Domain(values=tuple(range(1501)))),
    )
    assert ways[0].listed is None
    one, two = (
        averaged(of((way, *unit(1)), points, lambda a, b: (a / 1500) ** 8 * (1 + b)))["one"][1]
        for way in ways
    )
    assert one["mean"] == pytest.approx(two["mean"], abs=1e-5)


def test_many_choices_take_little_memory() -> None:
    """One array of every choice by every trial by every choice would take 8 GB here."""
    pytest.importorskip("sklearn")
    import tracemalloc

    import numpy as np

    from k4opt.optimization import _surrogate

    names = tuple(f"v{i}" for i in range(1000))
    axes = (Axis("kind", Domain(values=names), True), Axis("x", Domain(range=(0.0, 1.0))))
    samples = of(axes, [(names[i], i / 999) for i in range(1000)], lambda _, x: x)
    encoding = _surrogate._Encoding(axes)
    rows = encoding.all(samples.points)
    assert rows.shape == (1000, 2)
    model = _surrogate._Model(encoding, rows, np.array(samples.values), np.zeros(1000))
    tracemalloc.start()
    try:
        one, _ = model.averages([names, (0.0, 1.0)], [])
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 100e6 and one[1] == pytest.approx([0, 1], abs=0.05)


def test_many_choices_few_of_them_tried_take_little_memory() -> None:
    """One array of every choice by every other would take 100 MB here."""
    pytest.importorskip("sklearn")
    import tracemalloc

    from k4opt.optimization import _surrogate

    names = tuple(f"v{i}" for i in range(3000))
    axes = (*unit(2), Axis("kind", Domain(values=names), True))
    points = [(*point, names[i % 4]) for i, point in enumerate(scattered(20, 2))]
    samples = of(axes, points, lambda a, b, _: a + b)
    grids = [axis.shown(effects.SURFACE, cells=True) for axis in axes]
    tracemalloc.start()
    try:
        states = _surrogate._Support(samples, grids)((0, 2), [grids[0], grids[2]])
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert len(states) == 16 * 3000 and peak < 20e6


def test_an_interaction_no_curve_shows_is_in_the_surface_and_an_idle_parameter_is_flat() -> None:
    pytest.importorskip("sklearn")
    import numpy as np

    found = averaged(
        of(unit(4), scattered(60, 4), lambda a, b, c, d: 3 * a + 6 * (b - 0.5) * (c - 0.5))
    )
    assert found["status"] in ("predicted", "limited") and found["skill"] > 0.9
    curves = {c["parameter"]: np.array(c["mean"], float) for c in found["one"]}
    grid = np.array(found["one"][0]["grid"])
    shown = ~np.isnan(curves["x0"])
    assert np.abs(curves["x0"] - 3 * grid)[shown].max() < 0.15  # 5% of its range
    assert all(np.nanmax(curves[n]) - np.nanmin(curves[n]) < 0.2 for n in ("x1", "x2", "x3"))
    (surface,) = (s for s in found["two"] if s["parameters"] == ["x1", "x2"])
    b, c = (np.array(g) for g in surface["grids"])
    truth = 1.5 + 6 * np.outer(b - 0.5, c - 0.5).ravel()
    mean = np.array(surface["mean"], float)
    there = ~np.isnan(mean)
    assert 1 - ((mean - truth)[there] ** 2).sum() / ((truth[there] - 1.5) ** 2).sum() > 0.8


def test_the_model_uses_one_core(monkeypatch: pytest.MonkeyPatch) -> None:
    # on a machine others work on too, it kept every core busy and took as long
    pytest.importorskip("sklearn")
    from threadpoolctl import threadpool_info, threadpool_limits

    from k4opt.optimization import _surrogate

    used: list[int] = []
    folds = _surrogate.folds

    def looked(*given: Any) -> Any:
        used.extend(pool["num_threads"] for pool in threadpool_info())
        return folds(*given)

    monkeypatch.setattr(_surrogate, "folds", looked)
    with threadpool_limits(limits=4):
        before = [pool["num_threads"] for pool in threadpool_info()]
        averaged(of(unit(2), scattered(20, 2), lambda x, y: x + y))
        assert [pool["num_threads"] for pool in threadpool_info()] == before
    assert used and set(used) == {1}


def test_noise_is_not_averaged() -> None:
    pytest.importorskip("sklearn")
    import numpy as np

    noise = iter(np.random.default_rng(5).normal(size=40).tolist())
    found = averaged(of(unit(3), scattered(40, 3), lambda *p: next(noise)))
    assert (found["status"], found["reason"], found["one"]) == ("measured", "skill", [])


@pytest.mark.parametrize("scale", [100.0, 1e-6])
def test_the_unit_of_an_objective_changes_nothing(scale: float) -> None:
    """Values and uncertainties in percent, or in a unit a million times larger: a scaling missed in
    any fit would weigh the trials otherwise."""
    pytest.importorskip("sklearn")
    import numpy as np

    rng = np.random.default_rng(2)
    points = scattered(40, 2)
    sigma = [0.02 if i % 3 else 0.5 for i in range(40)]
    values = [
        p[0] + p[1] ** 2 + s * float(rng.normal()) for p, s in zip(points, sigma, strict=True)
    ]

    def made(by: float) -> dict[str, Any]:
        measured = [
            (tuple(p), by * v, by * s) for p, v, s in zip(points, values, sigma, strict=True)
        ]
        return averaged(Samples.merged(unit(2), measured))

    one, other = made(1.0), made(scale)
    assert other["skill"] == pytest.approx(one["skill"], abs=1e-4) and one["skill"] > 0.2
    for a, b in zip(one["one"] + one["two"], other["one"] + other["two"], strict=True):
        assert a["support"] == b["support"]
        for x, y in zip(a["mean"], b["mean"], strict=True):
            assert (x is None) == (y is None) and (
                x is None or y / scale == pytest.approx(x, abs=1e-3)
            )


def test_a_model_of_values_that_are_all_the_same_has_flat_averages() -> None:
    surrogate = pytest.importorskip("k4opt.optimization._surrogate")
    points = scattered(20, 2)
    encoding = surrogate._Encoding(unit(2))
    values = surrogate.np.full(20, 7.0)
    model = surrogate._Model(encoding, encoding.all(points), values, values * 0)
    one, two = model.averages([(0.0, 1.0)] * 2, [(0.0, 0.5, 1.0), (0.0, 1.0)])
    assert [each.tolist() for each in one] == [[7.0] * 2] * 2
    assert two[0, 1].tolist() == [[7.0] * 2] * 3


def test_repeating_a_trial_changes_nothing() -> None:
    pytest.importorskip("sklearn")
    points = scattered(30, 2)
    one = averaged(of(unit(2), points, lambda a, b: a * b, 0.1))
    again = averaged(of(unit(2), points + [points[4]] * 10, lambda a, b: a * b, 0.1))
    assert again == one


def test_a_failure_leaves_the_measurements_and_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    """In the first fit, in a later one, or in the averages: for that objective alone."""
    surrogate = pytest.importorskip("k4opt.optimization._surrogate")
    results = grid_study()
    results = replace(results, trials=results.trials[:-1])
    original, calls = surrogate._Model.__init__, itertools.count()

    def broken(self: Any, *args: Any, **kwargs: Any) -> None:
        if next(calls) == 4:
            raise MemoryError("no room")
        original(self, *args, **kwargs)

    monkeypatch.setattr(surrogate._Model, "__init__", broken)
    said: list[str] = []
    fitted: list[None] = []
    planned = plan(results)
    made = planned.run(warn=said.append, fitted=lambda: fitted.append(None))
    first, second = made["studies"][0]["objectives"]  # type: ignore[index]
    assert (first["status"], first["reason"]) == ("measured", "failed")
    assert second["reason"] != "failed"
    assert len(said) == 1 and "measurements only (MemoryError: no room)" in said[0]
    assert len(fitted) == planned.fits == 2 * effects.FITS  # the progress bar still ends full


# --- support -----------------------------------------------------------------------------------


def surface_states(found: dict[str, Any]) -> list[str]:
    (surface,) = found["two"]
    wide = len(surface["grids"][1])
    support = surface["support"]
    assert [m is None for m in surface["mean"]] == [s in "nx" for s in support]
    return [support[i : i + wide] for i in range(0, len(support), wide)]


def test_what_no_trial_is_near_has_no_prediction() -> None:
    pytest.importorskip("sklearn")
    points = [(i / 39, i / 39) for i in range(40)]  # along a diagonal
    rows = surface_states(averaged(of(unit(2), points, lambda a, b: a + b)))
    assert rows[0][-1] == rows[-1][0] == "n"
    assert rows[8][8] == "s"


@pytest.mark.parametrize("more", [0, 2])
def test_trials_of_other_cells_do_not_support_one_where_a_parameter_hardly_varied(
    more: int,
) -> None:
    """At a = b = 0 only 3 of the 20 values of c were measured, though all were at a = 0 and all at
    b = 0: a jump at the others is unseen, and nothing may call that average well supported, also
    not the ``more`` parameters that varied fully there."""
    pytest.importorskip("sklearn")
    two = Domain(values=(0, 1))
    axes = (Axis("a", two), Axis("b", two), Axis("c", Domain(values=tuple(range(20)))))
    cells = [(a, b, c) for a in (0, 1) for b in (0, 1) for c in range(20) if a or b or c < 3]
    cells = [cell for cell in cells for _ in range(7 if more and cell[:2] == (0, 0) else 1)]
    rest = scattered(len(cells), more)
    points = [(*cell, *others) for cell, others in zip(cells, rest, strict=True)]

    def jump(a: int, b: int, c: int, *_: float) -> float:
        return c + 50 * (a == b == 0 and c > 2)

    found = averaged(of(axes + unit(more), points, jump))
    assert found["skill"] > 0.99  # it cannot be known from the trials
    surface = next(each for each in found["two"] if each["parameters"] == ["a", "b"])
    assert surface["mean"][0] == pytest.approx(9.5, abs=0.1)  # 52 in truth
    assert surface["support"] == "wsss"


@pytest.mark.parametrize(
    ("domain", "values"),
    [
        (Domain(values=("a", "b")), ("a", "b")),
        (Domain(values=(0, 1)), (0, 1)),
        # by its distance, 0.01 is near three of the four
        (Domain(values=(0.01, 0.1, 1.0, 10.0)), (0.01, 0.1, 1.0, 10.0)),
    ],
)
def test_a_parameter_that_had_one_value_nearby_supports_no_average(
    domain: Domain, values: tuple[Any, ...]
) -> None:
    """Above x = 0.5 the second parameter was only ever at its first value, and nothing says what
    the others do there."""
    pytest.importorskip("sklearn")
    axes = (*unit(1), Axis("second", domain, isinstance(values[0], str)))
    points = [((i + 0.5) / 60, values[0 if i >= 30 else i % len(values)]) for i in range(60)]
    found = averaged(of(axes, points, lambda x, v: x + 6 * max(0, x - 0.5) * (v != values[0])))
    curve = found["one"][0]
    states = dict(zip(curve["grid"], curve["support"], strict=True))
    assert {s for x, s in states.items() if x > 0.63} == {"w"}
    assert {s for x, s in states.items() if x < 0.37} == {"s"}


def test_an_invalid_configuration_is_known_though_its_neighbors_are_valid() -> None:
    """Where a cell is one configuration, whatever surrounds it."""
    pytest.importorskip("sklearn")
    points = [(a / 9, b / 9) for a in range(10) for b in range(10)]
    samples = of(unit(2), points, lambda a, b: a + b, invalid=[(0.6, 0.6)])
    rows = surface_states(averaged(samples))
    assert [(i, j) for i in range(16) for j in range(16) if rows[i][j] == "x"] == [(9, 9)]


def test_a_measured_configuration_is_shown_though_an_invalid_one_is_in_its_cell() -> None:
    """Of a range, a cell stands for more configurations than one."""
    pytest.importorskip("sklearn")
    middles = [(i + 0.5) / 16 for i in range(16)]
    points = list(itertools.product(middles, middles))
    invalid = [(0.032, 0.032), (0.97, 0.5)]
    found = averaged(of(unit(2), points, lambda a, b: a + b, invalid=invalid))
    rows = surface_states(found)
    weak = [(i, j) for i in range(16) for j in range(16) if rows[i][j] != "s"]
    assert weak == [(0, 0), (15, 8)] and rows[0][0] == rows[15][8] == "w"
    assert found["two"][0]["mean"][0] == pytest.approx(0.0625, abs=0.01)


def test_a_measured_configuration_is_shown_though_its_neighbors_are_invalid() -> None:
    pytest.importorskip("sklearn")
    axes = (Axis("a", Domain(values=tuple(range(11)))), Axis("b", Domain(values=tuple(range(11)))))
    points = [(1, 0)] + [(a, b) for a in range(11) for b in range(2, 11) if (a + b) % 2]
    found = averaged(of(axes, points, lambda a, b: a + 2 * b, invalid=[(0, 0), (2, 0)]))
    rows = surface_states(found)
    assert [rows[a][0] for a in range(3)] == ["x", "w", "x"]
    assert found["two"][0]["mean"][11] == pytest.approx(1, abs=1)


def test_an_invalid_configuration_among_many_is_weak_and_as_many_as_the_valid_are_invalid() -> None:
    """Where a cell stands for many configurations, the others averaged."""
    pytest.importorskip("sklearn")
    points = scattered(80, 3)
    one = averaged(of(unit(3), points, lambda a, b, c: a + b, invalid=[(0.5, 0.5, 0.5)]))
    surface = one["two"][0]
    assert surface["parameters"] == ["x0", "x1"] and surface["support"][8 * 16 + 8] == "w"
    assert "x" not in surface["support"]
    corner = [(0.95, 0.95, i / 40) for i in range(40)]
    many = averaged(of(unit(3), points, lambda a, b, c: a + b, invalid=corner))
    assert many["two"][0]["support"][-1] == "x"


def test_a_value_belongs_to_the_nearest_of_a_range_and_to_itself_of_a_list() -> None:
    axis = Axis("a", Domain(range=(0.0, 10.0)))
    grid = axis.shown(5, cells=True)
    assert grid == (1.0, 3.0, 5.0, 7.0, 9.0)
    assert cells_of(grid, axis, (0.0, 1.9, 2.1, 10.0)) == [0, 0, 1, 4]
    listed = Axis("b", Domain(values=(1.0, 4.0)))
    assert cells_of((1.0, 4.0), listed, (4.0, 2.0)) == [1, None]


@pytest.mark.parametrize("span", [16, 48])
def test_the_cells_of_a_range_of_integers_are_equally_far_apart(span: int) -> None:
    """Where the middle of each is between two integers."""
    grid = Axis("n", Domain(range=(1, 1 + span)), integer=True).shown(16, cells=True)
    assert len(grid) == 16
    assert {b - a for a, b in itertools.pairwise(grid)} == {span // 16}  # type: ignore[operator]


def test_numbers_are_in_their_order_however_they_are_listed() -> None:
    axes = (
        Axis("a", Domain(values=(20, 5, 10.5))),
        Axis("b", Domain(values=("z", "a")), True),
        Axis("c", Domain(values=(4, 1, 2)), True),  # choices as well, as Studio draws them
    )
    points = list(itertools.product((5, 10.5, 20), ("a", "z"), (1, 2, 4)))
    found = averaged(of(axes, points, lambda a, b, c: a + (b == "z")))
    a, b, c = found["one"]
    assert (a["grid"], a["mean"]) == ([5, 10.5, 20], [5.5, 11.0, 20.5])
    assert (b["grid"], c["grid"]) == (["z", "a"], [1, 2, 4])


def test_listed_numbers_are_equally_far_apart() -> None:
    """Else 0.001 is as good as 1 where the list goes on to 10, and their averages are mixed up."""
    pytest.importorskip("sklearn")
    decades = (0.001, 0.01, 0.1, 1, 10)
    axis = Axis("a", Domain(values=decades[::-1]))
    assert [axis.place(value) for value in decades] == [0, 0.25, 0.5, 0.75, 1]
    points = [(decades[i % 5], b) for i, (b,) in enumerate(scattered(60, 1))]
    found = averaged(of((axis, *unit(1)), points, lambda a, b: math.log10(a) + b))
    curve = found["one"][0]
    assert (found["status"], curve["support"]) == ("predicted", "sssss")
    assert curve["mean"] == pytest.approx([-2.5, -1.5, -0.5, 0.5, 1.5], abs=0.1)
    # those tried at 1 say nothing of 0.001
    untried = [(a, b) for a, b in points if a != 0.001]
    found = averaged(of((axis, *unit(1)), untried, lambda a, b: math.log10(a) + b))
    assert found["one"][0]["support"][0] == "n"


@pytest.mark.parametrize("limit", ["MOST_PAIRED", "MOST_CELLS"])
def test_a_study_of_many_parameters_has_curves_alone(
    monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    pytest.importorskip("sklearn")
    monkeypatch.setattr(effects, limit, 2)
    found = averaged(of(unit(3), scattered(40, 3), lambda a, b, c: a + b))
    assert len(found["one"]) == 3 and found["two"] == []
    assert found["supported"] > 0


def test_every_study_has_something_to_show() -> None:
    """50 parameters with choices, 20 trials and an objective that jumps."""
    pytest.importorskip("sklearn")
    import numpy as np

    rng = np.random.default_rng(8)
    axes = [Axis(f"c{i}", Domain(values=("a", "b", "c", "d")), True) for i in range(50)]
    points = [tuple(rng.choice(list("abcd"), size=50).tolist()) for _ in range(20)]
    found = averaged(of(axes, points, lambda *p: float(p[0] == "a") + 10 * float(p[1] == p[2])))
    assert found["status"] in effects.STATUSES and found["two"] == []


# --- what the commands do ----------------------------------------------------------------------


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture
def loaded(monkeypatch: pytest.MonkeyPatch) -> StudyResults:
    """A study of 11 of the 12 points, which needs the model, read by the command."""
    results = grid_study()
    front = tuple(n for n in results.pareto if n != results.trials[-1].number)
    results = replace(results, trials=results.trials[:-1], pareto=front)
    monkeypatch.setattr("k4opt.optimization.cli.load_results", lambda path: results)
    return results


def exported(tmp_path: Path, *more: str, err: io.StringIO) -> Path:
    path = tmp_path / "study.json"
    command = ["study", "export", "s", "--format", "json", "--output", str(path), *more]
    assert main(command, stdout=io.StringIO(), stderr=err) == 0
    return path


def test_an_export_holds_the_averages_and_reads_back_without_them(
    tmp_path: Path, loaded: StudyResults
) -> None:
    err = io.StringIO()
    text = exported(tmp_path, err=err).read_text()
    data = json.loads(text)
    assert [o["label"] for o in data["effects"]["studies"][0]["objectives"]] == [
        o.label for o in loaded.scope.criteria.objectives
    ]
    assert data["effects"]["made_with"]["k4opt"] and data["effects"]["settings"]["folds"] == 10
    assert StudyResults.from_dict(data).to_dict() == loaded.to_dict()
    with pytest.raises(OptimizationError, match="effects"):
        StudyResults.from_dict(data | {"effects": []})
    del data["effects"]
    assert data == loaded.to_dict()
    assert "\x1b" not in err.getvalue() and "\r" not in err.getvalue()  # a log
    assert "Parameter effects" in err.getvalue()


def test_an_export_without_effects_is_the_study_alone(tmp_path: Path, loaded: StudyResults) -> None:
    err = io.StringIO()
    assert exported(tmp_path, "--no-effects", err=err).read_text() == loaded.to_json()
    assert err.getvalue() == ""


def test_standard_output_holds_nothing_but_the_export(loaded: StudyResults) -> None:
    out, err = io.StringIO(), Terminal()
    assert main(["study", "export", "s", "--format", "json"], stdout=out, stderr=err) == 0
    assert "effects" in json.loads(out.getvalue())


def test_a_person_sees_each_step_a_bar_and_what_came_of_it(
    tmp_path: Path, loaded: StudyResults, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sklearn")
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.delenv("NO_COLOR", raising=False)
    err = Terminal()
    exported(tmp_path, err=err)
    text = err.getvalue()
    plain = re.sub(r"\x1b\[[0-9;]*[mKA]", "", text)
    for step in (
        "reading the study",
        "averaging π⁰ photons resolved",
        "averaging Readout channels",
    ):
        assert f"✔ {step}" in plain
    assert "22/22 fits" in plain and "━" in plain and "\x1b[36m" in text
    assert "written" in plain and "local.html" in plain
    monkeypatch.setenv("NO_COLOR", "1")
    (tmp_path / "study.json").unlink()
    err = Terminal()
    exported(tmp_path, err=err)
    assert not re.search(r"\x1b\[[0-9;]*m", err.getvalue())  # redrawn, without color


def test_ctrl_c_writes_nothing(
    tmp_path: Path, loaded: StudyResults, monkeypatch: pytest.MonkeyPatch
) -> None:
    surrogate = pytest.importorskip("k4opt.optimization._surrogate")

    def stopped(*args: Any, **kwargs: Any) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(surrogate, "left_out", stopped)
    path, err = tmp_path / "study.json", io.StringIO()
    command = ["study", "export", "s", "--format", "json", "--output", str(path)]
    assert main(command, stdout=io.StringIO(), stderr=err) == 1
    assert not list(tmp_path.iterdir()) and "--no-effects" in err.getvalue()


def test_a_file_that_exists_is_refused_before_anything_is_computed(
    tmp_path: Path, loaded: StudyResults, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("k4opt.optimization.cli.watched", lambda *a, **k: pytest.fail("computed"))
    (tmp_path / "study.json").write_text("mine")
    command = ["study", "export", "s", "--format", "json", "--output", str(tmp_path / "study.json")]
    assert main(command, stdout=io.StringIO(), stderr=io.StringIO()) == 1
    assert (tmp_path / "study.json").read_text() == "mine"


@pytest.mark.parametrize("terminal", [True, False])
def test_an_export_goes_on_whatever_happens_to_its_averages(
    tmp_path: Path, loaded: StudyResults, monkeypatch: pytest.MonkeyPatch, terminal: bool
) -> None:
    def broken(*args: Any) -> None:
        raise OverflowError("too large a sum")

    monkeypatch.setattr(effects, "_summarize", broken)
    err = Terminal() if terminal else io.StringIO()
    assert exported(tmp_path, err=err).read_text() == loaded.to_json()
    assert "no averages: OverflowError: too large a sum" in err.getvalue()


def test_a_file_in_no_directory_is_refused_before_anything_is_computed(
    tmp_path: Path, loaded: StudyResults, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("k4opt.optimization.cli.watched", lambda *a, **k: pytest.fail("computed"))
    err = io.StringIO()
    command = ["study", "export", "s", "--format", "json", "--output", str(tmp_path / "no/s.json")]
    assert main(command, stdout=io.StringIO(), stderr=err) == 1
    assert "there is no directory" in err.getvalue()


def test_a_study_that_cannot_be_read_ends_its_step(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(path: str) -> StudyResults:
        raise OptimizationError("no study there")

    monkeypatch.setattr("k4opt.optimization.cli.load_results", broken)
    err = Terminal()
    assert main(["study", "export", "s", "--format", "json"], stdout=io.StringIO(), stderr=err) == 1
    assert re.search("✘[^\n]*reading the study[^\n]*\n", err.getvalue())


def test_an_export_never_grows_beyond_what_studio_opens() -> None:
    read = (ROOT / "studio" / "src" / "results" / "read.ts").read_text()
    found = re.search(r"LARGEST = (\d+) \* 1024 \* 1024;", read)
    assert found is not None and int(found[1]) * 2**20 == exporting.LARGEST
