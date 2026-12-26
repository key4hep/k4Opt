"""What a k4OptHub checkout holds, as one document (``k4opt.hub/1``): its studies, problems, samples
and evaluators, and how they are connected. k4opt Studio and the documentation show it; its fields
are described in docs/contributing/documentation.md. What a source does not say is ``None``, never
a guess, and a file that k4opt cannot read fails the export."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from k4opt.errors import K4OptError
from k4opt.hub.checkout import (
    DOCS,
    FORMAT,
    REPOSITORY,
    Entry,
    Hub,
    HubError,
    first_sentence,
    note,
    pin,
)
from k4opt.hub.evaluators import evaluator_entry, implementations, load_evaluators
from k4opt.hub.maps import map_alone, map_of
from k4opt.optimization import StudySpec, load_study
from k4opt.optimization.studymap import study_map
from k4opt.problem import read_problem
from k4opt.yamlio import Composed, compose


@dataclass(frozen=True)
class Known:
    """The evaluators of k4OptHub, by the ``FILE.py:Class`` a problem names: their classes, and
    the names they declare."""

    classes: Mapping[str, type]
    keys: Mapping[str, str]


# ------------------------------------------------------------------------------------------ samples

_PARTICLES = {
    "gamma": "photons", "e-": "electrons", "e+": "positrons", "mu-": "muons", "mu+": "antimuons",
    "pi0": "neutral pions", "pi-": "negative pions", "pi+": "positive pions",
    "kaon0L": "long-lived neutral kaons", "proton": "protons", "neutron": "neutrons",
}  # fmt: skip


def _member(name: str, stages: Any, file: str | None) -> Entry:
    """One sample: what is fired, and the stages that run."""
    stages = stages if isinstance(stages, dict) else {}
    generation = stages.get("generation")
    generation = generation if isinstance(generation, dict) else {}
    return {
        "name": name,
        "title": stages.get("title"),
        "file": file,
        "particle": generation.get("particle"),
        "energy": generation.get("energy"),
        "direction": generation.get("direction"),
        "input": generation.get("file"),
        "stages": [stage for stage, given in stages.items() if isinstance(given, dict)],
    }


def _energies(members: Iterable[Entry]) -> str | None:
    """``1–150 GeV``, if every sample has one energy and all are in one unit."""
    given = [member["energy"] for member in members]
    if not all(isinstance(energy, dict) and "value" in energy for energy in given):
        return None
    units = {energy.get("unit") for energy in given}
    if len(units) != 1:
        return None
    low, high = (pick(energy["value"] for energy in given) for pick in (min, max))
    return f"{low:g}" + (f"\u2013{high:g}" if high != low else "") + f" {units.pop()}"


def _samples_title(members: list[Entry]) -> str | None:
    fired = list(dict.fromkeys(member["particle"] for member in members))
    if not fired or not all(isinstance(particle, str) for particle in fired):
        return None
    words = [_PARTICLES.get(particle, particle) for particle in fired]
    text = " and ".join(filter(None, [", ".join(words[:-1]), words[-1]]))
    energies = _energies(members)
    return text[:1].upper() + text[1:] + (f", {energies}" if energies else "")


def _samples(hub: Hub) -> list[Entry]:
    found = []
    for path in hub.files("samples", "*.yaml"):
        entry: Entry = {"key": path, "title": path, "note": note(hub.text(path))}
        entry |= {"members": [], "usedBy": []}
        with _naming(hub, path):
            data = compose(hub.root / path, hub.root).data
        data = data if isinstance(data, dict) else {}
        entry["members"] = [_member(str(name), given, path) for name, given in data.items()]
        entry["title"] = (
            hub.titles.get(path)
            or _samples_title(entry["members"])
            or first_sentence(entry["note"])
        ) or path
        found.append(entry)
    return found


@contextmanager
def _naming(hub: Hub, path: str) -> Iterator[None]:
    """What k4opt refuses while it reads the file ``path``, as a failure that names the file."""
    try:
        yield
    except HubError:
        raise
    except K4OptError as exc:
        reason = str(exc).replace(f"{hub.root}/", "")
        raise HubError(reason if path in reason else f"{path}: {reason}") from exc


# ----------------------------------------------------------------------------------------- problems


def _upstream(definition: Mapping[str, Any]) -> list[str]:
    """The bindings whose results a combined evaluator reads."""
    items = [i for each in (definition.get("roles") or {}).values() for i in _listed(each)]
    return sorted({item["evaluator"] for item in items if item.get("evaluator")})


def _listed(items: Any) -> list[Any]:
    return list(items) if isinstance(items, (list, tuple)) else [items]


def _binding(hub: Hub, composed: Composed, plain: Entry, name: str, known: Known) -> Entry:
    definition = plain["evaluators"][name]
    where = composed.origin(f"evaluators.{name}") or (composed.sources[0].name, 1)
    implementation = definition["implementation"]
    file, _, cls = implementation.rpartition(":")
    evaluator = known.keys.get(implementation)
    if evaluator is None and file.endswith(".py"):
        wrong = f"{file} has no evaluator {cls}" if file in hub.tracked else f"{file} is no file"
        raise HubError(f"{where[0]}, line {where[1]}: {name}: {wrong} of k4OptHub")
    items = [i for each in (definition.get("roles") or {}).values() for i in _listed(each)]
    samples = [*(definition.get("samples") or ()), *(i["sample"] for i in items if "sample" in i)]
    return {
        "binding": name,
        "evaluator": evaluator,
        "implementation": implementation,
        "required": bool(definition.get("required")),
        "samples": list(dict.fromkeys(samples)),
        "collections": definition.get("collections") or {},
        "settings": definition.get("settings") or {},
        "metrics": [],
        "upstream": _upstream(definition),
    }


def _parameter(name: str, given: Mapping[str, Any]) -> Entry:
    default = given.get("default")
    return {
        "name": name,
        "title": given.get("title"),
        "unit": given.get("unit"),
        "type": given.get("type"),
        "default": {"from": "geometry"} if default == "geometry" else default,
        "targets": given.get("targets") or {},
    }


def _compact_file(geometry: Any) -> str | None:
    file = geometry.get("file") if isinstance(geometry, dict) else geometry
    return file if isinstance(file, str) else None


def _problem(hub: Hub, path: str, known: Known) -> tuple[Entry, set[str]]:
    """The entry of the problem ``path``, and every file it is written in."""
    said = note(hub.text(path))
    entry: Entry = {
        "key": path, "name": None, "title": hub.titles.get(path) or first_sentence(said) or path,
        "note": said, "geometry": None, "rules": [], "parameters": [], "samples": [],
        "includes": [], "bindings": [], "map": None, "usedBy": [],
    }  # fmt: skip
    with _naming(hub, path):
        composed = compose(hub.root / path, hub.root)
        spec = read_problem(hub.root / path, hub.root)
        plain: Any = spec.to_dict()
    files = {path, *(source.name for source in composed.sources)}
    data: Any = composed.data
    if lost := sorted(files - hub.tracked):
        raise HubError(f"{path} includes {', '.join(lost)}, which git does not track")
    geometry = data["geometry"]
    rules = (geometry.get("set") or {}) if isinstance(geometry, dict) else {}
    parsed = plain["geometry"]["set"] if rules else {}
    members = []
    for name, stages in plain["samples"].items():
        file, _ = composed.origin(f"samples.{name}") or (path, 1)
        members.append(_member(name, stages, file if file.startswith("samples/") else None))
    bindings = [_binding(hub, composed, plain, name, known) for name in plain["evaluators"]]
    with _naming(hub, path):
        own = implementations(spec, known.classes)
    for binding in bindings:
        binding["metrics"] = own.get(binding["binding"], {}).get("metrics", [])
    entry |= {
        "name": plain["name"],
        "geometry": _compact_file(geometry),
        "rules": [{"target": key, "value": str(parsed.get(key, rules[key]))} for key in rules],
        "parameters": [_parameter(name, given) for name, given in plain["parameters"].items()],
        "samples": members,
        "includes": sorted(f for f in files - {path} if not f.startswith("samples/")),
        "bindings": bindings,
        "map": map_of(StudySpec.flat(spec), own),
    }
    return entry, files


# ------------------------------------------------------------------------------------------ studies


def front_matter(text: str) -> tuple[dict[str, Any], str]:
    if text.startswith("---\n"):
        head, _, body = text[4:].partition("\n---\n")
        return yaml.safe_load(head) or {}, body.lstrip("\n")
    return {}, text


def _section(body: str, heading: str) -> str | None:
    found = re.search(rf"^## {re.escape(heading)}\n+(.+?)(?:\n\n|\Z)", body, re.M | re.S)
    return " ".join(found[1].split()) if found else None


def slug(directory: str) -> str:
    """``allegro-o1_v03-ecal_plate_inclination``: a study's directory as one name."""
    return "-".join(Path(directory).parts[1:])


def _domain(name: str, domain: Any) -> Entry:
    if domain.values is not None:
        return {"parameter": name, "values": list(domain.values)}
    return {"parameter": name, "range": list(domain.range)}


def _strategy(hub: Hub, spec: Any) -> str | None:
    own: str | None = spec.implementation
    return own.replace(f"{hub.root}/", "") if own else str(spec.name)


def _configuration(hub: Hub, path: str, directory: str, known: Known) -> tuple[Entry, set[str]]:
    """The entry of the study file ``path``, and every file it is written in."""
    name = Path(path).stem
    entry: Entry = {
        "name": name, "title": None, "description": None, "topics": [], "authors": [],
        "file": path, "problem": None, "note": note(hub.text(path)), "optimizes": None,
        "seed": None, "events": {}, "fixed": {}, "levels": [], "objectives": [],
        "constraints": [], "commands": [], "map": None,
    }  # fmt: skip
    with _naming(hub, path):
        composed = compose(hub.root / path, hub.root)
        study = load_study(hub.root / path)
        planned = study_map(study).levels
        own = implementations(study.problem, known.classes)
    files = {path, *(source.name for source in composed.sources)}
    problem = composed.data.get("problem") if isinstance(composed.data, dict) else None
    if problem not in hub.tracked:
        raise HubError(f"{path}: its problem {problem!r} is no file of k4OptHub")
    if (about := study.about) is None:
        raise HubError(f"{path}: give it a title, a description, topics and authors")
    command = "optimize" if study.optimizes else "evaluate"
    levels = zip(study.levels, planned, strict=True) if study.optimizes else ()
    entry |= {
        "problem": problem,
        "title": about.title,
        "description": about.description,
        "topics": list(about.topics),
        "authors": list(about.authors),
        "optimizes": study.optimizes,
        "seed": study.statistics.seed,
        "events": dict(study.statistics.events),
        "fixed": dict(study.fixed),
        "levels": [
            {
                "searches": [_domain(p, domain) for p, domain in level.parameters.items()],
                "strategy": _strategy(hub, level.strategy),
                "trials": plan.trials,
            }
            for level, plan in levels
        ],
        "objectives": [
            {
                "binding": each.evaluator, "stage": each.stage, "metric": each.metric,
                "title": each.title,
                "direction": each.direction, "sample": each.sample,
            }
            for each in study.all_objectives
        ],
        "constraints": [
            {
                "binding": each.evaluator, "stage": each.stage, "metric": each.metric,
                "min": each.min, "max": each.max, "sample": each.sample,
            }
            for each in study.constraints
        ],
        "commands": [
            f"k4opt explain {path}",
            # a directory of its own for each study: many have a scan.yaml
            f"k4opt {command} {path} --output runs/{slug(directory)}-{name}",
        ],
        "map": map_of(study, own),
    }  # fmt: skip
    return entry, files


def _study(hub: Hub, readme: str, known: Known) -> tuple[Entry, set[str]]:
    directory = str(Path(readme).parent)
    meta, body = front_matter(hub.text(readme))
    title = re.search(r"^# (.+)$", body, re.M)
    status = re.search(r"^\*\*Status:\*\*\s*(.+?)(?:\n\n|\Z)", body, re.M | re.S)
    topics = meta.get("topics")
    files = {readme}
    configurations = []
    for path in hub.files(directory, "*.yaml"):
        if str(Path(path).parent) == directory:
            entry, read = _configuration(hub, path, directory, known)
            configurations.append(entry)
            files |= read
    authors = (author for each in configurations for author in each["authors"])
    return {
        "key": directory,
        "title": title[1] if title else Path(directory).name,
        "question": _section(body, "Question"),
        "status": " ".join(status[1].split()) if status else None,
        "authors": list(dict.fromkeys(authors)),
        "topics": [str(topic) for topic in topics] if isinstance(topics, list) else [],
        "docs": f"{DOCS}/studies/{slug(directory)}/",
        "configurations": configurations,
    }, files


# --------------------------------------------------------------------------------------- everything


def _file(hub: Hub, path: str) -> Entry:
    content = (hub.root / path).read_bytes()
    entry: Entry = {"sha256": hashlib.sha256(content).hexdigest()}
    return (
        entry | {"text": content.decode("utf-8")}
        if path.endswith((".yaml", ".py", ".md"))
        else entry
    )


def _connect(studies: list[Entry], problems: list[Entry], samples: list[Entry],
             evaluators: list[Entry]) -> None:  # fmt: skip
    """Writes into each entry what uses it."""
    by_key = {entry["key"]: entry for entry in (*problems, *samples, *evaluators)}

    def used(key: str | None, by: Any) -> None:
        if key in by_key and by not in by_key[key]["usedBy"]:
            by_key[key]["usedBy"].append(by)

    for study in studies:
        for configuration in study["configurations"]:
            used(configuration["problem"], study["key"])
    for problem in problems:
        for member in problem["samples"]:
            used(member["file"], problem["key"])
        for binding in problem["bindings"]:
            used(binding["evaluator"], {"problem": problem["key"], "binding": binding["binding"]})


def inventory(hub: Hub) -> Entry:
    """Everything the checkout ``hub`` holds. Raises :class:`HubError` for what no catalog can be
    made from: two evaluators of one name, a reference that leads nowhere."""
    classes = load_evaluators(hub)
    entries = {
        reference: evaluator_entry(hub, reference, cls) for reference, cls in classes.items()
    }
    known = Known(classes, {reference: entry["key"] for reference, entry in entries.items()})
    evaluators = sorted(entries.values(), key=lambda entry: entry["key"])
    for each in evaluators:
        each["map"] = map_alone(each, evaluators)
    samples = _samples(hub)
    files = {path for e in evaluators for path in (e["file"], *e["helpers"])}
    files |= {sample["key"] for sample in samples}
    problems, studies = [], []
    for path in hub.files("problems", "*.yaml"):
        entry, read = _problem(hub, path, known)
        problems.append(entry)
        files |= read
    for path in hub.files("studies", "README.md"):
        entry, read = _study(hub, path, known)
        studies.append(entry)
        files |= read
    slugs = [slug(study["key"]) for study in studies]
    if twice := sorted({each for each in slugs if slugs.count(each) > 1}):
        raise HubError(f"two studies share the name {', '.join(twice)}: rename a directory")
    documented = {study["key"] for study in studies}
    for path in hub.files("studies", "*.yaml"):
        if str(Path(path).parent) not in documented:
            hub.warnings.append(f"{path} is left out: its directory has no README.md")
    _connect(studies, problems, samples, evaluators)
    return {
        "format": FORMAT,
        "hub": {"repository": REPOSITORY, "revision": hub.revision, "modified": hub.modified},
        "k4opt": {"pin": pin(hub)},
        "labels": list(hub.labels),
        "files": {path: _file(hub, path) for path in sorted(files)},
        "studies": studies,
        "problems": problems,
        "samples": samples,
        "evaluators": evaluators,
    }
