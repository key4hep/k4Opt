"""Internal: the ``evaluators`` of a problem document, parsed: each binding of an implementation,
keyed by its name in the problem, with its settings and collections, the samples it measures and the
roles of a combined evaluator."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from functools import cache
from graphlib import CycleError
from pathlib import Path
from typing import Any

from k4opt.frozen import Json
from k4opt.problem._fields import (
    _choice,
    _fail,
    _mapping,
    _seconds,
    _sequence,
    _show,
    _text,
)
from k4opt.problem._reads import ClassUnusableError, Read, StageUnknownError, reads_of
from k4opt.problem.models import (
    EvaluatorSpec,
    Reference,
    freeze,
)
from k4opt.problem.plan import RESERVED_NAMES, evaluations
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
    "inputs",
    "required",
    "timeout",
    "data",
)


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


def _evaluators(
    raw: object, samples: list[str], root: Path | None = None
) -> tuple[EvaluatorSpec, ...]:
    """The ``evaluators``, a mapping from each binding's name (what tasks, records and metrics
    call it) to the implementation it binds and how: the stage it reads and the samples it
    measures, or the candidate if it reads none. The implementation's name, version and contract
    are its class's, never repeated here (an expected ``version`` may be given). The stage is taken
    from the text of the class, if the workspace ``root`` is given, unless the entry says it."""
    m = _mapping(raw, "evaluators", tuple(raw) if isinstance(raw, Mapping) else ())
    if not m:
        raise _fail("evaluators", "must bind at least one evaluator")
    evaluators: list[EvaluatorSpec] = []
    for binding, item in m.items():
        path = f"evaluators.{binding}"
        _name(binding, "evaluators")
        if binding in RESERVED_NAMES:
            reserved = ", ".join(RESERVED_NAMES)
            raise _fail(path, f"{binding!r} names a step k4opt runs itself; reserved: {reserved}")
        evaluators.append(_binding(binding, item, path, samples, root))
    for entry in evaluators:  # once all are known: a role may read a later one
        _check_roles(entry, f"evaluators.{entry.binding}.inputs", evaluators, samples)
    try:
        evaluations(samples, evaluators)
    except CycleError as exc:
        circle = " -> ".join(reversed(exc.args[1]))  # each reads the next
        raise _fail("evaluators", f"evaluators read each other in a circle: {circle}") from None
    return tuple(evaluators)


def _binding(
    binding: str, raw: object, path: str, samples: list[str], root: Path | None
) -> EvaluatorSpec:
    m = _mapping(raw, path, _KEYS)
    implementation = (
        _implementation(m["implementation"], f"{path}.implementation")
        if "implementation" in m
        else None
    )

    @cache
    def reads() -> Mapping[str, Read]:  # only for an entry that does not say it
        if implementation is None or root is None:
            return {}
        return _reads(implementation, root, path, "inputs" in m)

    if "inputs" in m:
        others = [key for key in ("stage", "samples") if key in m]
        if others:
            raise _fail(
                path,
                f"an evaluator with inputs: measures the candidate, so it takes no "
                f"{', '.join(others)}; its inputs name what it reads",
            )
    settings = _settings(m["settings"], f"{path}.settings") if "settings" in m else {}
    if "stage" not in m and "inputs" not in m:
        stage = _own_stage(reads(), path)
    elif m.get("stage") is not None:
        stage = _choice(m["stage"], f"{path}.stage", STAGE_TYPES)
    else:
        stage = None
    return EvaluatorSpec(
        binding,
        settings=settings,
        stage=stage,
        collections=(
            _collections(m["collections"], f"{path}.collections") if "collections" in m else {}
        ),
        samples=_measured(m, path, stage, samples, root is not None),
        roles=_roles(m["inputs"], f"{path}.inputs", reads) if "inputs" in m else {},
        required=_required(m["required"], f"{path}.required") if "required" in m else False,
        timeout=_seconds(m["timeout"], f"{path}.timeout") if "timeout" in m else None,
        implementation=implementation,
        version=_text(m["version"], f"{path}.version") if "version" in m else None,
        data=_data(m["data"], f"{path}.data") if "data" in m else {},
    )


def _reads(implementation: str, root: Path, path: str, combined: bool) -> Mapping[str, Read]:
    """The inputs of the class of ``implementation`` that read events or results, by name.
    ``combined``: whether the entry has ``inputs:``, where the stages are said then."""
    try:
        found = reads_of(implementation, root)
    except ClassUnusableError as exc:
        raise _fail(f"{path}.implementation", str(exc)) from None
    except StageUnknownError as exc:
        fix = (
            "Add it to each input that reads events, such as {sample: NAME, stage: simulation}"
            if combined
            else "Add it here, such as stage: simulation, or stage: null if it reads none"
        )
        raise _fail(
            f"{path}.implementation",
            f"k4opt cannot tell which stage {implementation} reads: {exc}. {fix}",
        ) from None
    for name, read in found.items():
        if read.stage is not None and read.stage not in STAGE_TYPES:
            raise _fail(
                f"{path}.implementation",
                f"{name} of {implementation} reads {read.stage!r}, which is no stage; there are "
                f"{', '.join(STAGE_TYPES)}",
            )
    return found


def _own_stage(reads: Mapping[str, Read], path: str) -> str | None:
    """The stage of the sample that an evaluator with the inputs ``reads`` measures; ``None`` if
    it reads nothing."""
    if not reads:
        return None
    (stage, many), *others = reads.values()
    if stage is None or many or others:
        raise _fail(
            path,
            f"its class has the inputs {', '.join(reads)}; say what each reads under inputs:",
        )
    return stage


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
    (``self.data[name]``): a file or a directory, written as a reconstruction's ``data`` is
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


def _roles(
    raw: object, path: str, reads: Callable[[], Mapping[str, Read]]
) -> dict[str, tuple[Reference, ...]]:
    """The items each role of a combined evaluator reads, by role: each role is given one
    reference, ``{sample, evaluator}`` (an evaluation), ``{evaluator}`` (one of the candidate) or
    ``{sample}`` (the file of the stage that its class ``reads`` there, unless ``stage`` says it),
    with ``samples:`` for one such item per sample, or a list of references."""
    m = _mapping(raw, path, tuple(raw) if isinstance(raw, Mapping) else ())
    if not m:
        raise _fail(
            path, "must name at least one input; leave it out if the evaluator reads nothing"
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
            for item in _references(reference, at, role, reads):
                if item in items:
                    raise _fail(
                        at,
                        f"{item.label} is given twice to this input, so the evaluator would read "
                        "it twice; give it once",
                    )
                items.append(item)
        roles[role] = tuple(items)
    return roles


def _references(
    raw: object, path: str, role: str, reads: Callable[[], Mapping[str, Read]]
) -> list[Reference]:
    """The items one reference of ``role`` stands for: one per sample it names."""
    m = dict(_mapping(raw, path, _REFERENCE_KEYS))
    if "evaluator" in m and "stage" in m:
        raise _fail(path, "takes either evaluator: (its results) or stage: (its events), not both")
    if "evaluator" not in m and "stage" not in m:
        inputs = reads()
        if not inputs:
            raise _fail(path, "say what it reads: evaluator: (its results) or stage: (its events)")
        if role not in inputs:
            raise _fail(
                path,
                f"k4opt finds no input {role!r} in the text of its class, only "
                f"{', '.join(inputs)}; correct the name, or add evaluator: or stage:",
            )
        read = inputs[role]
        if read.stage is None:
            raise _fail(path, "add evaluator:, the name of the evaluator whose results it reads")
        m["stage"] = read.stage
    named = [key for key in ("sample", "samples") if key in m]
    if len(named) == 2 or ("stage" in m and not named):
        raise _fail(path, "needs exactly one of 'sample' and 'samples'")
    samples: list[str | None]
    if not named:
        samples = [None]  # the candidate
    elif "sample" in m:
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
    by a binding that measures it, or of the candidate by one that measures no sample; the stage
    of a stage item is checked with the samples (:func:`_check_pipeline`)."""
    measures = {other.binding: other.samples for other in evaluators}
    for role, items in entry.roles.items():
        for item in items:
            where = f"{path}.{role}"
            if item.sample is not None and item.sample not in samples:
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
            if item.sample is None and measured:
                raise _fail(
                    where,
                    f"evaluator {item.evaluator!r} measures {', '.join(measured)}; name one with "
                    "sample:, or several with samples:",
                )
            if item.sample is not None and not measured:
                raise _fail(
                    where,
                    f"evaluator {item.evaluator!r} measures the candidate, not a sample; remove "
                    "sample: or samples:",
                )
            if item.sample is not None and item.sample not in measured:
                raise _fail(
                    where,
                    f"evaluator {item.evaluator!r} does not measure {item.sample!r}; it measures "
                    f"{', '.join(measured)}",
                )


def _measured(
    m: Mapping[str, Any], path: str, stage: str | None, samples: list[str], looked: bool
) -> tuple[str, ...]:
    """The samples an evaluator entry measures: those it lists, the problem's only sample if it
    lists none, and none if it reads no stage (it measures the candidate). ``looked`` is whether
    the stage of an entry that does not say it was looked for in its class."""
    if "samples" in m:
        where = f"{path}.samples"
        if stage is None:
            if looked and "stage" not in m and "implementation" not in m:
                raise _fail(
                    path,
                    "say which class measures it, implementation: FILE.py:Class, or, if "
                    "--evaluator gives the class, which stage it reads, such as stage: simulation",
                )
            if looked and "stage" not in m:
                raise _fail(
                    where,
                    "k4opt finds no Events in the text of its class; add stage:, such as stage: "
                    "simulation, if it reads events, or remove samples:",
                )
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
