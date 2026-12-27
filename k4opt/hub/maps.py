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
                    "title": each["title"],
                    "about": each["about"],
                    "metrics": [
                        {
                            "stage": m["stage"],
                            "metric": m["name"],
                            "unit": m["unit"],
                            "about": m["about"],
                        }
                        for m in each["metrics"]
                    ],
                }
                for binding, each in implementations.items()
            },
        },
        "map": study_map(study, None if study.optimizes else 1).to_dict(),
    }


def source_of(role: Entry, evaluators: Iterable[Entry]) -> str | None:
    """The one evaluator of ``evaluators`` that writes the files and measures the metrics ``role``
    needs. ``None`` for a role that reads a stage or says nothing of what it needs, and where none
    or several have it: names alone do not tell which is meant."""
    if role["stage"] is not None or not (role["artifacts"] or role["metrics"]):
        return None
    needed = {(m["stage"], m["name"]) for m in role["metrics"]}
    found = [
        str(each["key"])
        for each in evaluators
        if each["stage"]
        and set(role["artifacts"]) <= {a["name"] for a in each["artifacts"]}
        and needed <= {(m["stage"], m["name"]) for m in each["metrics"]}
    ]
    return found[0] if len(found) == 1 else None


_SPARE = "spare"


def map_alone(entry: Entry, evaluators: Iterable[Entry]) -> Entry | None:
    """The map of the evaluator ``entry`` in the smallest problem that can use it, whose names say
    what is the reader's; ``None`` where that needs what k4OptHub does not have."""
    by_key = {each["key"]: each for each in evaluators}
    samples: Entry = {}
    bound: Entry = {}

    def sample(name: str, title: str, stage: str) -> str:
        """A sample simulated, and processed up to ``stage``."""
        samples[name] = {"title": title, "generation": {"file": "yours"}, "simulation": {}}
        if stage != "simulation":
            samples[name][stage] = {"options": "yours"}
        return name

    def bind(each: Entry, **given: Any) -> None:
        bound[each["key"]] = {"implementation": f"{each['file']}:{each['class']}", **given}

    roles: Entry = {}
    for role in entry["roles"]:
        name = role["name"]
        stage, source = role["stage"], {"stage": role["stage"]}
        if stage is None:
            if role["evaluator"] is None:
                return None
            writer = by_key[role["evaluator"]]
            stage, source = writer["stage"], {"evaluator": writer["key"]}
        title = "Your samples" if role["many"] else f"Your {name} sample"
        made = sample(name, title, stage)
        if "evaluator" in source:
            read = bound.get(writer["key"], {}).get("samples", [])
            bind(writer, stage=stage, samples=[*read, made])
        given = {"samples": [made]} if role["many"] else {"sample": made}
        roles[name] = {**given, **source}
    if roles:
        bind(entry, roles=roles)
    elif entry["stage"] is None:
        # a problem measures a sample, which this evaluator does not need: taken out again below
        made = sample(_SPARE, "Spare", "simulation")
        spare = {"implementation": "spare.py:Spare", "stage": "simulation", "samples": [made]}
        bound[_SPARE] = spare
        bind(entry)
    else:
        made = sample("yours", "Your samples", entry["stage"])
        bind(entry, stage=entry["stage"], samples=[made])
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
    known = {key: by_key[key] for key in bound if key in by_key}
    try:
        found = map_of(StudySpec.flat(parse_problem(problem)), known)
    except K4OptError:  # a stage no sample has without more being said of it
        return None
    definition, drawn = found["study"]["problem"]["definition"], found["map"]
    del definition["parameters"]["yours"]["unit"]
    for held in (definition["samples"], definition["evaluators"]):
        held.pop(_SPARE, None)
    drawn["nodes"] = [n for n in drawn["nodes"] if n.get("sample") != _SPARE]
    kept = {n["id"] for n in drawn["nodes"]}
    drawn["edges"] = [e for e in drawn["edges"] if {e["source"], e["target"]} <= kept]
    return found
