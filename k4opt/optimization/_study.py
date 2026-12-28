"""Internal: the directory of a study, its ``study.json`` and the records of its trials; nothing of
any strategy.

A study directory holds ``study.json``, written once with what the study is made with
(:func:`new_document`), its ledger ``trials.jsonl`` (:mod:`._ledger`), a ``.lock`` while a process
works on the study (:mod:`._lock`), for a strategy that keeps a state of its own the state it
committed last in ``strategy/`` (:mod:`._checkpoint`), and a ``trial-NNNNNN`` directory for
each trial that got as far as its evaluation, laid out as ``k4opt evaluate`` lays out its
output; a trial whose candidate an evaluator rejected, or a malformed proposal, has none.
:func:`check_record` refuses the record of a trial that is not its study's, by the comparison of
:mod:`._identity`. A file that only candidates name (a ``ref`` parameter) is not known before they
do: each record must read it as every earlier record of the study did
(:func:`check_candidate_files`).
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from k4opt.errors import is_file
from k4opt.frozen import freeze, same_json, thaw
from k4opt.jsonio import write_json
from k4opt.optimization._identity import (
    IMPLEMENTATION_PARTS,
    _contents,
    compared,
    digest,
    implementation,
    program_differences,
    revision_warnings,
)
from k4opt.optimization._scope import StudyScope
from k4opt.optimization._spec import StudySpec
from k4opt.optimization.errors import OptimizationError
from k4opt.problem.models import without_implementation
from k4opt.problem.plan import Judging
from k4opt.revision import Origin, origin_of

STUDY_NAME = "study.json"
_ORIGINS = ("study", "problem")
STUDY_SCHEMA = "k4opt.study/1"
LOCK_NAME = ".lock"
INNER_NAME = "inner"

_TRIAL = re.compile(r"trial-[0-9]{6,}")


def trial_directory(number: int) -> str:
    """The directory of trial ``number``, relative to the study: ``trial-000007``."""
    return f"trial-{number:06d}"


def inner_directory(directory: Path, number: int) -> Path:
    """The directory of the study of the level below that trial ``number`` of the study in
    ``directory`` stands for: beside the trial directories, each of them as any study keeps."""
    return directory / INNER_NAME / trial_directory(number)


def looked(
    path: Path,
    look: Callable[[Path], bool] = is_file,
    error: type[OptimizationError] = OptimizationError,
) -> bool:
    """What ``look`` (:func:`k4opt.errors.is_file`, ``is_dir`` or ``exists``) says of ``path``, a
    file of a study by which what it holds is decided; ``error`` if the filesystem cannot say,
    which pathlib would take for a path where nothing is."""
    try:
        return look(path)
    except OSError as exc:
        raise error(f"{path} cannot be looked at now ({exc.strerror or exc})") from None


def trial_directories(directory: Path) -> list[str]:
    """The trial directories in a study directory, by name."""
    return sorted(path.name for path in directory.iterdir() if _TRIAL.fullmatch(path.name))


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# --- study.json ------------------------------------------------------------------------------


type _Kept = bool | Mapping[str, _Kept]

_SOURCE: _Kept = {
    "bytes": True,
    "sha256": True,
    "helpers": True,
    "elsewhere": True,  # a strategy's modules from other directories, by name
    "executed": True,
    "revision": True,
}
PORTABLE: Mapping[str, _Kept] = {
    "schema": True,
    "id": True,
    "created": True,
    "identity": True,
    "name": True,
    # where its evaluators' classes are is a location too: their identity is kept below
    "problem": {"definition": True},
    # what every candidate is evaluated with: the events of each sample, the seed
    "statistics": True,
    "inputs": {"*": {"bytes": True, "sha256": True}},
    "implementations": {
        "*": {
            "name": True,
            "version": True,
            "class": True,
            "title": True,
            "about": True,
            "stage": True,
            "metrics": True,
            "artifacts": True,
            "roles": True,
            "files": True,
            "source": _SOURCE,
        }
    },
    "geometry": {
        "compact": True,
        "fingerprint": True,
        "targets": True,
        "externals": {"*": {"sha256": True, "files": True, "unresolved": True}},
    },
    # files relative to the directory a stage runs a copy of, XPath expressions: no locations
    "edits": True,
    # by content: where a program and its interpreter are is a location, as any other
    "programs": {
        "*": {"bytes": True, "sha256": True, "interpreter": {"bytes": True, "sha256": True}}
    },
    # the build and the system, not the variables, whose names can be private: its id is enough
    "software": {"id": True, "build": True, "system": True},
    "k4opt": {"version": True, "sha256": True, "git": True},
    # what the study searches and fixes, the level and replicate of its trials, and the trials
    # that lead to it from the top
    "scope": {
        "level": True,
        "searched": True,
        "fixed": True,
        "replicate": True,
        "parent": True,
        "path": True,
    },
    # how it is optimized: the values held, each level's parameters, budget, objective and
    # strategy (location-free: a strategy of one's own by its class and source's content)
    "optimization": True,
    # the files the study and its problem were composed of, by their names in their workspaces
    "sources": True,
    # what its authors say of it, and the repository its files are in: a public address, no path
    "about": True,
    "origin": {
        "*": {"repository": True, "commit": True, "folder": True, "changed": True},
    },
    # how the candidates were proposed: a strategy's settings, which name no location
    "strategy": True,
}
"""What of ``study.json`` leaves the study directory (:func:`portable`), key by key; ``*`` stands
for every key of a mapping keyed by name. Left out: every location (the problem file, the files
the problem names, the evaluators' files and where the problem says they are (its evaluators'
``implementation``), the workspaces, the geometry's source root and the files its external
references resolve to, ``K4GEO``, ``KEY4HEP_STACK``, which the software's build identifies,
the programs of the stack and their interpreters, which are kept by size and SHA-256), the
software's variables, whose names can be private, and any key not named here."""


def portable(document: Mapping[str, Any]) -> dict[str, Any]:
    """``study.json`` without its locations, as the JSON form of a study holds it
    (:data:`PORTABLE`): a fresh plain copy. Locations are no part of a study's identity, so its
    ``identity`` digest is that of the portable document too."""
    kept = _portable(document, PORTABLE, STUDY_NAME)
    assert isinstance(kept, dict)
    definition = (kept.get("problem") or {}).get("definition")
    if isinstance(definition, dict) and isinstance(definition.get("evaluators"), dict):
        definition["evaluators"] = {
            binding: without_implementation(entry)
            for binding, entry in definition["evaluators"].items()
        }
    return kept


def _portable(value: object, kept: _Kept, where: str) -> object:
    if kept is True:
        return thaw(freeze(value, where, OptimizationError))
    if value is None:
        return None
    if not isinstance(value, Mapping) or not isinstance(kept, Mapping):
        raise OptimizationError(f"{where} is not an object")
    if "*" in kept:
        return {key: _portable(item, kept["*"], f"{where}.{key}") for key, item in value.items()}
    return {
        key: _portable(value[key], rule, f"{where}.{key}")
        for key, rule in kept.items()
        if rule and key in value
    }


def new_document(
    scope: StudyScope,
    identity: Mapping[str, Any],
    strategy: Mapping[str, Any],
    study_id: str | None = None,
    optimization: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """``study.json`` of a new study of ``scope``, run in a session of ``identity`` with the
    ``strategy`` it records; ``study_id`` is its id if it has one already (a study of a level
    below the top, whose id its parent trial decides). Its name is the study's (or else the
    problem's) with the start of its id, or its whole id below the top, where the studies are
    many. The top study records the files it and its problem were composed of (``sources``) and
    where their workspaces are (``workspaces``, locations), the git commit those files are of
    (``origin``) and what its authors say of it (``about``); a study below has the
    same ones, and records the ``optimization`` of the study above as it recorded it (a resume may
    have given its objectives other titles, which it keeps as they were)."""
    study_id = study_id or str(uuid.uuid4())
    named = scope.study.name or scope.spec.name
    name = f"{named}-{study_id if scope.parent else study_id[:8]}"
    document: dict[str, Any] = {
        "schema": STUDY_SCHEMA,
        "id": study_id,
        "created": now(),
        "name": name,
    }
    document |= dict(identity)
    document["identity"] = digest(identity)
    document["scope"] = scope.to_dict()
    document["optimization"] = (
        scope.study.recorded() if optimization is None else copy.deepcopy(dict(optimization))
    )
    document["strategy"] = dict(strategy)
    if scope.parent is None:
        document["sources"] = sources_of(scope.study, identity)
        document["workspaces"] = {
            "study": None if scope.study.root is None else str(scope.study.root),
            "problem": _get(identity, "problem", "root"),
        }
        document["origin"] = origins_of(scope.study, identity)
        if scope.study.about is not None:
            document["about"] = scope.study.about.to_dict()
    return document


def sources_of(study: StudySpec, identity: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Each file the study and its problem were read from, in that order, by its name in its
    workspace, with its size and SHA-256: provenance, never compared, and no location."""
    found = [
        {"role": "study", "name": s.name, "bytes": s.bytes, "sha256": s.sha256}
        for s in study.sources
    ]
    found += [
        {"role": "problem", **{k: entry.get(k) for k in ("name", "bytes", "sha256")}}
        for entry in _get(identity, "problem", "sources") or []
    ]
    return found


def origins_of(study: StudySpec, identity: Mapping[str, Any]) -> dict[str, Any]:
    """Where the files of the study and of its problem come from, each a commit of a git repository
    or ``None`` (:func:`k4opt.revision.origin_of`): provenance, never compared."""
    files = {
        "study": (study.root, {s.name: s.path for s in study.sources}),
        "problem": (
            _get(identity, "problem", "root"),
            {s["name"]: s["path"] for s in _get(identity, "problem", "sources") or []},
        ),
    }
    found = {
        role: origin_of(Path(root), named) if root is not None and named else None
        for role, (root, named) in files.items()
    }
    return {role: None if o is None else o.to_dict() for role, o in found.items()}


def recorded_origins(document: Mapping[str, Any]) -> dict[str, Origin | None]:
    """The origins ``study.json`` records (:func:`origins_of`), checked; each ``None`` if it
    records none. Raises :class:`OptimizationError`."""
    recorded = document.get("origin", dict.fromkeys(_ORIGINS))
    if not isinstance(recorded, Mapping) or set(recorded) != set(_ORIGINS):
        raise OptimizationError(f"{STUDY_NAME}: origin is not one of the study and its problem")
    try:
        return {
            role: None if recorded[role] is None else Origin.from_dict(recorded[role])
            for role in _ORIGINS
        }
    except ValueError as exc:
        raise OptimizationError(f"{STUDY_NAME}: {exc}") from None


def compared_criteria(criteria: object) -> object:
    """Recorded criteria (:meth:`~k4opt.problem.Criteria.to_dict`) as two are compared: without
    the titles of their objectives and constraints."""
    if not isinstance(criteria, Mapping):
        return criteria
    return {
        key: [
            {k: v for k, v in item.items() if k != "title"} if isinstance(item, Mapping) else item
            for item in items
        ]
        if isinstance(items, list)
        else items
        for key, items in criteria.items()
    }


def strategy_digest(strategy: object) -> str:
    """SHA-256 of the strategy a ``study.json`` records, as its ledger commits to it when the
    study is made: whatever the order of its keys, plain or read-only."""
    plain = thaw(freeze(strategy, "strategy", OptimizationError))
    text = json.dumps(plain, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode()).hexdigest()


def write_study(directory: Path, document: Mapping[str, object]) -> None:
    try:
        write_json(directory / STUDY_NAME, document)
    except OSError as exc:
        raise OptimizationError(f"cannot write {directory / STUDY_NAME}: {exc}") from exc


def read_study(directory: Path) -> dict[str, Any]:
    """The ``study.json`` of ``directory``; raises :class:`OptimizationError` if there is none or
    it is not one this k4opt reads."""
    path = directory / STUDY_NAME
    if not looked(path):
        raise OptimizationError(
            f"{directory} holds no {STUDY_NAME}, so there is no study to resume; start one "
            "without --resume"
        )
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise OptimizationError(f"cannot read {path}: {exc}") from exc
    if not isinstance(document, dict) or document.get("schema") != STUDY_SCHEMA:
        schema = document.get("schema") if isinstance(document, dict) else None
        raise OptimizationError(f"{path}: schema {schema!r} is not {STUDY_SCHEMA!r}")
    compared(document)  # every part a resume compares is there
    return document


# --- the record of a trial -------------------------------------------------------------------


def _get(data: object, *keys: str) -> Any:
    for key in keys:
        if not isinstance(data, Mapping):
            return None
        data = data.get(key)
    return data


def _recorded_input(summary: Mapping[str, Any], label: str) -> Mapping[str, Any] | None:
    """The size and SHA-256 a record holds for the file ``label`` names
    (``samples.<sample>.<stage>.file`` or ``.<option>``), ``None`` if its stage did not get as
    far as reading it."""
    parts = label.split(".", 3)
    if len(parts) != 4 or parts[0] != "samples":
        return None  # a supplied file: a study supplies none
    _, sample, stage, rest = parts
    if rest == "file":
        entry = _get(summary, "samples", sample, "stages", stage)
    else:
        entry = _get(summary, "samples", sample, "stages", stage, "files", rest)
    if not isinstance(entry, Mapping) or "sha256" not in entry:
        return None
    return entry


def _contents_of(item: object) -> object:
    """What an evaluation's record says one entry of its ``data`` held: the size and SHA-256 of
    a file, or of each file of a directory, by its path in it; not where it was."""
    if not isinstance(item, Mapping):
        return item
    files = item.get("files")
    if "files" in item and isinstance(files, Mapping):
        return {inner: _contents_of(identity) for inner, identity in files.items()}
    return (item.get("bytes"), item.get("sha256"))


def _data_label(label: str) -> tuple[str | None, str, str, str]:
    """The binding, data name, ``/`` and path in the directory of an input ``label`` of evaluator
    data (``evaluators.<binding>.settings.<name>[/<file>]``); the binding is ``None`` for any other
    label. A setting's name holds no dot and a binding no ``/``: the last ``.settings.`` before the
    first ``/`` ends the binding, which may itself hold ``.settings.``."""
    head, slash, inner = label.partition("/")
    owner, found, name = head.rpartition(".settings.")
    if not found or not owner.startswith("evaluators."):
        return None, "", "", ""
    return owner.removeprefix("evaluators."), name, slash, inner


def _check_data(study: Mapping[str, Any], summary: object, where: str) -> None:
    """Each evaluation of the record that was called read the files its settings name (its
    ``data``) as the study identified them (``inputs``: ``evaluators.<binding>.settings.<name>``,
    each file of a directory as ``.../<name>/<file>``): the same files, each with the
    same content."""
    held: list[tuple[str, object]] = []
    samples = _get(summary, "samples")
    for part in samples.values() if isinstance(samples, Mapping) else ():
        evaluations = _get(part, "evaluations")
        held += list(evaluations.items()) if isinstance(evaluations, Mapping) else []
    evaluations = _get(summary, "evaluations")
    held += list(evaluations.items()) if isinstance(evaluations, Mapping) else []
    for binding, entry in held:
        if _get(entry, "workdir") is None:  # not called: it read nothing
            continue
        data = _get(entry, "data")
        data = data if isinstance(data, Mapping) else {}
        expected: dict[str, Any] = {}
        for label, identity in study["inputs"].items():
            owner, name, slash, inner = _data_label(label)
            if owner != binding:
                continue
            contents = (identity.get("bytes"), identity.get("sha256"))
            if slash:  # a file of a directory
                expected.setdefault(name, {})[inner] = contents
            else:
                expected[name] = contents
        recorded = {name: _contents_of(item) for name, item in data.items()}
        # a directory of the study that holds no file has no input of its own
        expected |= {
            name: {} for name, got in recorded.items() if got == {} and name not in expected
        }
        differ = [n for n in {**expected, **recorded} if recorded.get(n) != expected.get(n)]
        if differ:
            raise OptimizationError(
                f"{where}: evaluator {binding!r} read other data than the study identified: "
                f"{', '.join(differ)}"
            )


# what says which attribute of the geometry a change is of, and by which parameter
_RESOLVED = ("parameter", "target", "file", "locator", "attribute")

# what says where a value a stage set in one of its files is
_PLACED = ("file", "xpath", "location", "attribute", "line")


def _check_edits(study: Mapping[str, Any], summary: object, where: str) -> None:
    """Each stage of the record that was prepared with values in its files set them where the
    study found them, each from the value it found there (its ``edits``)."""
    samples = _get(summary, "samples")
    for sample, part in samples.items() if isinstance(samples, Mapping) else ():
        stages = _get(part, "stages")
        for name, stage in stages.items() if isinstance(stages, Mapping) else ():
            edits = stage.get("edits") if isinstance(stage, Mapping) else None
            if edits is None:  # not prepared: it failed before, or set no value in a file
                continue
            recorded = [
                {key: edit.get(key) for key in (*_PLACED, "old_value")}
                if isinstance(edit, Mapping)
                else None
                for edit in (edits if isinstance(edits, list) else [None])
            ]
            found = [
                {**{key: entry[key] for key in _PLACED}, "old_value": entry["value"]}
                for entry in study.get("edits") or ()
                if (entry["sample"], entry["stage"]) == (sample, name)
            ]
            if recorded != found:
                raise OptimizationError(
                    f"{where} set other values in the files of {sample}/{name} than the study's "
                    "parameters set, or found them elsewhere"
                )


def check_record(
    study: Mapping[str, Any],
    summary: object,
    number: int,
    params: Mapping[str, Any],
    replicate: int = 0,
    judging: Judging | None = None,
    selected: Mapping[str, Any] | None = None,
) -> list[str]:
    """Refuse a record that is not the one trial ``number`` of ``study`` asked for with the
    complete candidate ``params``, with the study's statistics (its events and seed: the record
    then proves its stages were made with them, :class:`~k4opt.record.CheckedRecord`), as its
    ``replicate`` and evaluated for ``judging`` (its
    criteria, and whether diagnostics ran: the study's scope), or was made with something the
    study does not compare equal;
    a trial that stands for a study of the level below names the trial ``selected`` of it. Return
    the warnings of :func:`revision_warnings`. Its assessment is checked apart, by
    :meth:`k4opt.record.CheckedRecord.from_summary`."""
    where = f"trial {number}: {trial_directory(number)}/summary.json"
    if not isinstance(summary, Mapping):
        raise OptimizationError(f"{where} is not a run record")
    made_for: dict[str, Any] = {"study": study["id"], "trial": number}
    if selected is not None:
        made_for["selected"] = {"study": selected["study"], "trial": selected["trial"]}
    if summary.get("run") != made_for:
        raise OptimizationError(f"{where} was made for {summary.get('run')!r}, not this trial")
    candidate = summary.get("candidate")
    # as given, type and value: 1, 1.0 and True are different candidates
    given = list(candidate.items()) if isinstance(candidate, Mapping) else None
    if given is None or [(k, type(v), v) for k, v in given] != [
        (k, type(v), v) for k, v in params.items()
    ]:
        raise OptimizationError(f"{where} holds candidate {candidate!r}, but the trial is {params}")
    # the statistics the study evaluates every candidate with: a record valid on its own, made
    # with others (more events, another seed), is no trial of the study
    if not same_json(summary.get("statistics"), study.get("statistics")):
        raise OptimizationError(
            f"{where} was evaluated with the statistics {summary.get('statistics')!r}, not the "
            f"study's {study.get('statistics')!r}"
        )
    made = summary.get("replicate")
    if made != replicate or isinstance(made, bool):  # the events the trial asked for
        raise OptimizationError(
            f"{where} is replicate {made!r} of its candidate, evaluated on other events than the "
            f"trial asked for (replicate {replicate})"
        )
    if judging is not None:  # by the criteria the study tells, with its diagnostics or not
        wanted = None if judging.criteria is None else judging.criteria.to_dict()
        if compared_criteria(summary.get("criteria")) != compared_criteria(wanted):
            raise OptimizationError(
                f"{where} is judged by {summary.get('criteria')!r}; the trial asked for {wanted!r}"
            )
        if summary.get("diagnosed") is not judging.diagnostics:
            raise OptimizationError(
                f"{where} ran the problem's other evaluations as diagnostics "
                f"({summary.get('diagnosed')!r}); the trial asked for {judging.diagnostics!r}"
            )
    if summary.get("represents_candidate") is not True or summary.get("supplied") != []:
        raise OptimizationError(f"{where} was not made from its candidate alone (a supplied stage)")
    implementations = summary.get("implementations")
    if not isinstance(implementations, Mapping) or set(implementations) != set(
        study["implementations"]
    ):
        raise OptimizationError(f"{where} does not hold the study's evaluators")
    for binding, old in study["implementations"].items():
        then, now_ = implementation(old), implementation(implementations[binding])
        for part, said in IMPLEMENTATION_PARTS.items():
            if not same_json(now_[part], then[part]):
                raise OptimizationError(f"{where}: evaluator {binding!r} {said} the study's")
    observed = _get(summary, "environment", "observed")
    if _get(observed, "software", "id") != study["software"]["id"]:
        raise OptimizationError(f"{where} ran on other software than the study")
    if _get(observed, "k4opt_source", "sha256") != study["k4opt"]["sha256"]:
        raise OptimizationError(f"{where} was made by other k4opt code than the study")
    ran = program_differences(study, {"programs": _get(observed, "programs")})
    if ran:
        raise OptimizationError(f"{where} ran other programs than the study: {'; '.join(ran)}")
    # a geometry that was not made (it ran out of time, its worker died) changed and read nothing
    if _get(summary, "geometry", "status") == "done":
        changes = _get(summary, "geometry", "changes")
        resolved = [
            {key: change.get(key) for key in (*_RESOLVED, "old_value")}
            if isinstance(change, Mapping)
            else None
            for change in (changes if isinstance(changes, list) else [None])
        ]
        targets = [
            {**{key: target[key] for key in _RESOLVED}, "old_value": target["value"]}
            for target in study["geometry"]["targets"]
        ]
        if resolved != targets:
            raise OptimizationError(
                f"{where} changed other attributes of the geometry than the study's parameters set"
            )
        if _get(summary, "geometry", "set") != study["geometry"].get("set"):
            raise OptimizationError(
                f"{where} wrote other values into the geometry than the study's problem"
            )
        externals = _get(summary, "geometry", "externals")
        if externals is None or _contents(externals) != _contents(study["geometry"]["externals"]):
            raise OptimizationError(
                f"{where} read other files through the geometry's external references than the "
                "study"
            )
    _check_edits(study, summary, where)
    _check_data(study, summary, where)
    for label, entry in study["inputs"].items():
        recorded = _recorded_input(summary, label)
        if recorded is not None and (recorded.get("bytes"), recorded.get("sha256")) != (
            entry.get("bytes"),
            entry.get("sha256"),
        ):
            raise OptimizationError(f"{where} read another {label} than the study")
    return revision_warnings(study["implementations"], implementations)


def check_candidate_files(
    read: dict[str, tuple[int, object]], summary: object, number: int
) -> None:
    """Refuse the record of trial ``number`` if an external reference that only candidates name
    (``geometry.candidate_externals``: a ``ref`` parameter choosing ``${CAD}/other.stl``) reads
    other files than for an earlier trial of the study, or a file below the geometry's root that
    only candidates reach (``geometry.candidate_files``: ``cad/other.stl``) is another; then add
    what it read to ``read``, by reference (a file by ``./`` and its path): the first trial that
    read it and the files' content."""
    where = f"trial {number}: {trial_directory(number)}/summary.json"
    if _get(summary, "geometry", "status") != "done":  # not made: its references read nothing
        return
    contents = _contents(_get(summary, "geometry", "candidate_externals"))
    added = _get(summary, "geometry", "candidate_files")
    if not isinstance(contents, dict) or not isinstance(added, Mapping):
        raise OptimizationError(f"{where} does not say what its candidate's own references read")
    # a file below the geometry's root, by its path there: no external reference names one so
    found = {**contents, **{f"{_LOCAL}{path}": sha256 for path, sha256 in added.items()}}
    for ref, content in found.items():
        if ref in read and read[ref][1] != content:
            raise OptimizationError(
                f"{where}: {ref.removeprefix(_LOCAL)} "
                f"{'is another file' if ref.startswith(_LOCAL) else 'reads other files'} than "
                f"for trial {read[ref][0]}, so the two trials did not evaluate one geometry"
            )
    for ref, content in found.items():
        read.setdefault(ref, (number, content))


_LOCAL = "./"
"""What the keys of the files below the geometry's root start with in what candidates read."""
