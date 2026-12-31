"""A :class:`~k4opt.measurement.Measurement` run as an evaluator.

A session creates, checks and calls evaluators. :func:`hosted` makes one of a measurement: its
inputs are those of the class, and its settings (:mod:`k4opt.run.problem` writes them) two texts,
``points`` and ``given``: which points each input receives, with their coordinates, and what the
study gives the class; and ``random``, the seed of its random numbers. What it measured is its
artifact ``result``, a JSON file with the values of every metric in the order of their points, which
is also what a measurement of results reads, with the files it names beside it.
"""

from __future__ import annotations

import copyreg
import json
import traceback
from collections.abc import Mapping
from functools import cache
from pathlib import Path
from typing import Any, cast

from k4opt import edm4hep
from k4opt.evaluation.base import Evaluator
from k4opt.evaluation.errors import CandidateRejected, EvaluationFailed, EvaluationInvalid
from k4opt.evaluation.inputs import Events, Geometry, Results
from k4opt.evaluation.results import Result, Returned
from k4opt.measurement import Events as EventsOf
from k4opt.measurement import InconclusiveError, InvalidError, Measurement, Value
from k4opt.measurement import Results as ResultsOf
from k4opt.measurement.base import entries_of, measured
from k4opt.measurement.values import converted, sample_of, value_of_point
from k4opt.usercode import raised, same_code

RESULT = "result"
"""The artifact that holds what was measured."""

_INPUT = "in_{}"  # so that an input may have any name, such as events or seed


class _Made(type):
    """The type of the classes that :func:`hosted` makes: another process makes them again."""


class Hosted(Evaluator, metaclass=_Made):
    """Runs ``measurement``, a class that :func:`hosted` sets."""

    measurement = Measurement
    points: str
    given: str
    random: int

    def check(self) -> None:
        """Ask the class about the settings of this candidate. What it needs events for shows when
        it measures."""
        declared = self.measurement.k4opt
        if self.measurement.check is Measurement.check or declared.geometry:
            return
        if any(not isinstance(each, EventsOf) for each in declared.inputs.values()):
            return
        try:
            self.measurement(**self._given({}))
        except InconclusiveError:
            return
        except (InvalidError, TypeError, ValueError) as exc:
            raise CandidateRejected(_said(exc, self.measurement)) from None
        except Exception:  # a mistake in the class: it fails as it measures, which says where
            return

    def evaluate(self) -> Returned:
        results: dict[tuple[str, str], tuple[Mapping[str, Any], Path]] = {}
        files: dict[tuple[str, str], Path] = {}
        for name, each in self.measurement.k4opt.inputs.items():
            for item in getattr(self, _INPUT.format(name)):
                if isinstance(each, EventsOf):
                    files[name, item.name] = item.path
                else:
                    path = item.artifacts[RESULT]
                    found = json.loads(path.read_text(encoding="utf-8"))
                    results[name, item.evaluator] = found, path.parent
        declared = self.measurement.k4opt
        out: dict[str, Any] = {"metrics": {}, "files": {}}
        try:
            given = self._given(files, results)
            made = self.measurement(**given)
            found = measured(made, self.random, self.workdir)
            for name, metric in declared.metrics.items():
                values = getattr(found, name)
                if metric.along is not None:
                    values = self._in_order(given, values, metric.along)
                out["metrics"][name] = list(map(_plain, values if metric.along else [values]))
            for name in declared.artifacts:
                path = getattr(found, name)
                where = None if path is None else path.relative_to(self.workdir.resolve())
                out["files"][name] = None if where is None else str(where)
        except InvalidError as exc:
            raise EvaluationInvalid(str(exc)) from None
        except InconclusiveError as exc:
            out["metrics"] = dict.fromkeys(declared.metrics, str(exc) or "inconclusive")
        except Exception as exc:  # of this candidate: another may work
            traceback.print_exc()  # to the log
            raise EvaluationFailed(raised(exc, self.measurement)) from exc
        path = self.workdir / f"{RESULT}.json"
        path.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
        return Result(artifacts={RESULT: path})

    def _in_order(
        self, given: Mapping[str, Any], curve: Mapping[Any, Value], along: str
    ) -> list[Value]:
        """The values of ``curve`` in the order of the plan, which is that of what the class was
        ``given``, whatever it does with it."""
        declared, points = self.measurement.k4opt, json.loads(self.points)
        inputs = [name for name, each in declared.inputs.items() if each.along == along]
        if not inputs:
            entries = entries_of(declared.settings[along], given.get(along))
            if set(entries) != curve.keys():
                raise TypeError(f"a curve along {along} has its entries as the study gives them")
            return [curve[entry] for entry in entries]
        found = {}
        for name in inputs:
            for entry, point in zip(given[name], points[name], strict=True):
                if entry in curve and point["place"] is not None:
                    found[point["place"]] = curve[entry]
        places = {point["place"] for name in inputs for point in points[name]} - {None}
        if found.keys() != places:
            lead = declared.lead if declared.lead in inputs else inputs[0]
            raise TypeError(f"a curve along {along} has the entries of {lead} as its keys")
        return [found[place] for place in sorted(found)]

    def _given(
        self,
        files: Mapping[tuple[str, str], Path],
        results: Mapping[tuple[str, str], tuple[Mapping[str, Any], Path]] = {},
    ) -> dict[str, Any]:
        """What the class is given; the events of ``files``, by input and sample."""
        declared = self.measurement.k4opt
        given: dict[str, Any] = json.loads(self.given)
        for name, points in json.loads(self.points).items():
            each = declared.inputs[name]
            unit = each.unit if isinstance(each, ResultsOf) else None
            values: list[Any] = []
            for point in points:
                if isinstance(each, EventsOf):  # the class says which collections it reads
                    there = [files[name, point["of"]]] if files else []
                    events = edm4hep.FileEvents(there)
                    values.append(sample_of(point["sample"], point["at"], events, there))
                else:
                    if each.along == "sample":  # these tell equal values apart
                        point["at"].setdefault("sample", point["sample"])
                        point["at"].setdefault("metric", point["sample"])
                    values.append(_value(*results[name, point["of"]], point, unit))
            given[name] = values if each.along is not None else values[0]
        for name in declared.geometry:
            given[name] = getattr(self, _INPUT.format(name))
        return given


def _plain(value: Value) -> dict[str, Any]:
    found = {"value": value.value, "uncertainty": value.uncertainty, "entries": value.entries}
    return {**found, "why": value.why} if value.value is None else found


def _value(
    result: Mapping[str, Any], directory: Path, point: Mapping[str, Any], unit: str | None
) -> Value:
    """The value at ``point`` of what another class measured, in ``unit``, with the files it wrote
    into ``directory``."""
    files = {
        name: directory / where for name, where in result["files"].items() if where is not None
    }
    found = result["metrics"][point["metric"]]
    if isinstance(found, str):  # nothing was measured
        return value_of_point(point["at"], None, why=found, files=files)
    entry = found[point["entry"]]
    value, uncertainty = (
        None if entry[key] is None else converted(entry[key], point["unit"], unit or point["unit"])
        for key in ("value", "uncertainty")
    )
    why = entry.get("why", "")
    return value_of_point(point["at"], value, uncertainty, entry["entries"], why, files)


def _said(exc: Exception, cls: type[Measurement]) -> str:
    return str(exc).removeprefix(f"{cls.__name__}: ") or type(exc).__name__


@cache
def hosted(cls: type[Measurement]) -> type[Hosted]:
    """The evaluator that runs ``cls``, identified by the code of ``cls``."""
    declared = cls.k4opt
    inputs: dict[str, Any] = {}
    for name, each in declared.inputs.items():
        key = _INPUT.format(name)
        if isinstance(each, EventsOf):
            inputs[key] = Events(each.stage, many=True)
        else:
            inputs[key] = Results(artifacts=(RESULT,), many=True)
    inputs |= {_INPUT.format(name): Geometry() for name in declared.geometry}
    made: Any = _Made(
        cls.__name__,
        (Hosted,),
        {
            **inputs,
            "measurement": cls,
            "artifacts": (RESULT,),
            "metrics": {},
            "__module__": cls.__module__,
            "__qualname__": cls.__qualname__,
            "__doc__": cls.__doc__,
        },
    )
    same_code(made, cls)
    return cast(type[Hosted], made)


def _again(made: Any) -> tuple[Any, ...]:
    return hosted, (made.measurement,)


copyreg.pickle(_Made, _again)
