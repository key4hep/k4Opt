"""Internal: an evaluator implementation bound to a problem, and the instance of an evaluation.

The session binds an implementation by what its class declares (:class:`_Declared`), read without
creating it or running its code (:func:`~k4opt.evaluation.check_class`). Every request is made from
that, in the session's own process. An instance is created only where an evaluation runs (the
session's process, or a worker that loaded the implementation again), once per evaluation, right
before its ``evaluate()`` (:func:`_instance`), and must declare what the class declared when the
session bound it. One process runs many evaluations, so none may leave values on the class
(:func:`check_kept_nothing`).
"""

from __future__ import annotations

import traceback
from collections.abc import Mapping, MutableMapping, MutableSequence, MutableSet
from copy import deepcopy
from dataclasses import dataclass

from k4opt.evaluation import (
    CandidateRejected,
    Declaration,
    EvaluationContractError,
    EvaluatorProtocol,
    Verdict,
    declared_artifacts,
    declared_collections,
)
from k4opt.evaluation.declaration import DECLARED
from k4opt.problem.models import EvaluatorSpec
from k4opt.usercode import raised


def _stage(evaluator: object) -> str | None:
    """The pipeline stage an evaluator class reads, ``None`` if it reads none."""
    stage: str | None = getattr(evaluator, "stage", None)
    return stage


@dataclass(frozen=True, slots=True)
class _Declared:
    """What an implementation's class declares: the session records the class as the code that
    runs, and its ``declaration`` as what the implementation declares (the stage and metrics
    decide what each evaluator reads and measures, the artifacts and roles what its results are
    checked against and what it reads); the settings and collections (their defaults included)
    make the request it gets, which must not change from one candidate to the next, and
    ``artifacts`` say what each file holds. Only the declaration is plain data a record keeps: the
    rest is this process's alone."""

    cls: type[EvaluatorProtocol]
    declaration: Declaration
    settings: Mapping[str, object]
    collections: Mapping[str, object]
    artifacts: Mapping[str, str] | None


def _declared(cls: object) -> _Declared:
    """What the class ``cls`` declares, read without creating it or running its code;
    :class:`EvaluationContractError` for a class that is no evaluator."""
    declaration = Declaration.of(cls)  # checks the class first
    assert isinstance(cls, type)
    return _Declared(
        cls,
        declaration,
        # a copy all through: an instance that changes a nested default changes its class's, and
        # the next request would hold the changed one unnoticed
        deepcopy(dict(getattr(cls, "settings", None) or {})),
        declared_collections(cls),
        declared_artifacts(cls),
    )


def _identity(declared: _Declared) -> dict[str, object]:
    """What a class declares, by what an error calls it, in the order it says it."""
    declaration = declared.declaration
    return {
        "class": declared.cls,
        "name": declaration.name,
        "version": declaration.version,
        "stage": declaration.stage,
        "settings": declared.settings,
        "collections": declared.collections,
        "metrics": declaration.metrics,
        "artifacts": declared.artifacts,
        "roles": declaration.roles,
    }


@dataclass(frozen=True, slots=True)
class _Bound:
    """A binding of the problem, resolved once, when the session bound it: its entry, what the
    class given for it declared, and what follows from both for every candidate."""

    entry: EvaluatorSpec
    declared: _Declared
    # the class's declaration, with the metrics the settings of the entry add (metrics_for): what
    # the record says
    declaration: Declaration
    collections: Mapping[str, str]  # the collection each role reads, defaults included

    @property
    def implementation(self) -> type[EvaluatorProtocol]:
        return self.declared.cls


def _instance(bound: _Bound) -> EvaluatorProtocol:
    """The one new instance of an evaluation; :class:`EvaluationContractError` if it cannot be
    created, sets a declaration of its own, or its class declares otherwise than when the
    session bound it (its ``__init__`` changed a default, say)."""
    cls = bound.implementation
    label = cls.__qualname__
    try:
        evaluator = cls()
    except CandidateRejected as exc:
        raise EvaluationContractError(
            f"evaluator {bound.entry.binding!r}: creating {label}() rejected the candidate "
            f"({exc}); a candidate is rejected in check() alone, before anything of it runs"
        ) from exc
    except (Exception, Verdict) as exc:
        traceback.print_exc()  # goes where the evaluator prints
        raise EvaluationContractError(
            f"evaluator {bound.entry.binding!r}: creating {label}() failed: {raised(exc, cls)}"
        ) from exc
    own = [name for name in DECLARED if name in getattr(evaluator, "__dict__", {})]
    if own:
        raise EvaluationContractError(
            f"evaluator {bound.entry.binding!r}: an instance of {label} sets {', '.join(own)} "
            "itself; declare them on the class, where k4opt reads them before any instance exists"
        )
    _check_unchanged(bound)
    return evaluator


def _check_unchanged(bound: _Bound) -> None:
    """Raise :class:`EvaluationContractError` if the class of ``bound`` declares otherwise than
    when the session bound it: an instance that changed a nested default changed its class's, and
    later requests would be made from what it changed."""
    cls = bound.implementation
    new, old = _identity(_declared(cls)), _identity(bound.declared)
    changed = [f"{key} {new[key]!r}, not {old[key]!r}" for key in old if new[key] != old[key]]
    if changed:
        raise EvaluationContractError(
            f"evaluator {bound.entry.binding!r}: {cls.__qualname__} now declares "
            f"{'; '.join(changed)}; what a class declares must not change once the session bound it"
        )


def held_by_class(cls: type) -> dict[tuple[type, str], str]:
    """What each list, dict or set on the class ``cls`` or a base of it holds, by the class it is
    on (a base may have the same name) and its attribute, as text: what every evaluation in one
    process shares. Not what the class declares, which :func:`_check_unchanged` compares."""
    return {
        (owner, name): repr(value)
        for owner in cls.__mro__
        for name, value in vars(owner).items()
        if isinstance(value, (MutableSequence, MutableMapping, MutableSet))
        and name not in DECLARED
        and not name.startswith("__")
    }


def check_kept_nothing(bound: _Bound, before: Mapping[tuple[type, str], str]) -> None:
    """Raise :class:`EvaluationContractError` if an evaluation, its ``__init__`` or its
    ``evaluate()``, changed, replaced or removed a list, dict or set of its class, which held
    ``before`` (:func:`held_by_class`): the next one would find the values of this one in it."""
    now = held_by_class(bound.implementation)
    changed = [
        f"{owner.__qualname__}.{name}"
        for owner, name in {**before, **now}
        if now.get((owner, name)) != before.get((owner, name))
    ]
    if changed:
        raise EvaluationContractError(
            f"evaluator {bound.entry.binding!r}: an evaluation changed {', '.join(changed)}, "
            "which belongs to the class, so the values of one candidate would count for the next; "
            "create it in evaluate() instead"
        )
