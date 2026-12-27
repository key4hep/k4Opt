"""What a k4OptHub checkout holds, as one document (``k4opt.hub/1``): its studies, problems, samples
and evaluators, and how they are connected. k4opt Studio shows it; its fields are described
in docs/contributing/documentation.md. What a source does not say is ``None``, never a guess, and a
file that k4opt cannot read fails the export."""

from __future__ import annotations

import hashlib
import json
import re
import shlex
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from k4opt.errors import K4OptError
from k4opt.execution import named_files
from k4opt.frozen import same_json, thaw
from k4opt.hub.checkout import (
    FORMAT,
    REPOSITORY,
    Entry,
    Hub,
    HubError,
    first_sentence,
    note,
    pin,
    read_yaml,
)
from k4opt.hub.evaluators import code_files, evaluator_entry, implementations, load_evaluators
from k4opt.hub.maps import map_alone, map_of, source_of
from k4opt.optimization import StrategySpec, StudySpec, load_strategy, load_study
from k4opt.optimization.studymap import study_map
from k4opt.problem import ProblemSpec, Sample, parse_samples, read_problem
from k4opt.yamlio import Composed, compose

type Names = Mapping[str, str]
"""The name of each evaluator of k4OptHub, by the ``FILE.py:Class`` a problem gives."""


# ------------------------------------------------------------------------------------------ samples

_PARTICLES = {
    "gamma": "photons", "e-": "electrons", "e+": "positrons", "mu-": "muons", "mu+": "antimuons",
    "pi0": "neutral pions", "pi-": "negative pions", "pi+": "positive pions",
    "kaon0L": "long-lived neutral kaons", "proton": "protons", "neutron": "neutrons",
}  # fmt: skip


def _member(sample: Sample, file: str | None) -> Entry:
    """One sample: what is fired, and its stages, as far as they are given."""
    generation: Any = sample.to_dict().get("generation") or {}
    return {
        "name": sample.name,
        "title": sample.title,
        "file": file,
        "particle": generation.get("particle"),
        "energy": generation.get("energy"),
        "direction": generation.get("direction"),
        "input": generation.get("file"),
        "stages": list(sample.stages),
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


def _included(hub: Hub, composed: Composed) -> list[str]:
    """The sample files that the entry ``composed`` includes itself: also through files that are no
    entries, but not through another entry, which is what includes those."""
    samples = hub.files("samples", "*.yaml")
    entries = {*samples, *hub.files("problems", "*.yaml")}
    found: set[str] = set()
    left = [composed.sources[0].name]
    while left:
        file = left.pop()
        new = {included for by, included in composed.includes if by == file} - found
        found |= new
        left += new - entries
    return sorted(found.intersection(samples))


def _samples(hub: Hub) -> tuple[list[Entry], set[str]]:
    """The entries of the sample files, and every file they are written in."""
    found, files = [], set()
    for path in hub.files("samples", "*.yaml"):
        entry: Entry = {"key": path, "title": path, "note": note(hub.text(path))}
        entry |= {"added": hub.added.get(path), "members": [], "includes": [], "usedBy": []}
        with _naming(hub, path):
            composed = compose(hub.root / path, hub.root)
            if not isinstance(composed.data, dict) or not composed.data:
                raise HubError("must hold samples by name")
            given = parse_samples(composed.data).values()
        written = {path, *(source.name for source in composed.sources)}
        hub.check_tracked(written, f"{path} includes files")
        files |= written
        entry["includes"] = _included(hub, composed)
        entry["members"] = [_member(sample, path) for sample in given]
        entry["title"] = (
            hub.titles.get(path)
            or _samples_title(entry["members"])
            or first_sentence(entry["note"])
        ) or path
        found.append(entry)
    return found, files


@contextmanager
def _naming(hub: Hub, path: str) -> Iterator[None]:
    """What k4opt refuses while it reads the file ``path``, as a failure that names the file."""
    try:
        yield
    except K4OptError as exc:
        reason = str(exc).replace(f"{hub.root}/", "")
        raise HubError(reason if path in reason else f"{path}: {reason}") from exc


# ----------------------------------------------------------------------------------------- problems


def _no_evaluator(hub: Hub, implementation: str | None) -> str:
    """Why the evaluators of k4OptHub do not hold ``implementation``."""
    if implementation is None:
        return "say which class measures it (implementation: evaluators/FILE.py:Class)"
    file, _, cls = implementation.rpartition(":")
    if file not in hub.tracked:
        there = (hub.root / file).is_file()
        return f"git does not track {file}; 'git add' it" if there else f"{file} is no file"
    if not file.startswith("evaluators/"):
        return f"{file}: the evaluators of k4OptHub are in evaluators/"
    return f"{file} has no evaluator {cls}, a class with a name and an evaluate() method"


def _binding(hub: Hub, composed: Composed, spec: ProblemSpec, name: str, keys: Names) -> Entry:
    entries = [entry for entry in spec.evaluators if entry.binding == name]
    where = composed.origin(f"evaluators.{name}") or (composed.sources[0].name, 1)
    implementation = entries[0].implementation
    evaluator = keys.get(implementation or "")
    if evaluator is None and (implementation is None or ".py:" in implementation):
        wrong = _no_evaluator(hub, implementation)
        raise HubError(f"{where[0]}, line {where[1]}: {name}: {wrong}")
    items = [item for entry in entries for role in entry.roles.values() for item in role]
    samples = [sample for entry in entries for sample in entry.samples]
    samples += [item.sample for item in items]
    collections, own_collections = _shared([entry.collections for entry in entries])
    settings, own_settings = _shared([thaw(entry.settings) for entry in entries])
    return {
        "binding": name,
        "evaluator": evaluator,
        "implementation": implementation,
        "required": entries[0].required,
        "samples": list(dict.fromkeys(samples)),
        "collections": collections,
        "settings": settings,
        # what only some samples have, where the problem gives them collections or settings
        "bySample": [
            {"samples": list(entry.samples), "collections": theirs, "settings": given}
            for entry, theirs, given in zip(entries, own_collections, own_settings, strict=True)
            if theirs or given
        ],
        "metrics": [],
        "upstream": sorted({item.evaluator for item in items if item.evaluator}),
    }


def _shared(given: Sequence[Any]) -> tuple[Entry, list[Entry]]:
    """What all of the mappings ``given`` hold alike, and what each holds besides."""
    first, *others = given
    alike = {
        key: value
        for key, value in first.items()
        if all(key in each and same_json(each[key], value) for each in others)
    }
    return alike, [{k: v for k, v in each.items() if k not in alike} for each in given]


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


def _problem(
    hub: Hub, path: str, keys: Names, code: Mapping[str, Iterable[str]]
) -> tuple[Entry, set[str]]:
    """The entry of the problem ``path``, and every file it is made of; ``code`` holds the files of
    each evaluator, by its key."""
    said = note(hub.text(path))
    entry: Entry = {
        "key": path, "name": None, "title": hub.titles.get(path) or first_sentence(said) or path,
        "note": said, "added": hub.added.get(path), "geometry": None, "parameters": [],
        "samples": [], "sampleFiles": [], "includes": [], "bindings": [], "map": None,
        "files": [], "usedBy": [],
    }  # fmt: skip
    with _naming(hub, path):
        composed = compose(hub.root / path, hub.root)
        spec = read_problem(hub.root / path, hub.root)
        plain: Any = spec.to_dict()
    written = {path, *(source.name for source in composed.sources)}
    files = set(written)
    data: Any = composed.data
    hub.check_tracked(files, f"{path} includes files")
    for what, named in named_files(spec, hub.root).items():
        files |= set(hub.part(named, f"{path}: {what}"))
    geometry = data["geometry"]
    members = []
    for name, sample in spec.samples.items():
        file, _ = composed.origin(f"samples.{name}") or (path, 1)
        members.append(_member(sample, file if file.startswith("samples/") else None))
    bindings = [_binding(hub, composed, spec, name, keys) for name in plain["evaluators"]]
    with _naming(hub, path):
        own = implementations(hub, spec)
    for binding in bindings:
        binding["metrics"] = own[binding["binding"]]["metrics"]
        files.update(code.get(binding["evaluator"], ()))
    entry |= {
        "name": plain["name"],
        "geometry": _compact_file(geometry),
        "parameters": [_parameter(name, given) for name, given in plain["parameters"].items()],
        "samples": members,
        "sampleFiles": _included(hub, composed),
        "includes": sorted(f for f in written - {path} if not f.startswith("samples/")),
        "bindings": bindings,
        "map": map_of(StudySpec.flat(spec), own),
        "files": sorted(files),
    }
    return entry, files


# ------------------------------------------------------------------------------------------ studies


def front_matter(text: str, path: str) -> tuple[dict[str, Any], str]:
    if text.startswith("---\n"):
        head, _, body = text[4:].partition("\n---\n")
        said = read_yaml(head, path)
        if not isinstance(said, dict):
            raise HubError(f"{path}: the lines between --- must be keys, such as topics: [...]")
        return said, body.lstrip("\n")
    return {}, text


def _section(body: str, heading: str) -> str | None:
    found = re.search(rf"^## {re.escape(heading)}\n+(.+?)(?:\n\n|\Z)", body, re.M | re.S)
    return " ".join(found[1].split()) if found else None


def _domain(name: str, domain: Any) -> Entry:
    if domain.values is not None:
        return {"parameter": name, "values": list(domain.values)}
    return {"parameter": name, "range": list(domain.range)}


def _strategy_files(
    hub: Hub, spec: StrategySpec, path: str
) -> tuple[set[str], dict[str, str | None]]:
    """The files of a strategy of the study's own, its code and those its settings name; and the
    file of each such setting, ``None`` for one that is not in k4OptHub."""
    if spec.implementation is None:
        return set(), {}
    cls = load_strategy(spec.implementation)
    files = set(code_files(hub, cls, path))
    settings: dict[str, str | None] = {}
    for name in getattr(cls, "files", ()):
        if isinstance(value := spec.settings.get(name), str):
            named = Path(value).expanduser()
            held = hub.part(hub.root / named, f"{path}: strategy setting {name}")
            files |= set(held)
            settings[name] = held[0] if held else None
    return files, settings


def _strategy(hub: Hub, spec: Any) -> str | None:
    own: str | None = spec.implementation
    return own.replace(f"{hub.root}/", "") if own else str(spec.name)


def _configuration(hub: Hub, path: str) -> tuple[Entry, set[str]]:
    """The entry of the study file ``path``, and every file it is made of besides its problem's."""
    name = Path(path).stem
    entry: Entry = {
        "name": name, "title": None, "description": None, "topics": [], "authors": [],
        "file": path, "problem": None, "note": note(hub.text(path)), "optimizes": None,
        "seed": None, "events": {}, "fixed": {}, "levels": [], "objectives": [],
        "constraints": [], "commands": [], "map": None, "files": [],
    }  # fmt: skip
    with _naming(hub, path):
        composed = compose(hub.root / path, hub.root)
        study = load_study(hub.root / path)
        planned = study_map(study).levels
        criteria = [judging.criteria for judging in study.judgings if judging.criteria]
        own = implementations(hub, study.problem, criteria)
        files = {path, *(source.name for source in composed.sources)}
        hub.check_tracked(files, f"{path} includes files")
        strategy_files = []
        for level in study.levels if study.optimizes else ():
            read, settings = _strategy_files(hub, level.strategy, path)
            files |= read
            strategy_files.append(settings)
    problem = composed.data.get("problem") if isinstance(composed.data, dict) else None
    if problem not in hub.tracked:
        raise HubError(f"{path}: its problem {problem!r} is no file of k4OptHub")
    if problem not in hub.files("problems", "*.yaml"):
        raise HubError(f"{path}: its problem {problem!r} must be a .yaml file in problems/")
    if (about := study.about) is None:
        raise HubError(f"{path}: give it a title, a description, topics and authors")
    output = f"runs/{Path(path).relative_to('studies').with_suffix('')}"
    command = "optimize" if study.optimizes else "evaluate"
    levels = zip(study.levels, planned, strategy_files, strict=True) if study.optimizes else ()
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
                "strategyFiles": settings,
                "trials": plan.trials,
            }
            for level, plan, settings in levels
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
            shlex.join(["k4opt", "explain", path]),
            # a directory of its own for each study: many have a scan.yaml
            shlex.join(["k4opt", command, path, "--output", output]),
        ],
        "map": map_of(study, own),
        "files": sorted(files),
    }  # fmt: skip
    return entry, files


def _study(hub: Hub, readme: str) -> tuple[Entry, set[str]]:
    directory = str(Path(readme).parent)
    meta, body = front_matter(hub.text(readme), readme)
    title = re.search(r"^# (.+)$", body, re.M)
    status = re.search(r"^\*\*Status:\*\*\s*(.+?)(?:\n\n|\Z)", body, re.M | re.S)
    topics = meta.get("topics")
    files = {readme}
    configurations = []
    for path in hub.files(directory, "*.yaml"):
        if str(Path(path).parent) == directory:
            entry, read = _configuration(hub, path)
            configurations.append(entry)
            files |= read
    days = [hub.added[each["file"]] for each in configurations if each["file"] in hub.added]
    authors = (author for each in configurations for author in each["authors"])
    return {
        "key": directory,
        "title": title[1] if title else Path(directory).name,
        "question": _section(body, "Question"),
        "status": " ".join(status[1].split()) if status else None,
        "added": min(days, default=None),
        "authors": list(dict.fromkeys(authors)),
        "topics": [str(topic) for topic in topics] if isinstance(topics, list) else [],
        "configurations": configurations,
    }, files


# --------------------------------------------------------------------------------------- everything


def _file(hub: Hub, path: str) -> Entry:
    content = (hub.root / path).read_bytes()
    entry: Entry = {"sha256": hashlib.sha256(content).hexdigest()}
    return entry | {"text": hub.text(path)} if path.endswith((".yaml", ".py", ".md")) else entry


def _check_json(entry: Entry) -> None:
    """Refuse a value of ``entry`` that JSON cannot hold, such as an evaluator's default."""
    try:
        json.dumps(entry, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise HubError(
            f"{entry.get('file', entry['key'])}: holds a value that is no text, finite number, "
            f"list or mapping: {exc}"
        ) from exc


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
        for file in problem["sampleFiles"]:
            used(file, problem["key"])
        for binding in problem["bindings"]:
            used(binding["evaluator"], {"problem": problem["key"], "binding": binding["binding"]})
    for each in samples:
        for file in each["includes"]:
            used(file, each["key"])


def inventory(hub: Hub) -> Entry:
    """Everything the checkout ``hub`` holds. Raises :class:`HubError` for what no catalog can be
    made from: two evaluators of one name, a reference that leads nowhere."""
    classes = load_evaluators(hub)
    entries = {
        reference: evaluator_entry(hub, reference, cls) for reference, cls in classes.items()
    }
    keys = {reference: entry["key"] for reference, entry in entries.items()}
    evaluators = sorted(entries.values(), key=lambda entry: entry["key"])
    for each in evaluators:
        for role in each["roles"]:
            role["evaluator"] = source_of(role, evaluators)
        each["map"] = map_alone(each, evaluators)
        each["added"] = hub.added.get(each["file"])
    code = {each["key"]: (each["file"], *each["helpers"]) for each in evaluators}
    samples, files = _samples(hub)
    files.update(*code.values())
    problems, studies = [], []
    for path in hub.files("problems", "*.yaml"):
        entry, read = _problem(hub, path, keys, code)
        problems.append(entry)
        files |= read
    kept = {str(Path(path).parent) for path in hub.files("studies", "*.yaml")}
    for path in hub.files("studies", "*.yaml"):
        if str(Path(path).parent) == "studies":
            raise HubError(f"{path}: give the study a directory of its own in studies/")
    for path in hub.files("studies", "README.md"):
        if str(Path(path).parent) not in kept:
            hub.warnings.append(f"{path} is left out: there is no study file (.yaml) beside it")
            continue
        entry, read = _study(hub, path)
        studies.append(entry)
        files |= read
    documented = {study["key"] for study in studies}
    for path in hub.files("studies", "*.yaml"):
        if str(Path(path).parent) not in documented:
            hub.warnings.append(f"{path} is left out: its directory has no README.md")
    for key in sorted(hub.titles.keys() - {each["key"] for each in (*problems, *samples)}):
        hub.warnings.append(f"titles.yaml: {key} is no problem or samples file")
    for entry in (*studies, *problems, *samples, *evaluators):
        _check_json(entry)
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
