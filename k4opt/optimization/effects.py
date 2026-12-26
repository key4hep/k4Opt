"""Parameter effects: how each objective of a study changes with one or two of its parameters,
averaged over the others.

For a value of the parameters shown, every other parameter the study searches takes every value of
its search domain with equal weight (a range evenly, listed values alike), and the objective is
averaged. That is a choice of what to average over, the same at every value shown; it says nothing
of which candidates the study's strategy proposed, which it usually chooses adaptively.

Where every combination was measured, the averages are those of the measurements, exact and without
a model. Otherwise they are those of a model fitted to the trials
(:mod:`k4opt.optimization._surrogate`, the one module that needs scikit-learn), given only where it
predicts trials it was not fitted to clearly better than their mean, and marked by how many trials
support them. A study for which neither holds has its measurements, and the reason
(:data:`REASONS`): no study is refused.

With each average by one parameter comes the band the objective is in as the others vary, but for a
share :data:`TAIL` at each end. A wide one says that the others matter; a narrow one can hide what
they do in a small part of their domains. It is no uncertainty of the average. A model that few
trials support misses what the others do and gives too narrow a one: only exact and well supported
averages have it.

:func:`plan` says what there is to average, and :meth:`Plan.run` does it (:func:`watched` as a
person watches it in a terminal): plain JSON-compatible data, which ``k4opt study export`` adds to
its JSON (``effects``) and ``k4opt publish`` writes as a file of its own. Nothing here runs or
changes a study, and ``k4opt optimize`` never imports it.
"""

from __future__ import annotations

import bisect
import itertools
import math
import warnings
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError, version
from typing import Any, TextIO

from k4opt import __version__
from k4opt.evaluation import Scalar
from k4opt.frozen import same_json
from k4opt.jsonio import compact
from k4opt.optimization._render import Progress
from k4opt.optimization._results import StudyResults
from k4opt.problem import Domain
from k4opt.revision import code_identity
from k4opt.terminal import Steps, Style, color, interactive, printable

LEAST = 10
"""The fewest different configurations a model is fitted to."""
FOLDS = 10
FITS = FOLDS + 1
"""The fits of one objective: one for each part of the trials left out, and one with all."""
SHOWN = 0.2
"""The least skill at which averages are shown. Pure noise rarely reaches it."""
STRONG = 0.5
"""The least skill at which a prediction is not called weak."""
NEARBY = 1 / 8
"""How far from a value, as a share of the range, a trial still supports it."""
WELL = 3
"""The fewest trials nearby that support a value well."""
COVERED = 0.5
"""The least share of the averaged parameters' domains the trials nearby have to cover, the mean of
all of them."""
EACH_COVERED = 3 * NEARBY
"""The least share of each one's: more than the trials around one value of a range cover. Trials
that all have the same value of it cover nothing."""
CURVE = 32
"""The values a curve is drawn at, of a range."""
SURFACE = 16
"""The cells a surface has along a range."""
TAIL = 0.16
"""The share of the other parameters' settings left out of a band at each end. Of measured ones at
least 68% are in it, more where they are too few to leave out that many; a model's is an estimate,
from :data:`DRAWN` of all the settings there are."""
DRAWN = 1024
"""The settings of the other parameters a model's band is of, spread evenly; a power of 2."""
MOST_PAIRED = 20
"""The most parameters whose pairs are all averaged; a study of more has curves alone."""
MOST_CELLS = 2_000_000
"""The most cells of all pairs together: more would make a file too large to open, and a study of
them has curves alone."""
MOST_TRIALS = 5000
"""The most configurations a model holds; of more, as many are chosen to cover the domain."""
LENGTH_SCALE_TRIALS = 300
"""The most configurations the length scales are fitted to."""
LENGTH_SCALES = (0.05, 20.0)
"""The length scales a parameter can have, in units of its range."""
STARTS = 2
"""The places the fit of the length scales starts from. Five take three times as long and predict no
better: 17 of the 360 held-out cases of ``tests/benchmarks/effects.py`` get another status, and none
of them is or becomes ``predicted``."""
LISTED = 1000
"""The most integers of a range that are averaged one by one. In a longer range each stands for the
step around it, which gives the same average to about 1e-5 of the objective's spread."""

EXACT, PREDICTED, LIMITED, MEASURED = "exact", "predicted", "limited", "measured"
STATUSES = {
    EXACT: "exact averages",
    PREDICTED: "predicted averages",
    LIMITED: "predicted, limited evidence",
    MEASURED: "measurements only",
}
"""What there is of an objective, and what a person is told."""

REASONS = {
    "one": "only one parameter varied",
    "few": f"fewer than {LEAST} combinations measured",
    "constant": "every trial gave the same value",
    "skill": "a model cannot predict these trials well enough",
    "unavailable": "scikit-learn is missing or does not work",
    "failed": "no model could be fitted",
    "size": "the file would be too large to open",
}
"""Why an objective has measurements only."""

Point = tuple[Scalar, ...]


@dataclass(frozen=True, slots=True)
class Axis:
    """A parameter a study searches, as it is averaged over and shown: its ``name``, its search
    ``domain`` and whether its values are ``choices``, names without an order or distance."""

    name: str
    domain: Domain
    choices: bool = False
    integer: bool = False
    # looked for once, as a list can be long and each value is placed by them: which of the listed
    # numbers each is, and the ends of these, or of a range
    order: dict[Scalar, int] = field(init=False, repr=False, compare=False)
    ends: tuple[float, float] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        listed = () if self.choices or self.domain.values is None else self.listed or ()
        order = {value: at for at, value in enumerate(listed)}
        numbers = [0.0] if self.choices else [float(v) for v in order.values() or self.domain.edges]
        object.__setattr__(self, "order", order)
        object.__setattr__(self, "ends", (min(numbers), max(numbers)))

    @property
    def listed(self) -> tuple[Scalar, ...] | None:
        """Every value it can take, numbers in their order; ``None`` for a range that is averaged
        as a whole."""
        if (values := self.domain.values) is not None:
            named = any(isinstance(value, (str, bool)) for value in values)
            return values if named else tuple(sorted(values, key=float))
        assert self.domain.range is not None
        low, high = self.domain.range
        if self.integer and high - low < LISTED:
            return tuple(range(int(low), int(high) + 1))
        return None

    @property
    def every(self) -> Sequence[Scalar] | None:
        """Every value it can take, however many: ``None`` for a range of real numbers alone."""
        if self.integer and self.domain.range is not None:
            low, high = self.domain.range
            return range(int(low), int(high) + 1)
        return self.listed

    def shown(self, count: int, *, cells: bool) -> tuple[Scalar, ...]:
        """The values it is shown at: every listed one, or ``count`` of a range, from end to end or
        in the middle of as many ``cells``."""
        listed = self.listed
        if listed is not None and (self.domain.values is not None or len(listed) <= count):
            return listed
        low, high = self.ends
        if cells:
            values = [low + (high - low) * (i + 0.5) / count for i in range(count)]
        else:
            values = [low + (high - low) * i / (count - 1) for i in range(count)]
        if not self.integer:
            return tuple(values)
        # halves go up, all of them: round() takes them to the even one, two cells to one integer
        return tuple(dict.fromkeys(math.floor(v + 0.5) for v in values))

    def place(self, value: Scalar) -> float:
        """Where ``value``, a number, is between the ends: 0 to 1. Listed numbers are equally far
        apart, as the search takes them: 0.01, 0.1 and 1 are at 0, 0.5 and 1."""
        low, high = self.ends
        at = float(self.order[value] if self.order else value)
        return (at - low) / (high - low) if high > low else 0.0


@dataclass(frozen=True, slots=True)
class Samples:
    """What was measured of one objective: its ``value`` and ``uncertainty`` (0 where none is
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
        """Trials as samples: those of one configuration count once, with their mean value and the
        mean of their uncertainties. It is no smaller for being repeated: the trials of a study
        share their events."""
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
        """These samples by the parameters that varied, and the value of each that could have varied
        and did not: one with a single value to take is no question left open. An invalid
        configuration with another value of one that did not is no part of them."""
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
        # those of more values than there are points are not looked at: a range can have billions
        most = len(self.points)
        listed = [frozenset(values or ()) for values in every if len(values or ()) <= most]
        return (
            len(listed) == len(every)
            and math.prod(map(len, listed)) == most
            and all(
                value in values
                for point in self.points
                for values, value in zip(listed, point, strict=True)
            )
        )


def tail(count: int) -> int:
    """How many of ``count`` settings are left out of a band at each end."""
    return math.floor(TAIL * count + 1e-9)


def well_predicted(skill: float, supported: float, held: bool) -> bool:
    """Whether averages of a model are more than limited evidence. Over a parameter that never
    varied (``held``) nothing is averaged, however many trials there are."""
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
        out = tail(len(values[0]))  # as many at each: every combination was measured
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
    """Which value of ``grid`` stands for each of ``values``: that value of listed ones, the
    nearest of a range; ``None`` if none does."""
    if axis.domain.values is not None:
        listed = {value: at for at, value in enumerate(grid)}
        return [listed.get(value) for value in values]
    places = [axis.place(each) for each in grid]
    middles = [(a + b) / 2 for a, b in itertools.pairwise(places)]
    return [bisect.bisect_right(middles, axis.place(value)) for value in values]


def analyzed(
    samples: Samples, fitted: Callable[[], None], fits: bool, starts: int = STARTS
) -> tuple[dict[str, object], str | None]:
    """What there is of ``samples``: its status and reason with the averages, and a warning where
    something kept them from being made. ``fits`` is what :func:`needs_model` said."""
    varied, held = samples.varied() if len(samples.points) > 1 else (samples, {})
    base: dict[str, object] = {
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

    def only(reason: str) -> dict[str, object]:
        return base | {"reason": reason}

    if len(varied.axes) < 2:
        return only("one"), None
    if len(samples.points) > 1 and varied.complete:  # at the one value of each held
        return base | {"status": EXACT, "supported": 1.0} | exact(varied), None
    if not fits:
        return only("few" if len(samples.points) < LEAST else "constant"), None
    surrogate = _surrogate()
    if surrogate is None:
        return only("unavailable"), None
    try:
        found = surrogate.predicted(varied, fitted, starts, held=bool(held))
    except Exception as exc:  # whatever it is, the measurements are shown and the study is kept
        return only("failed"), f"{type(exc).__name__}: {exc}"
    skill = found["skill"]
    if skill is None or skill < SHOWN:
        return base | {"used": found["used"], "skill": skill, "reason": "skill"}, None
    strong = well_predicted(skill, found["supported"], bool(held))
    return base | {"status": PREDICTED if strong else LIMITED} | found, None


def needs_model(samples: Samples) -> bool:
    """Whether a model has to be fitted to ``samples`` to average them."""
    if len(samples.points) < LEAST:
        return False
    low, high = min(samples.values), max(samples.values)
    if high - low <= 1e-12 * max(abs(low), abs(high)):  # they differ by rounding alone, if at all
        return False
    varied, _ = samples.varied()
    return len(varied.axes) > 1 and not varied.complete


@dataclass(frozen=True, slots=True)
class _Task:
    """One objective of one study: ``samples`` of it, what it is and what it leaves out."""

    study: StudyResults
    index: int
    samples: Samples
    left_out: Mapping[str, int]
    fits: bool

    @property
    def label(self) -> str:
        return self.study.scope.criteria.objectives[self.index].label


def _axes(results: StudyResults) -> tuple[Axis, ...]:
    kinds = {p.name: str(p.kind) for p in results.problem.parameters}
    return tuple(
        Axis(name, domain, kinds[name] == "categorical", kinds[name] == "integer")
        for name, domain in results.scope.domains.items()
    )


def _tasks(results: StudyResults) -> Iterator[_Task]:
    """The objectives of ``results`` and of each study its trials stand for, that search more than
    one parameter: of one, the measurements are all there is to show."""
    axes = _axes(results)
    if len(axes) > 1:
        names = [axis.name for axis in axes]
        measured, invalid = [], []
        left: Counter[str] = Counter()
        for trial in results.trials:
            objectives = trial.assessment.objectives if trial.assessment is not None else None
            point = tuple(trial.candidate[n] for n in names if n in trial.candidate)
            if trial.status == "valid" and objectives is not None:
                measured.append((point, objectives))
                continue
            left[trial.outcome] += 1
            if trial.status in ("invalid", "rejected") and len(point) == len(names):
                invalid.append(point)
        for index in range(len(results.scope.criteria.objectives)):
            samples = Samples.merged(
                axes,
                [(p, float(o[index].value), o[index].uncertainty) for p, o in measured],
                invalid,
            )
            yield _Task(results, index, samples, dict(left), needs_model(samples))
    for trial in results.trials:
        if trial.inner is not None:
            yield from _tasks(trial.inner)


def made_with() -> dict[str, object]:
    """The software the averages are made with: k4opt's own code and what the model needs."""
    found: dict[str, object] = {"k4opt": __version__, "code": code_identity()}
    for name in ("scikit-learn", "scipy", "numpy"):
        try:
            found[name] = version(name)
        except PackageNotFoundError:
            found[name] = None
    return found


def settings() -> dict[str, object]:
    """Everything the averages rest on besides the trials."""
    return {
        "average": "every value of the search domain with equal weight",
        "model": "Gaussian process, squared exponential",
        "noise": "independent between trials",
        "length_scale_bounds": list(LENGTH_SCALES),
        "starts": STARTS,
        "seed": 0,
        "folds": FOLDS,
        "length_scale_trials": LENGTH_SCALE_TRIALS,
        "most_trials": MOST_TRIALS,
        "least": LEAST,
        "shown": SHOWN,
        "strong": STRONG,
        "nearby": NEARBY,
        "well": WELL,
        "covered": COVERED,
        "tail": TAIL,
        "drawn": DRAWN,
        "each_covered": EACH_COVERED,
    }


def _frame() -> dict[str, Any]:
    """What the averages of any study hold, without a study."""
    return {"made_with": made_with(), "settings": settings(), "studies": []}


def _has_room(room: int | None) -> bool:
    """Whether ``room`` bytes of JSON can hold any averages."""
    return room is None or len(compact(_frame())) <= room


class Plan:
    """What there is to average of a study (:func:`plan`)."""

    def __init__(self, results: StudyResults) -> None:
        self.results = results
        self.tasks = tuple(_tasks(results))

    @property
    def fits(self) -> int:
        """How many times a model will be fitted."""
        return FITS * sum(task.fits for task in self.tasks) if _surrogate() is not None else 0

    def run(
        self,
        *,
        room: int | None = None,
        status: Callable[[str], None] = lambda message: None,
        fitted: Callable[[], None] = lambda: None,
        warn: Callable[[str], None] = lambda message: None,
    ) -> dict[str, object] | None:
        """The averages, as an export holds them. ``status`` is told what is averaged,
        ``fitted`` each time the model was fitted and ``warn`` what was left out and why. They take
        no more than ``room`` bytes of JSON: the last objectives keep their measurements only.
        ``None`` where there is no room for any, which is known before a model is fitted."""
        names = self.results.names
        studies: dict[str, dict[str, Any]] = {}
        made = _frame()
        if not _has_room(room):
            warn(f"no averages: {REASONS['size']}")
            return None
        entries: list[dict[str, Any]] = []
        missing = 0
        available = _surrogate() is not None
        for task in self.tasks:
            fitting = task.fits and available
            called, tuned = names.objective(task.label), ""
            if task.study is not self.results:
                trial = f"trial {task.study.scope.path[-1]}"
                called, tuned = (
                    f"the tuning of each trial: {trial}",
                    f" ({names.objective(task.label)})",
                )
            if fitting:
                status(f"averaging {called}")
            fits = 0

            def count() -> None:
                nonlocal fits
                fits += 1
                fitted()

            found, problem = analyzed(task.samples, count, task.fits)
            if fitting:
                for _ in range(FITS - fits):  # those a failure left out: the bar still ends full
                    fitted()
            if problem is not None:
                warn(f"{called}{tuned}: {REASONS['failed']}; measurements only ({problem})")
            missing += found["reason"] == "unavailable"
            objective = task.study.scope.criteria.objectives[task.index]
            entry = {
                "label": task.label,
                "direction": objective.direction,
                "left_out": dict(task.left_out),
                **found,
            }
            entries.append(entry)
            study = studies.setdefault(
                task.study.id, {"id": task.study.id, "level": task.study.scope.level}
            )
            study.setdefault("objectives", []).append(entry)
        if missing and (problem := _broken()) is not None:
            warn(f"no predicted averages: scikit-learn does not work here ({problem})")
        elif missing:
            warn(
                "No predicted averages: scikit-learn is missing\n"
                "All measured results are there.\n"
                "pip install scikit-learn"
            )
        made["studies"] = [*studies.values()]
        if room is None:
            return made
        size, large = len(compact(made)), 0
        for entry in reversed(entries):
            if size <= room:
                break
            if entry["one"]:
                before = len(compact(entry))
                entry |= {"status": MEASURED, "reason": "size", "supported": None}
                entry |= {"one": [], "two": []}
                size -= before - len(compact(entry))
                large += 1
        if size > room:
            warn(f"no averages: {REASONS['size']}")
            return None
        if large:
            warn(f"no averages for {large} of {len(entries)} objectives: {REASONS['size']}")
        return made


def plan(results: StudyResults) -> Plan:
    """What there is to average of ``results``, a study and those its trials stand for."""
    return Plan(results)


def _surrogate() -> Any:
    """The module of the model, ``None`` where scikit-learn or what it needs cannot be imported,
    for whatever reason: a stack may hold a broken one, and the measurements need none of it."""
    try:
        with warnings.catch_warnings():  # those of other packages, which nobody here can act on
            warnings.simplefilter("ignore")
            from k4opt.optimization import _surrogate
    except Exception:
        return None
    return _surrogate


def _broken() -> str | None:
    """Why scikit-learn, or what it needs, does not work here; ``None`` where it is missing."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import sklearn.gaussian_process  # noqa: F401
    except ModuleNotFoundError:
        return None
    except Exception as exc:
        return f"{type(exc).__name__}: {exc}"
    return None


def watched(
    results: StudyResults, err: TextIO, *, room: int | None = None
) -> dict[str, object] | None:
    """The averages of ``results`` (:meth:`Plan.run`), made as a person watches it: on the terminal
    ``err`` each objective is a step, over a progress bar of the fits; piped, only warnings and
    what came of each objective are said. ``None`` where there are none, whatever the reason: the
    study is exported and published without them."""
    try:
        return _watched(results, err, room)
    except Exception as exc:
        Steps(err).warn(f"no averages: {type(exc).__name__}: {exc}")
        return None


def _watched(results: StudyResults, err: TextIO, room: int | None) -> dict[str, object] | None:
    planned = plan(results)
    if planned.fits and _has_room(room):
        with Progress(
            planned.fits,
            err,
            err,
            bar=interactive(err),
            color=color(err),
            noun=("fit", "fits"),
        ) as progress:
            found = planned.run(
                room=room, status=progress.status, fitted=progress.finished, warn=progress.warning
            )
    else:
        found = planned.run(room=room, warn=Steps(err).warn)
    if found is not None:
        _summarize(results, found, err)
    return found


_MARKS = {EXACT: "●", PREDICTED: "≈", LIMITED: "◐", MEASURED: "○"}


def _summarize(results: StudyResults, found: Mapping[str, Any], err: TextIO) -> None:
    """What came of each objective of the top study, in the words Studio uses, and how many of the
    studies its trials stand for have what."""
    style = Style(color(err))
    paint = {
        EXACT: style.green,
        PREDICTED: style.green,
        LIMITED: style.yellow,
        MEASURED: style.gray,
    }
    lines: list[tuple[str, str, str]] = []
    below: Counter[str] = Counter()
    for study in found["studies"]:
        for each in study["objectives"]:
            if study["id"] != results.id:
                below[each["status"]] += 1
                continue
            if each["status"] in (PREDICTED, LIMITED):
                averages = "two-parameter averages" if each["two"] else "averages"
                detail = (
                    f"prediction quality {each['skill']:.2f} (1 is perfect), "
                    f"{each['supported']:.0%} of {averages} well supported"
                )
            elif each["status"] == EXACT:
                detail = "every combination was measured"
            else:
                detail = REASONS[each["reason"]]
            if each["held"] and each["status"] != MEASURED:
                never = ", ".join(results.names.parameter(name) for name in each["held"])
                detail += f"; never varied: {printable(never)}"
            called = printable(results.names.objective(each["label"]))
            lines.append((called, each["status"], detail))
    wide = max((len(called) for called, _, _ in lines), default=0)
    if not found["studies"] and not interactive(err):
        return
    print(f"\n  {style.bold('Parameter effects')}", file=err)
    for called, status, detail in lines:
        said = paint[status](f"{_MARKS[status]} {STATUSES[status]}")
        print(f"    {called:<{wide}}   {said}   {style.gray(detail)}", file=err)
    if below:
        counts = ", ".join(
            f"{below[status]} {STATUSES[status]}" for status in STATUSES if below[status]
        )
        print(f"    {style.gray(f'the tuning of each trial: {counts}')}", file=err)
    if not lines and not below:  # nothing a log would be read for
        said = "only one parameter searched: nothing to average"
        print(f"    {paint[MEASURED](f'{_MARKS[MEASURED]} {said}')}", file=err)
    print(file=err, flush=True)


def made_alike(one: Mapping[str, Any], two: Mapping[str, Any]) -> bool:
    """Whether two analyses were made with the same software and settings."""
    return all(same_json(one.get(key), two.get(key)) for key in ("made_with", "settings"))
