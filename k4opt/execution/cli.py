"""Argument types of the command lines that evaluate candidates (``k4opt evaluate``,
``k4opt optimize``, both of the optimization component, which reads the studies they run): the
evaluator class of a binding (``--evaluator``) and the number of workers (``--workers``). The
execution component registers no command of its own."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from k4opt.errors import K4OptError
from k4opt.evaluation import EvaluationContractError, EvaluatorProtocol, load_evaluator


def evaluator_class(text: str) -> tuple[str, type[EvaluatorProtocol]]:
    """``--evaluator BINDING=FILE.py:Class``: the class of a binding whose entry names no
    implementation, loaded (the file is executed) by :func:`~k4opt.evaluation.load_evaluator`,
    a path relative to the current directory."""
    binding, equals, reference = text.partition("=")
    if not equals or not binding or not reference:
        raise argparse.ArgumentTypeError(f"{text!r}: expected BINDING=FILE.py:Class")
    try:
        return binding, load_evaluator(reference)
    except K4OptError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def given_classes(
    given: Sequence[tuple[str, type[EvaluatorProtocol]]],
) -> dict[str, type[EvaluatorProtocol]]:
    """The classes ``--evaluator`` gave, by binding; :class:`EvaluationContractError` for a
    binding given twice, whose class would otherwise be the last one given."""
    classes: dict[str, type[EvaluatorProtocol]] = {}
    for binding, cls in given:
        if binding in classes:
            raise EvaluationContractError(f"--evaluator: {binding!r} is given twice")
        classes[binding] = cls
    return classes


def workers(text: str) -> int | str:
    """``--workers``: a number (checked by the session), ``auto`` or ``inline``; the type of the
    option of every command that evaluates candidates."""
    if text in ("auto", "inline"):
        return text
    try:
        return int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"expected a number of workers, auto or inline, got {text!r}"
        ) from None
