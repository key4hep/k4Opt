"""Parameter effects: how each objective of a study, and each value a scan measured, changes with
one or two of its parameters, averaged over the others. ``results.json`` holds them (``effects``),
and k4Opt Studio draws them.

For a value of the parameters shown, every other parameter that varied takes every value of its
domain with equal weight (a range evenly, listed values and steps alike), and the quantity is
averaged. That is a choice of what to average over, the same at every value shown; it says nothing
of which candidates a search proposed.

Where every combination was measured, as in a scan, the averages are those of the measurements,
exact and without a model. Otherwise they are those of a model fitted to the candidates
(:mod:`k4opt.run._surrogate`, the one module that needs scikit-learn), given only where it predicts
candidates it was not fitted to clearly better than their mean, and marked by how many candidates
support them. A quantity for which neither holds has its measurements, and the reason
(:data:`REASONS`).

They take at most :data:`MOST_BYTES` of ``results.json``: beyond that, the averages of two
parameters of the searches inside candidates are left out first, then all averages of those, then
the averages of two parameters of the study itself, each with the reason ``"size"``.

They are made again only when what they are made from changes (:func:`made_from`): the averages
of a study take seconds a quantity, and a study run or published again unchanged keeps its own.

With each average by one parameter comes the band the quantity is in as the others vary, but for a
share :data:`TAIL` at each end. A wide one says that the others matter. It is no uncertainty of the
average. A model that few candidates support misses what the others do and gives too narrow a one:
only exact and well supported averages have it.
"""

from __future__ import annotations

import bisect
import hashlib
import itertools
import json
import math
import warnings
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError, version
from typing import Any

from k4opt import __version__
from k4opt.strategy import Range

type Scalar = str | int | float | bool
type Point = tuple[Scalar, ...]

LEAST = 10
"""The fewest different configurations a model is fitted to."""
FOLDS = 10
"""The parts the configurations are left out in, one at a time, to test the model."""
SHOWN = 0.2
"""The least skill at which averages are shown. Pure noise rarely reaches it."""
STRONG = 0.5
"""The least skill at which a prediction is not called weak."""
NEARBY = 1 / 8
"""How far from a value, as a share of the range, a candidate still supports it."""
WELL = 3
"""The fewest candidates nearby that support a value well."""
COVERED = 0.5
"""The least share of the averaged parameters' domains the candidates nearby cover, the mean of
all of them."""
EACH_COVERED = 3 * NEARBY
"""The least share of each one's."""
CURVE = 32
"""The values a curve is drawn at, of a range."""
SURFACE = 16
"""The cells a surface has along a range."""
TAIL = 0.16
"""The share of the other parameters' settings left out of a band at each end."""
DRAWN = 1024
"""The settings of the other parameters a model's band is of, spread evenly; a power of 2."""
MOST_PAIRED = 20
"""The most parameters whose pairs are all averaged; a study of more has curves alone."""
MOST_CELLS = 2_000_000
"""The most cells of all pairs together; a study of more has curves alone."""
MOST_TRIALS = 5000
"""The most configurations a model holds; of more, as many are chosen to cover the domain."""
LENGTH_SCALE_TRIALS = 300
"""The most configurations the length scales are fitted to."""
LENGTH_SCALES = (0.05, 20.0)
"""The length scales a parameter can have, in units of its range."""
STARTS = 2
"""The places the fit of the length scales starts from."""
MOST_BYTES = 8 * 2**20
"""The most bytes of JSON the effects take in ``results.json``. Studio opens files of up to 50 MB
and reads them whole into the browser: the effects stay a small part of that, and leave the rest to
the candidates. 8 MiB hold the averages of two parameters of some 200 quantities of four
parameters, or of 50 of eight."""

EXACT, PREDICTED, LIMITED, MEASURED = "exact", "predicted", "limited", "measured"

REASONS = {
    "one": "only one parameter varied",
    "few": f"fewer than {LEAST} combinations measured",
    "constant": "every candidate gave the same value",
    "skill": "a model cannot predict these candidates well enough",
    "unavailable": "scikit-learn is missing or does not work",
    "failed": "no model could be fitted",
    "size": "results.json would be too large to open",
}
"""Why a quantity has measurements only; ``"size"`` also says why one has no averages of two
parameters."""

HINT = (
    "Predicted parameter effects need scikit-learn\n"
    "Install it, then run or publish the study again.\n"
    "pip install scikit-learn"
)
"""What to do without scikit-learn, said once however many studies lack it."""

USED = ("complete", "infeasible")
"""The outcomes of candidates whose objectives count."""


@dataclass(frozen=True, slots=True)
class Axis:
    """A parameter that varies, as it is averaged over and shown: its ``name``, the ``values`` it
    can take, listed or those of the steps of its ``range``, the ``range`` it is searched in, and
    whether its values are ``choices`` (names without an order or distance)."""

    name: str
    values: tuple[Scalar, ...] | None = None
    range: tuple[float, float] | None = None
    choices: bool = False
    every: tuple[Scalar, ...] | None = field(init=False, repr=False, compare=False)
    """Every value it can take, numbers in their order; ``None`` for a range without a step."""
    # the listed numbers as numbers, which of them each is, and the ends of these, or of a range
    numbers: tuple[float, ...] = field(init=False, repr=False, compare=False)
    order: dict[Scalar, int] = field(init=False, repr=False, compare=False)
    ends: tuple[float, float] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        every = self.values
        if every is not None and not any(isinstance(value, str | bool) for value in every):
            every = tuple(sorted(every, key=float))
        listed = () if self.choices or every is None else every
        order = {value: at for at, value in enumerate(listed)}
        edges = self.range or (0.0, 0.0)
        ends = [0.0] if self.choices else [float(v) for v in order.values() or edges]
        object.__setattr__(self, "every", every)
        object.__setattr__(self, "numbers", tuple(float(v) for v in listed))
        object.__setattr__(self, "order", order)
        object.__setattr__(self, "ends", (min(ends), max(ends)))

    def shown(self, count: int, *, cells: bool) -> tuple[Scalar, ...]:
        """The values a model's averages are shown at: every listed one, or ``count`` of a range,
        from end to end or in the middle of as many ``cells``; of a range with a step, the steps
        there, at most one at each."""
        every = self.every
        if every is not None and (self.range is None or len(every) <= count):
            return every
        if cells:
            shares = [(i + 0.5) / count for i in range(count)]
        else:
            shares = [i / (count - 1) for i in range(count)]
        if every is None:
            low, high = self.ends
            return tuple(low + (high - low) * share for share in shares)
        # the step in each cell, or nearest to each value from end to end
        picked = (
            math.floor(share * len(every)) if cells else round(share * (len(every) - 1))
            for share in shares
        )
        return tuple(dict.fromkeys(every[at] for at in picked))

    def place(self, value: Scalar) -> float:
        """Where ``value``, a number, is between the ends: 0 to 1. Listed numbers are equally far
        apart, as a search takes them."""
        low, high = self.ends
        at = float(self.order[value] if self.order else value)
        return (at - low) / (high - low) if high > low else 0.0

    def own(self, value: Any) -> Scalar | None:
        """``value`` as this axis has it: the listed one it is, a number of the range; ``None`` for
        one it cannot take."""
        if not _number(value):
            same = (v for v in self.values or () if type(v) is type(value) and v == value)
            return next(same, None)
        if self.values is None:
            return value  # type: ignore[no-any-return]
        # a number may be written otherwise in a candidate than in the study
        if self.choices:
            numbers = [v for v in self.values if _number(v)]
        else:  # many steps: only the two next to it
            at = bisect.bisect_left(self.numbers, value)
            numbers = list((self.every or ())[max(at - 1, 0) : at + 1])
        near = (v for v in numbers if abs(float(v) - value) <= 1e-9 * max(1.0, abs(float(v))))
        return next(near, None)


@dataclass(frozen=True, slots=True)
class Samples:
    """What was measured of one quantity: its ``value`` and ``uncertainty`` (0 where none is
    recorded) at each different configuration, by the values of the ``axes`` in order, and the
    configurations that are ``invalid``."""

    axes: tuple[Axis, ...]
    points: tuple[Point, ...]
    values: tuple[float, ...]
    uncertainties: tuple[float, ...]
    invalid: tuple[Point, ...] = ()

    @classmethod
    def merged(
        cls,
        axes: Sequence[Axis],
        measured: Sequence[tuple[Point, float, float | None]],
        invalid: Sequence[Point] = (),
    ) -> Samples:
        """Candidates as samples: those of one configuration count once, with their mean value and
        the mean of their uncertainties."""
        found: dict[Point, list[tuple[float, float]]] = {}
        for point, value, uncertainty in measured:
            found.setdefault(point, []).append((value, uncertainty or 0.0))
        return cls(
            tuple(axes),
            tuple(found),
            tuple(math.fsum(v for v, _ in each) / len(each) for each in found.values()),
            tuple(math.fsum(u for _, u in each) / len(each) for each in found.values()),
            tuple(dict.fromkeys(invalid)),
        )

    def varied(self) -> tuple[Samples, dict[str, Scalar]]:
        """These samples by the parameters that varied, and the value of each that could have
        varied and did not."""
        first = self.points[0]
        kept = [i for i in range(len(self.axes)) if any(p[i] != first[i] for p in self.points)]
        held = {i: first[i] for i in range(len(self.axes)) if i not in kept}
        invalid = [
            tuple(p[i] for i in kept)
            for p in self.invalid
            if all(p[i] == value for i, value in held.items())
        ]
        return (
            Samples(
                tuple(self.axes[i] for i in kept),
                tuple(tuple(p[i] for i in kept) for p in self.points),
                self.values,
                self.uncertainties,
                tuple(dict.fromkeys(invalid)),
            ),
            {
                self.axes[i].name: value
                for i, value in held.items()
                if len(self.axes[i].every or (0, 1)) > 1
            },
        )

    @property
    def complete(self) -> bool:
        """Whether every combination of the axes' values was measured."""
        every = [axis.every for axis in self.axes]
        if any(values is None for values in every):
            return False
        listed = [frozenset(values or ()) for values in every]
        return math.prod(map(len, listed)) == len(self.points) and all(
            value in values
            for point in self.points
            for values, value in zip(listed, point, strict=True)
        )


def tail(count: int) -> int:
    """How many of ``count`` settings are left out of a band at each end."""
    return math.floor(TAIL * count + 1e-9)


def well_predicted(skill: float, supported: float, held: bool) -> bool:
    """Whether averages of a model are more than limited evidence."""
    return skill >= STRONG and supported >= 0.5 and not held


def exact(samples: Samples) -> dict[str, object]:
    """The averages of :attr:`~Samples.complete` samples: means of what was measured."""

    def measured(*shown: int) -> list[list[float]]:
        found: dict[Point, list[float]] = {}
        for point, value in zip(samples.points, samples.values, strict=True):
            found.setdefault(tuple(point[i] for i in shown), []).append(value)
        grids = [samples.axes[i].every or () for i in shown]
        return [found[at] for at in itertools.product(*grids)]

    def means(values: list[list[float]]) -> list[float]:
        return [math.fsum(each) / len(each) for each in values]

    names = [axis.name for axis in samples.axes]
    grids = [list(axis.every or ()) for axis in samples.axes]
    one, two = [], []
    for i, name in enumerate(names):
        values = [sorted(each) for each in measured(i)]
        mean = means(values)
        out = tail(len(values[0]))
        one.append(
            {
                "parameter": name,
                "grid": grids[i],
                "mean": mean,
                "low": [each[out] for each in values],
                "high": [each[-1 - out] for each in values],
                "support": "s" * len(mean),
            }
        )
        for j in range(i):
            mean = means(measured(j, i))
            two.append(
                {
                    "parameters": [names[j], name],
                    "grids": [grids[j], grids[i]],
                    "mean": mean,
                    "support": "s" * len(mean),
                }
            )
    return {"one": one, "two": two}


def cells_of(grid: Sequence[Scalar], axis: Axis, values: Sequence[Scalar]) -> list[int | None]:
    """Which value of ``grid`` stands for each of ``values``: that value of choices, the nearest of
    numbers; ``None`` if none does."""
    if axis.choices:
        listed = {value: at for at, value in enumerate(grid)}
        return [listed.get(value) for value in values]
    places = [axis.place(each) for each in grid]
    middles = [(a + b) / 2 for a, b in itertools.pairwise(places)]
    return [bisect.bisect_right(middles, axis.place(value)) for value in values]


def needs_model(samples: Samples) -> bool:
    """Whether a model has to be fitted to ``samples`` to average them."""
    if len(samples.points) < LEAST:
        return False
    low, high = min(samples.values), max(samples.values)
    if high - low <= 1e-12 * max(abs(low), abs(high)):  # they differ by rounding alone, if at all
        return False
    varied, _ = samples.varied()
    return len(varied.axes) > 1 and not varied.complete


def analyzed(samples: Samples) -> tuple[dict[str, Any], str | None]:
    """What there is of ``samples``: its status and reason with the averages, and why a model
    could not be fitted, if it could not."""
    fits = needs_model(samples)
    varied, held = samples.varied() if len(samples.points) > 1 else (samples, {})
    base: dict[str, Any] = {
        "status": MEASURED,
        "reason": None,
        "configurations": len(samples.points),
        "used": len(samples.points),
        "held": held,
        "skill": None,
        "supported": None,
        "one": [],
        "two": [],
    }
    if len(varied.axes) < 2:
        return base | {"reason": "one"}, None
    if len(samples.points) > 1 and varied.complete:  # at the one value of each held
        return base | {"status": EXACT, "supported": 1.0} | exact(varied), None
    if not fits:
        return base | {"reason": "few" if len(samples.points) < LEAST else "constant"}, None
    surrogate = _surrogate()
    if surrogate is None:
        return base | {"reason": "unavailable"}, None
    try:
        found: dict[str, Any] = surrogate.predicted(varied, held=bool(held))
    except Exception as exc:  # whatever it is, the measurements are shown and the study is kept
        return base | {"reason": "failed"}, f"{type(exc).__name__}: {exc}"
    skill = found["skill"]
    if skill is None or skill < SHOWN:
        return base | {"used": found["used"], "skill": skill, "reason": "skill"}, None
    strong = well_predicted(skill, found["supported"], bool(held))
    return base | {"status": PREDICTED if strong else LIMITED} | found, None


def effects_of(
    exported: Mapping[str, Any],
    warn: Callable[[str], None] = lambda message: None,
    room: int = MOST_BYTES,
) -> dict[str, Any]:
    """The effects of the parameters of a study whose ``results.json`` holds ``exported``, and of
    each search inside a candidate: of objectives, or of each value of a scan. They take at most
    ``room`` bytes of JSON. ``warn`` is told what kept a model from being made, and what was left
    out for size."""
    name = str(exported["study"]["id"])
    studies: list[dict[str, Any]] = []
    missing = False
    for identity, level, data in _levels(exported, name, 0):
        axes = _axes(exported, level)
        if len(axes) < 2:
            continue
        entries = []
        for label, samples, left in _quantities(data, axes):
            found, problem = analyzed(samples)
            if problem is not None:
                warn(f"parameter effects of {label} in {identity}: {REASONS['failed']} ({problem})")
            missing |= found["reason"] == "unavailable"
            entries.append({"label": label, "left_out": left, **found})
        if entries:
            studies.append({"id": identity, "level": level, "quantities": entries})
    if missing:
        warn(f"no predicted parameter effects of {name}: {REASONS['unavailable']}")
        warn(HINT)
    found = {
        "made_with": made_with(),
        "made_from": made_from(exported),
        "settings": settings(),
        "studies": studies,
    }
    return _within(found, room, name, warn)


def _within(
    found: dict[str, Any], room: int, name: str, warn: Callable[[str], None]
) -> dict[str, Any]:
    """``found`` in ``room`` bytes of JSON: the averages of two parameters of inner searches left
    out first, then all averages of these, then those of two parameters of the study, then all."""
    size = size_of(found)
    if size <= room:
        return found
    entries = [(s["level"], entry) for s in found["studies"] for entry in s["quantities"]]
    inner = [entry for level, entry in reversed(entries) if level > 0]
    outer = [entry for level, entry in reversed(entries) if level == 0]
    left: Counter[str] = Counter()
    for group, part, what in (
        (inner, "two", "inner pairs"),
        (inner, "one", "inner"),
        (outer, "two", "pairs"),
        (outer, "one", "all"),
    ):
        for entry in group:
            if size <= room:
                break
            if not entry[part]:
                continue
            before = size_of(entry)
            entry |= {"two": [], "reason": "size"}
            if part == "one":
                entry |= {"status": MEASURED, "supported": None, "one": []}
            size -= before - size_of(entry)
            left[what] += 1
    count = sum(len(study["quantities"]) for study in found["studies"])
    said = {
        "inner pairs": "averages by two parameters inside candidates",
        "inner": "averages inside candidates",
        "pairs": "averages by two parameters",
        "all": "averages",
    }
    parts = ", ".join(f"{said[what]} of {n} of {count} quantities" for what, n in left.items())
    warn(f"parameter effects of {name}: left out {parts}; {REASONS['size']}")
    return found


def size_of(value: object) -> int:
    """How many bytes ``value`` takes as JSON in ``results.json``."""
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


def made_from(exported: Mapping[str, Any]) -> str:
    """A digest of all the effects of ``exported`` are made of: the study's parameters, each
    candidate's values, outcome and what was measured, and the settings of the averages. Not the
    software that made them, so that a study published again from elsewhere keeps its own."""

    def level(data: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "objectives": [o["name"] for o in data["objectives"]],
            "candidates": [
                {
                    "number": c["number"],
                    "outcome": c["outcome"],
                    "values": c["values"],
                    "objectives": [
                        [o["name"], o["value"], o.get("uncertainty")] for o in c["objectives"]
                    ],
                    "measured": [
                        [m["name"], m.get("value"), m.get("uncertainty"), m["status"]]
                        for m in c["measured"]
                    ],
                    "inner": level(c["inner"]) if c.get("inner") else None,
                }
                for c in data["candidates"]
            ],
        }

    inputs = {
        "study": [exported["study"]["id"], exported["study"]["kind"]],
        "parameters": exported["parameters"],
        "settings": settings(),
        "most_bytes": MOST_BYTES,
        **level(exported),
    }
    text = json.dumps(inputs, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def reusable(
    previous: object, exported: Mapping[str, Any], room: int = MOST_BYTES
) -> dict[str, Any] | None:
    """``previous`` effects, if they are those of ``exported`` and fit in ``room``: made from the
    same, and not without scikit-learn where it is there now."""
    if not isinstance(previous, dict) or previous.get("made_from") != made_from(exported):
        return None
    if size_of(previous) > room:
        return None
    lacking = any(
        entry.get("reason") == "unavailable"
        for study in previous.get("studies", ())
        for entry in study.get("quantities", ())
    )
    if lacking and _surrogate() is not None:
        return None
    return previous


def _levels(
    data: Mapping[str, Any], identity: str, level: int
) -> Iterator[tuple[str, int, Mapping[str, Any]]]:
    """The scan or search of ``data`` and each one inside its candidates, with their ids as Studio
    names them."""
    yield identity, level, data
    for candidate in data["candidates"]:
        if candidate.get("inner"):
            yield from _levels(candidate["inner"], f"{identity}-{candidate['number']}", level + 1)


def _axes(exported: Mapping[str, Any], level: int) -> tuple[Axis, ...]:
    """The parameters that vary at ``level``. A range with a step has every value of its steps,
    as a strategy proposes them."""
    found = []
    for p in exported["parameters"]:
        if p.get("level") != level or (p.get("values") is None and p.get("range") is None):
            continue
        if p.get("values") is not None:
            found.append(Axis(p["name"], tuple(p["values"]), None, p["kind"] == "categorical"))
            continue
        low, high = (float(v) for v in p["range"])
        steps: tuple[Scalar, ...] | None = None
        if p.get("step") is not None:
            steps = Range("", low, high, float(p["step"])).values
            if p["kind"] == "integer":
                steps = tuple(round(v) for v in steps)
        found.append(Axis(p["name"], steps, (low, high)))
    return tuple(found)


def _quantities(
    data: Mapping[str, Any], axes: Sequence[Axis]
) -> Iterator[tuple[str, Samples, dict[str, int]]]:
    """Each objective of a search, or each value a scan measured, as samples, with how many
    candidates were left out of them, by their outcome."""
    points: list[Point | None] = []
    for candidate in data["candidates"]:
        values = [axis.own(candidate["values"].get(axis.name)) for axis in axes]
        points.append(None if None in values else tuple(values))  # type: ignore[arg-type]
    invalid = [
        point
        for point, c in zip(points, data["candidates"], strict=True)
        if point is not None and c["outcome"] == "invalid"
    ]

    def held(c: Mapping[str, Any]) -> dict[str, tuple[Any, Any]]:
        if data["objectives"]:
            if c["outcome"] not in USED:
                return {}
            return {o["name"]: (o["value"], o.get("uncertainty")) for o in c["objectives"]}
        return {
            m["name"]: (m["value"], m.get("uncertainty"))
            for m in c["measured"]
            if m["status"] == "valid" and _number(m.get("value"))
        }

    found = [held(c) for c in data["candidates"]]
    if data["objectives"]:
        labels = [str(o["name"]) for o in data["objectives"]]
    else:
        labels = list(dict.fromkeys(label for each in found for label in each))
    for label in labels:
        measured, left = [], Counter[str]()
        for point, c, of in zip(points, data["candidates"], found, strict=True):
            value, uncertainty = of.get(label, (None, None))
            if point is None or not _number(value):
                left[c["outcome"]] += 1
                continue
            measured.append((point, float(value), uncertainty))
        yield label, Samples.merged(axes, measured, invalid), dict(left)


def _number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def made_with() -> dict[str, object]:
    """The software the averages are made with: k4opt and what the model needs."""
    found: dict[str, object] = {"k4opt": __version__}
    for name in ("scikit-learn", "scipy", "numpy"):
        try:
            found[name] = version(name)
        except PackageNotFoundError:
            found[name] = None
    return found


def settings() -> dict[str, object]:
    """Everything the averages rest on besides the candidates."""
    return {
        "average": "every value of the domain with equal weight",
        "model": "Gaussian process, squared exponential",
        "noise": "independent between candidates",
        "length_scale_bounds": list(LENGTH_SCALES),
        "starts": STARTS,
        "seed": 0,
        "folds": FOLDS,
        "least": LEAST,
        "shown": SHOWN,
        "strong": STRONG,
        "nearby": NEARBY,
        "well": WELL,
        "covered": COVERED,
        "each_covered": EACH_COVERED,
        "tail": TAIL,
        "drawn": DRAWN,
    }


def _surrogate() -> Any:
    """The module of the model, ``None`` where scikit-learn or what it needs cannot be imported,
    for whatever reason: the measurements need none of it."""
    try:
        with warnings.catch_warnings():  # those of other packages, which nobody here can act on
            warnings.simplefilter("ignore")
            from k4opt.run import _surrogate
    except Exception:
        return None
    return _surrogate


__all__: Sequence[str] = (
    "Axis",
    "Samples",
    "analyzed",
    "effects_of",
    "made_from",
    "reusable",
    "size_of",
)
