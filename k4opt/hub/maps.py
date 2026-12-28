"""The maps Studio draws of what did not run: of a problem, a study, an evaluator alone."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Any

from k4opt.errors import K4OptError
from k4opt.hub.checkout import Entry
from k4opt.optimization import Level, StudySpec
from k4opt.optimization.studymap import study_map
from k4opt.problem import parse_problem


def map_of(study: StudySpec, implementations: Mapping[str, Entry]) -> Entry:
    """The map Studio draws of ``study``, with what it reads of the study's record: as the export
    of a study holds both, but of one that did not run. A study that searches nothing evaluates
    one candidate. ``implementations``: the class and the metrics of each binding."""
    searched: set[str] = set()
    level: Level | None = study.optimization
    while level is not None:
        searched |= set(level.parameters)
        level = level.inner
    # a default the geometry gives is not known without it, and left out of the fixed ones
    held = dict(study.fixed)
    for p in study.problem.parameters:
        if p.name not in searched and p.default is not None:
            held.setdefault(p.name, p.default)
    return {
        "study": {
            "problem": {"definition": study.problem.to_dict()},
            "optimization": replace(study, fixed=held, pending=()).recorded(strategies=False),
            "implementations": {
                binding: {
                    "class": each["class"],
                    "metrics": [{"metric": m["name"], "unit": m["unit"]} for m in each["metrics"]],
                    "description": {
                        "title": each["title"],
                        "summary": each["summary"],
                        "metrics": {m["name"]: m["about"] for m in each["metrics"] if m["about"]},
                    },
                }
                for binding, each in implementations.items()
            },
        },
        "map": study_map(study, None if study.optimizes else 1).to_dict(),
    }


def source_of(role: Entry, others: Iterable[Entry]) -> str | None:
    """The one evaluator of ``others``, those but its own, that writes the files and measures the
    metrics ``role`` needs. ``None`` for a role that reads a stage or says nothing of what it
    needs, and where none or several have it: names alone do not tell which is meant."""
    if role["stage"] is not None or not (role["artifacts"] or role["metrics"]):
        return None
    found = [
        str(each["key"])
        for each in others
        if set(role["artifacts"]) <= {a["name"] for a in each["artifacts"]}
        and {(m["name"], m["unit"]) for m in role["metrics"]}
        <= {(m["name"], m["unit"]) for m in each["metrics"]}
    ]
    return found[0] if len(found) == 1 else None


_SPARE = "spare"


def map_alone(entry: Entry, evaluators: Iterable[Entry]) -> Entry | None:
    """The map of the evaluator ``entry`` in the smallest problem that can use it, whose names say
    what is the reader's; ``None`` where that needs what k4OptHub does not have."""
    by_key = {each["key"]: each for each in evaluators}
    samples: Entry = {}
    bound: Entry = {}

    def sample(role: str, title: str, stage: str) -> str:
        """A sample for ``role`` (of another evaluator, one may have the same name), simulated, and
        processed up to ``stage``."""
        name, n = role, 1
        while name in samples or name == _SPARE:
            n += 1
            name = f"{role}_{n}"
        samples[name] = {"title": title, "generation": {"file": "yours"}, "simulation": {}}
        if stage != "simulation":
            samples[name][stage] = {"options": "yours"}
        return name

    def bind(each: Entry, **given: Any) -> None:
        bound[each["name"]] = {"implementation": each["key"], **given}

    def bind_whole(each: Entry, readers: tuple[str, ...] = ()) -> bool:
        """Bind ``each``, which measures the candidate, with all it reads, in turn; ``False`` where
        what a role reads is not known."""
        key = each["key"]
        if each["name"] in bound:
            return True
        if key in readers:  # they would read each other
            return False
        roles: Entry = {}
        for role in each["roles"]:
            name, stage = role["name"], role["stage"]
            source, writer = {"stage": stage}, None
            if stage is None:
                writer = by_key.get(role["evaluator"])
                if writer is None:
                    return False
                stage, source = writer["stage"], {"evaluator": writer["name"]}
                if stage is None:
                    if not bind_whole(writer, (*readers, key)):
                        return False
                    roles[name] = source
                    continue
            title = "Your samples" if role["many"] else f"Your {name} sample"
            made = sample(name, title, stage)
            if writer is not None:
                read = bound.get(writer["name"], {}).get("samples", [])
                bind(writer, stage=stage, samples=[*read, made])
            roles[name] = {**({"samples": [made]} if role["many"] else {"sample": made}), **source}
        bind(each, **({"inputs": roles} if roles else {}))
        return True

    if entry["stage"] is not None:
        made = sample("yours", "Your samples", entry["stage"])
        bind(entry, stage=entry["stage"], samples=[made])
    elif not bind_whole(entry):
        return None
    spare = _SPARE
    while any(each["name"].casefold() == spare for each in by_key.values()):
        spare += "_"
    if not samples:
        # a problem measures a sample, which this evaluator does not need: taken out again below
        samples[_SPARE] = {"generation": {"file": "yours"}, "simulation": {}}
        simulated = {"stage": "simulation", "samples": [_SPARE]}
        bound[spare] = {"implementation": "spare.py:Spare", **simulated}
    problem = {
        "schema_version": "k4opt.problem/v1alpha1",
        "name": "yours",
        "geometry": "Your detector",
        "parameters": {
            "yours": {
                "title": "Your parameters", "type": "continuous", "unit": "mm",
                "targets": {"geometry": "yours"},
            }
        },
        "samples": samples,
        "evaluators": bound,
    }  # fmt: skip
    known = {each["name"]: each for each in by_key.values() if each["name"] in bound}
    try:
        found = map_of(StudySpec.flat(parse_problem(problem)), known)
    except K4OptError:  # a stage no sample has without more being said of it
        return None
    definition, drawn = found["study"]["problem"]["definition"], found["map"]
    del definition["parameters"]["yours"]["unit"]
    definition["samples"].pop(_SPARE, None)
    definition["evaluators"].pop(spare, None)
    drawn["nodes"] = [n for n in drawn["nodes"] if n.get("sample") != _SPARE]
    kept = {n["id"] for n in drawn["nodes"]}
    drawn["edges"] = [e for e in drawn["edges"] if {e["source"], e["target"]} <= kept]
    return found
