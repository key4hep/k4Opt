"""Internal: the ``evaluators`` of a problem document, parsed: each binding of an implementation,
keyed by its name in the problem, with its settings and collections, the samples it measures (with
settings of their own) and the roles of a combined evaluator."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from k4opt.frozen import Json, thaw
from k4opt.problem._fields import (
    _choice,
    _fail,
    _mapping,
    _seconds,
    _sequence,
    _show,
    _text,
)
from k4opt.problem.models import (
    EvaluatorSpec,
    Reference,
    freeze,
)
from k4opt.problem.plan import RESERVED_NAMES
from k4opt.problem.stages import STAGE_TYPES
from k4opt.workspace import check_reference

_EVALUATOR_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_KEYS = (
    "implementation",
    "version",
    "stage",
    "samples",
    "collections",
    "settings",
    "roles",
    "required",
    "timeout",
    "data",
)
_OWN = ("settings", "collections")  # what a sample of a binding may give of its own


def is_binding_name(name: str) -> bool:
    """Whether ``name`` can be the name of a binding, unless it is one of ``RESERVED_NAMES``."""
    return _EVALUATOR_NAME.fullmatch(name) is not None


def _name(value: object, path: str) -> str:
    """A binding's name: letters, digits, ``.``, ``_`` and ``-``."""
    name = _text(value, path)
    if not is_binding_name(name):
        raise _fail(
            path,
            f"{_show(name)} must start with a letter or digit and hold only letters, digits, '.', "
            "'_' and '-'",
        )
    return name


def _evaluators(raw: object, samples: list[str]) -> tuple[EvaluatorSpec, ...]:
    """The ``evaluators``, a mapping from each binding's name (what tasks, records and metrics
    call it) to the implementation it binds and how: the stage it reads, the samples it measures
    (a list, or a mapping from each sample to settings and collections of its own, merged key by
    key over the binding's), or the candidate if it reads none. A binding measuring samples with
    settings of their own is one entry per such sample; the implementation's name, version and
    contract are its class's, never repeated here (an expected ``version`` may be given)."""
    m = _mapping(raw, "evaluators", tuple(raw) if isinstance(raw, Mapping) else ())
    if not m:
        raise _fail("evaluators", "must bind at least one evaluator")
    evaluators: list[EvaluatorSpec] = []
    folded: dict[str, str] = {}  # run directories may be on a file system that folds case
    for binding, item in m.items():
        path = f"evaluators.{binding}"
        _name(binding, "evaluators")
        if binding in RESERVED_NAMES:
            reserved = ", ".join(RESERVED_NAMES)
            raise _fail(path, f"{binding!r} names a step k4opt runs itself; reserved: {reserved}")
        if binding.casefold() in folded:
            raise _fail(
                path,
                f"{binding!r} differs only in case from {folded[binding.casefold()]!r}, which run "
                "directories may not tell apart",
            )
        folded[binding.casefold()] = binding
        evaluators += _binding(binding, item, path, samples)
    for entry in evaluators:  # once all are known: a role may read a later one
        _check_roles(entry, f"evaluators.{entry.binding}.roles", evaluators, samples)
    return tuple(evaluators)


def _binding(binding: str, raw: object, path: str, samples: list[str]) -> list[EvaluatorSpec]:
    """The entries of one binding: one, or one per sample that has settings of its own."""
    m = _mapping(raw, path, _KEYS)
    if "roles" in m:
        others = [key for key in ("stage", "samples") if key in m]
        if others:
            raise _fail(
                path,
                f"a combined evaluator (roles:) reads no stage of its own, so it takes no "
                f"{', '.join(others)}; its roles name what it reads",
            )
    settings = _settings(m.get("settings"), f"{path}.settings") if "settings" in m else {}
    stage = _choice(m["stage"], f"{path}.stage", STAGE_TYPES) if "stage" in m else None
    collections = (
        _collections(m["collections"], f"{path}.collections") if "collections" in m else {}
    )
    version = _text(m["version"], f"{path}.version") if "version" in m else None
    roles = _roles(m["roles"], f"{path}.roles") if "roles" in m else {}
    required = _required(m["required"], f"{path}.required") if "required" in m else False
    timeout = _seconds(m["timeout"], f"{path}.timeout") if "timeout" in m else None
    data = _data(m["data"], f"{path}.data") if "data" in m else {}
    implementation = (
        _implementation(m["implementation"], f"{path}.implementation")
        if "implementation" in m
        else None
    )

    def entry(
        measured: tuple[str, ...], own: Mapping[str, Json], named: Mapping[str, str]
    ) -> EvaluatorSpec:
        return EvaluatorSpec(
            binding,
            settings=own,
            stage=stage,
            collections=named,
            samples=measured,
            roles=roles,
            required=required,
            timeout=timeout,
            implementation=implementation,
            version=version,
            data=data,
        )

    if not isinstance(m.get("samples"), Mapping):
        return [entry(_measured(m, path, stage, samples), settings, collections)]
    # settings or collections of their own: one entry per distinct pair, its samples in order
    where = f"{path}.samples"
    if stage is None:
        raise _fail(where, "an evaluator measures samples at the stage it reads; add that stage")
    given = _mapping(m["samples"], where, tuple(m["samples"]))
    if not given:
        raise _fail(where, "must name at least one sample")
    groups: dict[str, tuple[list[str], dict[str, Json], dict[str, str]]] = {}
    for sample, raw_own in given.items():
        at = f"{where}.{sample}"
        if sample not in samples:
            known = f"its samples are {', '.join(samples)}" if samples else "it has none"
            raise _fail(at, f"the problem has no sample {sample!r}; {known}")
        own = _mapping({} if raw_own is None else raw_own, at, _OWN)
        merged = settings | (
            _settings(own["settings"], f"{at}.settings") if "settings" in own else {}
        )
        names = collections | (
            _collections(own["collections"], f"{at}.collections") if "collections" in own else {}
        )
        key = json.dumps([thaw(merged), names], sort_keys=True)
        groups.setdefault(key, ([], merged, names))[0].append(sample)
    return [entry(tuple(found), own, named) for found, own, named in groups.values()]


def _settings(raw: object, path: str) -> dict[str, Json]:
    if not isinstance(raw, Mapping):
        raise _fail(path, f"must be a mapping, got {type(raw).__name__}")
    frozen = freeze(raw, path)
    assert isinstance(frozen, Mapping)
    return dict(frozen)


def _collections(raw: object, path: str) -> dict[str, str]:
    roles = _mapping(raw, path, tuple(raw) if isinstance(raw, Mapping) else ())
    return {role: _text(name, f"{path}.{role}") for role, name in roles.items()}


_DATA_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _data(raw: object, path: str) -> dict[str, str]:
    """The files an evaluator reads beyond the stages it is given, by the name it reads each under
    (``request.data[name]``): a file or a directory, written as a reconstruction's ``data`` is
    (relative to the workspace root, absolute, ``~`` or ``$VARIABLE``)."""
    named = _mapping(raw, path, tuple(raw) if isinstance(raw, Mapping) else ())
    found = {}
    for name, value in named.items():
        if not isinstance(name, str) or not _DATA_NAME.fullmatch(name):
            raise _fail(path, f"{_show(name)} must be a name: letters, digits and '_'")
        text = _text(value, f"{path}.{name}")
        why = check_reference(text, external=True)
        if why is not None:
            raise _fail(f"{path}.{name}", why)
        found[name] = text
    return found


_MODULE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*")


def _implementation(value: object, path: str) -> str:
    """Where an evaluator's class is: ``FILE.py:Class``, a file of the workspace (relative to its
    root), or ``package.module:Class``, imported as Python imports it. Read, never imported."""
    reference = _text(value, path)
    where, colon, attribute = reference.rpartition(":")
    if not colon or not where or not attribute.isidentifier():
        raise _fail(path, f"{_show(reference)}: expected FILE.py:Class or package.module:Class")
    if where.endswith(".py") or "/" in where:
        problem = check_reference(where, external=False)
        if problem is not None:
            raise _fail(path, f"{_show(where)} {problem}")
    elif not _MODULE.fullmatch(where):
        raise _fail(path, f"{_show(where)} is neither a .py file nor a module name")
    return reference


def _required(value: object, path: str) -> bool:
    """``required: true``, the one value it takes: an evaluator is required already when an
    objective or a constraint, or a required evaluator, reads it, and a diagnostic otherwise."""
    if value is not True:
        raise _fail(
            path,
            f"must be true, got {_show(value)}; an evaluator that no objective, constraint or "
            "required evaluator reads is a diagnostic without it",
        )
    return True


_REFERENCE_KEYS = ("sample", "samples", "evaluator", "stage")


def _roles(raw: object, path: str) -> dict[str, tuple[Reference, ...]]:
    """The items each role of a combined evaluator reads, by role: each role is given one
    reference, ``{sample, evaluator}`` (an evaluation) or ``{sample, stage}`` (a stage's file),
    with ``samples:`` for one such item per sample, or a list of references."""
    m = _mapping(raw, path, tuple(raw) if isinstance(raw, Mapping) else ())
    if not m:
        raise _fail(
            path, "must name at least one role; an evaluator without roles measures the candidate"
        )
    roles: dict[str, tuple[Reference, ...]] = {}
    for role, value in m.items():
        where = f"{path}.{role}"
        _text(role, path)
        given = value if isinstance(value, (list, tuple)) else [value]
        if not given:
            raise _fail(where, "must reference at least one evaluation or stage")
        items: list[Reference] = []
        for index, reference in enumerate(given):
            at = f"{where}[{index}]" if isinstance(value, (list, tuple)) else where
            for item in _references(reference, at):
                if item in items:
                    raise _fail(
                        at,
                        f"{item.label} is given twice in this role, so the evaluator would read "
                        "it twice; give it once",
                    )
                items.append(item)
        roles[role] = tuple(items)
    return roles


def _references(raw: object, path: str) -> list[Reference]:
    """The items one reference of a role stands for: one per sample it names."""
    m = _mapping(raw, path, _REFERENCE_KEYS)
    if ("sample" in m) == ("samples" in m):
        raise _fail(path, "needs exactly one of 'sample' and 'samples'")
    if ("evaluator" in m) == ("stage" in m):
        raise _fail(
            path, "needs exactly one of 'evaluator' (its evaluation) and 'stage' (its file)"
        )
    if "sample" in m:
        samples = [_text(m["sample"], f"{path}.sample")]
    else:
        listed = _sequence(m["samples"], f"{path}.samples")
        if not listed:
            raise _fail(f"{path}.samples", "must list at least one sample")
        samples = [_text(s, f"{path}.samples[{i}]") for i, s in enumerate(listed)]
    if "evaluator" in m:
        evaluator = _text(m["evaluator"], f"{path}.evaluator")
        return [Reference(sample, evaluator=evaluator) for sample in samples]
    stage = _choice(m["stage"], f"{path}.stage", STAGE_TYPES)
    return [Reference(sample, stage=stage) for sample in samples]


def _check_roles(
    entry: EvaluatorSpec, path: str, evaluators: list[EvaluatorSpec], samples: list[str]
) -> None:
    """Each item a role of ``entry`` reads is of a sample of the problem, and an evaluation of it
    by a binding that measures it; the stage of a stage item is checked with the samples
    (:func:`_check_pipeline`)."""
    measures: dict[str, list[str]] = {}
    for other in evaluators:
        measures.setdefault(other.binding, []).extend(other.samples)
    for role, items in entry.roles.items():
        for item in items:
            where = f"{path}.{role}"
            if item.sample not in samples:
                known = f"its samples are {', '.join(samples)}" if samples else "it has none"
                raise _fail(where, f"the problem has no sample {item.sample!r}; {known}")
            if item.evaluator is None:
                continue
            if item.evaluator not in measures:
                raise _fail(
                    where,
                    f"the problem has no evaluator {item.evaluator!r}; its evaluators are "
                    f"{', '.join(measures)}",
                )
            measured = measures[item.evaluator]
            if not measured:
                raise _fail(
                    where,
                    f"{item.evaluator!r} measures the candidate, not a sample; chained combined "
                    "evaluators are not supported yet",
                )
            if item.sample not in measured:
                raise _fail(
                    where,
                    f"evaluator {item.evaluator!r} does not measure {item.sample!r}; it measures "
                    f"{', '.join(measured)}",
                )


def _measured(
    m: Mapping[str, Any], path: str, stage: str | None, samples: list[str]
) -> tuple[str, ...]:
    """The samples an evaluator entry measures: those it lists, the problem's only sample if it
    lists none, and none if it reads no stage (it measures the candidate)."""
    if "samples" in m:
        where = f"{path}.samples"
        if stage is None:
            raise _fail(
                where,
                "an evaluator measures samples at the stage it reads; add that stage, or remove "
                "samples to measure the candidate",
            )
        items = _sequence(m["samples"], where)
        if not items:
            raise _fail(where, "must list at least one sample")
        for index, item in enumerate(items):
            at = f"{where}[{index}]"
            sample = _text(item, at)
            if sample not in samples:
                known = f"its samples are {', '.join(samples)}" if samples else "it has none"
                raise _fail(at, f"the problem has no sample {sample!r}; {known}")
            if sample in items[:index]:
                raise _fail(at, f"{sample!r} is listed twice")
        return tuple(items)
    if stage is None:
        return ()
    if len(samples) == 1:
        return (samples[0],)
    if not samples:
        raise _fail(path, f"it reads the {stage} stage of a sample, but the problem has no samples")
    raise _fail(
        path,
        f"the problem has the samples {', '.join(samples)}; add samples: with those this "
        "evaluator measures",
    )
