"""Internal: the model behind predicted averages, a Gaussian process, and its averages.

The kernel is a squared exponential with one length scale for each parameter (all choices of a
categorical one are equally far apart), so it is a product with a factor for each parameter. The
average of the model over a parameter is then the average of that factor, a sum or an error
function: no points are drawn, and the averages are the model's own to rounding. How far the model
goes to either side of them has no such form: for that, it is asked at points that cover the domain.

The recorded uncertainty of each trial is noise of its own, independent of the other trials', and
one more noise is fitted. Trials of a study may share their events, so that their fluctuations go
together: the model does not know. Everything is scaled by the mean and spread of the trials of one
fit, the uncertainties too. The one module that imports scikit-learn, SciPy and NumPy.

It all runs on one thread: the matrices are small, so that more threads, by default one for each
core of the machine, take as long and keep every core busy.
"""

from __future__ import annotations

import itertools
import warnings
from collections.abc import Callable, Sequence
from typing import Any

import numpy as np
from scipy.linalg import cho_solve, cholesky
from scipy.special import erf
from scipy.stats.qmc import Sobol
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import (
    ConstantKernel,
    Hyperparameter,
    Kernel,
    NormalizedKernelMixin,
    StationaryKernelMixin,
    WhiteKernel,
)
from threadpoolctl import threadpool_limits

from k4opt.evaluation import Scalar
from k4opt.optimization import effects
from k4opt.optimization.effects import Axis, Samples, cells_of

Array = Any  # NumPy ships its types, but the checks run where it is not installed


class _PerParameter(StationaryKernelMixin, NormalizedKernelMixin, Kernel):  # type: ignore[misc]
    """A squared exponential with one length scale for each parameter; ``choices`` says which are
    choices."""

    def __init__(self, length_scale: Array, length_scale_bounds: Any, choices: Any) -> None:
        self.length_scale = length_scale
        self.length_scale_bounds = length_scale_bounds
        self.choices = choices

    @property
    def hyperparameter_length_scale(self) -> Any:
        return Hyperparameter(
            "length_scale", "numeric", self.length_scale_bounds, len(self.length_scale)
        )

    def __call__(self, X: Array, Y: Array = None, eval_gradient: bool = False) -> Any:  # noqa: N803
        distances = _distances(X, X if Y is None else Y, self.choices)
        distances = distances / np.asarray(self.length_scale) ** 2
        kernel = np.exp(-0.5 * distances.sum(axis=2))
        return (kernel, kernel[:, :, None] * distances) if eval_gradient else kernel


def _distances(one: Array, two: Array, choices: Any) -> Array:
    """The squared distance of each row of ``one`` to each of ``two``, for each parameter: 1 between
    any two ``choices``."""
    apart = one[:, None, :] - two[None, :, :]
    return np.where(np.asarray(choices), apart != 0, apart**2)


class _Encoding:
    """Configurations as the model takes them, one column for each parameter: a number between 0 and
    1 by its search domain, or which of its choices one is. A choice is compared with others alone,
    never by that number: any two are at a distance of 1, however many there are."""

    def __init__(self, axes: Sequence[Axis]) -> None:
        self.axes = axes
        self.choices = tuple(axis.choices for axis in axes)
        self.numbered = [
            {value: at for at, value in enumerate(axis.domain.values or ())} if axis.choices else {}
            for axis in axes
        ]

    def one(self, index: int, values: Sequence[Scalar]) -> Array:
        """``values`` of one parameter."""
        axis, numbered = self.axes[index], self.numbered[index]
        return np.array(
            [numbered[v] if axis.choices else axis.place(v) for v in values], dtype=float
        )

    def all(self, points: Sequence[tuple[Scalar, ...]]) -> Array:
        return np.column_stack([self.one(i, [p[i] for p in points]) for i in range(len(self.axes))])

    def covering(self, count: int) -> Array:
        """``count`` rows, a power of 2, that cover the search domain evenly: always the same."""
        shares = Sobol(len(self.axes), scramble=False).random(count) + 0.5 / count
        columns = []
        for index, axis in enumerate(self.axes):
            every, share = axis.every, shares[:, index]
            columns.append(
                share
                if every is None
                else self.one(index, [every[int(each * len(every))] for each in share.tolist()])
            )
        return np.column_stack(columns)


def spread_out(rows: Array, count: int, choices: Sequence[bool]) -> Array:
    """The indices of ``count`` rows that cover all of them: from the one nearest the middle on,
    always the one farthest from those chosen."""
    if len(rows) <= count:
        return np.arange(len(rows))
    numbers = rows[:, ~np.asarray(choices)]
    chosen = [int(((numbers - 0.5) ** 2).sum(axis=1).argmin())]
    nearest = np.full(len(rows), np.inf)
    for _ in range(count - 1):
        last = _distances(rows, rows[chosen[-1]][None], choices)[:, 0].sum(axis=1)
        nearest = np.minimum(nearest, last)
        chosen.append(int(nearest.argmax()))
    return np.array(chosen)


class _Model:
    """A Gaussian process fitted to ``rows``, their ``values`` and squared uncertainties
    ``noise``."""

    def __init__(
        self,
        encoding: _Encoding,
        rows: Array,
        values: Array,
        noise: Array,
        starts: int = effects.STARTS,
    ) -> None:
        self.encoding, self.rows = encoding, rows
        self.mean, self.spread = float(values.mean()), float(values.std())
        # values that differ by rounding alone are all the same
        self.flat = self.spread <= 1e-12 * max(abs(self.mean), 1e-300)
        if self.flat:
            return
        scaled = (values - self.mean) / self.spread
        noise = np.maximum(noise / self.spread**2, 1e-10)
        some = spread_out(rows, effects.LENGTH_SCALE_TRIALS, encoding.choices)
        kernel = ConstantKernel(1.0, (1e-2, 1e2)) * _PerParameter(
            np.full(len(encoding.axes), 0.5), effects.LENGTH_SCALES, encoding.choices
        ) + WhiteKernel(0.05, (1e-5, 1.0))
        with warnings.catch_warnings():  # a length scale at a bound is what the bound is for
            warnings.simplefilter("ignore")
            fit = GaussianProcessRegressor(
                kernel, alpha=noise[some], n_restarts_optimizer=starts - 1, random_state=0
            ).fit(rows[some], scaled[some])
        product, white = fit.kernel_.k1, fit.kernel_.k2
        self.variance = float(product.k1.constant_value)
        self.scales = np.asarray(product.k2.length_scale, dtype=float)
        covariance = self._kernel(rows, rows)
        covariance[np.diag_indices(len(rows))] += white.noise_level + noise
        lower = cholesky(covariance, lower=True, overwrite_a=True)
        self.weights = cho_solve((lower, True), scaled)

    def _kernel(self, one: Array, two: Array, without: int | None = None) -> Array:
        """The kernel between two sets of rows, but for the factor of the parameter ``without``."""
        choices = np.asarray(self.encoding.choices)
        kept = np.arange(len(choices)) != without
        a, b = ((each / self.scales)[:, ~choices & kept] for each in (one, two))
        apart = np.maximum((a**2).sum(axis=1)[:, None] + (b**2).sum(axis=1) - 2 * a @ b.T, 0)
        for i in np.flatnonzero(choices & kept):
            apart += (one[:, i][:, None] != two[:, i]) / self.scales[i] ** 2
        return self.variance * np.exp(-0.5 * apart)

    def predict(self, rows: Array) -> Array:
        if self.flat:
            return np.full(len(rows), self.mean)
        return self.mean + self.spread * self._kernel(rows, self.rows) @ self.weights

    def _factor(self, index: int, values: Sequence[Scalar]) -> Array:
        """The factor of one parameter between ``values`` of it and each trial."""
        apart = self.encoding.one(index, values)[:, None] - self.rows[:, index]
        squared = apart != 0 if self.encoding.choices[index] else apart**2
        return np.exp(-0.5 * squared / self.scales[index] ** 2)

    def _averaged(self, index: int) -> Array:
        """That factor averaged over the parameter's search domain, for each trial."""
        listed, scale = self.encoding.axes[index].listed, self.scales[index]
        if listed is not None and self.encoding.choices[index]:  # itself, and all others alike
            other = np.exp(-0.5 / scale**2)
            return np.full(len(self.rows), (1 + (len(listed) - 1) * other) / len(listed))
        if listed is not None:  # some at a time: a list can be long
            parts = (listed[i : i + 256] for i in range(0, len(listed), 256))
            return sum(self._factor(index, part).sum(axis=0) for part in parts) / len(listed)
        every = self.encoding.axes[index].every
        # each of many integers stands for the step around it, half of one beyond the ends
        half = 0.0 if every is None else 0.5 / (len(every) - 1)
        at = self.rows[:, index]
        wide = np.sqrt(2) * scale
        area: Array = erf((1 + half - at) / wide) + erf((at + half) / wide)
        return scale * np.sqrt(np.pi / 2) * area / (1 + 2 * half)

    def averages(
        self, curves: Sequence[Sequence[Scalar]], surfaces: Sequence[Sequence[Scalar]]
    ) -> tuple[list[Array], dict[tuple[int, int], Array]]:
        """The average at each value of ``curves`` of each parameter, over all others, and at each
        pair of values of ``surfaces`` (none for pairs that are not averaged)."""
        if self.flat:
            sizes = [len(grid) for grid in surfaces]
            pairs = [(j, i) for i in range(len(sizes)) for j in range(i)]
            return [np.full(len(grid), self.mean) for grid in curves], {
                (j, i): np.full((sizes[j], sizes[i]), self.mean) for j, i in pairs
            }
        logs = np.log(
            np.maximum([self._averaged(i) for i in range(len(self.scales))], np.finfo(float).tiny)
        )
        total = logs.sum(axis=0)
        scale = self.spread * self.variance
        one = [
            self.mean + scale * (self._factor(i, grid) * np.exp(total - logs[i])) @ self.weights
            for i, grid in enumerate(curves)
        ]
        factors = [self._factor(i, grid) for i, grid in enumerate(surfaces)]
        two = {
            (j, i): self.mean
            + scale
            * (factors[j] * (np.exp(total - logs[i] - logs[j]) * self.weights))
            @ factors[i].T
            for i in range(len(factors))
            for j in range(i)
        }
        return one, two

    def bands(self, curves: Sequence[Sequence[Scalar]]) -> list[tuple[Array, Array]]:
        """The ends of the band the model is in at each value of ``curves`` of each parameter, as
        all others vary."""
        if self.flat:
            return [(np.full(len(grid), self.mean),) * 2 for grid in curves]
        others = self.encoding.covering(effects.DRAWN)
        out = effects.tail(len(others))
        found = []
        for i, grid in enumerate(curves):
            weighted = self._kernel(others, self.rows, without=i) * self.weights
            values = np.sort(weighted @ self._factor(i, grid).T, axis=0)
            low, high = (self.mean + self.spread * values[at] for at in (out, -1 - out))
            found.append((low, high))
        return found


def folds(count: int, parts: int) -> Array:
    """Which of ``parts`` parts each of ``count`` configurations is left out with."""
    part: Array = np.empty(count, dtype=int)
    part[np.random.default_rng(0).permutation(count)] = np.arange(count) % parts
    return part


def skill(values: Array, predicted: Array) -> float | None:
    """How much better ``predicted`` is than the mean of the other configurations: 1 for exact
    predictions, 0 for none better. ``None`` if every configuration has the same value."""
    others = (values.sum() - values) / (len(values) - 1)
    mean = float(((values - others) ** 2).sum())
    return 1 - float(((values - predicted) ** 2).sum()) / mean if mean > 0 else None


def left_out(
    encoding: _Encoding,
    rows: Array,
    values: Array,
    noise: Array,
    part: Array,
    fitted: Callable[[], None] = lambda: None,
    starts: int = effects.STARTS,
) -> Array:
    """What each configuration is predicted as by a model that was fitted, all of it anew, without
    the configurations of its ``part``."""
    predicted = np.empty(len(values))
    for each in np.unique(part):
        kept = part != each
        model = _Model(encoding, rows[kept], values[kept], noise[kept], starts)
        predicted[~kept] = model.predict(rows[~kept])
        fitted()
    return predicted


def _near(axis: Axis, grid: Sequence[Scalar], points: Sequence[Scalar]) -> Array:
    """Which of ``points`` are near each value of ``grid``, both values of ``axis``."""
    if axis.choices:
        numbered = {value: at for at, value in enumerate(axis.domain.values or ())}
        one, two = (np.array([numbered[v] for v in each]) for each in (grid, points))
        return (one[:, None] == two).astype(float)
    at = np.array([axis.place(value) for value in grid])[:, None]
    near = np.abs(at - np.array([axis.place(point) for point in points]))
    return (near <= effects.NEARBY + 1e-9).astype(float)


class _Support:
    """How well the trials support a value shown: ``s`` well, ``w`` weakly, ``n`` not (no trial
    nearby), ``x`` for what is known to be invalid."""

    def __init__(self, samples: Samples, surfaces: Sequence[Sequence[Scalar]]) -> None:
        self.samples, self.surfaces = samples, surfaces
        # for each parameter, which trials are near each of its values
        self.near = [self._of(i, grid, samples.points) for i, grid in enumerate(surfaces)]
        # which of the values tried each trial has, for each parameter
        tried = [
            {value: at for at, value in enumerate(dict.fromkeys(p[i] for p in samples.points))}
            for i in range(len(samples.axes))
        ]
        self.tried: Array = np.array(
            [[each[p[i]] for p in samples.points] for i, each in enumerate(tried)], dtype=float
        )

    def _of(self, index: int, grid: Sequence[Scalar], points: Sequence[tuple[Any, ...]]) -> Array:
        if not points:
            return np.zeros((len(grid), 0))
        return _near(self.samples.axes[index], grid, [p[index] for p in points])

    def _covered(self, near: Sequence[Array], others: Sequence[int]) -> Array:
        """The share of the values of each parameter of ``others`` that the trials near a value
        shown are near to: of a pair, the trials that are near both of its values, each trial by
        itself. None of a parameter all those trials have the same value of: it can be near to
        many listed ones, or be one of two, and what the others change is unseen."""
        # not of those shown: every value of one by every other is too much for a long list
        every = np.vstack([self.near[k] for k in others])
        lengths = [len(self.near[k]) for k in others]
        starts: Array = np.cumsum([0, *lengths[:-1]])
        rows = []
        for first in near[0] > 0:
            there = near[1][:, first] if len(near) == 2 else np.ones((1, first.sum()))
            found = there @ every[:, first].T > 0
            share = np.add.reduceat(found, starts, axis=1, dtype=float) / lengths
            tried = self.tried[others][:, first]
            count = there.sum(axis=1, keepdims=True)
            differ = count * (there @ (tried**2).T) > (there @ tried.T) ** 2  # whole numbers
            rows.append(share * differ)
        return np.array(rows) if len(near) == 2 else np.concatenate(rows)

    def __call__(self, shown: tuple[int, ...], grids: Sequence[Sequence[Scalar]]) -> str:
        axes, invalid = self.samples.axes, self.samples.invalid
        near = [
            self._of(i, grid, self.samples.points) for i, grid in zip(shown, grids, strict=True)
        ]
        wrong = [self._of(i, grid, invalid) for i, grid in zip(shown, grids, strict=True)]
        shape = tuple(len(grid) for grid in grids)
        if len(shown) == 1:
            count, bad = near[0].sum(axis=1), wrong[0].sum(axis=1)
        else:
            count, bad = near[0] @ near[1].T, wrong[0] @ wrong[1].T

        def inside(points: Sequence[tuple[Any, ...]]) -> Array:
            """The cells one of ``points`` is in, not only near."""
            found: Array = np.zeros(shape, dtype=bool)
            cells = [
                cells_of(grid, axes[i], [point[i] for point in points])
                for i, grid in zip(shown, grids, strict=True)
            ]
            for cell in zip(*cells, strict=True):
                if None not in cell:
                    found[cell] = True
            return found

        held = inside(invalid)
        others = [k for k in range(len(axes)) if k not in shown]
        well = (count >= effects.WELL) & ~held
        if others:
            covered = self._covered(near, others)
            # one parameter that hardly varied there is not made up for by the others
            well &= covered.mean(axis=-1) >= effects.COVERED - 1e-9
            well &= covered.min(axis=-1) >= effects.EACH_COVERED - 1e-9
        state = np.where(well, "s", "w")
        state = np.where(count == 0, "n", state)
        # where as many nearby were invalid as measured, a cell is invalid. If nothing is averaged
        # there, what was found in the cell itself says so, and one that was measured is shown: the
        # invalid ones in it or nearby only make it weak
        mostly = (bad > 0) & (bad >= count)
        if not others:
            state = np.where(mostly & (state == "s"), "w", state)
            mostly = (held | mostly) & ~inside(self.samples.points)
        state = np.where(mostly, "x", state)
        return "".join(state.ravel())


@threadpool_limits.wrap(limits=1)  # type: ignore[untyped-decorator]
def predicted(
    samples: Samples,
    fitted: Callable[[], None],
    starts: int = effects.STARTS,
    held: bool = False,
) -> dict[str, Any]:
    """The averages of a model fitted to ``samples``, whose parameters all varied, and its skill;
    no averages where the skill is too low to show them, no bands where they are limited evidence.
    ``held`` says whether another parameter never varied. ``fitted`` is called after each fit."""
    encoding = _Encoding(samples.axes)
    rows = encoding.all(samples.points)
    some = spread_out(rows, effects.MOST_TRIALS, encoding.choices)
    rows = rows[some]
    values = np.array(samples.values, dtype=float)[some]
    noise = np.array(samples.uncertainties, dtype=float)[some] ** 2
    if not (np.isfinite(rows).all() and np.isfinite(values).all() and np.isfinite(noise).all()):
        raise ValueError("a value is not finite")
    part = folds(len(rows), effects.FOLDS)
    guessed = left_out(encoding, rows, values, noise, part, fitted, starts)
    found = skill(values, guessed)
    result: dict[str, Any] = {"used": len(rows), "skill": found}
    if found is None or not np.isfinite(found) or found < effects.SHOWN:
        fitted()
        return result | {"skill": found if found is not None and np.isfinite(found) else None}
    model = _Model(encoding, rows, values, noise, starts)
    fitted()
    axes = samples.axes
    curves = [axis.shown(effects.CURVE, cells=False) for axis in axes]
    surfaces = [axis.shown(effects.SURFACE, cells=True) for axis in axes]
    cells = sum(len(a) * len(b) for a, b in itertools.combinations(surfaces, 2))
    paired = len(axes) <= effects.MOST_PAIRED and cells <= effects.MOST_CELLS
    one, two = model.averages(curves, surfaces if paired else [])
    support = _Support(samples, surfaces)
    near = [support((i,), [grid]) for i, grid in enumerate(curves)]
    paired_near = {(j, i): support((j, i), [surfaces[j], surfaces[i]]) for j, i in two}
    states = "".join(paired_near.values() if two else near)
    result["supported"] = states.count("s") / len(states)
    strong = effects.well_predicted(found, result["supported"], held)
    bands = model.bands(curves) if strong else [(mean, mean) for mean in one]
    banded = "s" if strong else ""
    result["one"] = [
        {
            "parameter": axes[i].name,
            "grid": list(curves[i]),
            "mean": _shown(mean, near[i]),
            "low": _shown(bands[i][0], near[i], banded),
            "high": _shown(bands[i][1], near[i], banded),
            "support": near[i],
        }
        for i, mean in enumerate(one)
    ]
    result["two"] = [
        {
            "parameters": [axes[j].name, axes[i].name],
            "grids": [list(surfaces[j]), list(surfaces[i])],
            "mean": _shown(mean, paired_near[j, i]),
            "support": paired_near[j, i],
        }
        for (j, i), mean in two.items()
    ]
    return result


def _shown(mean: Array, states: str, which: str = "sw") -> list[float | None]:
    """The values that are shown: those with a state of ``which``."""
    values: Array = np.asarray(mean, dtype=float).ravel()
    if not np.isfinite(values).all():
        raise ValueError("an average is not finite")
    return [
        float(value) if state in which else None
        for value, state in zip(values, states, strict=True)
    ]
