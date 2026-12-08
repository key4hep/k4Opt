"""What the command lines that evaluate candidates share (``k4opt evaluate``, ``k4opt optimize``,
both of the optimization component, which reads the studies they run): the evaluator class of a
binding (``--evaluator``), and where the tasks run (``--on``, ``--workers``, ``--jobs``). The
execution component registers no command of its own."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from typing import Literal

from k4opt.evaluation import EvaluationContractError, EvaluatorProtocol, load_evaluator
from k4opt.execution._where import Workers
from k4opt.execution.batch import Batch
from k4opt.execution.errors import RunError


def evaluator_reference(text: str) -> tuple[str, str]:
    """``--evaluator BINDING=FILE.py:Class``, as it is written: the binding and the reference of
    its class. Nothing is loaded while the arguments are read: the file is executed by
    :func:`given_classes`, once the command runs where its software is."""
    binding, equals, reference = text.partition("=")
    if not equals or not binding or not reference:
        raise argparse.ArgumentTypeError(f"{text!r}: expected BINDING=FILE.py:Class")
    return binding, reference


def given_classes(given: Sequence[tuple[str, str]]) -> dict[str, type[EvaluatorProtocol]]:
    """The classes ``--evaluator`` gave, by binding, each loaded (its file is executed) by
    :func:`~k4opt.evaluation.load_evaluator`, a path relative to the current directory;
    :class:`EvaluationContractError` for a binding given twice, whose class would otherwise be
    the last one given."""
    classes: dict[str, type[EvaluatorProtocol]] = {}
    for binding, reference in given:
        if binding in classes:
            raise EvaluationContractError(f"--evaluator: {binding!r} is given twice")
        classes[binding] = load_evaluator(reference)
    return classes


def add_placement(parser: argparse.ArgumentParser, local: str) -> None:
    """The options that say where the tasks of ``parser``'s command run; ``local`` says what
    ``--workers`` is without one."""
    parser.add_argument(
        "--on",
        metavar="PROFILE",
        help=(
            "the execution profile the tasks run on (~/.config/k4opt/profiles.yaml): 'local', "
            "this machine (default), or one of the file's, such as a batch system. It is not "
            "part of the study: the same study gives the same records on every profile"
        ),
    )
    parser.add_argument(
        "--workers",
        type=workers,
        metavar="N|auto|inline",
        help=(
            "on this machine, run up to N tasks at once, in worker processes; 'auto': one per "
            f"usable core; 'inline': in this process, one after another ({local})"
        ),
    )
    parser.add_argument(
        "--jobs",
        type=jobs,
        metavar="N",
        help="on a batch profile, submit up to N jobs at once (default: the profile's jobs)",
    )


def placed(args: argparse.Namespace, default: int | Literal["auto", "inline"]) -> Workers:
    """Where the tasks of the command ``args`` was read for run: its profile (``--on``), with
    ``--workers`` or ``--jobs``; ``default`` is the workers of this machine when nothing says.

    For a batch profile, this process first becomes the same command run in the environment the
    profile's recipe makes (:mod:`k4opt.execution._restart`), unless it is that already: it
    returns only in that process. Raises :class:`~k4opt.execution.profiles.ProfileError` for a
    profile that is not there or options that do not fit it, and
    :class:`~k4opt.execution.RunError` for a profile whose directory the machines of its batch
    system would not see."""
    from k4opt.execution import _restart
    from k4opt.execution.profiles import profile_named, profiles_file, resolve

    where = resolve(args.on, workers=args.workers, jobs=args.jobs, default=default)
    if isinstance(where, Batch):
        unseen = where.jobs.unreachable([where.directory])
        if unseen:
            raise RunError("; ".join(unseen))
        _restart.restart(profile_named(args.on), args.argv, profiles_file())
    return where


def jobs(text: str) -> int:
    """``--jobs``: a positive number of jobs."""
    try:
        number = int(text)
    except ValueError:
        number = 0
    if number < 1:
        raise argparse.ArgumentTypeError(f"expected a positive number of jobs, got {text!r}")
    return number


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
