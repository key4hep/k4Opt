"""What a k4OptHub checkout holds, as one document (``k4opt.hub/1``), which k4Opt Studio shows: its
studies, problems, samples and measurements, and how they are connected.

A study is a directory of ``studies/`` with a ``README.md`` and its study files; a problem is a file
of ``problems/`` that study files name (``problem:``); a measurement is a class of ``measurements/``
with a Markdown file of the same name beside it. The samples are those the problems write. What a
file does not say is ``None``, never a guess, and a file that k4opt cannot read fails the export.
"""

from __future__ import annotations

import ast
import hashlib
import inspect
import json
import os
import re
import shlex
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import yaml

from k4opt.errors import K4OptError
from k4opt.hub.checkout import FORMAT, REPOSITORY, Hub, HubError, note, pin
from k4opt.measurement import Measurement, describe
from k4opt.measurement.values import NOWHERE
from k4opt.plan import Checked, Plan, check, plan_of
from k4opt.plan.check import example_of
from k4opt.run.candidates import rows_of
from k4opt.run.export import parameter_entries
from k4opt.run.files import named
from k4opt.run.problem import problem_of
from k4opt.run.studymap import study_map
from k4opt.study import Document, StudyError, file_name, load
from k4opt.study.reading import Map
from k4opt.study.values import NUMBER, Interval, Quantity, value_of
from k4opt.usercode import load_class, source_of

type Entry = dict[str, Any]

_PARTICLES = {
    "gamma": "photons", "e-": "electrons", "e+": "positrons", "mu-": "muons", "mu+": "antimuons",
    "pi0": "neutral pions", "pi-": "negative pions", "pi+": "positive pions",
    "kaon0L": "long-lived neutral kaons", "proton": "protons", "neutron": "neutrons",
}  # fmt: skip
_GUN = ("particle", "energy", "momentum", "theta", "phi", "vertex", "distribution")
_FILES = ("generated", "simulated", "reconstructed")


def inventory(hub: Hub) -> Entry:
    """Everything the checkout ``hub`` holds. Raises :class:`HubError` for what no ``hub.json``
    can be made from, such as a study that k4opt cannot read."""
    classes = list(_classes(hub))
    code = [reference.rpartition(":")[0] for reference, _ in classes]
    measurements = [
        _measurement(hub, *each, code.count(file) > 1)
        for each, file in zip(classes, code, strict=True)
    ]
    names = _names([each["key"] for each in measurements])
    for each in measurements:
        each["name"] = names[each["key"]]
    by_key = {each["key"]: each for each in measurements}
    files = {path for each in measurements for path in (each["file"], *each["helpers"])}
    files |= {each["page"] for each in measurements if each["page"]}
    problems: dict[str, Entry] = {}
    fired: dict[str, Entry] = {}
    for path in hub.files("problems", "*.yaml"):
        entry, samples = _problem(hub, path, by_key)
        problems[path] = entry
        for each in samples:
            known = fired.setdefault(each["key"], each | {"added": entry["added"]})
            known["added"] = min(filter(None, (known["added"], entry["added"])), default=None)
        files |= set(entry["files"])
    studies = []
    directories = {str(Path(path).parent) for path in hub.files("studies", "*.yaml")}
    for directory in sorted(directories):
        if directory == "studies":
            raise HubError("studies/: give each study a directory of its own")
        readme = f"{directory}/README.md"
        if readme not in hub.tracked:
            hub.warnings.append(f"{directory} is left out: it has no README.md")
            continue
        study = _study(hub, directory, by_key)
        studies.append(study)
        files |= {readme, *(path for each in study["configurations"] for path in each["files"])}
    for study in studies:  # a problem is shown with the map of the first study of it
        for each in study["configurations"]:
            problem = problems.get(each["problem"])
            if problem is not None and problem["map"] is None:
                problem["map"] = each["map"]
    found = {
        "format": FORMAT,
        "hub": {"repository": REPOSITORY, "revision": hub.revision, "modified": hub.modified},
        "k4opt": {"pin": pin(hub)},
        "files": {path: _file(hub, path) for path in sorted(files)},
        "studies": studies,
        "problems": list(problems.values()),
        "samples": list(fired.values()),
        "measurements": measurements,
    }
    try:
        json.dumps(found, allow_nan=False)
    except ValueError as exc:
        raise HubError(f"a value is no finite number: {exc}") from exc
    return found


def _file(hub: Hub, path: str) -> Entry:
    """A file of the checkout: its SHA-256, and its text if it is one to show. A study file is
    hashed as a run records it, by its text (lines that end in CRLF end in LF)."""
    data = hub.text(path).encode() if path.endswith(".yaml") else (hub.root / path).read_bytes()
    entry: Entry = {"sha256": hashlib.sha256(data).hexdigest()}
    return entry | {"text": hub.text(path)} if path.endswith((".yaml", ".py", ".md")) else entry


def _relative(hub: Hub, path: str | None) -> str | None:
    """``path`` as a file of the checkout, ``None`` for one elsewhere."""
    if path is None or not Path(path).is_relative_to(hub.root):
        return None
    return Path(os.path.normpath(path)).relative_to(hub.root).as_posix()


# --- measurements ---------------------------------------------------------------------------------


def _classes(hub: Hub) -> Iterable[tuple[str, type[Measurement]]]:
    """The classes of measurements of the checkout, by ``FILE.py:Class`` as a study names them.
    This runs their files, as a study does."""
    for path in hub.files("measurements", "*.py"):
        try:
            module = ast.parse(hub.text(path), path)
        except SyntaxError as exc:
            raise HubError(f"{path}, line {exc.lineno}: {exc.msg}") from None
        for node in module.body:
            if not isinstance(node, ast.ClassDef) or not node.bases or node.name.startswith("_"):
                continue
            reference = f"{path}:{node.name}"
            try:
                cls = load_class(str(hub.root / reference), "class")
            except K4OptError as exc:
                raise HubError(f"{path} cannot be loaded: {exc}") from exc
            if issubclass(cls, Measurement) and not inspect.isabstract(cls):
                yield reference, cls


def _names(keys: Iterable[str]) -> dict[str, str]:
    """What a study may call each measurement ``FILE.py:Class``: the name of its class in small
    letters, with that of its file before it where two classes have the same name."""
    plain = {key: re.sub(r"(?<!^)(?=[A-Z])", "_", key.rpartition(":")[2]).lower() for key in keys}
    taken = list(plain.values())
    return {
        key: name if taken.count(name) == 1 else f"{Path(key.rpartition(':')[0]).stem}_{name}"
        for key, name in plain.items()
    }


def _measurement(hub: Hub, reference: str, cls: type[Measurement], shared: bool) -> Entry:
    """The entry of the class ``cls``; its file holds others if it is ``shared``, and its Markdown
    file then says what they have in common."""
    path, _, name = reference.rpartition(":")
    found: Any = describe(cls)
    folder = Path(path).parent
    imported = source_of(cls).get("helpers")
    helpers = sorted(
        (folder / each).as_posix() for each in (imported if isinstance(imported, Mapping) else {})
    )
    hub.check_tracked(helpers, f"{path} imports files")
    page = Path(path).with_suffix(".md").as_posix()
    words = hub.text(page) if page in hub.tracked else ""
    heading = re.search(r"^# (.+)$", words, re.M)
    text = found.get("text") or ""
    inputs = found.get("inputs", {})
    lead = next((each for each in inputs.values() if each.get("leads")), None)
    return {
        "key": reference,
        "title": f"{heading[1].strip()} ({name})"
        if heading and shared
        else heading[1].strip()
        if heading
        else name,
        "added": hub.added.get(path),
        "file": path,
        "class": name,
        "helpers": helpers,
        "summary": (None if shared else _paragraph(words[heading.end() :] if heading else ""))
        or _paragraph(text),
        "page": page if words else None,
        "applies": _section(words, "Applicability"),
        "stage": None if lead is None or lead["reads"] == "results" else lead["reads"],
        "geometry": bool(found.get("reads_geometry")),
        "inputs": [
            {
                "name": each,
                "reads": held["reads"],
                "along": held.get("along"),
                "collections": list(held.get("collections", [])),
            }
            for each, held in inputs.items()
        ],
        "collections": [
            {"name": each, "type": held["type"], "default": held.get("default")}
            for each, held in found.get("collections", {}).items()
        ],
        "settings": [
            {
                "name": each,
                "type": held["type"],
                "unit": None if held.get("unit", NUMBER) == NUMBER else held["unit"],
                "required": "default" not in held,
                "about": held.get("text"),
                "limits": {
                    key: _quantity_in(held[key], held.get("unit")) or _quantity(held[key])[0]  # type: ignore[index]
                    for key in ("min", "max")
                    if key in held and _quantity(held[key]) is not None
                },
                "default": _written(held["default"]) if "default" in held else None,
            }
            for each, held in found.get("settings", {}).items()
        ],
        "metrics": [
            {"name": each, "unit": held["unit"], "about": held.get("text")}
            for each, held in found.get("metrics", {}).items()
        ],
        "artifacts": [
            {"name": each, "about": held.get("text")}
            for each, held in found.get("artifacts", {}).items()
        ],
    }


def _written(value: Any) -> str:
    """A default as a study writes it."""
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, list | tuple):
        return f"[{', '.join(map(_written, value))}]"
    return str(value)


def _paragraph(text: str) -> str | None:
    """The first paragraph of Markdown ``text`` that is no heading, on one line."""
    for each in re.split(r"\n\s*\n", text.strip()):
        if each.strip() and not each.lstrip().startswith("#"):
            return " ".join(each.split())
    return None


def _section(text: str, heading: str) -> str | None:
    """The first paragraph of the section ``heading`` of Markdown ``text``."""
    found = re.search(rf"^## {re.escape(heading)}\n+(.+?)(?:\n\n|\Z)", text, re.M | re.S)
    return " ".join(found[1].split()) if found else None


# --- problems and their samples -------------------------------------------------------------------


def _loaded(hub: Hub, path: str, whole: bool) -> Document:
    try:
        document = load(hub.root / path, whole=whole)
    except (StudyError, K4OptError) as exc:
        raise HubError(f"{path}: {exc}") from exc
    hub.check_tracked(list(document.files), f"{path} includes files")
    return document


def _problem(hub: Hub, path: str, measurements: Mapping[str, Entry]) -> tuple[Entry, list[Entry]]:
    """The entry of the problem ``path``, and those of its samples."""
    document = _loaded(hub, path, whole=False)
    data = document.data
    said = [_text(data.get("description")), note(hub.text(path))]
    simulation = _map(_map(data.get("simulation")).get("with"))
    samples, uses = [], []
    for name, sample in _map(data.get("samples")).items():
        entry = _samples(str(name), _map(sample))
        own = _map(_map(_map(sample).get("simulation")).get("with"))
        physics = own.get("physics.list") or simulation.get("physics.list")
        samples.append(entry)
        uses.append({"key": entry["key"], "name": name, "samples": [name], "physics": physics})
    bindings = _bindings(hub, data, measurements)
    code = {
        file
        for each in bindings
        if (known := measurements.get(each["measurement"] or "")) is not None
        for file in (known["file"], *known["helpers"])
    }
    entry = {
        "key": path,
        "title": _text(data.get("title")) or path,
        "added": hub.added.get(path),
        "note": "\n\n".join(filter(None, said)) or None,
        "geometry": _text(_map(data.get("geometry")).get("use")),
        "parameters": [
            _parameter(str(n), _map(p)) for n, p in _map(data.get("parameters")).items()
        ],
        "samples": uses,
        "includes": [each for each in document.files if each != path],
        "measurements": bindings,
        "map": None,
        "files": sorted({*document.files, *code}),
    }
    return entry, samples


def _bindings(hub: Hub, data: Map, measurements: Mapping[str, Entry]) -> list[Entry]:
    """What each measurement of ``data`` is: its class, and the samples and the measurements whose
    results it reads."""
    found = []
    for name, given in _map(data.get("measurements")).items():
        use = str(_map(given).get("use", ""))
        key = use if use in measurements else None
        inputs = {each["name"]: each for each in measurements[key]["inputs"]} if key else {}
        read: dict[str, list[str]] = {"samples": [], "reads": []}
        for option, value in _map(_map(given).get("with")).items():
            if option not in inputs:
                continue
            kind = "reads" if inputs[option]["reads"] == "results" else "samples"
            for each in value if isinstance(value, list) else [value]:
                named = _map(each).get("sample") or _map(each).get("metric") or each
                if isinstance(named, str):
                    read[kind].append(named.split(".")[0] if kind == "reads" else named)
        found.append(
            {
                "name": name,
                "measurement": key,
                "use": use,
                "samples": list(dict.fromkeys(read["samples"])),
                "metrics": measurements[key]["metrics"] if key else [],
                "reads": list(dict.fromkeys(read["reads"])),
            }
        )
    return found


def _parameter(name: str, given: Mapping[str, Any]) -> Entry:
    value = given.get("value")
    sets = given.get("sets")
    targets = sets if isinstance(sets, list) else [sets]
    quantity = _quantity(value)
    default: Any = None
    if quantity is not None:
        default = quantity[0]
    elif value is not None:
        default = value
    elif any(str(each).startswith("geometry.") for each in targets):
        default = {"from": "geometry"}  # the value the detector has
    return {
        "name": name,
        "title": _text(given.get("title")),
        "unit": None if quantity is None else quantity[1],
        "default": default,
    }


def _samples(name: str, sample: Mapping[str, Any]) -> Entry:
    """The entry of the sample ``sample``, which a problem calls ``name``."""
    fired = {key: _plain(value) for key, value in sample.items() if key in (*_GUN, *_FILES)}
    settings = [_setting(key, sample[key]) for key in (*_GUN, *_FILES) if key in sample]
    particles: list[Any] = next((s["values"] for s in settings if s["name"] == "particle"), [])
    digest = hashlib.sha256(json.dumps(fired, sort_keys=True).encode()).hexdigest()
    written = {name: _plain(sample)}
    return {
        # follows from what is fired, so that a link holds until that changes
        "key": f"samples/{digest[:10]}",
        "title": _sample_title(name, sample, settings),
        "about": _about(settings),
        "particles": particles,
        "settings": settings,
        "yaml": "samples:\n"
        + "".join(
            f"  {line}\n"
            for line in yaml.safe_dump(
                written, default_flow_style=None, sort_keys=False, allow_unicode=True, width=96
            ).splitlines()
        ),
    }


def _setting(name: str, raw: Any) -> Entry:
    """A setting of the gun, or the files of events: its values, each a number, a range or a text,
    and their unit."""
    values: list[Any] = []
    unit = None
    for each in raw if isinstance(raw, list) and name != "vertex" else [raw]:
        if name == "vertex":
            ends = [_quantity(v) for v in each]
            unit = next((e[1] for e in ends if e), None)
            values.append([e[0] if e else 0 for e in ends])
        elif isinstance(each, Map) and {"min", "max"} <= set(each):
            low, high = _quantity(each["min"]), _quantity(each["max"])
            if low is None or high is None:
                values.append(f"{each['min']} to {each['max']}")
                continue
            unit = low[1]
            values.append([low[0], _quantity_in(each["max"], unit) or high[0]])
        elif (quantity := _quantity(each)) is not None:
            unit = unit or quantity[1]
            values.append(_quantity_in(each, unit) or quantity[0])
        else:
            values.append(_plain(each))
    distinct = [value for i, value in enumerate(values) if value not in values[:i]]
    return {"name": "file" if name in _FILES else name, "unit": unit, "values": distinct}


def _quantity(raw: Any) -> tuple[float | int, str | None] | None:
    """``raw`` as a number and the unit it is written in; ``None`` for what is no number."""
    if isinstance(raw, bool) or raw is None or isinstance(raw, Map | list):
        return None
    try:
        value = value_of(raw, NOWHERE)
    except StudyError:
        return None
    if isinstance(value, Interval) or not isinstance(value, Quantity):
        return None
    number = value.to(value.written)
    unit = None if value.written == NUMBER else value.written
    return (int(number) if float(number).is_integer() and unit is None else number), unit


def _quantity_in(raw: Any, unit: str | None) -> float | None:
    """``raw`` as a number in ``unit``; ``None`` for no unit or what is no number in it."""
    if unit is None or unit == NUMBER or isinstance(raw, bool):
        return None
    try:
        value = value_of(raw, NOWHERE)
        return value.to(unit) if isinstance(value, Quantity) else None
    except (StudyError, ValueError):
        return None


def _sample_title(name: str, sample: Mapping[str, Any], settings: list[Entry]) -> str:
    """``Photons, 1–150 GeV``; for events of files, or a particle a parameter sets, what its author
    calls it."""
    given = {setting["name"]: setting for setting in settings if setting["values"]}
    if "particle" not in given:
        return _text(sample.get("title")) or name
    words = [_PARTICLES.get(str(each), str(each)) for each in given["particle"]["values"]]
    if len(words) > 4:
        words = [*words[:3], f"{len(words) - 3} more"]
    text = " and ".join(filter(None, [", ".join(words[:-1]), words[-1]]))
    fired = given.get("energy") or given.get("momentum")
    span = _span(fired) if fired else None
    return text[:1].upper() + text[1:] + (f", {span}" if span else "")


def _about(settings: list[Entry]) -> str:
    """What varies, then what is the same for all, without what the title says:
    ``8 energies, θ 85–95°``."""
    varying, fixed = [], []
    for setting in settings:
        name, values, unit = setting["name"], setting["values"], setting["unit"]
        if name == "file":
            more = [f"{len(values) - 1} more"] if len(values) > 1 else []
            fixed.append(" and ".join([str(values[0]), *more]))
        elif len(values) > 1 and name not in ("particle",):
            many = {"energy": "energies", "momentum": "momenta", "vertex": "vertices"}
            symbol = {"theta": "θ ", "phi": "φ "}.get(name)
            if symbol is None:
                varying.append(f"{len(values)} {many.get(name, f'{name}s')}")
            else:
                varying.append(symbol + ", ".join(_shown(v, unit) for v in values))
        elif name in ("theta", "phi") and values:
            full = isinstance(values[0], list) and values[0][1] - values[0][0] >= _turn(unit)
            if not (name == "phi" and full):
                fixed.append(f"{'θ' if name == 'theta' else 'φ'} {_shown(values[0], unit)}")
        elif name == "vertex" and values and any(values[0]):
            fixed.append(f"vertex {_shown(values[0], unit)}")
        elif name == "distribution" and values and values[0] != "uniform":
            fixed.append(f"drawn by {values[0]}")
    return ", ".join([*varying, *fixed])


def _turn(unit: str | None) -> float:
    return 360 if unit == "deg" else 6.28


def _span(setting: Entry) -> str | None:
    numbers = [v for v in setting["values"] if isinstance(v, int | float)]
    if not numbers:
        return None
    low, high = min(numbers), max(numbers)
    return f"{_number(low)}{f'–{_number(high)}' if high != low else ''} {setting['unit'] or ''}"


def _number(value: float) -> str:
    return str(int(value) if float(value).is_integer() else value)


def _shown(value: Any, unit: str | None) -> str:
    """``85–95°``, ``90°``, ``(0, 0, 100) mm``."""
    if not isinstance(value, list):
        text = _number(value) if isinstance(value, int | float) else str(value)
    elif len(value) == 2:
        text = "–".join(dict.fromkeys(_number(each) for each in value))
    else:
        text = f"({', '.join(_number(each) for each in value)})"
    return f"{text}°" if unit == "deg" else f"{text} {unit}" if unit else text


# --- studies --------------------------------------------------------------------------------------


def _front_matter(text: str, path: str) -> tuple[dict[str, Any], str]:
    if not text.startswith("---\n"):
        return {}, text
    head, _, body = text[4:].partition("\n---\n")
    try:
        said = yaml.safe_load(head) or {}
    except yaml.YAMLError as exc:
        raise HubError(f"{path}: {exc}") from exc
    if not isinstance(said, dict):
        raise HubError(f"{path}: the lines between --- must be keys, such as topics: [...]")
    return said, body.lstrip("\n")


def _study(hub: Hub, directory: str, measurements: Mapping[str, Entry]) -> Entry:
    readme = f"{directory}/README.md"
    meta, body = _front_matter(hub.text(readme), readme)
    title = re.search(r"^# (.+)$", body, re.M)
    status = re.search(r"^\*\*Status:\*\*\s*(.+?)(?:\n\n|\Z)", body, re.M | re.S)
    topics = meta.get("topics")
    configurations = [
        _configuration(hub, path, measurements)
        for path in hub.files(directory, "*.yaml")
        if str(Path(path).parent) == directory
    ]
    days = [hub.added[each["file"]] for each in configurations if each["file"] in hub.added]
    authors = (author for each in configurations for author in each["authors"])
    return {
        "key": directory,
        "title": title[1].strip() if title else Path(directory).name,
        "added": min(days, default=None),
        "question": _section(body, "Question"),
        "status": " ".join(status[1].split()) if status else None,
        "authors": list(dict.fromkeys(authors)),
        "topics": [str(topic) for topic in topics] if isinstance(topics, list) else [],
        "configurations": configurations,
    }


def _configuration(hub: Hub, path: str, measurements: Mapping[str, Entry]) -> Entry:
    """The entry of the study file ``path``."""
    document = _loaded(hub, path, whole=True)
    try:
        plan = plan_of(document)
    except (StudyError, K4OptError) as exc:
        raise HubError(f"{path}: {exc}") from exc
    if plan.unknown:
        name, why = next(iter(plan.unknown.items()))
        raise HubError(f"{path}: the measurement {name} cannot be loaded: {why}")
    data: Any = json.loads(json.dumps(document.data, default=str))
    written = yaml.safe_load(hub.text(path))
    problem = _text(written.get("problem")) if isinstance(written, dict) else None
    problem = file_name(problem) if problem else None
    of_problem = _loaded(hub, problem, whole=False) if problem else None
    problem_files = set(of_problem.files) if of_problem else set()
    theirs = set(_map(of_problem.data.get("measurements"))) if of_problem else set()
    code: set[str | None] = set()
    for name, measured in plan.measurements.items():
        if name in theirs:
            continue  # the problem's files
        file = _code_file(hub, measured.cls)
        held = measurements.get(f"{file}:{measured.cls.__name__}")
        code |= {held["file"], *held["helpers"]} if held else {file}
    for search in plan.searches:
        if search.own is not None and (file := _code_file(hub, search.own.cls)) is not None:
            code.add(file)
    entries = parameter_entries(data)
    mapped = _map_of(hub, path, plan)
    nodes = mapped["map"]["nodes"] if mapped else []
    levels: list[Entry] = []
    for level, searched in enumerate(_varied(data)):
        trials = mapped["map"]["levels"][level]["trials"] if mapped else None
        strategy = searched.get("strategy")
        if isinstance(strategy, Mapping):
            strategy = strategy.get("use")
        levels.append(
            {
                "searches": [
                    {"parameter": e["name"], "values": e["values"]}
                    if e["values"] is not None
                    else {"parameter": e["name"], "range": e["range"]}
                    for e in entries
                    if e["level"] == level and e["role"] != "formula"
                ],
                "strategy": None if strategy is None else str(strategy),
                "trials": trials,
            }
        )
    common = data.get("events_per_point")
    return {
        "name": Path(path).stem,
        "title": _text(data.get("title")),
        "description": _text(data.get("description")),
        "topics": [str(each) for each in data.get("topics") or ()],
        "authors": [str(each) for each in data.get("authors") or ()],
        "file": path,
        "problem": problem,
        "note": note(hub.text(path)),
        "optimizes": "optimize" in data,
        "events": {
            str(name): _map(sample).get("events_per_point", common)
            for name, sample in _map(data.get("samples")).items()
        },
        "fixed": {e["name"]: e["value"] for e in entries if e["role"] == "fixed"},
        "levels": levels,
        "objectives": [
            {
                "binding": node["measurement"],
                "metric": node["metric"],
                "title": None,
                "direction": node["direction"],
            }
            for node in nodes
            if node["kind"] in ("objective", "choice") and "direction" in node
        ],
        "commands": [shlex.join(["k4opt", "explain", path]), shlex.join(["k4opt", "run", path])],
        "map": mapped,
        "files": sorted(
            ({*document.files, *filter(None, code)} - problem_files) | {path} | _named(hub, plan)
        ),
    }


def _named(hub: Hub, plan: Plan) -> set[str]:
    """The other files of the checkout the study of ``plan`` names, as its run records them among
    its sources: options files, a detector in its folder; not the code of its classes."""
    own = [each.own.cls for each in plan.searches if each.own is not None]
    classes = {_code_file(hub, cls) for cls in [*(m.cls for m in plan.measurements.values()), *own]}
    try:
        found = set(named(plan.document)) - set(plan.document.files) - classes
    except K4OptError as exc:
        raise HubError(f"{plan.document.name}: {exc}") from exc
    return found & hub.tracked


def _code_file(hub: Hub, cls: type) -> str | None:
    return _relative(hub, str(source_of(cls).get("path")))


def _varied(data: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The scan, or the search and the one inside each of its candidates."""
    if data.get("scan"):
        return [{"parameters": data["scan"], "strategy": None}]
    found, block = [], data.get("optimize")
    while isinstance(block, Mapping):
        found.append(block)
        block = block.get("inner")
    return found


def _map_of(hub: Hub, path: str, plan: Plan) -> Entry | None:
    """The map of the study of ``plan`` as Studio draws it from ``results.json``. Making it opens
    the detector and the files of the study, as ``k4opt check`` does; where that fails, the study
    is shown without its map."""
    try:
        checked: Checked = check(plan)
        rows = [] if plan.search else rows_of(checked)
        if plan.search is None:
            example = next((row.candidate for row in rows if row.candidate is not None), None)
            if example is None:
                raise HubError(f"no candidate can be measured: {rows[0].why}")
        else:
            example = example_of(plan, checked.catalog)
        mapped = study_map(checked, problem_of(checked, example), len(rows) or None)
    except Exception as exc:  # the study is shown without it
        hub.warnings.append(f"{path} is shown without its map: {exc}")
        return None
    data = json.loads(json.dumps(plan.document.data, default=str))
    return {"map": mapped, "parameters": parameter_entries(data)}


# --- values ---------------------------------------------------------------------------------------


def _map(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _text(value: Any) -> str | None:
    return " ".join(value.split()) if isinstance(value, str) and value.strip() else None


def _plain(data: Any) -> Any:
    if isinstance(data, Mapping):
        return {str(key): _plain(value) for key, value in data.items()}
    if isinstance(data, list | tuple):
        return [_plain(each) for each in data]
    return data if data is None or isinstance(data, str | int | float | bool) else str(data)
