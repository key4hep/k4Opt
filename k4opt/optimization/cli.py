"""Command-line interface of the optimization component: ``k4opt optimize``, ``k4opt explain``
and ``k4opt study``.

    k4opt optimize FILE --output DIR [--trials N] [--evaluator FILE.py:Class ...] [--resume]
        [--reuse DIR] [--workers N|auto|inline] [--observe files|libraries|none]
        [--strategy optuna|grid|FILE.py:Class] [--strategy-settings FILE] [--grid NAME=V1,...]
        [--seed S] [--fix NAME=VALUE]
    k4opt explain FILE [--trials N] [--strategy ...] [--strategy-settings FILE] [--grid ...]
        [--seed S] [--fix NAME=VALUE]
    k4opt study show DIR
    k4opt study trial DIR NUMBER
    k4opt study export DIR --format {csv,json} [--output FILE]

FILE is a study file (``k4opt.study/v1alpha1``: :func:`k4opt.optimization.load_study`) or a
problem file, which is then a flat study of the strategy flags (:func:`study_of`); with a study
file those flags are refused, since the file says how it is optimized. Thin wrappers over
:func:`k4opt.optimization.optimize` and :func:`k4opt.optimization.load_results`; :func:`register`
plugs them into the top-level ``k4opt`` command (:mod:`k4opt.cli`). ``optimize`` exits 0 when the
study has as many trials as asked for in all (or its strategy has nothing more to propose),
whatever its candidates' statuses, and 1 when the study cannot start or resume, a trial stops it,
or it is interrupted; a new study first prints what it will do, as ``k4opt explain`` does, and
the grid of a grid study. ``explain`` reads the files alone (no geometry, no code) and needs no
Key4hep. ``study`` exits 0 once it has printed or exported the study, and 1 when the study cannot
be read; it changes nothing in the study, and an export writes only the data to its output, any
warning to stderr.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, TextIO

from k4opt.errors import ConfigError
from k4opt.evaluation import Scalar, load_evaluator
from k4opt.execution.cli import workers
from k4opt.optimization import (
    OptimizationError,
    StudyResults,
    load_results,
    optimize,
)
from k4opt.optimization._config import is_study, load_study, study_of
from k4opt.optimization._export import FORMATS, export
from k4opt.optimization._grid import grid_values, size
from k4opt.optimization._outline import render_outline
from k4opt.optimization._read import trials_of
from k4opt.optimization._render import Progress, render_study
from k4opt.optimization._scope import StudyScope
from k4opt.optimization._show import render_results, render_trial
from k4opt.optimization._spec import StudySpec
from k4opt.problem import CandidateError, ProblemSpec, read_problem
from k4opt.problem.candidate import parse_candidate
from k4opt.program import OBSERVATIONS
from k4opt.terminal import color, interactive, printable
from k4opt.workspace import find_root
from k4opt.yamlio import compose

_DIRECT = ("strategy", "strategy_settings", "grid", "seed", "fix")


def _study_arguments(parser: argparse.ArgumentParser) -> None:
    """The arguments that say which study: its file, and for a problem file the strategy."""
    parser.add_argument(
        "file",
        metavar="FILE",
        help=(
            "a study file, or a problem file to optimize as a flat study of the flags below; "
            "the paths inside it are relative to its workspace root, never to the current "
            "directory"
        ),
    )
    parser.add_argument(
        "--trials",
        type=int,
        metavar="N",
        help=(
            "how many trials the study has in all once the run ends (a resume finishes the trials "
            "an interrupted session left, and adds new ones up to N); default: the study file's "
            "trials, or a grid's every point"
        ),
    )
    direct = parser.add_argument_group(
        "with a problem file", "how the flat study of a problem file searches; refused with a study"
    )
    direct.add_argument(
        "--strategy",
        metavar="optuna|grid|FILE.py:Class",
        help=(
            "what proposes the candidates: 'optuna' (default for a new study), Optuna's TPE "
            "sampler; 'grid', every combination of the values --grid gives (each choice of a "
            "categorical parameter and each integer of an integer one without), in order; or a "
            "strategy of your own, a class with propose, proposed and tell, as FILE.py:Class "
            "(relative to the current directory) or package.module:Class. A resume left without "
            "it runs the study's own, and a strategy of your own is given again"
        ),
    )
    direct.add_argument(
        "--strategy-settings",
        metavar="FILE",
        help=(
            "the settings of a strategy of your own, a YAML mapping, passed to it by name and "
            "recorded with the study; a file a setting names, as the class says, is relative to "
            "the problem's workspace root, as in a study file. A resume is given the same"
        ),
    )
    direct.add_argument(
        "--grid",
        action="append",
        default=[],
        metavar="NAME=V1,V2,...",
        help=(
            "the values the grid takes for a parameter, e.g. ecal_cell_size=2.5,5,10 "
            "(repeatable); a continuous parameter needs them. With --strategy grid"
        ),
    )
    direct.add_argument(
        "--seed",
        type=int,
        metavar="S",
        help="seed of Optuna's sampler, in [0, 2**32); drawn and recorded without it",
    )
    direct.add_argument(
        "--fix",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help=(
            "give a parameter one value for every trial, which the optimizer then does not "
            "search, e.g. ecal_cell_size=6.0 (repeatable); part of the study: a resume needs the "
            "same"
        ),
    )


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the ``optimize``, ``explain`` and ``study`` commands to the top-level parser."""
    parser = commands.add_parser(
        "optimize",
        help="search the parameters of a problem for its best candidates",
        description=(
            "Run a study: a strategy (Optuna's TPE sampler, a grid, or one of your own) proposes "
            "candidates, and each is evaluated as k4opt evaluate evaluates one, into a trial "
            "directory of the study. Needs the Key4hep environment, and Optuna for its strategy."
        ),
    )
    _study_arguments(parser)
    parser.add_argument(
        "--output",
        required=True,
        metavar="DIR",
        help="the study directory: new or empty for a new study, the study's own with --resume",
    )
    parser.add_argument(
        "--evaluator",
        action="append",
        default=[],
        metavar="FILE.py:Class",
        help=(
            "the class of an evaluator whose entries in the problem name no implementation, as "
            "for k4opt evaluate (repeatable)"
        ),
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help=(
            "continue the study in DIR: the same problem, files, code and optimization, and the "
            "same strategy (a seed the study file leaves out is the one drawn)"
        ),
    )
    parser.add_argument(
        "--reuse",
        action="append",
        default=[],
        metavar="DIR",
        help=(
            "a run or a study whose stages the trials reuse when a stage would be made from the "
            "same things (the same signature) and its output is still there, unchanged "
            "(repeatable); a study reuses its own trials' stages anyway. Not part of the study"
        ),
    )
    parser.add_argument(
        "--workers",
        type=workers,
        default=1,
        metavar="N|auto|inline",
        help=(
            "run the tasks in N worker processes, at most N at once, of one trial and of several; "
            "a simulation with numberOfThreads holds as many. 'auto': as many as the processors "
            "this process may use; 'inline': one task after another in this process, to debug, "
            "where a crash of an evaluator ends the study. It bounds what k4opt starts, not the "
            "memory of each task, and is not part of the study. Default 1: one trial after "
            "another, in one worker"
        ),
    )
    parser.add_argument(
        "--observe",
        choices=OBSERVATIONS,
        default="files",
        help=(
            "how closely the program of each stage is watched as it runs: 'files' (default) "
            "records every file it read, under strace, which another study needs to reuse its "
            "output; 'libraries' only the libraries it loaded; 'none' nothing. Where strace "
            "cannot run, the next level that works is taken, with a warning. It changes no "
            "output and is not part of the study"
        ),
    )
    parser.set_defaults(func=cmd_optimize)
    explain = commands.add_parser(
        "explain",
        help="what a study does, and at most what it runs",
        description=(
            "Print what a new run of a study does, as k4opt optimize does when it starts: its "
            "levels as loops, each with its budget and what picks its best trial, what judges "
            "the top level, and at most how many times each stage and evaluation runs if every "
            "stage succeeds. Reads the files alone: it does not check the geometry, imports no "
            "code, and needs no Key4hep."
        ),
    )
    _study_arguments(explain)
    explain.set_defaults(func=cmd_explain)
    _register_study(commands)


def _register_study(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    group = commands.add_parser(
        "study",
        help="inspect or export the results of a study, without changing it",
        description=(
            "Read a study that k4opt optimize made, as its ledger and records hold it: nothing is "
            "evaluated or written, and the problem, geometry, evaluators and strategy need not "
            "exist any more. Each record is checked against the study and its ledger."
        ),
    )
    actions = group.add_subparsers(dest="action", required=True, metavar="ACTION")

    def action(name: str, help: str, description: str) -> argparse.ArgumentParser:
        parser = actions.add_parser(name, help=help, description=description)
        parser.add_argument(
            "study", metavar="DIR", help="the study directory (--output of optimize)"
        )
        return parser

    show = action(
        "show",
        "what a study optimizes, how its trials ended and its Pareto front",
        "Print the study's parameters, objectives and limits, how many trials ended how, and "
        "the trials on the Pareto front of the feasible valid ones, with their values.",
    )
    show.set_defaults(func=cmd_show)
    trial = action(
        "trial",
        "one trial of a study, with every value as recorded",
        "Print one trial: its status, candidate, objectives with units and uncertainties, "
        "limits with their margins, the times its record holds, its record and its message.",
    )
    trial.add_argument("number", type=int, metavar="NUMBER", help="the trial's number")
    trial.set_defaults(func=cmd_trial)
    exported = action(
        "export",
        "the results of a study as CSV or JSON, for plotting and analysis",
        "Write one CSV row per trial, or the whole study as JSON, every value as recorded "
        "(docs/optimization.md describes both).",
    )
    exported.add_argument("--format", required=True, choices=FORMATS, help="csv or json")
    exported.add_argument(
        "--output",
        metavar="FILE",
        help="a new file outside the study directory; standard output without it",
    )
    exported.set_defaults(func=cmd_export)


def _study(args: argparse.Namespace) -> StudySpec:
    """The study FILE is: a study file, with no strategy flags, or a problem file and the flags."""
    if is_study(args.file):
        given = [f"--{name.replace('_', '-')}" for name in _DIRECT if getattr(args, name)]
        if given:
            raise OptimizationError(
                f"{', '.join(given)}: {args.file} is a study file, which says how it is "
                "optimized; change it there (or start from its problem file)"
            )
        return load_study(args.file)
    spec = read_problem(args.file)
    settings: dict[str, Any] = {}
    if args.strategy_settings is not None:
        settings = _strategy_settings(args.strategy_settings, find_root(args.file))
    if args.grid:
        settings["values"] = _grid(spec, args.grid)
    if args.seed is not None:
        settings["seed"] = args.seed
    fixed = parse_candidate(spec, args.fix, "--fix") if args.fix else None
    return study_of(args.file, strategy=args.strategy, settings=settings, fixed=fixed)


def _planned(study: StudySpec, trials: int | None, out: TextIO) -> int:
    """How many trials a new run of ``study`` has in all, printing the grid of a grid study."""
    total = study.trials if trials is None else trials
    if study.strategy.name == "grid":
        points = _preview(study, study.strategy.settings.get("values"), out)  # type: ignore[arg-type]
        total = points if total is None else min(total, points)
    if total is None:
        raise OptimizationError(
            "say how many trials the study runs in all: trials: in its optimization, or --trials"
        )
    if total < 1:
        raise OptimizationError(f"trials must be a positive integer, got {total}")
    return total


def cmd_optimize(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    implementations = [load_evaluator(reference) for reference in args.evaluator]
    study = _study(args)
    if args.resume:
        known = trials_of(args.output)
        total = study.trials if args.trials is None else args.trials
        expected = max((total or known) - known, 0)
    else:
        expected = _planned(study, args.trials, out)
        render_outline(study, expected, out, color=color(out))
    try:
        with Progress(expected, out, err, bar=interactive(out), color=color(out)) as progress:
            report = optimize(
                study,
                args.output,
                trials=args.trials,
                implementations=implementations,
                resume=args.resume,
                workers=args.workers,
                reuse=args.reuse,
                observe=args.observe,
                warn=progress.warning,
                progress=progress.trial,
                activity=progress.activity,
            )
    except KeyboardInterrupt:
        print(
            f"k4opt: interrupted; continue the study with --resume --output {args.output}", file=err
        )
        return 1
    render_study(report, out, color=color(out))
    return 0


def cmd_explain(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    study = _study(args)
    render_outline(study, _planned(study, args.trials, out), out, color=color(out))
    return 0


def _strategy_settings(path: str, root: Path) -> dict[str, Any]:
    """The settings ``--strategy-settings`` gives: a YAML mapping (composed in the workspace of
    ``root``, the problem's, as a study file's settings are), its file settings relative to
    that root."""
    try:
        settings = compose(Path(path).expanduser(), root).data
    except ConfigError as exc:
        raise OptimizationError(f"--strategy-settings {path}: {exc}") from exc
    if settings is None:
        settings = {}
    if not isinstance(settings, dict) or not all(isinstance(key, str) for key in settings):
        raise OptimizationError(f"--strategy-settings {path}: settings are a mapping by name")
    return settings


def _grid(spec: ProblemSpec, assignments: list[str]) -> dict[str, list[Scalar]]:
    """The values ``--grid NAME=V1,V2,...`` gives, each read as its parameter's kind."""
    grid: dict[str, list[Scalar]] = {}
    for assignment in assignments:
        name, equals, text = assignment.partition("=")
        if not equals or not text:
            raise CandidateError(f"--grid {assignment!r}: expected NAME=V1,V2,...")
        if name in grid:
            raise CandidateError(f"--grid {name} is given more than once")
        items = [parse_candidate(spec, [f"{name}={item}"], "--grid") for item in text.split(",")]
        grid[name] = [item[name] for item in items]
    return grid


def _preview(study: StudySpec, grid: Mapping[str, Sequence[Scalar]] | None, out: TextIO) -> int:
    """Print the grid of each level, before anything is made: how many points, of which values;
    refuse one that is not a grid of the study. How many points the top level has."""
    values = grid_values(StudyScope.of(study), grid)
    for level in range(study.depth + 1):
        own = [name for name in study.parameters_of(level) if name in values]
        axes = "; ".join(f"{name} {', '.join(map(repr, values[name]))}" for name in own)
        where = "grid" if study.depth == 0 else f"grid of level {level}"
        print(printable(f"{where}: {size(study, values, level)} points: {axes}"), file=out)
    return size(study, values, 0)


def _load(args: argparse.Namespace, err: TextIO) -> StudyResults:
    results = load_results(args.study)
    for warning in results.warnings:  # it can name a path or what a record holds
        print(f"k4opt: warning: {printable(warning)}", file=err)
    return results


def cmd_show(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    render_results(_load(args, err), out, color=color(out))
    return 0


def cmd_trial(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    results = _load(args, err)
    render_trial(results, results.trial(args.number), out, color=color(out))
    return 0


def cmd_export(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    export(_load(args, err), args.format, out, args.output)
    return 0
