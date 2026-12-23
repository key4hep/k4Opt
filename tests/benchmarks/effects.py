"""Benchmark of the averages of ``k4opt.optimization.effects`` against functions whose averages are
known.

Not a test (pytest does not collect it) and no thresholds: it prints, and with ``--output`` writes
as JSON, how well the model's averages match the true ones, and how far its skill, which decides
whether they are shown, can be trusted. Nothing here is a detector: no setting of the model may
rest on one study. The functions are in two sets: ``development``, to choose settings with, and
``final``, to be run once they are chosen::

    python tests/benchmarks/effects.py                        # the development functions
    python tests/benchmarks/effects.py --set final            # those held back
    python tests/benchmarks/effects.py --starts 2 5 10        # where the fit starts from
    python tests/benchmarks/effects.py --set noise            # how often noise is shown
    python tests/benchmarks/effects.py --set scale            # time and memory, up to 20,000 trials
    python tests/benchmarks/effects.py --set special          # units, constants, designs that fail
    python tests/benchmarks/effects.py --set measured         # a real study against a finer grid

Each case is a function, a number of trials, a way of choosing them (evenly at random, on a coarse
grid, clustered around one place, or by Optuna's TPE as a study does), a noise and a seed. Columns:

- ``random``, ``blocked``: the skill with trials left out at random, as k4opt does it, and by
  neighborhood, so that a trial left out has no close neighbor left;
- ``dense``: the skill against the function itself, at random points of the whole domain: what the
  other two estimate;
- ``curve``, ``well``, ``weak``: the error of the curves, and of the surfaces where they are said to
  be well and weakly supported, as shares of the function's spread (its standard deviation);
- ``band``: the error of the ends of the bands where they are shown, as a share of that spread;
- ``wide``: how wide they are, as a share of the true ones (in the JSON also ``narrowest``, the one
  of a case that falls short most, of those that are not narrow in truth);
- ``forest``: the dense skill of a random forest, for comparison;
- ``said``: what k4opt says of the case.
"""

from __future__ import annotations

import argparse
import csv
import itertools
import json
import resource
import statistics
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from multiprocessing import get_context
from pathlib import Path
from typing import Any

import numpy as np

from k4opt.optimization import _surrogate, effects
from k4opt.optimization.effects import Axis, Samples
from k4opt.problem import Domain

DENSE = 4096
MEASURED = Path(__file__).parents[1] / "fixtures" / "optimization" / "cld-pi0-resolved.csv"


@dataclass(frozen=True)
class Function:
    """A function of ``axes``; ``of`` takes a list of columns, one for each axis."""

    axes: tuple[Axis, ...]
    of: Callable[[list[Any]], Any]


def numbers(*ranges: tuple[float, float]) -> tuple[Axis, ...]:
    return tuple(Axis(f"x{i + 1}", Domain(range=each)) for i, each in enumerate(ranges))


def branin(x: list[Any]) -> Any:
    a, b = x
    return (
        (b - 5.1 / (4 * np.pi**2) * a**2 + 5 / np.pi * a - 6) ** 2
        + 10 * (1 - 1 / (8 * np.pi)) * np.cos(a)
        + 10
    )


def hartmann(x: list[Any]) -> Any:
    alpha = np.array([1.0, 1.2, 3.0, 3.2])
    a = np.array(
        [
            [10, 3, 17, 3.5, 1.7, 8],
            [0.05, 10, 17, 0.1, 8, 14],
            [3, 3.5, 1.7, 10, 17, 8],
            [17, 8, 0.05, 10, 0.1, 14],
        ]
    )
    p = 1e-4 * np.array(
        [
            [1312, 1696, 5569, 124, 8283, 5886],
            [2329, 4135, 8307, 3736, 1004, 9991],
            [2348, 1451, 3522, 2883, 3047, 6650],
            [4047, 8828, 8732, 5743, 1091, 381],
        ]
    )
    points = np.stack(x, axis=-1)
    return -(alpha * np.exp(-(a * (points[..., None, :] - p) ** 2).sum(axis=-1))).sum(axis=-1)


def rosenbrock(x: list[Any]) -> Any:
    return sum(100 * (b - a**2) ** 2 + (1 - a) ** 2 for a, b in itertools.pairwise(x))


def rastrigin(x: list[Any]) -> Any:
    return sum(a**2 - 10 * np.cos(2 * np.pi * a) + 10 for a in x)


def sobol_g(x: list[Any]) -> Any:
    product = 1.0
    for a, weight in zip(x, (0, 1, 4.5, 9, 99, 99, 99, 99), strict=True):
        product = product * (np.abs(4 * a - 2) + weight) / (1 + weight)
    return product


def friedman(x: list[Any]) -> Any:
    return 10 * np.sin(np.pi * x[0] * x[1]) + 20 * (x[2] - 0.5) ** 2 + 10 * x[3] + 5 * x[4]


def steps(x: list[Any]) -> Any:
    return 2.0 * (x[0] > 0.35) + 1.0 * ((x[1] > 0.6) & (x[0] > 0.35)) + 0.3 * x[2]


MIXED = (
    Axis("size", Domain(range=(1.0, 20.0))),
    Axis("layers", Domain(range=(10, 40)), integer=True),
    Axis("thickness", Domain(values=(1.4, 1.9, 2.6))),
    Axis("material", Domain(values=("W", "Pb", "Cu")), choices=True),
)


def mixed(x: list[Any]) -> Any:
    size, layers, thickness, material = x
    density = np.select([material == "W", material == "Pb"], [1.0, 0.6], 0.3)
    return (
        0.1 * np.asarray(size, float)
        + 30 / np.asarray(layers, float) * np.asarray(thickness, float)
        + density * (np.asarray(size, float) - 10) / 5
    )


UNIT = (0.0, 1.0)
DEVELOPMENT = {
    "branin": Function(numbers((-5, 10), (0, 15)), branin),
    "ishigami": Function(
        numbers(*[(-np.pi, np.pi)] * 3),
        lambda x: np.sin(x[0]) + 7 * np.sin(x[1]) ** 2 + 0.1 * x[2] ** 4 * np.sin(x[0]),
    ),
    "friedman": Function(numbers(*[UNIT] * 10), friedman),
    "steps": Function(numbers(*[UNIT] * 3), steps),
    "hidden": Function(  # an interaction no curve shows, and parameters without an effect
        numbers(*[UNIT] * 5), lambda x: 3 * x[0] + 6 * (x[1] - 0.5) * (x[2] - 0.5)
    ),
}
FINAL = {
    "hartmann": Function(numbers(*[UNIT] * 6), hartmann),
    "rosenbrock": Function(numbers(*[(-2, 2)] * 4), rosenbrock),
    "rastrigin": Function(numbers(*[(-5.12, 5.12)] * 2), rastrigin),
    "sobol-g": Function(numbers(*[UNIT] * 8), sobol_g),
    "mixed": Function(MIXED, mixed),
}
FUNCTIONS = DEVELOPMENT | FINAL


def drawn(axis: Axis, rng: Any, count: int) -> Any:
    """``count`` values of ``axis``, each equally likely."""
    listed = axis.listed
    if listed is not None:
        return np.array(listed, dtype=object if axis.choices else None)[
            rng.integers(len(listed), size=count)
        ]
    return rng.uniform(*axis.ends, size=count)


def noisy(function: Function, x: list[Any], noise: str, rng: Any, spread: float) -> tuple[Any, Any]:
    """The function at ``x`` as measured, and the uncertainties recorded."""
    values = np.asarray(function.of(x), float)
    share = {"none": 0.0, "even": 0.1, "uneven": rng.choice([0.03, 0.6], size=len(values))}[noise]
    sigma = np.broadcast_to(np.asarray(share) * spread, values.shape)
    return values + sigma * rng.normal(size=len(values)), sigma


def tpe(function: Function, count: int, noise: str, rng: Any, spread: float) -> tuple[Any, ...]:
    """Trials as Optuna's TPE proposes them, from what was measured before."""
    import optuna

    optuna.logging.set_verbosity(optuna.logging.ERROR)
    study = optuna.create_study(
        sampler=optuna.samplers.TPESampler(seed=int(rng.integers(2**31)), multivariate=False)
    )
    points, values, sigmas = [], [], []
    for _ in range(count):
        trial = study.ask()
        point = []
        for axis in function.axes:
            if axis.domain.values is not None:
                point.append(trial.suggest_categorical(axis.name, axis.domain.values))
            elif axis.integer:
                point.append(trial.suggest_int(axis.name, *axis.domain.range))
            else:
                point.append(trial.suggest_float(axis.name, *axis.domain.range))
        value, sigma = noisy(function, [np.array([each]) for each in point], noise, rng, spread)
        study.tell(trial, float(value[0]))
        points.append(tuple(point))
        values.append(float(value[0]))
        sigmas.append(float(sigma[0]))
    return points, values, sigmas


def trials(
    function: Function, count: int, design: str, noise: str, rng: Any, spread: float
) -> Samples:
    axes = function.axes
    if design == "adaptive":
        points, values, sigmas = tpe(function, count, noise, rng, spread)
    else:
        columns = [drawn(axis, rng, count) for axis in axes]
        if design == "grid":  # 5 values of each range, some of their combinations
            columns = [
                c
                if a.listed is not None
                else a.ends[0] + rng.integers(5, size=count) / 4 * (a.ends[1] - a.ends[0])
                for a, c in zip(axes, columns, strict=True)
            ]
        if design == "clustered":  # 4 of 5 trials within a tenth of the range around one place
            near = rng.random(count) < 0.8
            for i, axis in enumerate(axes):
                if axis.listed is None:
                    low, high = axis.ends
                    middle = rng.uniform(0.2, 0.8)
                    close = middle + rng.normal(scale=0.05, size=count)
                    columns[i] = np.where(
                        near, low + np.clip(close, 0, 1) * (high - low), columns[i]
                    )
        measured, sigma = noisy(function, columns, noise, rng, spread)
        points = [tuple(row) for row in zip(*(c.tolist() for c in columns), strict=True)]
        values, sigmas = measured.tolist(), sigma.tolist()
    return Samples.merged(axes, list(zip(points, values, sigmas, strict=True)))


def blocks(rows: Any, parts: int, choices: Any) -> Any:
    """Which of ``parts`` neighborhoods each row is in."""
    middles = rows[_surrogate.spread_out(rows, parts, choices)]
    return _surrogate._distances(rows, middles, choices).sum(axis=2).argmin(axis=1)


def true_averages(function: Function, shown: tuple[int, ...], grids: Any, dense: list[Any]) -> Any:
    found = []
    for at in np.ndindex(*(len(grid) for grid in grids)):
        x = list(dense)
        for i, grid, k in zip(shown, grids, at, strict=True):
            x[i] = np.full(len(dense[i]), grid[k], dtype=np.asarray(dense[i]).dtype)
        found.append(float(np.mean(function.of(x))))
    return np.array(found)


def true_bands(function: Function, index: int, grid: Any, dense: list[Any]) -> tuple[Any, Any]:
    ends = []
    for value in grid:
        x = list(dense)
        x[index] = np.full(len(dense[index]), value, dtype=np.asarray(dense[index]).dtype)
        values = np.sort(np.broadcast_to(function.of(x), len(dense[index])))
        out = effects.tail(len(values))
        ends.append((values[out], values[-1 - out]))
    low, high = np.array(ends, float).T
    return low, high


def r2(truth: Any, guess: Any) -> float:
    return float(1 - ((truth - guess) ** 2).sum() / ((truth - truth.mean()) ** 2).sum())


def case(name: str, count: int, design: str, noise: str, seed: int, starts: int) -> dict[str, Any]:
    from sklearn.ensemble import RandomForestRegressor

    function = FUNCTIONS[name]
    rng = np.random.default_rng([seed, count, len(name)])
    dense = [
        drawn(axis, np.random.default_rng([99, i]), DENSE) for i, axis in enumerate(function.axes)
    ]
    truth = np.asarray(function.of(dense), float)
    spread = float(truth.std())
    samples = trials(function, count, design, noise, rng, spread)
    said, problem = effects.analyzed(samples, lambda: None, effects.needs_model(samples), starts)
    assert problem is None, problem
    varied, _ = samples.varied()
    encoding = _surrogate._Encoding(varied.axes)
    rows = encoding.all(varied.points)
    values = np.array(varied.values)
    variances = np.array(varied.uncertainties) ** 2
    skills = {}
    for way, part in (
        ("random", _surrogate.folds(len(rows), effects.FOLDS)),
        ("blocked", blocks(rows, effects.FOLDS, encoding.choices)),
    ):
        guess = _surrogate.left_out(encoding, rows, values, variances, part, starts=starts)
        skills[way] = _surrogate.skill(values, guess)
    began = time.perf_counter()
    model = _surrogate._Model(encoding, rows, values, variances, starts)
    took = time.perf_counter() - began
    everywhere = encoding.all(list(zip(*(np.asarray(c).tolist() for c in dense), strict=True)))
    forest = RandomForestRegressor(300, random_state=0, n_jobs=1).fit(rows, values)
    curves = [axis.shown(effects.CURVE, cells=False) for axis in varied.axes]
    surfaces = [axis.shown(effects.SURFACE, cells=True) for axis in varied.axes]
    one, two = model.averages(curves, surfaces)
    support = _surrogate._Support(varied, surfaces)
    few = [column[:1024] for column in dense]
    errors = [
        ((mean - true_averages(function, (i,), [curves[i]], few)) ** 2).mean()
        for i, mean in enumerate(one)
    ]
    off_band, widths, true_widths = [], [], []
    for i, curve in enumerate(said["one"]):
        given = [k for k, end in enumerate(curve["low"]) if end is not None]
        if not given:
            continue
        ends = true_bands(function, i, curves[i], few)
        low, high = (np.array(curve[key], float)[given] for key in ("low", "high"))
        true_low, true_high = (each[given] for each in ends)
        off_band.append(((low - true_low) ** 2 + (high - true_high) ** 2).mean() / 2)
        widths.append(float((high - low).mean()))
        true_widths.append(float((true_high - true_low).mean()))
    by_state: dict[str, list[float]] = {"s": [], "w": []}
    for (j, i), mean in list(two.items())[:6]:  # the first four parameters: those that matter
        off = (mean.ravel() - true_averages(function, (j, i), [surfaces[j], surfaces[i]], few)) ** 2
        for state, error in zip(support((j, i), [surfaces[j], surfaces[i]]), off, strict=True):
            if state in by_state:
                by_state[state].append(float(error))
    share = {k: float(np.sqrt(np.mean(v))) / spread if v else None for k, v in by_state.items()}
    return {
        "function": name,
        "trials": count,
        "design": design,
        "noise": noise,
        "seed": seed,
        "starts": starts,
        **skills,
        "dense": r2(truth, model.predict(everywhere)),
        "forest": r2(truth, forest.predict(everywhere)),
        "curve": float(np.sqrt(np.mean(errors))) / spread,
        "band": float(np.sqrt(np.mean(off_band))) / spread if off_band else None,
        "wide": sum(widths) / sum(true_widths) if sum(true_widths) > 0 else None,
        "narrowest": min(
            (w / t for w, t in zip(widths, true_widths, strict=True) if t > 0.1 * spread),
            default=None,
        ),
        "well": share["s"],
        "weak": share["w"],
        "curves": [each.tolist() for each in one],
        "spread": spread,
        "seconds": took,
        "said": said["status"],
    }


def cases(
    functions: dict[str, Function], seeds: int, starts: list[int]
) -> Iterator[tuple[Any, ...]]:
    for name in functions:
        for count in (20, 60, 200):
            for design in ("even", "grid", "clustered", "adaptive"):
                for noise in ("none", "even", "uneven") if design == "even" else ("even",):
                    for seed in range(seeds):
                        for each in starts:
                            yield name, count, design, noise, seed, each


def shown(value: float | None) -> str:
    return "    -" if value is None else f"{max(value, -9.99):5.2f}"


def table(found: list[dict[str, Any]], by: tuple[str, ...]) -> None:
    """The median of each group, and what k4opt said of its cases."""
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for each in found:
        groups.setdefault(tuple(each[key] for key in by), []).append(each)
    columns = ("random", "blocked", "dense", "forest", "curve", "band", "wide", "well", "weak")
    print("  ".join([*(f"{key:<10}" for key in by), *(f"{c:>7}" for c in columns), "said"]))
    for key, group in groups.items():
        medians = []
        for column in columns:
            values = [each[column] for each in group if each[column] is not None]
            medians.append(f"{shown(statistics.median(values) if values else None):>7}")
        said = {s: sum(e["said"] == s for e in group) for s in effects.STATUSES}
        print(
            "  ".join([*(f"{k!s:<10}" for k in key), *medians]),
            "",
            ", ".join(f"{n} {s}" for s, n in said.items() if n),
        )


def trust(found: list[dict[str, Any]]) -> None:
    """How often averages are shown of a model that says little of the whole domain, by the skill
    that decides."""
    print("\nShown (skill >= 0.2), though the skill over the whole domain is below 0.2:")
    for design in ("even", "grid", "clustered", "adaptive"):
        group = [each for each in found if each["design"] == design]
        for way in ("random", "blocked"):
            passed = [e for e in group if e[way] is not None and e[way] >= effects.SHOWN]
            wrong = [e for e in passed if e["dense"] < effects.SHOWN]
            good = [e for e in group if e["dense"] >= effects.STRONG]
            lost = [e for e in good if e not in passed]
            bad = sum(e["said"] == effects.PREDICTED for e in wrong) if way == "random" else None
            print(
                f"  {design:<10}{way:<8} {len(wrong):3} of {len(passed):3} shown"
                f"; good ones not shown: {len(lost):3} of {len(good):3}"
                + (f"; without a warning: {bad}" if bad is not None else "")
            )


def initialization(found: list[dict[str, Any]]) -> None:
    """How the averages change with the number of places the fit starts from."""
    by: dict[tuple[Any, ...], dict[int, dict[str, Any]]] = {}
    for each in found:
        key = tuple(each[k] for k in ("function", "trials", "design", "noise", "seed"))
        by.setdefault(key, {})[each["starts"]] = each
    most = max(each["starts"] for each in found)
    print(f"\nStarting points, compared with {most}:")
    for starts in sorted({each["starts"] for each in found}):
        pairs = [(group[starts], group[most]) for group in by.values()]
        apart = [
            max(
                float(np.abs(np.subtract(a, b)).max())
                for a, b in zip(*(p["curves"] for p in pair), strict=True)
            )
            / pair[0]["spread"]
            for pair in pairs
        ]
        skill = [abs((a["random"] or 0) - (b["random"] or 0)) for a, b in pairs]
        dense = [a["dense"] - b["dense"] for a, b in pairs]
        print(
            f"  {starts:3}: curves differ by more than 5% of the spread in "
            f"{sum(d > 0.05 for d in apart):3} of {len(apart)}, skill by more than 0.05 in "
            f"{sum(d > 0.05 for d in skill):3}; dense skill worse by 0.05 in "
            f"{sum(d < -0.05 for d in dense):3}, better in {sum(d > 0.05 for d in dense):3}; "
            f"another status in {sum(a['said'] != b['said'] for a, b in pairs):3}; "
            f"{statistics.mean(a['seconds'] for a, _ in pairs):.2f} s a fit"
        )


def noise_case(count: int, wide: int, seed: int) -> float | None:
    rng = np.random.default_rng([7, count, wide, seed])
    encoding = _surrogate._Encoding(numbers(*[UNIT] * wide))
    rows, values = rng.random((count, wide)), rng.normal(size=count)
    part = _surrogate.folds(count, effects.FOLDS)
    return _surrogate.skill(
        values, _surrogate.left_out(encoding, rows, values, np.zeros(count), part)
    )


def noise(seeds: int, pool: Any) -> None:
    print("Pure noise: how often its averages would be shown")
    for count in (10, 20, 40, 100):
        for wide in (2, 5, 10):
            found = list(
                pool.map(noise_case, [count] * seeds, [wide] * seeds, range(seeds), chunksize=4)
            )
            passed = sum(f is not None and f >= effects.SHOWN for f in found)
            print(f"  {count:4} trials, {wide:2} parameters: {passed / seeds:6.1%} of {seeds}")


KINDS = {
    "objective x 1e6": (1e6, 0.0, 1.0),
    "objective x 1e-6": (1e-6, 0.0, 1.0),
    "objective + 1000": (1.0, 1000.0, 1.0),
    "parameters x 1e-3": (1.0, 0.0, 1e-3),
}
SMALL = ("branin", "ishigami", "hidden")


def units_case(kind: str, name: str, seed: int) -> tuple[float, float]:
    """How far the skill and a curve, as a share of the spread, move in other units."""
    factor, shift, wide = KINDS[kind]
    function = FUNCTIONS[name]
    samples = trials(function, 40, "even", "even", np.random.default_rng([5, seed]), 1.0)
    other = Samples(
        numbers(*[(a.ends[0] * wide, a.ends[1] * wide) for a in function.axes]),
        tuple(tuple(v * wide for v in point) for point in samples.points),
        tuple(v * factor + shift for v in samples.values),
        tuple(u * factor for u in samples.uncertainties),
    )
    one, two = (effects.analyzed(s, lambda: None, True)[0] for s in (samples, other))
    size = float(np.std(samples.values))
    moved = [
        abs(v - (w - shift) / factor) / size
        for a, b in zip(one["one"], two["one"], strict=True)
        for v, w in zip(a["mean"], b["mean"], strict=True)
        if v is not None
    ]
    return abs((one["skill"] or 0) - (two["skill"] or 0)), max(moved, default=0.0)


def region_case(name: str, count: int, seed: int) -> dict[bool, dict[str, int]]:
    """The cells of the first two parameters where trials with x1 + x2 > 1.3 (as shares of their
    ranges) are invalid: by whether all of a cell is, and by how it is shown."""
    function = FUNCTIONS[name]
    samples = trials(function, count, "even", "even", np.random.default_rng([6, seed, count]), 1.0)
    works = [
        sum(a.place(v) for a, v in zip(samples.axes[:2], point[:2], strict=True)) <= 1.3
        for point in samples.points
    ]
    valid = [i for i, each in enumerate(works) if each]
    partial = Samples(
        samples.axes,
        tuple(samples.points[i] for i in valid),
        tuple(samples.values[i] for i in valid),
        tuple(samples.uncertainties[i] for i in valid),
        tuple(samples.points[i] for i, each in enumerate(works) if not each),
    )
    counts = {True: dict.fromkeys("swnx", 0), False: dict.fromkeys("swnx", 0)}
    said, _ = effects.analyzed(partial, lambda: None, True)
    side = effects.SURFACE
    for k, state in enumerate(said["two"][0]["support"] if said["two"] else ""):
        low = k // side / side + k % side / side
        if low >= 1.3 or low + 2 / side <= 1.3:
            counts[low >= 1.3][state] += 1
    return counts


def special(seeds: int, pool: Any) -> None:
    """What the other sets leave out: units, objectives that do not change, and domains of which a
    part gives no result."""
    print("Units: the largest change of the skill, and of a curve as a share of the spread")
    each = [(name, seed) for name in SMALL for seed in range(seeds)]
    for kind in KINDS:
        found = list(pool.map(units_case, [kind] * len(each), *zip(*each, strict=True)))
        print(f"  {kind:<18} {max(a for a, _ in found):.1e}  {max(b for _, b in found):.1e}")

    print("\nObjectives without a signal: what is said of them")
    rng = np.random.default_rng(1)
    points = [tuple(row) for row in rng.random((40, 3)).tolist()]
    for name, values in {
        "constant": np.full(40, 3.7),
        "constant but for rounding": 3.7 + 1e-15 * rng.integers(3, size=40),
        "one trial apart": np.r_[np.full(39, 3.7), 5.0],
    }.items():
        measured = [(p, float(v), 0.0) for p, v in zip(points, values, strict=True)]
        samples = Samples.merged(numbers(*[UNIT] * 3), measured)
        said, _ = effects.analyzed(samples, lambda: None, effects.needs_model(samples))
        print(f"  {name:<26} {said['status']}, {said['reason']}")

    print("\nA domain of which a part is invalid: how its cells are shown")
    for name in ("branin", "ishigami"):
        for count in (40, 200):
            found = list(pool.map(region_case, [name] * seeds, [count] * seeds, range(seeds)))
            for wrong in (True, False):
                counts = {s: sum(f[wrong][s] for f in found) for s in "swnx"}
                total = max(1, sum(counts.values()))
                called = {"s": "well", "w": "weak", "n": "blank", "x": "known invalid"}
                shares = ", ".join(f"{counts[s] / total:4.0%} {called[s]}" for s in called)
                kind = "invalid" if wrong else "valid"
                print(f"  {name:<9} {count:3} trials, {kind:<7} cells: {shares}")


def measured() -> None:
    """The trials of a real study against measurements it did not have, on a grid: an example of
    what the skill of trials an optimizer chose does not say. No setting may be chosen with it."""
    lines = [line for line in MEASURED.read_text().splitlines() if not line.startswith("#")]
    rows = [(kind, *map(float, rest)) for kind, *rest in csv.reader(lines[1:])]
    axes = numbers((2.5, 20), (0.1, 4))
    samples = Samples.merged(axes, [((a, b), v, u) for k, a, b, v, u in rows if k == "sampled"])
    grid = [((a, b), v) for k, a, b, v, _ in rows if k == "grid"]
    said, problem = effects.analyzed(samples, lambda: None, True)
    assert problem is None, problem
    encoding = _surrogate._Encoding(axes)
    variances = np.array(samples.uncertainties) ** 2
    model = _surrogate._Model(
        encoding, encoding.all(samples.points), np.array(samples.values), variances
    )
    truth = np.array([v for _, v in grid])
    guess = model.predict(encoding.all([p for p, _ in grid]))
    print(f"{len(samples.points)} trials: {said['status']}, skill {said['skill']:.2f}")
    print(f"against {len(grid)} grid points up to 10 mm: R2 {r2(truth, guess):.2f}")
    print("  cell size   measured, by threshold   predicted")
    for size in sorted({p[0] for p, _ in grid}):
        here = np.array([p[0] == size for p, _ in grid])
        low, high, below, above = (f(x[here]) for x in (truth, guess) for f in (np.min, np.max))
        print(f"  {size:6} mm   {low:5.2f} to {high:4.2f}           {below:5.2f} to {above:4.2f}")


def scale() -> None:
    print("Time and memory of one objective")
    for count, wide in ((40, 3), (200, 5), (200, 20), (1000, 20), (5000, 20), (20000, 20)):
        rng = np.random.default_rng(0)
        axes = numbers(*[UNIT] * wide)
        x = rng.random((count, wide))
        values = 3 * x[:, 0] + 6 * (x[:, 1] - 0.5) * (x[:, 2] - 0.5) + 0.15 * rng.normal(size=count)
        samples = Samples(
            axes, tuple(map(tuple, x.tolist())), tuple(values.tolist()), (0.15,) * count
        )
        began = time.perf_counter()
        found, problem = effects.analyzed(samples, lambda: None, True)
        assert problem is None, problem
        took = time.perf_counter() - began
        size = len(effects.compact(found))
        memory = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024**2
        print(
            f"  {count:6} trials, {wide:2} parameters: {took:6.1f} s, {size / 1000:6.0f} kB, "
            f"at most {memory:.1f} GiB so far; {found['used']} used, skill {found['skill']:.2f}",
            flush=True,
        )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument(
        "--set",
        default="development",
        choices=("development", "final", "noise", "scale", "special", "measured"),
    )
    parser.add_argument("--seeds", type=int, default=5, help="cases of each kind (noise: 40 times)")
    parser.add_argument("--starts", type=int, nargs="+", default=[effects.STARTS])
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--output", type=Path, help="write every case here, as JSON")
    args = parser.parse_args()
    if args.set == "scale":
        scale()
        return
    if args.set == "measured":
        measured()
        return
    with ProcessPoolExecutor(args.workers, get_context("spawn")) as pool:
        if args.set == "noise":
            noise(args.seeds * 40, pool)
            return
        if args.set == "special":
            special(args.seeds, pool)
            return
        functions = DEVELOPMENT if args.set == "development" else FINAL
        each = list(zip(*cases(functions, args.seeds, args.starts), strict=True))
        found = list(pool.map(case, *each, chunksize=2))
    kept = [f for f in found if f["starts"] == args.starts[0]]
    table(kept, ("function", "trials"))
    print()
    table(kept, ("design", "noise"))
    trust(kept)
    if len(args.starts) > 1:
        initialization(found)
    if args.output is not None:
        args.output.write_text(json.dumps(found) + "\n")


if __name__ == "__main__":
    main()
