"""Command-line interface of the optimization component: ``k4opt evaluate``, ``k4opt optimize``,
``k4opt explain`` and ``k4opt study``.

    k4opt evaluate STUDY [--param NAME=VALUE ...] [--evaluator BINDING=FILE.py:Class ...]
        [--input SAMPLE/STAGE=FILE ...] [--replicate N] [--reuse DIR] [--workers N|auto|inline]
        [--observe files|libraries|none] (--output DIR | --dry-run)
    k4opt optimize STUDY --output DIR [--trials N] [--evaluator BINDING=FILE.py:Class ...]
        [--resume] [--reuse DIR] [--workers N|auto|inline] [--observe files|libraries|none]
    k4opt explain STUDY|PROBLEM [--trials N]
    k4opt study show DIR
    k4opt study trial DIR NUMBER
    k4opt study export DIR --format {csv,json} [--output FILE]

STUDY is a study file (``k4opt.study/v1alpha1``: :func:`k4opt.optimization.load_study`): its
problem, the events and seed every candidate is evaluated with, and what to optimize of it and
how; ``evaluate`` runs one that optimizes nothing, its one candidate. Thin wrappers over
:func:`k4opt.optimization.evaluate`, :func:`k4opt.optimization.optimize` and
:func:`k4opt.optimization.load_results`; :func:`register` plugs them into the top-level
``k4opt`` command (:mod:`k4opt.cli`). ``evaluate`` exits 0 only for a ``valid`` candidate (every
evaluation required, no criteria judged) or one ``--dry-run`` checked; 1 for a candidate that is
not valid or that an evaluator rejected (nothing is created for it). ``optimize`` exits 0 when
the study has as many trials as asked for in all (or its strategy has nothing more to
propose), whatever its candidates' statuses, and 1 when the study cannot start or resume, a trial
stops it, or it is interrupted; a
new study first prints what it will do, as ``k4opt explain`` does, and the grid of a grid study.
``explain`` reads the files alone (no geometry, no code) and needs no Key4hep; of a problem it
says what evaluating a candidate runs. ``study`` exits 0 once it has printed or exported the
study, and 1 when the study cannot be read; it changes nothing in the study, and an export writes
only the data to its output, any warning to stderr.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from typing import TextIO

from k4opt.evaluation import CandidateRejected, Status
from k4opt.execution import Rejected
from k4opt.execution.cli import evaluator_class, given_classes, workers
from k4opt.optimization import (
    OptimizationError,
    StudyResults,
    evaluate,
    load_results,
    optimize,
)
from k4opt.optimization._config import is_study, load_study
from k4opt.optimization._evaluate import preview
from k4opt.optimization._export import FORMATS, export
from k4opt.optimization._grid import level_values
from k4opt.optimization._grid import points as points_of
from k4opt.optimization._outline import evaluation_outline, render_outline, render_problem
from k4opt.optimization._read import trials_of
from k4opt.optimization._render import Progress, render_study
from k4opt.optimization._report import render_outcome, render_preview
from k4opt.optimization._show import render_results, render_trial
from k4opt.optimization._spec import StudySpec
from k4opt.problem import read_problem
from k4opt.problem.candidate import parse_candidate
from k4opt.program import OBSERVATIONS
from k4opt.terminal import color, interactive, printable


def _trials(parser: argparse.ArgumentParser) -> None:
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


def _register_evaluate(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the ``evaluate`` command to the top-level parser."""
    evaluate = commands.add_parser(
        "evaluate",
        help="simulate the one candidate of a study and measure it",
        description=(
            "Evaluate the one candidate of a study that searches nothing (no optimization): the "
            "values it fixes and the problem's defaults, with the study's events and seed. "
            "Generate the candidate's geometry, run the stages of each sample of the problem on "
            "it once (ddsim, k4run) and measure the result with every evaluator of the problem. "
            "Needs the Key4hep environment."
        ),
    )
    evaluate.add_argument(
        "study",
        metavar="STUDY",
        help=(
            "a study file without optimization: its problem, the values it fixes, its events and "
            "seed; the paths inside it are relative to its workspace root"
        ),
    )
    evaluate.add_argument(
        "--evaluator",
        action="append",
        default=[],
        metavar="BINDING=FILE.py:Class",
        type=evaluator_class,
        help=(
            "the class of an evaluator binding whose entry in the problem names no "
            "implementation: the binding's name, then a file and class (relative to the current "
            "directory) or package.module:Class (repeatable). The file is executed. A binding "
            "whose entry names its implementation is measured by that one alone"
        ),
    )
    evaluate.add_argument(
        "--param",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help=(
            "value of a parameter the study does not fix, e.g. ecal_cell_size=6.0 (repeatable); "
            "one the study fixes is refused, and one given neither takes the problem's default"
        ),
    )
    evaluate.add_argument(
        "--replicate",
        type=int,
        default=0,
        metavar="N",
        help=(
            "evaluate the candidate on other events: every stage's seed another of its stream, "
            "derived from the study's seed and N, the same on every machine (default 0: the "
            "study's own); for samples that make their events from random numbers, without "
            "--input"
        ),
    )
    evaluate.add_argument(
        "--input",
        action="append",
        default=[],
        metavar="SAMPLE/STAGE=FILE",
        help=(
            "use FILE as the output of STAGE of SAMPLE instead of running it, e.g. "
            "gamma/simulation=events.root to try an evaluator on an existing file (repeatable). "
            "A simulation supplied this way was not made with this candidate's geometry, and the "
            "summary says so; it must hold as many events as the study evaluates of the sample, "
            "and no seed is claimed for it"
        ),
    )
    evaluate.add_argument(
        "--reuse",
        action="append",
        default=[],
        metavar="DIR",
        help=(
            "a run or a study whose stages a stage of this candidate reuses when it would be "
            "made from the same things (the same signature: definition, inputs, geometry, files, "
            "programs, environment and k4opt code) and its output is still there, unchanged; "
            "the summary says where it comes from (repeatable)"
        ),
    )
    evaluate.add_argument(
        "--workers",
        type=workers,
        metavar="N|auto|inline",
        help=(
            "run the tasks (simulations of different samples, evaluators, the geometry) in N "
            "worker processes, at most N at once; a simulation with numberOfThreads holds as "
            "many. 'auto': as many as the processors this process may use. It bounds what k4opt "
            "starts, not the memory of each task. Default inline: one after another, in this "
            "process"
        ),
    )
    evaluate.add_argument(
        "--observe",
        choices=OBSERVATIONS,
        help=(
            "how closely the program of each stage is watched as it runs: 'files' (default) "
            "records every file it read, under strace, which another study needs to reuse its "
            "output; 'libraries' only the libraries it loaded; 'none' nothing. Where strace "
            "cannot run, the next level that works is taken, with a warning. It changes no "
            "output and the summary says how each stage was watched"
        ),
    )
    evaluate.add_argument("--output", help="new directory for the geometry, simulation and summary")
    evaluate.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "check the candidate as an evaluation would before it simulates (its values, the "
            "options of its stages, every evaluator's settings and check()) and show what each "
            "parameter sets: in the geometry, the stages and the evaluators. Nothing is "
            "simulated and no output is written, so no --output is needed; it does not show that "
            "the simulation or the evaluation will succeed"
        ),
    )
    evaluate.set_defaults(func=cmd_evaluate)


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the ``evaluate``, ``optimize``, ``explain`` and ``study`` commands to the top-level
    parser."""
    _register_evaluate(commands)
    parser = commands.add_parser(
        "optimize",
        help="search a problem for its best candidates, as a study says",
        description=(
            "Run a study: a strategy (Optuna's TPE sampler, a grid, or one of your own) proposes "
            "candidates, and each is evaluated as k4opt evaluate evaluates one, into a trial "
            "directory of the study. Needs the Key4hep environment, and Optuna for its strategy."
        ),
    )
    parser.add_argument(
        "study",
        metavar="STUDY",
        help=(
            "a study file: its problem, what to optimize and how; the paths inside it are "
            "relative to its workspace root, never to the current directory"
        ),
    )
    _trials(parser)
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
        metavar="BINDING=FILE.py:Class",
        type=evaluator_class,
        help=(
            "the class of an evaluator binding whose entry in the problem names no "
            "implementation, as for k4opt evaluate (repeatable)"
        ),
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help=(
            "continue the study in DIR: the same problem, files, code, optimization and "
            "strategy (a seed the study file leaves out is the one drawn)"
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
        help="what a study does, or what evaluating a candidate of a problem runs",
        description=(
            "Of a study, print what a new run does, as k4opt optimize does when it starts: its "
            "levels as loops, each with its budget and what picks its best trial, what judges "
            "the top level, and at most how many times each stage and evaluation runs if every "
            "stage succeeds. Of a problem, print its parameters with their reference values and "
            "the tasks a candidate runs, with the parameters each varies with. Reads the files "
            "alone: it does not check the geometry, imports no code, and needs no Key4hep."
        ),
    )
    explain.add_argument("file", metavar="STUDY|PROBLEM", help="a study or a problem file")
    _trials(explain)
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


def _planned(study: StudySpec, trials: int | None, out: TextIO) -> int:
    """How many trials a new run of ``study`` has in all, printing the grid of each level a grid
    searches."""
    total = study.trials if trials is None else trials
    points = _preview(study, out)
    if points is not None:
        total = points if total is None else min(total, points)
    if total is None:
        raise OptimizationError(
            "say how many trials the study runs in all: trials: in its optimization, or --trials"
        )
    if total < 1:
        raise OptimizationError(f"trials must be a positive integer, got {total}")
    return total


def cmd_optimize(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    implementations = given_classes(args.evaluator)
    study = load_study(args.study)
    if not study.optimizes:  # before anything is planned
        raise OptimizationError(
            "the study searches nothing (it has no optimization): it evaluates one candidate; "
            "run it with k4opt evaluate"
        )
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
    if not is_study(args.file):
        spec = read_problem(args.file)  # a file that is neither says why first
        if args.trials is not None:
            raise OptimizationError("--trials is a study's: a problem alone runs one candidate")
        render_problem(spec, out)
        return 0
    study = load_study(args.file)
    if not study.optimizes:
        if args.trials is not None:
            raise OptimizationError(
                "--trials is an optimization's: this study evaluates one candidate"
            )
        for line in evaluation_outline(study):
            print(printable(line), file=out)
        return 0
    render_outline(study, _planned(study, args.trials, out), out, color=color(out))
    return 0


def _preview(study: StudySpec, out: TextIO) -> int | None:
    """Print the grid of each level a grid searches, before anything is made: how many points,
    of which values; refuse one that is no grid. How many points the top level has, if a grid
    searches it."""
    top = None
    for level, strategy in enumerate(study.strategies):
        if strategy.kind != "grid":
            continue
        values = level_values(study, level)
        axes = "; ".join(f"{name} {', '.join(map(repr, axis))}" for name, axis in values.items())
        points = points_of(study, level)
        where = "grid" if study.depth == 0 else f"grid of level {level}"
        print(printable(f"{where}: {points} points: {axes}"), file=out)
        if level == 0:
            top = points
    return top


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


def cmd_evaluate(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    if (args.output is None) != args.dry_run:
        print("k4opt evaluate: give exactly one of --output DIR and --dry-run", file=err)
        return 2
    told = [name for name in ("workers", "observe") if getattr(args, name) is not None]
    if args.dry_run and told:
        print(
            f"k4opt evaluate: --{told[0]} says how a candidate runs, and --dry-run runs none; "
            "leave it out",
            file=err,
        )
        return 2
    implementations = given_classes(args.evaluator)
    study = _evaluated(args.study)
    values = parse_candidate(study.problem, args.param)
    inputs = _inputs(args.input)
    if args.dry_run:
        try:
            shown = preview(
                study,
                values,
                implementations=implementations,
                inputs=inputs,
                warn=lambda message: print(f"k4opt: warning: {message}", file=err, flush=True),
                replicate=args.replicate,
            )
        except CandidateRejected as exc:
            print(f"k4opt: candidate {exc}; nothing would be created", file=err)
            return 1
        render_preview(shown, out)
        return 0
    outcome = evaluate(
        study,
        args.output,
        values=values,
        implementations=implementations,
        inputs=inputs,
        workers="inline" if args.workers is None else args.workers,
        reuse=args.reuse,
        observe=args.observe or "files",
        warn=lambda message: print(f"k4opt: warning: {message}", file=err, flush=True),
        replicate=args.replicate,
    )
    if isinstance(outcome, Rejected):
        print(f"k4opt: candidate {outcome}; nothing was created", file=err)
        return 1
    render_outcome(outcome, out)
    candidate = outcome.candidate
    for result in candidate.diagnostics:  # the candidate's status leaves them out
        print(
            f"k4opt: warning: diagnostic {result.id.label} {result.status}: {result.message}",
            file=err,
        )
    if candidate.status is not Status.VALID:
        print(f"k4opt: evaluation {candidate.status}: {candidate.message}", file=err)
        return 1
    return 0


def _evaluated(path: str) -> StudySpec:
    """The study ``k4opt evaluate`` runs: a study file (a problem file is refused, since it
    says neither the events nor the seed a candidate is evaluated with)."""
    if not is_study(path):
        read_problem(path)  # a file that is neither says why first
        raise OptimizationError(
            f"{path} is a problem, which says what a candidate is, not how many events it is "
            "evaluated on nor from which seed: name it in a study (problem:, seed:, events:) and "
            "evaluate that"
        )
    return load_study(path)


def _inputs(assignments: Sequence[str]) -> dict[str, str]:
    """``--input SAMPLE/STAGE=FILE`` strings as files by stage label; the session checks the
    samples, stages and files."""
    inputs: dict[str, str] = {}
    for assignment in assignments:
        label, separator, text = assignment.partition("=")
        if not separator or not label or not text:
            raise OptimizationError(f"--input {assignment!r}: expected SAMPLE/STAGE=FILE")
        if label in inputs:
            raise OptimizationError(f"--input {label} is given more than once")
        inputs[label] = text
    return inputs
