"""Command-line interface of the optimization component: ``k4opt evaluate``, ``k4opt optimize``,
``k4opt explain`` and ``k4opt study``.

    k4opt evaluate STUDY [--param NAME=VALUE ...] [--evaluator BINDING=FILE.py:Class ...]
        [--input SAMPLE/STAGE=FILE ...] [--replicate N] [--reuse DIR] [--on PROFILE]
        [--workers N|auto|inline] [--jobs N] [--observe files|libraries|none]
        (--output DIR | --dry-run)
    k4opt optimize STUDY [--trials N] [--evaluator BINDING=FILE.py:Class ...]
        [--resume] [--reuse DIR] [--on PROFILE] [--workers N|auto|inline] [--jobs N]
        [--observe files|libraries|none] (--output DIR | --dry-run)
    k4opt explain STUDY|PROBLEM [--trials N]
    k4opt study show DIR [--needs]
    k4opt study trial DIR NUMBER
    k4opt study check DIR NUMBER --output FILE
    k4opt study export DIR --format {csv,json} [--output FILE] [--no-effects]

STUDY is a study file (``k4opt.study/v1alpha1``: :func:`k4opt.optimization.load_study`): its
problem, the events and seed every candidate is evaluated with, and what to optimize of it and
how; ``evaluate`` runs one that optimizes nothing, its one candidate. Thin wrappers over
:func:`k4opt.optimization.evaluate`, :func:`k4opt.optimization.optimize` and
:func:`k4opt.optimization.load_results`; :func:`register` plugs them into the top-level
``k4opt`` command (:mod:`k4opt.cli`). ``evaluate`` exits 0 only for a ``valid`` candidate (every
evaluation required, no criteria judged) or one ``--dry-run`` checked; 1 for a candidate that is
not valid or that an evaluator rejected (nothing is created for it). ``optimize`` exits 0 when
the study has as many trials as asked for in all (or its strategy has nothing more to
propose) and one of them is valid, or ``--dry-run`` found that it can start; and 1 when none is,
the study cannot start or resume, a trial stops it, or it is interrupted; a
new study first prints what it will do, as ``k4opt explain`` does: its parameters, its search and
what each candidate runs (:mod:`k4opt.optimization._outline`). ``explain`` reads the files alone
(no geometry, no code) and needs no Key4hep; of a problem it says what evaluating a candidate
runs. ``study`` exits 0 once it has printed or exported the
study, or written the study file that checks a trial, and 1 when it cannot; it changes nothing in
the study, and an export writes only the data to its output, any warning to stderr.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TextIO

from k4opt.evaluation import CandidateRejected, Status
from k4opt.execution import Rejected, check_ready
from k4opt.execution.cli import add_placement, evaluator_reference, given_classes, placed
from k4opt.optimization import (
    OptimizationError,
    StudyResults,
    evaluate,
    load_results,
    optimize,
)
from k4opt.optimization._check import check_command, write_check
from k4opt.optimization._config import is_study, load_study
from k4opt.optimization._evaluate import preview
from k4opt.optimization._export import FORMATS, check_output, export, room_beside
from k4opt.optimization._grid import level_values
from k4opt.optimization._grid import points as points_of
from k4opt.optimization._outline import render_evaluation, render_outline, render_problem
from k4opt.optimization._read import trials_of
from k4opt.optimization._render import Progress, render_study
from k4opt.optimization._report import render_outcome, render_preview
from k4opt.optimization._run import check as check_study
from k4opt.optimization._show import render_results, render_trial
from k4opt.optimization._spec import StudySpec
from k4opt.optimization.commands import fitting
from k4opt.optimization.effects import watched
from k4opt.problem import read_problem
from k4opt.problem.candidate import parse_candidate
from k4opt.problem.statistics import block
from k4opt.program import OBSERVATIONS
from k4opt.terminal import Steps, Style, color, interactive, printable, say_notes

STUDIO = "https://k4opt-dashboard.app.cern.ch/local.html"
"""Where k4Opt Studio opens an export; the file stays in the browser."""


def _trials(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--trials",
        type=int,
        metavar="N",
        help=(
            "how many trials the study has in all once the run ends (a resume evaluates again the "
            "trials a stopped session left without a result, and adds new ones up to N); "
            "default: the study file's trials, or a grid's every point"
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
        type=evaluator_reference,
        help=(
            "the class of an evaluator binding the problem names no implementation for; FILE is "
            "relative to the current directory (repeatable)"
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
        metavar="N",
        help=(
            "evaluate the candidate on independent events: every stage's seed another of its "
            "stream, derived from the study's seed and N, the same on every machine (default 0: "
            "the study's own; a file k4opt study check wrote states its N); of a generation "
            "file, the events after those of the replicates before; for samples k4opt "
            "simulates, without --input"
        ),
    )
    evaluate.add_argument(
        "--input",
        action="append",
        default=[],
        metavar="SAMPLE/STAGE=FILE",
        help=(
            "use FILE as the output of STAGE of SAMPLE instead of running it, e.g. "
            "gamma/simulation=events.root (repeatable)"
        ),
    )
    evaluate.add_argument(
        "--reuse",
        action="append",
        default=[],
        metavar="DIR",
        help="a run or a study whose identical stages this candidate reuses (repeatable)",
    )
    add_placement(evaluate, "default inline")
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
        metavar="DIR",
        help="the study directory: new or empty for a new study, the study's own with --resume",
    )
    parser.add_argument(
        "--evaluator",
        action="append",
        default=[],
        metavar="BINDING=FILE.py:Class",
        type=evaluator_reference,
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
        help="a run or a study whose identical stages the trials reuse (repeatable)",
    )
    add_placement(parser, "default 1; tasks of one trial or of several")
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
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=(
            "check that a new study can start here, as a start does (its geometry, evaluators, "
            "settings, metrics, strategy and software, with --observe), and run nothing. No "
            "--output is needed. An evaluator's own check() sees each candidate only once it is "
            "proposed"
        ),
    )
    parser.set_defaults(func=cmd_optimize)
    explain = commands.add_parser(
        "explain",
        help="what a study does, or what evaluating a candidate of a problem runs",
        description=(
            "Of a study, print what a new run does, as k4opt optimize does when it starts: each "
            "parameter with the values it takes and what it sets; how the candidates are "
            "searched (each level a loop, with its budget and what picks its best trial) and "
            "compared; what each candidate runs, sample by sample, with at most how many times "
            "each stage and evaluation runs if every stage succeeds and which searched "
            "parameters make it run again; and what each evaluation measures. Of a problem, the "
            "same without the search: its parameters with their defaults and the tasks a "
            "candidate runs. Reads the files alone: it does not check the geometry, imports no "
            "code, and needs no Key4hep."
        ),
    )
    explain.add_argument("file", metavar="STUDY|PROBLEM", help="a study or a problem file")
    _trials(explain)
    explain.set_defaults(func=cmd_explain)
    _register_study(commands)


def _register_study(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    group = commands.add_parser(
        "study",
        help="inspect, check or export the results of a study, without changing it",
        description=(
            "Read a study that k4opt optimize made, as its ledger and records hold it: nothing is "
            "evaluated, and nothing in the study is written. The problem, geometry, evaluators "
            "and strategy need not exist any more, but for check, which compares them. Each record "
            "is checked against the study and its ledger."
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
        "Print the study's parameters, objectives and limits, how many trials ended how, the "
        "trials on the Pareto front of the feasible valid ones, with their values, and what a "
        "rerun of the study needs.",
    )
    show.add_argument(
        "--needs",
        action="store_true",
        help="list every requirement of a rerun, not only how many of each kind",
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
    check = action(
        "check",
        "write the study that evaluates one trial again on new events",
        "Write a study file with the candidate of one trial, and print the k4opt evaluate command "
        "that runs it on events the study never used. The best trial of a study was partly "
        "selected for its fluctuations, so its values are optimistic; those of the check are not. "
        "The problem, its geometry and its evaluators must be those the study ran with.",
    )
    check.add_argument("number", type=int, metavar="NUMBER", help="the trial's number")
    check.add_argument(
        "--output",
        required=True,
        metavar="FILE",
        help="the new study file, outside the study directory; best in the study's workspace",
    )
    check.set_defaults(func=cmd_check)
    exported = action(
        "export",
        "the results of a study as CSV or JSON, for plotting and analysis",
        "Write one CSV row per trial, or the whole study as JSON, every value as recorded. The "
        "JSON also holds the parameter effects k4Opt Studio shows: how each objective changes "
        "with one or two parameters, averaged over the others; and the ddsim and k4run commands to "
        "run a trial again by hand.",
    )
    exported.add_argument("--format", required=True, choices=FORMATS, help="csv or json")
    exported.add_argument(
        "--output",
        metavar="FILE",
        help="a new file outside the study directory; standard output without it",
    )
    exported.add_argument(
        "--no-effects",
        action="store_true",
        help="leave the parameter effects out of the JSON",
    )
    exported.set_defaults(func=cmd_export)


def _planned(study: StudySpec, trials: int | None) -> int:
    """How many trials a new run of ``study`` has in all: no more than the points of its grid, if
    a grid searches its top level."""
    total = study.trials if trials is None else trials
    points = _grid_points(study)
    if points is not None:
        total = points if total is None else min(total, points)
    if total is None:
        raise OptimizationError(
            "say how many trials the study runs in all: trials: in its optimization, or --trials"
        )
    if total < 1:
        raise OptimizationError(f"trials must be a positive integer, got {total}")
    return total


def _ready(study: StudySpec, inputs: Mapping[str, str] | None = None) -> None:
    """Refuse a study whose problem cannot be evaluated here (:func:`check_ready`)."""
    assert study.problem_path is not None
    check_ready(study.problem_path, study.problem_root, inputs)


def _searched(path: str) -> StudySpec:
    """The study in the file ``path``, which has to search something."""
    study = load_study(path)
    if not study.optimizes:
        raise OptimizationError(
            "the study searches nothing (it has no optimization): it evaluates one candidate; "
            "run it with k4opt evaluate"
        )
    return study


def _misused(args: argparse.Namespace, err: TextIO) -> bool:
    """Whether ``--dry-run`` and what the command would do without it are not told apart, which
    ``err`` then says. Of a study, how its programs are observed decides whether it can start, so
    its dry run takes ``--observe``."""
    if (args.output is None) != args.dry_run:
        print(f"k4opt {args.command}: give exactly one of --output DIR and --dry-run", file=err)
        return True
    study = args.command == "optimize"
    running = ("on", "workers", "jobs", "runtime", "memory", *(() if study else ("observe",)))
    told = [name for name in running if getattr(args, name) is not None]
    if args.dry_run and told:
        print(
            f"k4opt {args.command}: --{told[0]} says how a {'study' if study else 'candidate'} "
            "runs, and --dry-run runs none; leave it out",
            file=err,
        )
        return True
    return False


def cmd_optimize(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    if _misused(args, err):
        return 2
    if args.dry_run and args.resume:
        print("k4opt optimize: --dry-run checks a new study; leave --resume out", file=err)
        return 2

    def check() -> None:
        study = _searched(args.study)
        _planned(study, args.trials)
        _ready(study)

    if args.dry_run:
        check()
        where = None
    else:  # first: on a batch profile, the rest runs where its software is
        where = placed(args, 1, err, check=check)
    implementations = given_classes(args.evaluator)
    study = _searched(args.study)  # before anything is planned
    if args.resume:
        known = trials_of(args.output)
        total = study.trials if args.trials is None else args.trials
        expected = max((total or known) - known, 0)
    else:
        expected = _planned(study, args.trials)
        render_outline(study, expected, out, color=color(out), title=Path(args.study).stem)
    if args.dry_run:
        check_study(
            study,
            trials=args.trials,
            implementations=implementations,
            reuse=args.reuse,
            observe=args.observe,
            warn=lambda message: print(f"k4opt: warning: {message}", file=err, flush=True),
        )
        print("\nThe study can start here. Nothing was run.", file=out)
        return 0
    try:
        with Progress(expected, out, err, bar=interactive(out), color=color(out)) as progress:
            report = optimize(
                study,
                args.output,
                trials=args.trials,
                implementations=implementations,
                resume=args.resume,
                workers=where,
                reuse=args.reuse,
                observe=args.observe,
                warn=progress.warning,
                progress=progress.trial,
                activity=progress.activity,
                status=progress.status,
            )
    except KeyboardInterrupt as stopped:
        print(
            f"k4opt: interrupted; continue the study with --resume --output {args.output}", file=err
        )
        say_notes(stopped, err)
        return 1
    render_study(report, out, color=color(out))
    if not any(trial.status == "valid" for trial in report.trials):
        raise OptimizationError("the study has no valid trial, so it has no result")
    return 0


def cmd_explain(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    if not is_study(args.file):
        spec = read_problem(args.file)  # a file that is neither says why first
        if args.trials is not None:
            raise OptimizationError("--trials is a study's: a problem alone runs one candidate")
        render_problem(spec, out, color=color(out))
        return 0
    study = load_study(args.file)
    title = Path(args.file).stem
    if not study.optimizes:
        if args.trials is not None:
            raise OptimizationError(
                "--trials is an optimization's: this study evaluates one candidate"
            )
        render_evaluation(study, out, color=color(out), title=title)
        return 0
    render_outline(study, _planned(study, args.trials), out, color=color(out), title=title)
    return 0


def _grid_points(study: StudySpec) -> int | None:
    """How many points the top level has, if a grid searches it; refuse a level a grid searches
    that is no grid (:func:`level_values`), before anything is made."""
    top = None
    for level, strategy in enumerate(study.strategies):
        if strategy.kind != "grid":
            continue
        level_values(study, level)
        if level == 0:
            top = points_of(study, level)
    return top


def _load(args: argparse.Namespace, err: TextIO) -> StudyResults:
    results = load_results(args.study)
    _warn(results, err)
    return results


def _warn(results: StudyResults, err: TextIO) -> None:
    for warning in results.warnings:  # it can name a path or what a record holds
        print(f"k4opt: warning: {printable(warning)}", file=err)


def cmd_show(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    render_results(_load(args, err), out, color=color(out), needs=args.needs)
    return 0


def cmd_trial(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    results = _load(args, err)
    render_trial(results, results.trial(args.number), out, color=color(out))
    return 0


def cmd_check(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    results = _load(args, err)
    steps, live = Steps(err), interactive(err)
    if live:
        steps("checking that the problem, its geometry and its evaluators are the study's")
    said: list[str] = []
    try:
        check = write_check(results, args.number, args.output, warn=said.append)
    except BaseException:
        steps.done(ok=False)
        raise
    steps.done()
    for warning in said:
        print(f"k4opt: warning: {printable(warning)}", file=err)
    command = check_command(results, args.number, check, args.study, args.output)
    style = Style(color(out))
    print(f"{style.green('written')}   {printable(args.output)}", file=out)
    if results.statistics.events:
        print("events    as many as the study; more of them give smaller uncertainties", file=out)
        if any(
            block(results.problem, name, results.statistics) for name in results.problem.samples
        ):
            print("          never fewer: a sample would read events of its file again", file=out)
    print(f"run it    {style.cyan(printable(command))}", file=out)
    return 0


def cmd_export(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    steps, live = Steps(err), interactive(err)
    if live:
        steps("reading the study")
    try:
        results = load_results(args.study)
    except BaseException:
        steps.done(ok=False)
        raise
    steps.done()
    _warn(results, err)
    if args.output is not None:  # before anything is computed for it
        check_output(results, args.output)
    commands = effects = None
    if args.format == "json":
        commands = fitting(
            results,
            room_beside(results),
            lambda message: print(f"k4opt: warning: {printable(message)}", file=err),
        )
    if args.format == "json" and not args.no_effects:
        try:
            effects = watched(results, err, room=room_beside(results, commands))
        except KeyboardInterrupt:
            print("k4opt: interrupted; nothing was written (--no-effects skips this)", file=err)
            return 1
    export(results, args.format, out, args.output, effects, commands)
    if live and args.output is not None:
        style = Style(color(err))
        print(f"  {style.green('written')}   {printable(args.output)}", file=err)
        if args.format == "json":
            print(f"  open it   {style.cyan(STUDIO)}", file=err)
    return 0


def cmd_evaluate(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    if _misused(args, err):
        return 2

    def check() -> None:
        study = _evaluated(args.study)
        parse_candidate(study.problem, args.param)
        _ready(study, _inputs(args.input))

    where = None if args.dry_run else placed(args, "inline", err, check=check)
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
    # what is waited for and what runs, where a person watches; a log holds what was done
    progress = Progress(
        1, out, err, bar=interactive(out), color=color(out), noun=("candidate", "candidates")
    )
    try:
        with progress:
            outcome = evaluate(
                study,
                args.output,
                values=values,
                implementations=implementations,
                inputs=inputs,
                workers=where,
                reuse=args.reuse,
                observe=args.observe or "files",
                warn=progress.warning,
                status=progress.status,
                activity=progress.activity,
                replicate=args.replicate,
            )
            progress.finished()
    except KeyboardInterrupt as stopped:
        print(f"k4opt: interrupted; {args.output} holds no record of the candidate", file=err)
        say_notes(stopped, err)
        return 1
    if isinstance(outcome, Rejected):
        print(f"k4opt: candidate {outcome}; nothing was created", file=err)
        return 1
    render_outcome(outcome, out)
    candidate = outcome.candidate
    for result in candidate.diagnostics:  # the candidate's status leaves them out
        print(
            f"k4opt: warning: {result.id.label} {result.status}, which decides nothing: "
            f"{result.message}",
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
