"""The commands for studies: ``k4opt explain``, ``check``, ``run``, ``describe``, ``publish``,
``compare``, ``show`` and ``schema``.

Each is a thin wrapper: :mod:`k4opt.study` and :mod:`k4opt.plan` read a study, and
:mod:`k4opt.run.study` runs it. With ``--json`` a command prints data for other programs, also for
a mistake in the study: its kind, its message and where it is.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any, TextIO

from k4opt._imports import local_modules
from k4opt.errors import CodeLoadError, ConfigError, K4OptError
from k4opt.execution import Workers
from k4opt.execution.cli import add_placement, placed
from k4opt.measurement import Measurement, describe
from k4opt.plan import Checked, Cost, Plan, check, cost_of, explain, explained, plan_of
from k4opt.plan.check import InputFile
from k4opt.record.write import SUMMARY_NAME
from k4opt.run.candidates import CANDIDATES, CONFIRM, INSIDE
from k4opt.run.compare import as_data, compared, differing, located, told
from k4opt.run.describe import described, offered, offers
from k4opt.run.files import ignored, named
from k4opt.run.progress import (
    Progress,
    confirmed_of,
    tabled,
    told_of,
    told_table,
    values_table,
)
from k4opt.run.publish import Files, Published, publish
from k4opt.run.results import OUTCOMES, TABLE, Line, read_results
from k4opt.run.running import RUNS, Told
from k4opt.run.search import best_of, strategy_of
from k4opt.run.sheet import LARGEST
from k4opt.run.show import candidate_shown, place_of, study_shown, told_candidate, told_study
from k4opt.run.study import is_study, recorded, refuse_changed, refuse_used, run, study_changed
from k4opt.strategy import Strategy
from k4opt.study import Document, StudyError, json_schema, load
from k4opt.study.reading import Map
from k4opt.study.samples import MAX_POINTS
from k4opt.terminal import Steps, Style, color, homed, interactive, printable, say_notes
from k4opt.usercode import load_class
from k4opt.workspace import copied_from, find_root

MOST_BEST = 5
"""So many of the best candidates are listed at the end."""

type Command = Callable[[argparse.Namespace, TextIO, TextIO], int]


def register(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the commands to the top-level parser."""

    def command(name: str, func: Command, text: str, more: str) -> argparse.ArgumentParser:
        parser = commands.add_parser(name, help=text, description=more)
        parser.set_defaults(func=_as_json(func) if name != "schema" else func)
        return parser

    parser = command(
        "explain",
        cmd_explain,
        "what a study measures, on which events, and what it costs",
        "Say what a study measures, on which events, and what it costs. Reads the study and its "
        "classes; opens no detector and no events.",
    )
    _study(parser)
    parser = command(
        "check",
        cmd_check,
        "whether a study can run: its detector, files, collections and settings",
        "Check whether a study can run: open its detector and its files, compare the collections "
        "and settings, ask its classes, and try each reconstruction job (k4run --dry-run). "
        "Nothing is simulated.",
    )
    _study(parser)
    parser = command(
        "run",
        cmd_run,
        "check a study and run it, or go on with it",
        "Check a study and run it: one detector, every one of a scan, or a search for the best. "
        "The same command goes on "
        "with a study that was stopped; what is finished is not repeated.",
    )
    _study(parser)
    parser.add_argument(
        "--output",
        metavar="DIR",
        help=f"where the results go (default: {RUNS}/ of the workspace, by the name of the study)",
    )
    parser.add_argument(
        "--max-events", type=_number, metavar="N", help="refuse to simulate more events than this"
    )
    parser.add_argument(
        "--delete-events",
        action="store_true",
        help="delete simulated and reconstructed events once everything that reads them has "
        "finished; results and logs stay",
    )
    parser.add_argument(
        "--reuse",
        action="append",
        default=[],
        metavar="DIR",
        help="take over what another study made where everything it depends on is the same: "
        "simulations and reconstructions",
    )
    parser.add_argument(
        "--repeat-failed",
        action="store_true",
        help="measure again what failed when the study ran before, and every result of a class "
        "that was edited since",
    )
    # what the study says now, for one that goes on from its copy; 0: as many as the strategy has
    parser.add_argument("--trials", type=int, help=argparse.SUPPRESS)
    add_placement(parser, "default 1")
    parser = command(
        "describe",
        cmd_describe,
        "what a class takes and returns, or what a configuration offers",
        "Say what a class of measurements or a strategy takes and returns, or which samples and "
        "parameters a YAML file offers to a study that includes it.",
    )
    parser.add_argument("what", metavar="CLASS|FILE", help="FILE.py:CLASS, or a YAML file")
    parser.add_argument("--json", action="store_true", help="print it as JSON")
    parser = command(
        "publish",
        cmd_publish,
        "put studies where k4Opt Studio shows them",
        "Put the results of studies into a publication, a directory that k4Opt Studio serves as "
        "it is: each study as a snapshot named by its content, beside it the commands to run "
        "each candidate again and its software sheet, the files you approve, and an entry in the "
        "catalog. A study published again adds a snapshot if its results changed. Each study "
        "needs a title and a description. What looks like a secret is withheld, and paths of "
        "this machine are cut to their last part, except in the files you approve, which are "
        "published as they are.",
    )
    parser.add_argument("studies", nargs="+", metavar="DIR", help="the results of a study")
    parser.add_argument("--to", required=True, metavar="DIR", help="the publication")
    parser.add_argument(
        "--files",
        action="store_true",
        help="publish the study's own files: the study file, the files it names, its measurement "
        "classes and the files they import, its detector files unless Key4hep holds them, and the "
        "files the detector reads outside public paths (a field map)",
    )
    parser.add_argument(
        "--artifact",
        action="append",
        default=[],
        metavar="NAME[.FILE]",
        help="publish the files this measurement writes, in every candidate",
    )
    parser.add_argument(
        "--file",
        action="append",
        default=[],
        metavar="PATH",
        help="publish this file too with each study, also one outside it",
    )
    parser.add_argument(
        "--include-large",
        action="store_true",
        help=f"publish more than {LARGEST / 1e6:g} MB of files with a study; each file is read "
        "whole to be checked, about 4 minutes and a little more than 1 GB of memory for a 1 GB "
        "file",
    )
    parser.add_argument("--json", action="store_true", help="print it as JSON")
    parser = command(
        "compare",
        cmd_compare,
        "why the results of two candidates differ",
        "Say for each result of two candidates, of one study or of two, which parts of its key "
        "are the same and which differ: detector, simulation or reconstruction, events, class or "
        "settings, results read, software; and the values of both side by side. Before that, "
        "what the candidates were measured with that differs: parameter values, and of two "
        "studies the study file, classes, files and software. A candidate is DIR:N, the "
        "directory of a study and its number; DIR alone for a study of one candidate.",
    )
    parser.add_argument("first", metavar="A", help="a candidate: runs/STUDY:N")
    parser.add_argument("second", metavar="B", help="another, of the same study or another")
    parser.add_argument("--json", action="store_true", help="print it as JSON")
    parser = command(
        "show",
        cmd_show,
        "a study as it stands, or one of its candidates",
        "Show a study as it stands: how its candidates ended, the best, what is left to do and "
        "where its files are. DIR:N shows one candidate: its values, every value it measured, its "
        "tasks and its files. Reads only the directory of the study; Key4hep is not needed.",
    )
    parser.add_argument("what", metavar="DIR|DIR:N", help="the results of a study, or runs/STUDY:N")
    parser.add_argument("--json", action="store_true", help="print it as JSON")
    command(
        "schema",
        cmd_schema,
        "the JSON Schema of a study file, for editors",
        "Print the JSON Schema of a study file. An editor that knows it completes keys and marks "
        "mistakes.",
    )


def _study(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("study", metavar="STUDY", help="a study file")
    parser.add_argument(
        "--max-points",
        type=_number,
        default=MAX_POINTS,
        metavar="N",
        help=f"allow so many points of a sample, and candidates of a scan (default {MAX_POINTS:,})",
    )
    parser.add_argument("--json", action="store_true", help="print the result as JSON")


def _number(text: str) -> int:
    try:
        number = int(text)
    except ValueError:
        number = 0
    if number < 1:
        raise argparse.ArgumentTypeError(f"expected a number above 0, got {text!r}")
    return number


def _as_json(func: Command) -> Command:
    """``func``, which with ``--json`` also prints what is wrong as data."""

    def command(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
        if not args.json:
            return func(args, out, err)
        try:
            with contextlib.redirect_stdout(err):  # what a class prints is no part of the data
                return func(args, out, err)
        except K4OptError as exc:
            _print({"error": _wrong(exc)}, out)
            return 1

    return command


def _wrong(exc: K4OptError) -> dict[str, object]:
    if not isinstance(exc, StudyError):
        return {"code": "other", "message": str(exc)}
    place = exc.place
    at = {} if place is None else {"file": place.file, "line": place.line, "column": place.column}
    return {"code": exc.code, "message": exc.message, "hint": exc.hint, **at}


def _print(data: object, out: TextIO) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False), file=out)


def _planned(args: argparse.Namespace) -> tuple[Plan, Cost]:
    plan = plan_of(load(args.study), args.max_points)
    return plan, cost_of(plan, args.max_points)


def cmd_explain(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    plan, cost = _planned(args)
    if args.json:
        _print(explained(plan, cost), out)
    else:
        out.write(explain(plan, cost))
    return 0


def cmd_check(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    plan, cost = _planned(args)
    for search in plan.searches:  # before the slow dry runs: says if what it needs is missing
        strategy_of(search)
    checked = check(plan, trying=lambda text: print(f"k4opt: {text}", file=err))
    notes = [*plan.notes, *cost.notes, *checked.notes, *ignored(plan.document)]
    if args.json:
        files = {name: [str(each.path) for each in found] for name, found in checked.files.items()}
        _print({"study": plan.document.name, "notes": notes, "files": files}, out)
        return 0
    for note in notes:
        print(f"note: {printable(note)}", file=out)
    print(f"{plan.document.name} can run", file=out)
    return 0


def cmd_run(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    if not Path(args.study).expanduser().is_file():
        load(args.study)  # says why
    root = find_root(args.study)
    given = args.output or root / RUNS / Path(args.study).stem
    output = Path(os.path.abspath(Path(given).expanduser()))
    args.output = str(output)
    args.resume = is_study(output)
    for other in args.reuse:
        if os.path.realpath(Path(other).expanduser()) == os.path.realpath(output):
            raise ConfigError(f"--reuse {other} is this study itself, which goes on anyway")
        if not is_study(Path(other).expanduser()):
            raise ConfigError(f"--reuse {other} holds no study")
    # also where it goes on from the copy of its workspace
    args.reuse = [os.path.abspath(Path(other).expanduser()) for other in args.reuse]
    goes_on, args.edited = "", []
    if args.resume:  # before it goes on from the copy of what it was started with
        document = load(args.study)
        edited = refuse_changed(
            recorded(output),
            document,
            output,
            repeat_failed=args.repeat_failed,
            command=args.argv,
        )
        if edited:  # a new copy of the workspace takes these, and the files the study names
            args.names = list(named(document).values())
            args.edited = [document.root / each for each in edited]
            args.edited += [each for path in _classes(document) for each in _imported_by(path)]
        search = document.data.get("optimize")
        if isinstance(search, Map):
            if args.trials is None:  # else this is the copy, which holds the study as it was
                args.trials = search.get("trials") or 0
            if args.trials != (then := recorded(output)["search"]["trials"] or 0):
                now, before_ = (
                    f"{n} trials" if n else "every combination" for n in (args.trials, then)
                )
                more = not args.trials or (then and args.trials > then)
                verb = "goes on to" if more else "proposes no new candidates after"
                goes_on = f"k4opt: the search {verb} {now} (it had {before_})"
    else:
        refuse_used(output)
        document = load(args.study)
        args.names = list(named(document).values())
        for note in ignored(document):  # nothing in a copy, which has none of them
            print(f"k4opt: note: {printable(note)}", file=err)

    def settled(workers: Workers | None) -> Checked:
        return _allowed(args, output, workers)

    where = placed(args, 1, err, check=settled)
    checked = settled(where)
    if goes_on:
        print(goes_on, file=err)
    plan = checked.plan
    cost = cost_of(plan, args.max_points)
    quiet = args.json
    if not args.resume and not quiet:
        print(explain(plan, cost), file=out)
    for note in checked.notes:
        print(f"k4opt: note: {printable(note)}", file=err)
    screen = err if quiet else out
    try:
        with Progress(
            cost.candidates * (1 + cost.inner) + cost.confirmed,
            screen,
            err,
            bar=interactive(screen),
            color=color(screen),
        ) as progress:
            lines = run(
                checked,
                output,
                workers=where,
                most=args.max_points,
                delete_events=args.delete_events,
                reuse=[Path(each).expanduser() for each in args.reuse],
                repeat_failed=args.repeat_failed,
                command=args.argv,
                told=Told(
                    progress.warning,
                    progress.candidate,
                    progress.activity,
                    progress.status,
                    lambda ended, others: progress.going_on(ended * (1 + cost.inner) + others),
                ),
            )
    except KeyboardInterrupt as stopped:
        print("k4opt: stopped; the same command goes on with the study", file=err)
        say_notes(stopped, err)
        if quiet:
            _print({"error": {"code": "stopped", "message": "stopped"}}, out)
        return 1
    best = (
        None
        if plan.search is None
        else best_of([each.minimize for each in plan.search.objectives], lines)
    )
    confirm = plan.search.confirm if plan.search is not None else None
    confirmed = list(read_results(output / CONFIRM).values()) if confirm else None
    if quiet:
        found: dict[str, object] = {} if best is None else {"best": best}
        if confirmed is not None:
            found["confirmed"] = confirmed
        named_ = {"study": plan.document.name, "output": str(output)}
        _print({**named_, **found, "candidates": lines}, out)
    else:
        _ended(lines, best, output, out, confirmed)
        if args.reuse:
            print(f"{Style(color(out)).dim('reused:')}     {_reused(output)}", file=out)
    return 0 if any(line["outcome"] == "complete" for line in lines) else 1


def _classes(document: Document) -> list[Path]:
    """The files of the measurement classes of ``document`` that are files of its workspace."""
    measurements = document.data.get("measurements")
    found = []
    for entry in measurements.values() if isinstance(measurements, Map) else ():
        where = str(entry.get("use", "")).rpartition(":")[0] if isinstance(entry, Map) else ""
        if where.endswith(".py"):
            found.append(Path(os.path.normpath(document.root / where)))
    return found


def _imported_by(path: Path) -> list[Path]:
    """The files of the modules beside the file ``path`` of a class that it imports, as Python
    finds them once it runs: none if they cannot be found (the run says why)."""
    sys.path.insert(0, str(path.parent))
    try:
        return list(local_modules(path, path.parent).values())
    except CodeLoadError:
        return []
    finally:
        sys.path.remove(str(path.parent))


def _allowed(args: argparse.Namespace, output: Path, workers: Workers | None) -> Checked:
    """The study, if it can run on ``workers`` (``None``: a batch system) and may."""
    document = load(args.study)
    if workers == "inline" and (limited := _limited(document)):
        raise ConfigError(
            f"measurements.{limited[0]}.timeout: a measurement is stopped in time only in a "
            "worker process; run with worker processes (--workers 1 or more)"
        )
    plan = plan_of(document, args.max_points)
    if plan.search is not None and args.trials is not None:
        plan = replace(plan, search=replace(plan.search, trials=args.trials or None))
    cost = cost_of(plan, args.max_points)
    if args.max_events is not None and cost.events > args.max_events:
        raise ConfigError(
            f"{document.name} {'may simulate' if plan.search else 'simulates'} {cost.events:,} "
            f"events, more than the {args.max_events:,} of --max-events"
        )
    for search in plan.searches:
        strategy_of(search)  # says if what it needs is missing
    stages = {stage for jobs in plan.jobs.values() for stage in jobs}
    for stage, program in (("simulation", "ddsim"), ("reconstruction", "k4run")):
        if stage in stages and shutil.which(program) is None:
            raise ConfigError(f"{program} is not found here: set up Key4hep first")
    listed = None
    if is_study(output):
        listed = {
            sample: [InputFile(_place(f["path"]), f["events"], f["stat"]) for f in files]
            for sample, files in recorded(output)["files"].items()
        }
    try:
        return check(plan, listed)
    except StudyError as exc:
        if exc.code != "file-changed":
            raise
        raise study_changed([exc.message], document, output, args.argv) from None


def _limited(document: Document) -> list[str]:
    """The measurements of ``document`` that have a time limit."""
    given = document.data.get("measurements")
    return [
        name
        for name, how in (given.items() if isinstance(given, Map) else ())
        if isinstance(how, Map) and "timeout" in how
    ]


def _place(path: str) -> Any:
    return path if "://" in path else Path(path)


def _ended(
    lines: list[Line],
    best: list[int] | None,
    output: Path,
    out: TextIO,
    confirmed: list[Line] | None,
) -> None:
    style = Style(color(out))
    counts = {name: sum(line["outcome"] == name for line in lines) for name in OUTCOMES}
    told = ", ".join(f"{count} {name}" for name, count in counts.items() if count)
    print(f"{style.dim('candidates:')} {told}", file=out)
    if best is not None:
        print(f"{style.dim('best:')}       {_best(lines, best)}", file=out)
        if best and confirmed is None:
            chose = "it" if len(best) == 1 else "them"
            print(f"{' ' * 12}measured only on the events that selected {chose}", file=out)
    if confirmed is not None:
        said = [confirmed_of(line) for line in confirmed] or ["none, as no candidate is complete"]
        print(f"{style.dim('again:')}      {said[0]}", file=out)
        for each in said[1:]:
            print(f"{' ' * 12}{each}", file=out)
        if confirmed:
            print(f"{' ' * 12}on new events; {CONFIRM}/results.csv has all values", file=out)
    table, here = output / TABLE, _here()
    where = table.relative_to(here) if table.is_relative_to(here) else table
    if best is None and tabled(lines):  # a scan
        rows = told_table(values_table(lines), TABLE)
        print(f"{style.dim('values:')}     {rows[0]}", file=out)
        for row in rows[1:]:
            print(f"{' ' * 12}{row}", file=out)
    print(f"{style.dim('results:')}    {printable(where)}", file=out)


def _reused(output: Path) -> str:
    """How many simulations and reconstructions the study in ``output`` took over from other
    studies, whose run directories its records name by their absolute path; one that several
    candidates took over counts once."""
    taken: dict[str, set[tuple[str, str]]] = {"simulation": set(), "reconstruction": set()}
    for where in (CANDIDATES, f"{INSIDE}/*/{CANDIDATES}", f"{CONFIRM}/{CANDIDATES}"):
        for path in output.glob(f"{where}/*/{SUMMARY_NAME}"):
            with contextlib.suppress(OSError, ValueError):
                for sample in json.loads(path.read_bytes()).get("samples", {}).values():
                    for stage, part in sample.get("stages", {}).items():
                        reused = part.get("reused") or {}
                        run_dir = str(reused.get("run_dir", ""))
                        if stage in taken and os.path.isabs(run_dir):
                            taken[stage].add((run_dir, str(reused.get("path"))))
    counts = {stage: len(outputs) for stage, outputs in taken.items()}
    told = [f"{n} {stage}{'s' * (n != 1)}" for stage, n in counts.items() if n]
    return " and ".join(told) + " of the other studies" if told else "nothing of the other studies"


def _best(lines: list[Line], best: list[int]) -> str:
    if not best:
        missed = any(line["outcome"] == "infeasible" for line in lines)
        return "none meets all constraints" if missed else "none could be measured"
    found = {line["candidate"]: line for line in lines}
    if len(best) == 1:
        return told_of(found[best[0]])
    rows = [told_of(found[number]) for number in best[:MOST_BEST]]
    if len(best) > MOST_BEST:
        rows.append(f"and {len(best) - MOST_BEST} more; --json names all")
    head = f"{len(best)} candidates, none of which is worse than another in every objective"
    return "\n".join((head, *(f"{' ' * 12}{row}" for row in rows)))


def _here() -> Path:
    """Where the command was given, also if it runs in the same place of a copy."""
    here = Path.cwd()
    for part in (here, *here.parents):
        if (origin := copied_from(part)) is not None:
            return origin / here.relative_to(part)
    return here


def cmd_describe(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    if args.what.endswith((".yaml", ".yml")):
        found = offered(args.what)
        out.write(json.dumps(found, indent=2) + "\n" if args.json else offers(found))
        return 0
    cls = load_class(args.what, "class")
    if not issubclass(cls, Measurement | Strategy):
        raise ConfigError(f"{args.what} is neither a Measurement nor a Strategy")
    of_class = describe(cls)
    text = json.dumps(of_class, indent=2, ensure_ascii=False) + "\n"
    out.write(text if args.json else described(of_class))
    return 0


def cmd_publish(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    to = Path(args.to).expanduser()
    steps = Steps(err)
    try:
        files = Files(
            own=args.files,
            artifacts=args.artifact,
            named=[Path(each).expanduser() for each in args.file],
            most=None if args.include_large else LARGEST,
        )
        studies = [Path(each).expanduser() for each in args.studies]
        done = publish(studies, to, steps.warn, steps, files)
    except BaseException:
        steps.done(ok=False)
        raise
    steps.done()
    for each in done:
        if each.warning is not None:
            print(f"k4opt: warning: {printable(each.warning)}", file=err)
    if args.json:
        _print({"published": [_published(each) for each in done]}, out)
    else:
        out.write("\n".join(told_published(each, to, color(out)) for each in done))
    return 0


def _published(each: Published) -> dict[str, object]:
    return {
        "id": each.id,
        "title": each.title,
        "snapshot": each.snapshot,
        "new": each.new,
        "sheet": each.sheet,
        "outcomes": dict(each.outcomes),
        "files": list(each.files),
        "commands": each.commands,
        "missing": list(each.misses),
        "withheld": list(each.withheld),
    }


def told_published(each: Published, to: Path, colored: bool = False) -> str:
    """What ``k4opt publish`` says of a study it published into ``to``."""
    style = Style(colored)
    lines = [f"published {printable(homed(str(each.directory)))}: {printable(each.title)}"]
    told = ", ".join(f"{count} {name}" for name, count in each.outcomes.items())
    rows = [("candidates", told or "none")]
    rows.append(("snapshot", each.snapshot + ("" if each.new else ", unchanged")))
    rows.append(("sheet", each.sheet))
    files = ", ".join(each.files[:3]) + f", and {len(each.files) - 3} more" * (len(each.files) > 3)
    rows.append(("files", files or "none; --files, --artifact or --file publish some"))
    rows.append(("commands", "to run each candidate again" if each.commands else "none"))
    rows.append(("rerun", f"needs {', '.join(each.misses)}" if each.misses else "ready"))
    rows += [("withheld", why) for why in each.withheld]
    rows.append(("Studio", f"in the catalog of {homed(str(to))}, as ?study={each.id}"))
    lines += [f"  {style.dim(f'{label}:'.ljust(11))} {printable(text)}" for label, text in rows]
    return "\n".join(lines) + "\n"


def cmd_compare(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    first, second = located(args.first), located(args.second)
    differences = differing(first, second)
    comparison = compared(first[1], second[1], (args.first, args.second), differences)
    if args.json:
        _print(as_data(comparison), out)
    else:
        out.write(told(comparison))
    return 0


def cmd_show(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    _, colon, number = args.what.rpartition(":")
    one = bool(colon) and number.isdigit()
    place = place_of(args.what)
    found = candidate_shown(args.what) if one else study_shown(Path(place).expanduser())
    if args.json:
        _print(found, out)
    elif one:
        out.write(told_candidate(found, place, color=color(out)))
    else:
        out.write(told_study(found, place, color=color(out)))
    return 0


def cmd_schema(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    _print(json_schema(), out)
    return 0
