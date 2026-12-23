"""Internal: the model behind predicted averages, a Gaussian process, and its averages.

The kernel is a squared exponential with one length scale for each parameter (all choices of a
categorical one are equally far apart), so it is a product with a factor for each parameter. The
average of the model over a parameter is then the average of that factor, a sum or an error
function: no points are drawn, and the averages are the model's own to rounding.

The recorded uncertainty of each trial is noise of its own, independent of the other trials', and
one more noise is fitted. Trials of a study may share their events, so that their fluctuations go
together: the model does not know. Everything is scaled by the mean and spread of the trials of one
fit, the uncertainties too. The one module that imports scikit-learn, SciPy and NumPy.
"""

from __future__ import annotations

import warnings
from collections.abc import Callable, Sequence
from typing import Any

import numpy as np
from scipy.linalg import cho_solve, cholesky
from scipy.special import erf
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import (
    ConstantKernel,
    Hyperparameter,
    Kernel,
    NormalizedKernelMixin,
    StationaryKernelMixin,
    WhiteKernel,
)

from k4opt.evaluation import Scalar
from k4opt.optimization import effects
from k4opt.optimization.effects import Axis, Samples, cell_of

Array = Any  # NumPy ships its types, but the checks run where it is not installed


class _PerParameter(StationaryKernelMixin, NormalizedKernelMixin, Kernel):  # type: ignore[misc]
    """A squared exponential with one length scale for each group of ``columns``."""

    def __init__(self, length_scale: Array, length_scale_bounds: Any, columns: Any) -> None:
        self.length_scale = length_scale
        self.length_scale_bounds = length_scale_bounds
        self.columns = columns

    @property
    def hyperparameter_length_scale(self) -> Any:
        return Hyperparameter(
            "length_scale", "numeric", self.length_scale_bounds, len(self.length_scale)
        )

    def __call__(self, X: Array, Y: Array = None, eval_gradient: bool = False) -> Any:  # noqa: N803
        distances = _distances(X, X if Y is None else Y, self.columns)
        distances = distances / np.asarray(self.length_scale) ** 2
        kernel = np.exp(-0.5 * distances.sum(axis=2))
        return (kernel, kernel[:, :, None] * distances) if eval_gradient else kernel


def _distances(one: Array, two: Array, columns: Any) -> Array:
    """The squared distance of each row of ``one`` to each of ``two``, for each parameter."""
    apart = (one[:, None, :] - two[None, :, :]) ** 2
    if apart.shape[2] == len(columns):
        return apart
    return np.stack([apart[:, :, first:last].sum(axis=2) for first, last in columns], axis=2)


class _Encoding:
    """Configurations as the model takes them: a number between 0 and 1 by its search domain, a
    choice as one column for each of its choices, any two of them at a distance of 1."""

    def __init__(self, axes: Sequence[Axis]) -> None:
        self.axes = axes
        self.columns: list[tuple[int, int]] = []
        for axis in axes:
            first = self.columns[-1][1] if self.columns else 0
            wide = len(axis.domain.values or ()) if axis.choices else 1
            self.columns.append((first, first + wide))

    def one(self, index: int, values: Sequence[Scalar]) -> Array:
        """``values`` of one parameter."""
        axis = self.axes[index]
        if not axis.choices:
            return np.array([[axis.place(value)] for value in values], dtype=float)
        listed = axis.domain.values or ()
        return np.array(
            [[np.sqrt(0.5) * (value == each) for each in listed] for value in values], dtype=float
        )

    def all(self, points: Sequence[tuple[Scalar, ...]]) -> Array:
        return np.hstack([self.one(i, [p[i] for p in points]) for i in range(len(self.axes))])


def spread_out(rows: Array, count: int) -> Array:
    """The indices of ``count`` rows that cover all of them: from the one nearest the middle on,
    always the one farthest from those chosen."""
    if len(rows) <= count:
        return np.arange(len(rows))
    chosen = [int(((rows - 0.5) ** 2).sum(axis=1).argmin())]
    nearest = np.full(len(rows), np.inf)
    for _ in range(count - 1):
        nearest = np.minimum(nearest, ((rows - rows[chosen[-1]]) ** 2).sum(axis=1))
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
        some = spread_out(rows, effects.LENGTH_SCALE_TRIALS)
        kernel = ConstantKernel(1.0, (1e-2, 1e2)) * _PerParameter(
            np.full(len(encoding.columns), 0.5), effects.LENGTH_SCALES, tuple(encoding.columns)
        ) + WhiteKernel(0.05, (1e-5, 1.0))
        with warnings.catch_warnings():  # a length scale at a bound is what the bound is for
            warnings.simplefilter("ignore")
            fit = GaussianProcessRegressor(
                kernel, alpha=noise[some], n_restarts_optimizer=starts - 1, random_state=0
            ).fit(rows[some], scaled[some])
        product, white = fit.kernel_.k1, fit.kernel_.k2
        self.variance = float(product.k1.constant_value)
        self.scales = np.asarray(product.k2.length_scale, dtype=float)
        # each column by the length scale of its parameter
        self.wide = np.concatenate(
            [
                np.full(last - first, scale)
                for (first, last), scale in zip(encoding.columns, self.scales, strict=True)
            ]
        )
        covariance = self._kernel(rows, rows)
        covariance[np.diag_indices(len(rows))] += white.noise_level + noise
        lower = cholesky(covariance, lower=True, overwrite_a=True)
        self.weights = cho_solve((lower, True), scaled)

    def _kernel(self, one: Array, two: Array) -> Array:
        one, two = one / self.wide, two / self.wide
        apart = (one**2).sum(axis=1)[:, None] + (two**2).sum(axis=1) - 2 * one @ two.T
        return self.variance * np.exp(-0.5 * np.maximum(apart, 0))

    def predict(self, rows: Array) -> Array:
        if self.flat:
            return np.full(len(rows), self.mean)
        return self.mean + self.spread * self._kernel(rows, self.rows) @ self.weights

    def _factor(self, index: int, values: Sequence[Scalar]) -> Array:
        """The factor of one parameter between ``values`` of it and each trial."""
        first, last = self.encoding.columns[index]
        shown = self.encoding.one(index, values)
        apart = ((shown[:, None, :] - self.rows[None, :, first:last]) ** 2).sum(axis=2)
        return np.exp(-0.5 * apart / self.scales[index] ** 2)

    def _averaged(self, index: int) -> Array:
        """That factor averaged over the parameter's search domain, for each trial."""
        listed = self.encoding.axes[index].listed
        if listed is not None:
            return self._factor(index, listed).mean(axis=0)
        at, scale = self.rows[:, self.encoding.columns[index][0]], self.scales[index]
        wide = np.sqrt(2) * scale
        area: Array = erf((1 - at) / wide) + erf(at / wide)
        return scale * np.sqrt(np.pi / 2) * area

    def averages(
        self, curves: Sequence[Sequence[Scalar]], surfaces: Sequence[Sequence[Scalar]]
    ) -> tuple[list[Array], dict[tuple[int, int], Array]]:
        """The average at each value of ``curves`` of each parameter, over all others, and at each
        pair of values of ``surfaces`` (none for pairs that are not averaged)."""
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
        return np.array([[value == point for point in points] for value in grid], dtype=float)
    at = np.array([axis.place(value) for value in grid])[:, None]
    near = np.abs(at - np.array([axis.place(point) for point in points]))
    return (near <= effects.NEARBY + 1e-9).astype(float)


class _Support:
    """How well the trials support a value shown: ``s`` well, ``w`` weakly, ``n`` not (no trial
    nearby), ``x`` for what is known to be invalid."""

    def __init__(self, samples: Samples, surfaces: Sequence[Sequence[Scalar]]) -> None:
        self.samples, self.surfaces = samples, surfaces
        self.near = [self._of(i, grid, samples.points) for i, grid in enumerate(surfaces)]

    def _of(self, index: int, grid: Sequence[Scalar], points: Sequence[tuple[Any, ...]]) -> Array:
        if not points:
            return np.zeros((len(grid), 0))
        return _near(self.samples.axes[index], grid, [p[index] for p in points])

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
        held: Array = np.zeros(shape, dtype=bool)  # an invalid configuration is in the cell itself
        for point in invalid:
            cell = [cell_of(grid, axes[i], point[i]) for i, grid in zip(shown, grids, strict=True)]
            if None not in cell:
                held[tuple(cell)] = True
        others = [k for k in range(len(axes)) if k not in shown]
        covered = np.ones(shape)
        if others:
            covered = np.zeros(shape)
            for k in others:
                there = [(each @ self.near[k].T > 0).astype(float) for each in near]
                both = there[0].mean(axis=1) if len(shown) == 1 else there[0] @ there[1].T
                covered += both if len(shown) == 1 else both / len(self.surfaces[k])
            covered /= len(others)
        well = (count >= effects.WELL) & (covered >= effects.COVERED) & ~held
        state = np.where(well, "s", "w")
        state = np.where(count == 0, "n", state)
        # a cell that is one configuration is invalid if one was; one that stands for many is if
        # as many nearby were invalid as measured
        known = held if not others else np.zeros(shape, dtype=bool)
        state = np.where(known | ((bad > 0) & (bad >= count)), "x", state)
        return "".join(state.ravel())


def predicted(samples: Samples, fitted: Callable[[], None]) -> dict[str, Any]:
    """The averages of a model fitted to ``samples``, whose parameters all varied, and its skill;
    no averages where the skill is too low to show them. ``fitted`` is called after each fit."""
    encoding = _Encoding(samples.axes)
    rows = encoding.all(samples.points)
    some = spread_out(rows, effects.MOST_TRIALS)
    rows = rows[some]
    values = np.array(samples.values, dtype=float)[some]
    noise = np.array(samples.uncertainties, dtype=float)[some] ** 2
    if not (np.isfinite(rows).all() and np.isfinite(values).all() and np.isfinite(noise).all()):
        raise ValueError("a value is not finite")
    guessed = left_out(encoding, rows, values, noise, folds(len(rows), effects.FOLDS), fitted)
    found = skill(values, guessed)
    result: dict[str, Any] = {"used": len(rows), "skill": found}
    if found is None or not np.isfinite(found) or found < effects.SHOWN:
        fitted()
        return result | {"skill": found if found is not None and np.isfinite(found) else None}
    model = _Model(encoding, rows, values, noise)
    fitted()
    axes = samples.axes
    curves = [axis.shown(effects.CURVE, cells=False) for axis in axes]
    surfaces = [axis.shown(effects.SURFACE, cells=True) for axis in axes]
    paired = len(axes) <= effects.MOST_PAIRED
    one, two = model.averages(curves, surfaces if paired else [])
    support = _Support(samples, surfaces)
    result["one"] = []
    for i, mean in enumerate(one):
        states = support((i,), [curves[i]])
        result["one"].append(
            {
                "parameter": axes[i].name,
                "grid": list(curves[i]),
                "mean": _shown(mean, states),
                "support": states,
            }
        )
    result["two"] = []
    for (j, i), mean in two.items():
        states = support((j, i), [surfaces[j], surfaces[i]])
        result["two"].append(
            {
                "parameters": [axes[j].name, axes[i].name],
                "grids": [list(surfaces[j]), list(surfaces[i])],
                "mean": _shown(mean, states),
                "support": states,
            }
        )
    states = "".join(each["support"] for each in result["two"] or result["one"])
    result["supported"] = states.count("s") / len(states)
    return result


def _shown(mean: Array, states: str) -> list[float | None]:
    """The averages that are shown: none where no trial supports them or they are invalid."""
    values: Array = np.asarray(mean, dtype=float).ravel()
    if not np.isfinite(values).all():
        raise ValueError("an average is not finite")
    return [
        float(value) if state in "sw" else None for value, state in zip(values, states, strict=True)
    ]
