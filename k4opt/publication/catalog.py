"""The catalog of a publication: which studies it holds, each by its latest snapshot.

A publication is a directory, served as static files or copied anywhere::

    catalog.json                                       k4opt.catalog/1, the one file rewritten
    studies/<study id>/snapshots/<sha256[:16]>.json    each the JSON form of a study, never changed
    studies/<study id>/software/<sha256[:16]>.json     its software sheet: what a rerun needs
    studies/<study id>/effects/<sha256[:16]>.json      averages of its parameters, never changed
    studies/<study id>/commands/<sha256[:16]>.json     to run its trials again, never changed
    studies/<study id>/artifacts/<sha256[:16]>         the files its author approved

A snapshot is the JSON form of a study (:meth:`~k4opt.optimization.StudyResults.to_json`) without
what its authors say of it, which they may correct: the catalog alone says that. It is named by its
content, so a name stands for one content forever. The catalog has an entry for each study,
by the study's own id, with all that a list of studies shows, searches and sorts by
(:class:`CatalogEntry`), so that nobody opens a study to find it: what its authors say of it, and
what k4opt derives from the study itself. It names the study's files by their SHA-256 and size
alone, which with the id give their paths. Reading one is strict: every entry must be well formed
(:data:`FORM`), and a malformed one refuses the whole catalog, so that no study goes missing
unnoticed.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, fields
from pathlib import PurePosixPath
from typing import Any, NoReturn, cast

from k4opt.frozen import Json, freeze, thaw
from k4opt.optimization import OUTCOMES, About, StudyConfigError, StudyResults
from k4opt.optimization.about import checked
from k4opt.publication.errors import PublicationError
from k4opt.publication.preview import FORM as PREVIEW
from k4opt.publication.preview import preview
from k4opt.software import Build

CATALOG_NAME = "catalog.json"
CATALOG_FORMAT = "k4opt.catalog/1"
MAX_CATALOG_BYTES = 16 * 2**20
"""The largest catalog read: some ten thousand studies."""
MAX_SNAPSHOT_BYTES = 32 * 2**20
"""The largest snapshot published or read: some 20000 trials of one parameter and two objectives
(1.5 kB each). A study read back holds about 1.5 times its snapshot's size, and reading it takes
about 5 times at its peak (measured), so a reader with 1 GiB holds a few of them."""
MAX_SHEET_BYTES = 8 * 2**20
"""The largest software sheet published or read: some thousands of requirements."""

MAX_EFFECTS_BYTES = 32 * 2**20
"""The largest file of averages published or read."""
MAX_COMMANDS_BYTES = 32 * 2**20
"""The largest file of commands published or read."""

_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_SHA256 = re.compile(r"[0-9a-f]{64}")

_FILE = {"sha256": str, "bytes": int}
FORM: Mapping[str, Any] = {
    "id": str,
    "name": str,
    "title": str,
    "description": str,
    "authors": [str],
    "topics": [str],
    "created": str,
    "published": str,
    "trials": int,
    "outcomes": dict.fromkeys(OUTCOMES, int),
    "detector": {"concept": (str, None), "model": str},
    "key4hep": {"kind": str, "date": (str, None), "platform": (str, None), "label": str},
    "samples": [{"name": str, "title": str, "particle": (str, None)}],
    "parameters": [{"name": str, "title": str, "level": int}],
    "objectives": [{"label": str, "title": str, "metric": str, "direction": str, "level": int}],
    "constraints": [
        {
            "label": str,
            "title": str,
            "metric": str,
            "min": (float, None),
            "max": (float, None),
            "unit": (str, None),
        }
    ],
    "levels": [{"strategy": str, "class": (str, None), "trials": (int, None)}],
    "problem": (str, None),
    "evaluators": [{"binding": str, "name": str, "class": str}],
    "files": [str],
    "preview": (PREVIEW, None),
    "snapshot": _FILE,
    "software": (_FILE, None),
    "effects": (_FILE, None),
    "commands": (_FILE, None),
}
"""The form of an entry, each key there: a type, ``(form, None)`` for what may be ``null``,
``[form]`` for a list, ``{key: form}`` for an object. An ``int`` is a count, never negative, a
``float`` any number, an ``object`` any value of a parameter."""


def snapshot_path(study: str, sha256: str) -> str:
    """Where the snapshot of ``study`` with this SHA-256 is, relative to the publication; only a
    study's own id, a UUID, names a directory, so that no id leads out of the publication."""
    if not _ID.fullmatch(study):
        raise PublicationError(f"{study!r} is not the id of a study (a UUID)")
    if not _SHA256.fullmatch(sha256):
        raise PublicationError(f"{sha256!r} is not a SHA-256")
    return f"studies/{study}/snapshots/{sha256[:16]}.json"


def sheet_path(study: str, sha256: str) -> str:
    """Where the software sheet of ``study`` with this SHA-256 is, relative to the publication."""
    return snapshot_path(study, sha256).replace("/snapshots/", "/software/")


def effects_path(study: str, sha256: str) -> str:
    """Where the averages of ``study`` with this SHA-256 are, relative to the publication."""
    return snapshot_path(study, sha256).replace("/snapshots/", "/effects/")


def commands_path(study: str, sha256: str) -> str:
    """Where the commands of ``study`` with this SHA-256 are, relative to the publication."""
    return snapshot_path(study, sha256).replace("/snapshots/", "/commands/")


@dataclass(frozen=True, slots=True)
class Snapshot:
    """A published snapshot: its ``path`` in the publication, its ``sha256`` and its size in
    ``bytes``, which a reader checks it by. The catalog leaves out the path, which its study's id
    and SHA-256 give."""

    path: str
    sha256: str
    bytes: int

    def to_dict(self) -> dict[str, object]:
        return {"sha256": self.sha256, "bytes": self.bytes}


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    """A study of the catalog, as its latest published snapshot holds it.

    ``title``, ``description``, ``authors`` and ``topics`` are what its authors say of it, as they
    last corrected it: the snapshot does not hold it. The rest is the study's own, nothing of it
    typed for the catalog:

    * ``id``, ``name`` and ``created``; ``published`` is when this snapshot was first published
      (UTC, ISO 8601); ``trials`` counts its trials and ``outcomes`` how many ended how, every
      outcome a key (a ``running`` one was running when it was published);
    * ``detector`` names the geometry it starts from, by its ``concept`` (``CLD``) and ``model``
      (``CLD_o2_v09``) where its compact file lies as in k4geo (``<concept>/compact/<model>/``),
      by the name of the file and no concept anywhere else;
    * ``key4hep`` is the build it ran on: its ``kind`` (``release``, ``nightly`` or
      ``unrecognized``), ``date``, ``platform`` and ``label``, the build for a person;
    * ``samples``, ``parameters`` (those searched), ``objectives`` and ``constraints`` have a
      title each, as figures call them, and their technical name (``label``: which metric of which
      evaluator, on which sample); a constraint has its limits; ``particle`` is what a particle
      gun fires; ``level`` is the level of a nested study, 0 the top, and an objective of a level
      below that is one of the top's too is listed once;
    * ``levels`` says how the candidates of each level are proposed (``strategy``: ``optuna``,
      ``grid`` or ``custom``, and then the ``class``) and how many trials it runs, below the top
      for each candidate of the level above;
    * ``problem``, ``evaluators`` and ``files`` are what it is built of: the name of its problem,
      the evaluators by binding, and the files it and its problem include;
    * ``preview`` is a small plot of its results (:func:`k4opt.publication.preview.preview`),
      ``None`` if it has none yet.

    ``software`` is its software sheet (:class:`~k4opt.publication.SoftwareSheet`), ``None`` for a
    study published from its JSON form, which has no directory to read what it ran on from;
    ``effects`` the averages of its parameters, and ``commands`` those to run its trials again by
    hand (:mod:`k4opt.optimization.commands`), each ``None`` where there are none.
    """

    id: str
    name: str
    title: str
    description: str
    authors: tuple[str, ...]
    topics: tuple[str, ...]
    created: str
    published: str
    trials: int
    outcomes: Mapping[str, int]
    detector: Mapping[str, str | None]
    key4hep: Mapping[str, str | None]
    samples: tuple[Mapping[str, Json], ...]
    parameters: tuple[Mapping[str, Json], ...]
    objectives: tuple[Mapping[str, Json], ...]
    constraints: tuple[Mapping[str, Json], ...]
    levels: tuple[Mapping[str, Json], ...]
    problem: str | None
    evaluators: tuple[Mapping[str, Json], ...]
    files: tuple[str, ...]
    preview: Mapping[str, Json] | None
    snapshot: Snapshot
    software: Snapshot | None = None
    effects: Snapshot | None = None
    commands: Snapshot | None = None

    @property
    def finished(self) -> int:
        """How many of its trials had ended when it was published: all but the running ones."""
        return self.trials - self.outcomes["running"]

    @property
    def about(self) -> About:
        """What its authors say of it."""
        return About(self.title, self.description, self.topics, self.authors)

    @classmethod
    def of(
        cls,
        results: StudyResults,
        about: About,
        snapshot: Snapshot,
        published: str,
        software: Snapshot | None = None,
        effects: Snapshot | None = None,
        commands: Snapshot | None = None,
    ) -> CatalogEntry:
        """The entry of ``results``, of which its authors say ``about``, published at ``snapshot``
        at the time ``published``, its software sheet at ``software``, its averages at
        ``effects`` and its commands at ``commands``."""
        derived = freeze(_derived(results), "the entry", PublicationError)
        assert isinstance(derived, Mapping)
        return cls(
            id=results.id,
            name=results.name,
            title=about.title,
            description=about.description,
            authors=about.authors,
            topics=about.topics,
            created=results.created,
            published=published,
            trials=len(results.trials),
            outcomes=results.outcomes,
            snapshot=snapshot,
            software=software,
            effects=effects,
            commands=commands,
            **cast(dict[str, Any], dict(derived)),
        )

    def check(self, results: StudyResults) -> None:
        """Refuse ``results`` read from this entry's snapshot if it is not the study the entry
        names, with as many trials that ended as it says. What k4opt derives of it for a reader is
        not compared: another version may word or draw it otherwise."""
        found = {
            "id": results.id,
            "name": results.name,
            "created": results.created,
            "outcomes": results.outcomes,
        }
        differ = [key for key, value in found.items() if getattr(self, key) != value]
        if differ:
            raise PublicationError(
                f"{self.snapshot.path} is not the study its catalog entry describes: its "
                f"{', '.join(differ)} differ"
            )

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {}
        for each in fields(self):
            value = getattr(self, each.name)
            data[each.name] = value.to_dict() if isinstance(value, Snapshot) else thaw(value)
        return data

    @classmethod
    def from_dict(cls, data: object, where: str) -> CatalogEntry:
        """The entry ``data`` holds, checked; :class:`PublicationError` naming ``where``."""
        study = data.get("id") if isinstance(data, dict) else None
        if isinstance(study, str) and _ID.fullmatch(study):
            where = f"the entry of study {study}"
        _check(data, FORM, where)
        assert isinstance(data, dict)
        assert isinstance(study, str)
        if not _ID.fullmatch(study):
            _refuse(f"{where}: id", f"is {study!r}, not the id of a study")
        if sum(data["outcomes"].values()) != data["trials"]:
            _refuse(
                f"{where}: outcomes",
                f"count {sum(data['outcomes'].values())} trials, not {data['trials']}",
            )
        files = {
            key: _file(data[key], f"{where}: {key}", study, path, most)
            for key, path, most in (
                ("snapshot", snapshot_path, MAX_SNAPSHOT_BYTES),
                ("software", sheet_path, MAX_SHEET_BYTES),
                ("effects", effects_path, MAX_EFFECTS_BYTES),
                ("commands", commands_path, MAX_COMMANDS_BYTES),
            )
        }
        entry = freeze({k: v for k, v in data.items() if k not in files}, where, PublicationError)
        assert isinstance(entry, Mapping)
        held: dict[str, Any] = {**entry, **files}
        made = cls(**held)
        try:
            checked(made.about)
        except StudyConfigError as exc:
            _refuse(where, f"is of no study: {exc}")
        return made


def _derived(results: StudyResults) -> dict[str, object]:
    """What an entry says of the study of ``results`` that its authors do not write for it."""
    spec, study, names = results.problem, results.study, results.names
    objectives: dict[str, dict[str, object]] = {}  # each once, a top one first
    for level, judged in enumerate((study.objectives, *((o,) for o in study.inner_objectives))):
        for o in judged:
            objectives.setdefault(
                o.label,
                {
                    "label": o.label,
                    "title": names.objective(o.label),
                    "metric": o.metric,
                    "direction": o.direction,
                    "level": level,
                },
            )
    return {
        "detector": _detector(spec.geometry),
        "key4hep": _key4hep(results.build),
        "samples": [
            {
                "name": name,
                "title": names.sample(name),
                "particle": next(
                    (
                        stage.options["particle"]
                        for stage in sample.stages.values()
                        if stage.executor == "gun" and "particle" in stage.options
                    ),
                    None,
                ),
            }
            for name, sample in spec.samples.items()
        ],
        "parameters": [
            {"name": name, "title": names.parameter(name), "level": level}
            for level in range(len(study.levels))
            for name in study.parameters_of(level)
        ],
        "objectives": list(objectives.values()),
        "constraints": [
            {
                "label": c.label,
                "title": names.constraint(c.label),
                "metric": c.metric,
                "min": c.min,
                "max": c.max,
                "unit": c.unit,
            }
            for c in study.constraints
        ],
        "levels": [
            {
                "strategy": level.strategy.kind,
                "class": (level.strategy.record or {}).get("class"),
                "trials": len(results.trials) if at == 0 else study.budget(at),
            }
            for at, level in enumerate(study.levels)
        ],
        "problem": spec.name,
        "evaluators": [
            {"binding": binding, "name": made["name"], "class": made["class"]}
            for binding, made in _objects(results.document, "implementations")
        ],
        "files": _included(results.document),
        "preview": preview(results),
    }


def _detector(geometry: str) -> dict[str, object]:
    """The detector of the compact file ``geometry``, by where k4geo keeps one."""
    match PurePosixPath(geometry).parts:
        case (*_, concept, "compact", model, _) if concept not in ("/", "..") and model != "..":
            return {"concept": concept, "model": model}
    return {"concept": None, "model": PurePosixPath(geometry).stem}


_KINDS = {"lcg": "nightly"}
_BUILT = re.compile(r"\w{3} (\w{3}) +(\d{1,2}) .*\b(\d{4})")  # Sat Nov  7 04:17:32 2026
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _key4hep(build: Build) -> dict[str, object]:
    date = build.release if build.kind == "release" else None
    if build.built is not None:
        found = _BUILT.fullmatch(build.built.strip())
        if found is not None and found[1] in _MONTHS:
            date = f"{found[3]}-{_MONTHS.index(found[1]) + 1:02}-{int(found[2]):02}"
    return {
        "kind": _KINDS.get(build.kind, build.kind),
        "date": date,
        "platform": build.platform,
        "label": build.label,
    }


def _objects(document: Mapping[str, Any], key: str) -> list[tuple[str, Mapping[str, Any]]]:
    """The objects ``study.json`` holds as ``key``, by name; none if it holds none."""
    held = document.get(key)
    return list(held.items()) if isinstance(held, Mapping) else []


def _included(document: Mapping[str, Any]) -> list[str]:
    """The files a study and its problem include (a list of samples, some parameters), by their
    names in their workspaces: every source but the first of each, which is its own file."""
    sources: Sequence[Mapping[str, Any]] = document.get("sources") or ()
    found: list[str] = []
    for role in ("study", "problem"):
        found += [str(s["name"]) for s in sources if s["role"] == role][1:]
    return list(dict.fromkeys(found))


def _file(
    held: Mapping[str, Any] | None,
    where: str,
    study: str,
    path: Callable[[str, str], str],
    most: int,
) -> Snapshot | None:
    """The file an entry names, checked; ``None`` for none."""
    if held is None:
        return None
    if not _SHA256.fullmatch(held["sha256"]):
        _refuse(f"{where}.sha256", f"is {held['sha256']!r}, not a SHA-256")
    if held["bytes"] > most:
        _refuse(f"{where}.bytes", f"is {held['bytes']}, more than {most}")
    return Snapshot(path(study, held["sha256"]), held["sha256"], held["bytes"])


@dataclass(frozen=True, slots=True)
class Catalog:
    """The studies a publication holds, an entry each, by id."""

    studies: tuple[CatalogEntry, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "studies", tuple(sorted(self.studies, key=lambda e: e.id)))

    def study(self, study: str) -> CatalogEntry | None:
        """The entry of the study with the id ``study``, ``None`` if it has none."""
        return next((entry for entry in self.studies if entry.id == study), None)

    def with_entry(self, entry: CatalogEntry) -> Catalog:
        """This catalog with ``entry`` in place of the entry of its study, or added."""
        return Catalog((*(e for e in self.studies if e.id != entry.id), entry))

    def to_json(self) -> str:
        data = {"format": CATALOG_FORMAT, "studies": [e.to_dict() for e in self.studies]}
        return json.dumps(data, indent=2, allow_nan=False) + "\n"

    @classmethod
    def from_json(cls, text: bytes | str) -> Catalog:
        """The catalog ``text`` holds, checked: :class:`PublicationError` if it is malformed in
        any part."""
        data = loads(text, CATALOG_NAME)
        catalog = _object(data, CATALOG_NAME, ("format", "studies"))
        if catalog["format"] != CATALOG_FORMAT:
            _refuse(f"{CATALOG_NAME}: format", f"is {catalog['format']!r}, not {CATALOG_FORMAT!r}")
        studies = catalog["studies"]
        if not isinstance(studies, list):
            _refuse(f"{CATALOG_NAME}: studies", "is not a list")
        entries = [
            CatalogEntry.from_dict(entry, f"{CATALOG_NAME}: studies[{index}]")
            for index, entry in enumerate(studies)
        ]
        ids = [entry.id for entry in entries]
        if len(set(ids)) != len(ids):
            _refuse(f"{CATALOG_NAME}: studies", "name a study more than once")
        return cls(tuple(entries))


def loads(text: bytes | str, where: str) -> Any:
    """JSON as a publication holds it: no ``NaN`` or ``Infinity``, which JSON does not have."""

    def refused(constant: str) -> NoReturn:
        _refuse(where, f"holds {constant}, which is no JSON number")

    try:
        return json.loads(text, parse_constant=refused)
    except ValueError as exc:  # UnicodeDecodeError included
        raise PublicationError(f"{where} is not JSON: {exc}") from None


def _refuse(where: str, problem: str) -> NoReturn:
    raise PublicationError(f"{where} {problem}")


def _object(value: object, where: str, keys: Sequence[str]) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        _refuse(where, "is not an object")
    if set(value) != set(keys):
        _refuse(where, f"has the keys {sorted(value)}, not {sorted(keys)}")
    return value


def _check(value: object, form: Any, where: str) -> None:
    """Refuse ``value`` unless it is of ``form`` (:data:`FORM`)."""
    if isinstance(form, tuple):
        if value is not None:
            _check(value, form[0], where)
    elif isinstance(form, list):
        if not isinstance(value, list):
            _refuse(where, "is not a list")
        for index, item in enumerate(value):
            _check(item, form[0], f"{where}[{index}]")
    elif isinstance(form, Mapping):
        held = _object(value, where, tuple(form))
        for key, each in form.items():
            at = f"{where}: {key}" if form is FORM else f"{where}.{key}"
            _check(held[key], each, at)
    elif form is int:
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            _refuse(where, f"is {value!r}, not a count")
    elif form is float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            _refuse(where, f"is {value!r}, not a number")
    elif form is object:
        if value is None or isinstance(value, (list, dict)):
            _refuse(where, f"is {value!r}, not a value")
    elif not isinstance(value, form):
        _refuse(where, f"is {value!r}, not text")
