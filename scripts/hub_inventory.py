"""What a k4OptHub checkout holds, as one document: its studies, problems, samples and evaluators,
and how they are connected (``k4opt.hub/1``, described in docs/contributing/documentation.md).
``scripts/hub_catalog.py`` writes it, for Studio, and the pages of the documentation from it.

Problems and studies are read with k4opt, evaluators from their source: nothing of k4OptHub is
imported or run, and no Key4hep stack is needed. Only what git tracks is read. What a source does
not say is ``None``, never a guess.
"""

from __future__ import annotations

import ast
import hashlib
import re
import subprocess
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yaml

from k4opt._imports import _beside, imports_of
from k4opt.errors import K4OptError
from k4opt.evaluation import Collection, Quantity, Role, Setting
from k4opt.optimization import Level, StudySpec, load_study
from k4opt.optimization.studymap import study_map
from k4opt.problem import parse_problem, read_problem
from k4opt.yamlio import Composed, compose

FORMAT = "k4opt.hub/1"
REPOSITORY = "https://github.com/key4hep/k4OptHub"
DOCS = "https://key4hep.github.io/k4Opt/hub/explore"
HOLDS = ("evaluators", "problems", "samples", "studies")
"""The directories whose every file is of the catalog; what they refer to may be elsewhere."""

type Entry = dict[str, Any]


class HubError(Exception):
    """The checkout holds something no catalog can be made from; the message names the file."""


# ------------------------------------------------------------------------------------- the checkout


def read_labels(text: str) -> dict[str, list[str]]:
    """The labels an evaluator may have, by group: labels.yaml."""
    held = yaml.safe_load(text) or {}
    if not isinstance(held, dict) or not all(isinstance(each, list) for each in held.values()):
        raise HubError("labels.yaml: must hold a list of labels for each group")
    return {str(group): [str(label) for label in labels] for group, labels in held.items()}


@dataclass
class Hub:
    """A k4OptHub checkout: the files git tracks, and what was noticed while reading them."""

    root: Path
    revision: str
    modified: bool  # tracked files differ from the revision: it does not describe them
    tracked: frozenset[str]
    titles: Mapping[str, str]
    labels: Mapping[str, list[str]]
    warnings: list[str] = field(default_factory=list)

    def files(self, directory: str, name: str) -> list[str]:
        """The tracked files below ``directory`` whose name matches the glob ``name``."""
        below = (path for path in self.tracked if path.startswith(f"{directory}/"))
        return sorted(path for path in below if Path(path).match(name))

    def text(self, path: str) -> str:
        return (self.root / path).read_text(encoding="utf-8")


def _git(root: Path, *arguments: str) -> str:
    # safe.directory: in a container the checkout belongs to another user
    command = ["git", "-c", "safe.directory=*", "--no-optional-locks", *arguments]
    try:
        done = subprocess.run(command, cwd=root, check=True, capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        said = (getattr(exc, "stderr", "") or str(exc)).strip()
        raise HubError(f"{root}: git cannot say what it holds: {said}") from None
    return done.stdout


def open_hub(root: Path) -> Hub:
    """The checkout ``root``. Its revision comes from git, so a copy without git is refused."""
    root = root.resolve()
    if not (root / ".git").exists():
        raise HubError(f"{root} is no git checkout: clone {REPOSITORY}.git")
    listed = _git(root, "ls-files", "-z").split("\0")
    others = _git(root, "ls-files", "-z", "--others", "--exclude-standard", "--", *HOLDS)
    unknown = sorted(path for path in others.split("\0") if path)
    tracked = frozenset(path for path in listed if path and (root / path).is_file())
    titles = yaml.safe_load((root / "titles.yaml").read_text()) if "titles.yaml" in tracked else {}
    if not isinstance(titles, dict):
        raise HubError("titles.yaml: must map the path of a problem to its title")
    hub = Hub(
        root=root,
        revision=_git(root, "rev-parse", "HEAD").strip(),
        modified=bool(_git(root, "status", "--porcelain", "--untracked-files=no")),
        tracked=tracked,
        titles={str(key): str(title) for key, title in titles.items()},
        labels=read_labels((root / "labels.yaml").read_text()) if "labels.yaml" in tracked else {},
    )
    if hub.modified:
        hub.warnings.append(f"the checkout has changes that are not in {hub.revision[:7]}")
    if unknown:
        hub.warnings.append(f"left out until you 'git add' them: {', '.join(unknown)}")
    return hub


def pin(hub: Hub) -> str | None:
    """The commit of k4opt that k4OptHub runs with."""
    text = hub.text("requirements.txt") if "requirements.txt" in hub.tracked else ""
    found = re.search(r"^k4opt @ git\+https://github.com/key4hep/k4Opt@([0-9a-f]+)", text, re.M)
    return found[1] if found else None


# --------------------------------------------------------------------------------------------- text


def paragraphs(text: str) -> list[str]:
    """The paragraphs of a docstring, each on one line, its literals written as in Markdown."""
    text = text.replace("``", "`")
    return [" ".join(p.split()) for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]


def note(text: str) -> str | None:
    """What the comment at the top of a YAML file says, without its indented lines (commands)."""
    lines = []
    for line in text.splitlines():
        if not line.startswith("#"):
            break
        lines.append("" if line.startswith("#  ") else line.lstrip("#").strip())
    return "\n\n".join(paragraphs("\n".join(lines))) or None


def _sentence(text: str | None) -> str | None:
    """The first sentence of ``text``, which stands in for a title."""
    return re.split(r"(?<=[.?!])\s", text)[0].rstrip(".") if text else None


def _without_example(paragraph: str) -> str:
    """``paragraph`` without the words that introduce a literal block, which is not shown."""
    return re.sub(r"(^|(?<=[.?!])\s+)[^.?!]*::$", "", paragraph).strip()


def applicability(docstring: str) -> str | None:
    """Which detectors an evaluator says it applies to: its section ``Applicability``, or its
    paragraph that starts with ``**For which`` or ``Works for``. No other text is taken for it."""
    section = re.search(
        r"^Applicability\n-+\n(.*?)(?=^[^\n]+\n(?:-{3,}|={3,})$|\Z)", docstring, re.M | re.S
    )
    if section:  # without its literal blocks, which hold settings, say
        found = paragraphs(re.sub(r"(::\n)(?:[ \t]+.*\n|\n)+", r"\1\n", section[1]))
    else:
        marked = (p for p in paragraphs(docstring) if p.startswith(("**For which", "Works for")))
        found = [next(marked, "")]
    return "\n\n".join(p for p in map(_without_example, found) if p) or None


# --------------------------------------------------------------------------------------- evaluators

_KINDS = {kind.__name__: kind for kind in (str, int, float, bool, dict, list)}
_CALLS = {"Quantity": Quantity, "Collection": Collection, "Role": Role, "Setting": Setting}


class _UnreadableError(Exception):
    """An expression whose value only running the code could give."""


def _value(node: ast.expr | None, names: Mapping[str, ast.expr]) -> Any:
    """What ``node`` evaluates to, if it is made of literals, types, k4opt's declarations and the
    constants ``names`` of its module."""
    match node:
        case ast.Constant(value=value):
            return value
        case ast.Name(id=name) if name in names:
            return _value(names[name], {k: v for k, v in names.items() if k != name})
        case ast.Name(id=name) if name in _KINDS:
            return _KINDS[name]
        case ast.UnaryOp(op=ast.USub(), operand=operand):
            value = _value(operand, names)
            if isinstance(value, (int, float)):
                return -value
        case ast.Tuple(elts=items):
            return tuple(_value(item, names) for item in items)
        case ast.List(elts=items):
            return [_value(item, names) for item in items]
        case ast.Dict(keys=keys, values=values) if None not in keys:
            pairs = zip(keys, values, strict=True)
            return {_value(key, names): _value(value, names) for key, value in pairs}
        case ast.Call(func=ast.Name(id=name), args=args, keywords=keywords) if name in _CALLS:
            given = {word.arg: _value(word.value, names) for word in keywords if word.arg}
            if len(given) == len(keywords):
                try:
                    return _CALLS[name](*(_value(arg, names) for arg in args), **given)
                except (K4OptError, TypeError) as exc:
                    raise _UnreadableError(str(exc)) from None
    raise _UnreadableError(ast.unparse(node) if node is not None else "nothing")


def _assigned(body: Iterable[ast.stmt]) -> dict[str, ast.expr]:
    """What a class or module assigns to names: ``a = 1``, ``a: int = 1``, ``a, b = 1, 2``."""
    found: dict[str, ast.expr] = {}
    for statement in body:
        if isinstance(statement, ast.AnnAssign) and statement.value is not None:
            pairs = [(statement.target, statement.value)]
        elif isinstance(statement, ast.Assign):
            pairs = [(target, statement.value) for target in statement.targets]
        else:
            continue
        for target, value in pairs:
            if isinstance(target, ast.Name):
                found[target.id] = value
            elif isinstance(target, ast.Tuple) and isinstance(value, ast.Tuple):
                for name, each in zip(target.elts, value.elts, strict=False):
                    if isinstance(name, ast.Name):
                        found[name.id] = each
    return found


def _lineage(node: ast.ClassDef, classes: Mapping[str, ast.ClassDef]) -> Iterator[ast.ClassDef]:
    """The classes of the file ``node`` inherits from, the furthest first, and itself."""
    for base in reversed(node.bases):
        if isinstance(base, ast.Name) and base.id in classes and base.id != node.name:
            yield from _lineage(classes[base.id], classes)
    yield node


def _setting(name: str, declared: Any) -> Entry:
    """A setting: its type (``None``: said by its default), its unit, its default and what its
    evaluator says it is."""
    about = getattr(declared, "about", None)
    if isinstance(declared, Setting):
        declared = declared.value
    if isinstance(declared, Quantity):
        required = declared.default is None
        given = {} if required else {"default": declared.default}
        return {
            "name": name,
            "type": "number",
            "unit": declared.unit,
            "required": required,
            "about": about,
            **given,
        }
    if isinstance(declared, type):
        kind, given = declared.__name__, {}
    else:
        kind, given = type(declared).__name__, {"default": declared}
    said = {"name": name, "type": kind, "unit": None, "required": not given, "about": about}
    return {**said, **given}


def _labels(hub: Hub, path: str, declared: Any) -> list[Entry]:
    """The labels an evaluator of the file ``path`` declares, in the order of labels.yaml. One
    that is not in it is refused: it would be a typo, or found by nobody."""
    if declared is None:
        return []
    if not isinstance(declared, dict):
        raise HubError(f"{path}: labels must map each group to a list, {{'Detector': ['ECAL']}}")
    for group, names in declared.items():
        if group not in hub.labels:
            known = ", ".join(hub.labels) or "none"
            raise HubError(f"{path}: labels.yaml has no group {group!r}; it has {known}")
        if unknown := [name for name in names if name not in hub.labels[group]]:
            known = ", ".join(hub.labels[group])
            raise HubError(f"{path}: {group} in labels.yaml has no {unknown[0]!r}; it has {known}")
    return [
        {"group": group, "labels": [label for label in known if label in declared[group]]}
        for group, known in hub.labels.items()
        if declared.get(group)
    ]


def _role(name: str, role: Role) -> Entry:
    metrics = [{"stage": stage, "name": metric} for stage, metric in role.metrics]
    return {
        "name": name,
        "many": role.many,
        "stage": role.stage,
        "metrics": metrics,
        "artifacts": list(role.artifacts),
        "about": role.about,
    }


class _Declared:
    """What an evaluator class declares, and what of it could not be read (``incomplete``)."""

    def __init__(self, attributes: Mapping[str, ast.expr], names: Mapping[str, ast.expr]) -> None:
        self.attributes, self.names = attributes, names
        self.incomplete: set[str] = set()

    def one(self, attribute: str) -> Any:
        if attribute not in self.attributes:
            return None
        try:
            return _value(self.attributes[attribute], self.names)
        except _UnreadableError:
            self.incomplete.add(attribute)
            return None

    def items(self, attribute: str) -> list[tuple[Any, Any]] | None:
        """The items of a declared mapping, those that can be read; ``None`` if there is none."""
        node = self.attributes.get(attribute)
        while isinstance(node, ast.Name) and node.id in self.names:
            node = self.names[node.id]
        if node is None or (isinstance(node, ast.Constant) and node.value is None):
            return None
        if not isinstance(node, ast.Dict):
            self.incomplete.add(attribute)
            return []
        found = []
        for key, value in zip(node.keys, node.values, strict=True):
            try:
                found.append((_value(key, self.names), _value(value, self.names)))
            except _UnreadableError:
                self.incomplete.add(attribute)
        return found


def _helpers(hub: Hub, path: str) -> list[str]:
    """The files beside an evaluator that it imports, directly or through one another."""
    beside = (hub.root / path).parent
    found: set[str] = set()
    pending = [path]
    while pending:
        here = pending.pop()
        relative = (hub.root / here).relative_to(beside)
        name = ".".join(relative.with_suffix("").parts) if here != path else None
        for module in imports_of(str(hub.root / here), name, None):
            file = _beside(beside, module)
            helper = file.relative_to(hub.root).as_posix() if file else ""
            if helper in hub.tracked and helper != path and helper not in found:
                found.add(helper)
                pending.append(helper)
    return sorted(found)


def _evaluator(hub: Hub, path: str, node: ast.ClassDef, module: ast.Module) -> Entry | None:
    """The entry of the class ``node`` of the file ``path``; ``None`` if it is no evaluator."""
    classes = {each.name: each for each in module.body if isinstance(each, ast.ClassDef)}
    lineage = list(_lineage(node, classes))
    attributes: dict[str, ast.expr] = {}
    methods: set[str] = set()
    foreign = False  # a base from another file may declare more
    for each in lineage:
        attributes |= _assigned(each.body)
        methods |= {f.name for f in each.body if isinstance(f, ast.FunctionDef)}
        bases = {ast.unparse(base) for base in each.bases}
        foreign |= bool(bases - set(classes) - {"Evaluator", "ABC", "object"})
    if "name" not in attributes or "evaluate" not in methods:
        return None
    declared = _Declared(attributes, _assigned(module.body))
    name, version = declared.one("name"), declared.one("version")
    if not isinstance(name, str) or not name or "/" in name:
        raise HubError(f"{path}: the name of {node.name} must be a text without '/'")
    docstring = ast.get_docstring(module) or ast.get_docstring(node) or ""
    stage = declared.one("stage")
    described = paragraphs(docstring)
    summary = re.sub(r"^(`[^`]+`|[\w.]+):\s+", "", described[0]) if described else ""
    summary = _without_example(summary) or summary
    metrics = [
        {"stage": key[0], "name": key[1], "unit": unit}
        if isinstance(key, tuple)
        else {"stage": stage, "name": key, "unit": unit}
        for key, unit in declared.items("metrics") or []
    ]
    collections = [
        {"name": role, "type": each.type, "default": each.default, "about": each.about}
        for role, each in declared.items("collections") or []
        if isinstance(each, Collection)
    ]
    roles = [_role(r, each) for r, each in declared.items("roles") or [] if isinstance(each, Role)]
    settings = [_setting(key, each) for key, each in declared.items("settings") or []]
    artifacts = [{"name": key, "about": each} for key, each in declared.items("artifacts") or []]
    if "metrics_for" in methods:  # metrics that its settings name
        declared.incomplete.add("metrics")
    if foreign:
        kinds = {"stage", "collections", "roles", "settings", "metrics", "artifacts"}
        declared.incomplete |= kinds - set(attributes)
    summary = summary[:1].upper() + summary[1:]
    return {
        "key": name,
        "title": declared.one("title") or _sentence(summary) or name,
        "version": version,
        "file": path,
        "class": node.name,
        "helpers": _helpers(hub, path),
        "summary": summary or None,
        "applies": applicability(docstring),
        "labels": _labels(hub, path, declared.one("labels")),
        "stage": stage,
        "collections": collections,
        "roles": roles,
        "settings": settings,
        "metrics": metrics,
        "artifacts": artifacts,
        "incomplete": sorted(declared.incomplete),
        "usedBy": [],
    }


def _evaluators(hub: Hub) -> list[Entry]:
    found: dict[str, Entry] = {}
    for path in hub.files("evaluators", "*.py"):
        try:
            module = ast.parse(hub.text(path), path)
        except SyntaxError as exc:
            raise HubError(f"{path}, line {exc.lineno}: {exc.msg}") from None
        for node in (n for n in module.body if isinstance(n, ast.ClassDef)):
            entry = _evaluator(hub, path, node, module)
            if entry is None:
                continue
            if other := found.get(entry["key"]):
                raise HubError(
                    f"{other['file']} and {path} both declare the evaluator {node.name!r}"
                    f" as {entry['key']!r}: give each a name of its own"
                )
            found[entry["key"]] = entry
    return [found[key] for key in sorted(found)]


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
        try:
            data = compose(hub.root / path, hub.root).data
        except K4OptError as exc:
            _refused(hub, entry, exc)
        else:
            data = data if isinstance(data, dict) else {}
            entry["members"] = [_member(str(name), given, path) for name, given in data.items()]
        entry["title"] = (
            hub.titles.get(path) or _samples_title(entry["members"]) or _sentence(entry["note"])
        ) or path
        found.append(entry)
    return found


def _refused(hub: Hub, entry: Entry, exc: K4OptError) -> None:
    """``entry`` is of a file this k4opt does not take, which may be newer than k4OptHub's: it is
    listed with the reason, and is no failure."""
    reason = str(exc).replace(f"{hub.root}/", "")
    entry["error"] = reason
    hub.warnings.append(f"{entry.get('file') or entry['key']} cannot be read: {reason}")


# --------------------------------------------------------------------------------------------- maps

type Measures = Mapping[tuple[str, str], Entry]
"""The entry of each evaluator, by its file and class."""


def _map(study: StudySpec, evaluators: Measures) -> Entry:
    """The map Studio draws of ``study``, with what it reads of the study's record: as the export
    of a study holds both, but of one that did not run. A study that searches nothing evaluates
    one candidate."""
    implementations = {}
    for entry in study.problem.evaluators:
        file, _, name = str(entry.implementation).rpartition(":")
        if found := evaluators.get((file, name)):
            metrics = [
                {"stage": m["stage"], "metric": m["name"], "unit": m["unit"]}
                for m in found["metrics"]
            ]
            implementations[entry.binding] = {"class": name, "metrics": metrics}
    searched: set[str] = set()
    level: Level | None = study.optimization
    while level is not None:
        searched |= set(level.parameters)
        level = level.inner
    # a default the geometry gives is not known without it, and left out of the fixed ones
    held = {
        p.name: study.fixed.get(p.name, p.default)
        for p in study.problem.parameters
        if p.name not in searched and (p.name in study.fixed or p.default is not None)
    }
    return {
        "study": {
            "problem": {"definition": study.problem.to_dict()},
            "optimization": replace(study, fixed=held, pending=()).recorded(strategies=False),
            "implementations": implementations,
        },
        "map": study_map(study, None if study.optimizes else 1).to_dict(),
    }


_SPARE = "spare"


def _alone(entry: Entry, evaluators: Iterable[Entry]) -> Entry | None:
    """The map of the evaluator ``entry`` in the smallest problem that can use it, whose names say
    what is the reader's; ``None`` where that needs what k4OptHub does not have."""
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
            writers = [
                each for each in evaluators
                if each["stage"] and role["artifacts"]
                and set(role["artifacts"]) <= {a["name"] for a in each["artifacts"]}
            ]  # fmt: skip
            if not writers:
                return None
            stage, source = writers[0]["stage"], {"evaluator": writers[0]["key"]}
        title = "Your samples" if role["many"] else f"Your {name} sample"
        made = sample(name, title, stage)
        if "evaluator" in source:
            read = bound.get(writers[0]["key"], {}).get("samples", [])
            bind(writers[0], stage=stage, samples=[*read, made])
        given = {"samples": [made]} if role["many"] else {"sample": made}
        roles[name] = {**given, **source}
    if roles:
        bind(entry, roles=roles)
    elif entry["stage"] in (None, "geometry"):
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
    known = {(each["file"], each["class"]): each for each in evaluators}
    try:
        found = _map(StudySpec.flat(parse_problem(problem)), known)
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


# ----------------------------------------------------------------------------------------- problems


def _upstream(definition: Mapping[str, Any]) -> list[str]:
    """The bindings whose results a combined evaluator reads."""
    items = [i for each in (definition.get("roles") or {}).values() for i in _listed(each)]
    return sorted({item["evaluator"] for item in items if item.get("evaluator")})


def _listed(items: Any) -> list[Any]:
    return list(items) if isinstance(items, (list, tuple)) else [items]


def _binding(hub: Hub, composed: Composed, plain: Entry, name: str, evaluators: Measures) -> Entry:
    definition = plain["evaluators"][name]
    where = composed.origin(f"evaluators.{name}") or (composed.sources[0].name, 1)
    implementation = definition["implementation"]
    file, _, cls = implementation.rpartition(":")
    evaluator = (evaluators.get((file, cls)) or {}).get("key")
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


def _problem(hub: Hub, path: str, evaluators: Measures) -> tuple[Entry, set[str]]:
    """The entry of the problem ``path``, and every file it is written in."""
    said = note(hub.text(path))
    entry: Entry = {
        "key": path, "name": None, "title": hub.titles.get(path) or _sentence(said) or path,
        "note": said, "geometry": None, "rules": [], "parameters": [], "samples": [],
        "includes": [], "bindings": [], "map": None, "usedBy": [],
    }  # fmt: skip
    files = {path}
    try:
        composed = compose(hub.root / path, hub.root)
        files |= {source.name for source in composed.sources}
        data: Any = composed.data if isinstance(composed.data, dict) else {}
        entry["geometry"] = _compact_file(data.get("geometry"))
        spec = read_problem(hub.root / path, hub.root)
        plain: Any = spec.to_dict()
    except K4OptError as exc:
        _refused(hub, entry, exc)
        return entry, files & hub.tracked
    if lost := sorted(files - hub.tracked):
        raise HubError(f"{path} includes {', '.join(lost)}, which git does not track")
    geometry = data["geometry"]
    rules = (geometry.get("set") or {}) if isinstance(geometry, dict) else {}
    parsed = plain["geometry"]["set"] if rules else {}
    members = []
    for name, stages in plain["samples"].items():
        file, _ = composed.origin(f"samples.{name}") or (path, 1)
        members.append(_member(name, stages, file if file.startswith("samples/") else None))
    entry |= {
        "name": plain["name"],
        "rules": [{"target": key, "value": str(parsed.get(key, rules[key]))} for key in rules],
        "parameters": [_parameter(name, given) for name, given in plain["parameters"].items()],
        "samples": members,
        "includes": sorted(f for f in files - {path} if not f.startswith("samples/")),
        "bindings": [
            _binding(hub, composed, plain, name, evaluators) for name in plain["evaluators"]
        ],
        "map": _map(StudySpec.flat(spec), evaluators),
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
    own = spec.implementation
    return own.replace(f"{hub.root}/", "") if own else spec.name


def _configuration(
    hub: Hub, path: str, directory: str, evaluators: Measures
) -> tuple[Entry, set[str]]:
    """The entry of the study file ``path``, and every file it is written in."""
    name = Path(path).stem
    entry: Entry = {
        "name": name, "title": None, "description": None, "topics": [], "authors": [],
        "file": path, "problem": None, "note": note(hub.text(path)), "optimizes": None,
        "seed": None, "events": {}, "fixed": {}, "levels": [], "objectives": [],
        "constraints": [], "commands": [], "map": None,
    }  # fmt: skip
    files = {path}
    try:
        composed = compose(hub.root / path, hub.root)
        files |= {source.name for source in composed.sources}
        if isinstance(composed.data, dict):
            entry["problem"] = composed.data.get("problem")
        if entry["problem"] not in hub.tracked:
            raise HubError(f"{path}: its problem {entry['problem']!r} is no file of k4OptHub")
        study = load_study(hub.root / path)
        planned = study_map(study).levels
    except K4OptError as exc:
        _refused(hub, entry, exc)
        return entry, files & hub.tracked
    command = "optimize" if study.optimizes else "evaluate"
    levels = zip(study.levels, planned, strict=True) if study.optimizes else ()
    entry |= {
        "title": study.about.title,
        "description": study.about.description,
        "topics": list(study.about.topics),
        "authors": list(study.about.authors),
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
        "map": _map(study, evaluators),
    }  # fmt: skip
    return entry, files


def _study(hub: Hub, readme: str, evaluators: Measures) -> tuple[Entry, set[str]]:
    directory = str(Path(readme).parent)
    meta, body = front_matter(hub.text(readme))
    title = re.search(r"^# (.+)$", body, re.M)
    status = re.search(r"^\*\*Status:\*\*\s*(.+?)(?:\n\n|\Z)", body, re.M | re.S)
    topics = meta.get("topics")
    files: set[str] = set()
    configurations = []
    for path in hub.files(directory, "*.yaml"):
        if str(Path(path).parent) == directory:
            entry, read = _configuration(hub, path, directory, evaluators)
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
    return entry | {"text": content.decode("utf-8")} if path.endswith((".yaml", ".py")) else entry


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
    evaluators = _evaluators(hub)
    for each in evaluators:
        each["map"] = _alone(each, evaluators)
    classes = {(e["file"], e["class"]): e for e in evaluators}
    samples = _samples(hub)
    files = {path for e in evaluators for path in (e["file"], *e["helpers"])}
    files |= {sample["key"] for sample in samples}
    problems, studies = [], []
    for path in hub.files("problems", "*.yaml"):
        entry, read = _problem(hub, path, classes)
        problems.append(entry)
        files |= read
    for path in hub.files("studies", "README.md"):
        entry, read = _study(hub, path, classes)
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
