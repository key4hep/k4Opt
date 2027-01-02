"""Where the tasks of a study run, as ``k4opt run`` is told (``--on``, ``--workers``, ``--jobs``),
and the command started again there. The execution component registers no command of its own."""

from __future__ import annotations

import argparse
import contextlib
import os
import shlex
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal, TextIO

from k4opt.execution._where import Workers
from k4opt.execution.batch import LAUNCH_NAME
from k4opt.execution.errors import RunError
from k4opt.terminal import Steps, Style, color, homed
from k4opt.workspace import find_root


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
    parser.add_argument(
        "--runtime",
        type=runtime,
        metavar="TIME",
        help=(
            "on a batch profile, how long one job may run: a duration (20m, 8h, 2d), or on "
            "HTCondor at CERN one of its job flavours (workday). A task that needs longer is "
            "stopped, and the study with it. Asked for at the terminal if neither this nor the "
            "profile says"
        ),
    )
    parser.add_argument(
        "--memory",
        type=memory,
        metavar="SIZE",
        help=(
            "on a batch profile, how much memory every job may use (8GB). A job that uses more "
            "is stopped, and the study with it, saying what it used. Asked for at the terminal "
            "if neither this nor the profile says"
        ),
    )


def placed(
    args: argparse.Namespace,
    default: int | Literal["auto", "inline"],
    err: TextIO | None = None,
    stdin: TextIO | None = None,
    check: Callable[[Workers | None], object] | None = None,
) -> Workers:
    """Where the tasks of the command ``args`` was read for run: its profile (``--on``), with
    ``--workers``, or ``--jobs`` and ``--runtime``; ``default`` is the workers of this machine
    when nothing says. ``args.names``, if there is one, are files of the workspace that are copied
    though git ignores them.

    What the study runs is settled first (:mod:`k4opt.execution._placement`): the environment and
    a copy of the code, or, for a resume, those it was started with; for a batch profile also how
    long a job may run (asked at ``stdin`` if no option says), and what will be used is printed on
    ``err``. ``check`` raises for a command that could not run (a mistake in the study's file),
    before anything is copied; it is given the workers of this machine, ``None`` for a batch
    system. This process then becomes the same
    command run in that environment (:mod:`k4opt.execution._restart`): it returns only in that
    process, which reads what was settled and settles nothing again. Raises
    :class:`~k4opt.execution.profiles.ProfileError` for a profile that is not there or options
    that do not fit it, and :class:`~k4opt.execution.RunError` where the jobs could not run."""
    from k4opt.execution import _entry, _kerberos, _placement, _restart, _where
    from k4opt.execution.batch._mounts import local_paths as unreachable
    from k4opt.execution.profiles import ProfileError, batch_of, local_workers, profile_named

    err, stdin = err or sys.stderr, stdin or sys.stdin
    _kerberos.keep(args, err)  # first: what is read below may be on EOS or AFS
    study, given = getattr(args, "study", None), getattr(args, "output", None)
    # a resume of a study started with a launch runs from its copy: the study file given may be
    # gone, moved or renamed since
    copied = (
        isinstance(given, str)
        and getattr(args, "resume", False)
        and (Path(given).expanduser() / LAUNCH_NAME).is_file()
    )
    if study is not None and not copied and not Path(study).expanduser().is_file():
        given_in = homed(os.getcwd())
        raise RunError(f"{study}: no such study file (in {given_in}, where the command was given)")
    steps = Steps(err)
    runtime = getattr(args, "runtime", None)
    memory = getattr(args, "memory", None)
    told = os.environ.get(_placement.LAUNCH)
    if told and os.environ.get(_restart.UNDER):  # started again: all of it was settled
        launch = _placement.read_launch(Path(told))
        if launch is None:
            raise RunError(f"{told}, which says what this k4opt was started with, is gone")
        profile = _placement.profile_of(launch)
        _restart.under(profile)  # the recipe it says, or this is another's launch
        # this process's alone: a k4opt that a measurement class runs is started as any other
        del os.environ[_placement.LAUNCH], os.environ[_restart.UNDER]
        _where.launched(launch)
        _from_copies(launch)
        _where.contained(tuple(launch["container"]))
        _runs_here(profile, [study, given], steps)
        if not profile.batch:
            assert profile.workers is not None
            return profile.workers
        name = Path(args.output).name if getattr(args, "output", None) else None
        return batch_of(profile, args.jobs or int(launch["jobs"]), name)
    entered = _entry.taken()
    if entered is not None:  # started again in what the profile runs on: as the host resolved it
        _entry.check_seen(entered)
        profile = entered.profile
        _where.contained(profile.container)
    else:
        profile = profile_named(args.on)
    # the options that do not fit the profile: said before a container or Key4hep is started
    if not profile.batch:
        for value, name in ((runtime, "--runtime"), (memory, "--memory")):
            if value is not None:
                raise ProfileError(
                    f"{name} is for a batch profile; {profile.name!r} runs on this machine"
                )
        workers = local_workers(profile, workers=args.workers, jobs=args.jobs, default=default)
    elif args.workers is not None:
        raise ProfileError(
            f"--workers is for this machine; {profile.name!r} runs batch jobs (--jobs)"
        )
    ticket = _placement.needs_ticket(profile, [study, given])
    if entered is None and ticket:  # once: not by the k4opt this one starts
        _placement.said_ticket(steps, profile)
    if entered is None and profile.entered:
        _enter(profile, args, err)  # returns only for a resume that runs on its own recipe
    if not profile.batch:
        return _started_here(args, workers, err, steps, check)
    steps.apart()  # what k4opt says, from the command it was given
    capacity = args.jobs or profile.jobs
    if capacity is None:
        raise ProfileError(
            f"profile {profile.name!r} does not say how many jobs to submit at once; give "
            "jobs: in the profile, or --jobs"
        )
    output = Path(os.path.abspath(Path(args.output).expanduser()))
    recorded = (
        _placement.read_launch(output / LAUNCH_NAME) if getattr(args, "resume", False) else None
    )
    if recorded is None and getattr(args, "resume", False) and (output / "study.json").is_file():
        raise RunError(
            "the study was started without copies of what it runs (from Python, or by an earlier "
            "k4opt): go on with it on this machine (--on local), or start it again with another "
            "--output"
        )
    before = None if recorded is None else _placement.profile_of(recorded)
    scheduler = profile.scheduler
    # before anything is asked or copied: whether jobs can be submitted from this shell at all
    # (a container, a machine that does not submit there), before anything that depends on the
    # machine's filesystems is looked for; then where what is kept of them goes can be written
    scheduler.check(profile.settings or {}, None, None)
    # where a link of this machine's own leads to what the jobs see, they are given that
    output = _placement.seen_as(output.parent, unreachable) / output.name
    args = argparse.Namespace(**{**vars(args), "output": str(output)})
    if "directory" in (profile.settings or {}):
        named = _placement.seen_as(Path((profile.settings or {})["directory"]), unreachable)
        profile = replace(profile, settings={**(profile.settings or {}), "directory": named})
    early = profile
    if recorded is not None and before is not None and not before.batch:
        seen = _placement.of_the_machine(unreachable)
        _placement.check_seen(output, recorded["snapshot"], before.environment, seen)
    if before is not None and not early.environment:  # its own: nothing of this shell's
        early = replace(early, environment=before.environment)
    # a new study's always: a home its jobs would not see is refused before anything is asked
    if recorded is None or not early.environment or "directory" not in (early.settings or {}):
        early = _placement.settled(early, unreachable=unreachable)
    directory = _placement.directory_of(early)
    # what the profile says of its batch system (a flavour, a site's settings) is checked
    # before anything is asked or copied, not once the command started again in its environment
    scheduler.check_settings(early.settings or {})
    if not _where.container():  # what concerns the machine was said there, before the container
        _placement.ensure_credentials(afs=str(directory).startswith("/afs/"))
    unseen = unreachable([directory])
    if unseen:
        raise RunError("; ".join(unseen))
    _placement.writable(directory)
    if not _where.container() and _placement.ends_with_logout():
        steps.warn(_placement.LOGOUT)
    if recorded is not None and before is not None:  # what the jobs run as then; where, as now
        profile = _placement.resumed(before, early, runtime=runtime, memory=memory)
        if not profile.limited:  # nothing says how long a job may run there: asked, never assumed
            profile = replace(
                profile, runtime=_placement.asked_runtime(stdin, err, scheduler.named)
            )
        if profile.memory is None and not before.batch:
            profile = replace(profile, memory=_placement.asked_memory(stdin, err))
        _admitted(profile)
        copy = _recorded_copy(recorded, args, err, unreachable)
    else:
        # what refuses the command is said before anything is asked; a resume of a study killed
        # before its study.json was written is set up as a new start is
        if not getattr(args, "resume", False):
            _check_output(output, unreachable)
        if check is not None and not profile.environment:  # else its lines set the variables
            check(None)
        if runtime is not None:
            profile = replace(profile, runtime=runtime)
        elif not profile.limited:
            profile = replace(
                profile, runtime=_placement.asked_runtime(stdin, err, scheduler.named)
            )
        if memory is not None:
            profile = replace(profile, memory=memory)
        elif profile.memory is None:
            profile = replace(profile, memory=_placement.asked_memory(stdin, err))
        if "directory" not in (profile.settings or {}):  # as settled: where Slurm reads its check
            assert early.settings is not None
            settled_in = {"directory": early.settings["directory"]}
            profile = replace(profile, settings={**(profile.settings or {}), **settled_in})
        _admitted(profile)  # before anything is copied: what a job asks for, as it will
        copy = _placement.copied(
            find_root(args.study),
            output,
            unreachable,
            software=not profile.environment,
            named=[Path(args.study).expanduser(), *getattr(args, "names", ())],
            bar=_placement.progress_bar(err, output.parent / _placement.SNAPSHOTS),
        )
        profile = _placement.settled(profile, unreachable=unreachable, frozen=copy.frozen)
        if copy.frozen is None:  # what a profile's own lines derive from where they run
            _placement.private(profile.directory)  # which their recipe is written into
            steps("checking what the jobs' environment depends on")
            environment = _placement.with_context(
                profile.environment, profile.directory, cwd=_run_from(copy, output, unreachable)[1]
            )
            profile = replace(profile, environment=environment)
            steps.done()
    unseen = unreachable([profile.directory])
    if unseen:
        raise RunError("; ".join(unseen))
    shown = _placement.described(
        profile, capacity, copy, recorded is not None, Style(color(err)), output
    )
    print(f"\n{shown}\n", file=err)
    here, there = _run_from(copy, output, unreachable)
    if recorded is not None and not unreachable([ran := _ran_in(recorded, copy)]):
        there = ran  # where its recipe ran, wherever given now
    _placement.private(profile.directory)  # which the jobs read the environment from
    kept = (
        _placement.keep_environment(profile, unreachable)
        if recorded is None
        else recorded["environment"]
    )
    launch = _placement.launch_of(profile, capacity, copy, kept, there)
    path = _placement.write_launch(launch, profile.directory)
    _started(steps, profile, there)
    _restart.restart(profile, argv_of(relocated(args, copy, here)), path, there)
    # under its recipe already: as it was settled
    return batch_of(profile, capacity, output.name)


def _runs_here(profile: Any, paths: Sequence[str | None], steps: Steps) -> None:
    """Make this process the one that runs the study, which reads and writes ``paths``."""
    from k4opt.execution import _placement, _where
    from k4opt.execution.batch import _relay

    _relay.claim()  # in a container: none of what runs the study is given its relay
    # a study may run longer than a ticket lasts: renewed while this process runs (in a
    # container, by the host, where the ticket is)
    if not _where.container():
        needed = _placement.needs_ticket(profile, paths)
        _placement.keep_credentials(steps.warn_amid if needed else None)


def _enter(profile: Any, args: argparse.Namespace, err: TextIO) -> None:
    """Run the command again in what ``profile`` runs on (:mod:`k4opt.execution._entry`): its
    container, the software it names. Returns only where there is nothing to enter: a resume,
    without a container, of a study that keeps the recipe it was started with (``launch.json``),
    which runs on it as it does on any profile."""
    from k4opt.execution import _entry, _placement
    from k4opt.execution.batch import _schedulers

    recorded = None
    left: list[dict[str, str]] = []  # the batch systems the study may still have jobs on
    output = getattr(args, "output", None)
    if isinstance(output, str):
        directory = Path(os.path.abspath(Path(output).expanduser()))
        if getattr(args, "resume", False):
            recorded = _placement.read_launch(directory / LAUNCH_NAME)
        # also for a new study: one in the directory of a start that came to nothing (killed as
        # its first job ran) removes the jobs that start left first, through the relay
        if profile.container and directory.is_dir():
            left = _schedulers.active(directory)
    _entry.reached(profile, left)  # said before anything is set up
    if recorded is not None:
        if not profile.container:
            return
        _placement.profile_of(recorded)  # a launch this k4opt can read
        _verified(recorded)  # before its recipe runs: the code it puts first is the study's
    argv = argv_of(relocated(args, None, Path.cwd()))
    _entry.enter(profile, args, argv, err, recorded, left)


def _admitted(profile: Any) -> None:
    """Check, once how long a job of ``profile`` runs and how much memory it has are known, that
    its batch system would take such a job (:attr:`~k4opt.execution.batch.Scheduler.check`):
    how long, as the profile, or its batch system's settings, say it."""
    settings = profile.settings or {}
    runtime = profile.runtime
    if runtime is None:
        runtime = profile.scheduler.runtime(settings)
    if runtime is not None:
        profile.scheduler.check(settings, runtime, profile.memory)


def _started(steps: Steps, profile: Any, cwd: Path) -> None:
    """Check, as a step ``steps`` shows, that the environment of ``profile`` sets up here in
    ``cwd``, before this process becomes the same command run in it."""
    from k4opt.execution import _restart

    if _restart.under(profile):
        return
    steps("setting up the jobs' environment here" if profile.batch else "starting from the copies")
    try:
        _restart.check(profile, cwd)
    except BaseException:
        steps.done(ok=False)
        raise
    steps.done()


def _check_output(output: Path, unreachable: Callable[[Sequence[Path]], list[str]]) -> None:
    """Raise :class:`~k4opt.execution.RunError` for an ``output`` that the batch system's machines
    would not see."""
    if unreachable([output.parent]):
        raise RunError(
            f"{output} is on a disk of this machine, which the batch machines do not see; give "
            "an --output on a filesystem they share (at CERN: EOS, AFS)"
        )


def _started_here(
    args: argparse.Namespace,
    workers: Workers,
    err: TextIO,
    steps: Steps,
    check: Callable[[Workers | None], object] | None = None,
) -> Workers:
    """Start the command of ``args`` again on ``workers`` of this machine, from copies of its code
    in the environment of this shell; a resume, from the copies and in the environment its study
    was started with, wherever that was. Returns only for a resume of a study that was started
    without copies (from Python), which goes on as it was started, in this process."""
    from k4opt.execution import _placement, _restart, _where
    from k4opt.execution.batch._mounts import local_paths

    def seen(paths: Sequence[Path]) -> list[str]:
        return []  # this machine sees all of it

    output = Path(os.path.abspath(Path(args.output).expanduser()))
    resume = getattr(args, "resume", False)
    recorded = _placement.read_launch(output / LAUNCH_NAME) if resume else None
    profile = replace(_placement.here(workers), container=_where.container())
    if recorded is not None:
        before = _placement.profile_of(recorded)
        if before.batch:
            said = f"resuming on this machine, as the study was started on profile {before.name!r}"
            steps.warn(said)
            if not _where.container():  # in one, the host saw to them
                _placement.ensure_credentials(afs=str(before.directory).startswith("/afs/"))
        copy = _recorded_copy(recorded, args, err, seen)
        profile = replace(profile, environment=before.environment)
        kept = recorded["environment"]
    else:
        if resume and (output / "study.json").is_file():
            _runs_here(profile, [args.study, args.output], steps)
            return workers
        if check is not None:
            check(workers)
        copies = output.parent / _placement.SNAPSHOTS
        copy = _placement.copied(
            find_root(args.study),
            output,
            seen,
            software=True,
            named=[Path(args.study).expanduser(), *getattr(args, "names", ())],
            bar=_placement.progress_bar(err, copies),
        )
        assert copy.frozen is not None
        home = f"export HOME={shlex.quote(os.path.expanduser('~'))}"
        profile = replace(profile, environment=(home, *copy.frozen.lines))
        _said_left_out(copy, steps)
        # where every machine that sees the output finds it, if it can be written
        kept = None
        if not local_paths([output.parent]):
            try:
                kept = _placement.keep_environment(profile, local_paths)
            except RunError as exc:
                steps.warn(f"the study can be resumed on this machine only: {exc}")
        kept = kept or _placement.keep_environment(profile, seen)
    here, there = _run_from(copy, output, seen)
    if recorded is not None and (ran := _ran_in(recorded, copy)).is_dir():
        there = ran  # where its recipe ran
    _placement.private(profile.directory)  # the environment is written there too
    launch = _placement.launch_of(profile, None, copy, kept, there)
    path = _placement.write_launch(launch, profile.directory)
    _started(steps, profile, there)
    _restart.restart(profile, argv_of(relocated(args, copy, here)), path, there)
    return workers


def _said_left_out(copy: Any, steps: Steps) -> None:
    """Warn of what a study on this machine goes without (what looks like a credential), and of
    the software that is not copied."""
    from k4opt.execution import _placement

    if copy.frozen.secrets:
        steps.warn(
            f"the study runs without {', '.join(copy.frozen.secrets)}: the value looks like a "
            "secret"
        )
    for path in copy.kept:
        steps.warn(f"{homed(path)} is not copied{copy.why(path)}: changing it stops the study")
    for path, name in _placement.used_in_place(copy.frozen.lines, copy):
        steps.warn(f"{homed(path)} ({name}) is not copied: changing it stops the study")
    if copy.left:
        more = f" and {len(copy.left) - 3} more" if len(copy.left) > 3 else ""
        steps.warn(f"{', '.join(copy.left[:3])}{more} not copied: named like credentials")


def _from_copies(launch: Mapping[str, Any]) -> None:
    """Say, in the process ``launch`` started, what its copies were made from: what git says of
    them, and where a person has the files a message names."""
    from k4opt import revision, workspace

    said = launch["snapshot"]
    root = Path(said["root"])
    originals = {str(root / name): path for name, path in said["originals"].items()}
    revision.copied(
        {
            root / name: revision.Checkout.from_dict(each)
            for name, each in said["checkouts"].items()
        },
        originals,
    )
    for copy, original in originals.items():
        workspace.copied(Path(copy), Path(original))
    workspace.copied(root / said["workspace"], Path(said["origin"]))


def _run_from(
    copy: Any, output: Path, unreachable: Callable[[Sequence[Path]], list[str]]
) -> tuple[Path, Path]:
    """The working directory the command was given in, and the one it runs in under its recipe,
    as its jobs do: the same place in the ``copy`` of the workspace."""
    from k4opt.execution import _placement

    here = Path.cwd()
    there = _placement.moved(here, copy)
    if there != here and not there.is_dir():  # a directory the copy does not hold (git ignores)
        there = copy.root / copy.workspace
    if there == here and unreachable([here]):
        there = output.parent  # given from outside the workspace: nothing is read from here
    return here, there


def _ran_in(launch: Mapping[str, Any], copy: Any) -> Path:
    """Where the recipe of the study of ``launch`` ran; in a workspace that was copied again
    (:func:`_recorded_copy`), the same place in the new copy."""
    said = launch["snapshot"]
    cwd, old = Path(launch["cwd"]), Path(said["root"], said["workspace"])
    if copy.workspace == said["workspace"] or not cwd.is_relative_to(old):
        return cwd
    workspace: Path = Path(copy.root) / copy.workspace
    new = workspace / cwd.relative_to(old)
    return new if new.is_dir() else workspace


def _verified(launch: Mapping[str, Any]) -> None:
    """Raise :class:`~k4opt.execution.RunError` unless the copy of its code a study was started
    with, as its ``launch`` says, is still there, whole and unchanged."""
    from k4opt.execution import _snapshot

    said = launch["snapshot"]
    for name in (said["workspace"], *said["software"]):
        _snapshot.verified(Path(said["root"]) / name)


def _changed_since(launch: Mapping[str, Any]) -> list[Path]:
    """The files of the workspace that the copy ``launch`` says of was taken from that differ from
    it now; empty if they cannot be compared now."""
    from k4opt.execution import _snapshot

    said = launch["snapshot"]
    if Path(said["origin"]).is_dir():
        with contextlib.suppress(OSError, RunError):
            return _snapshot.changed(Path(said["root"]) / said["workspace"], Path(said["origin"]))
    return []


def _recorded_copy(
    launch: Mapping[str, Any], args: argparse.Namespace, err: TextIO, unreachable: Any
) -> Any:
    """The copy of its code a study was started with, as its launch says, which must still be
    there; says on ``err`` if the workspace it was taken from changed since, apart from the
    study of ``args`` itself, whose changes the command looks at. Where the command measures
    again with classes that were edited (``args.edited``: their files and those they import), a
    new workspace part is made from that copy with those files and the ones the study names
    (``args.names``) as they are now; nothing else of it changes, and the software stays as it was
    started with."""
    from k4opt.execution import _placement
    from k4opt.revision import Checkout

    said = launch["snapshot"]
    root, origin = Path(said["root"]), Path(said["origin"])
    counts: dict[str, tuple[int, int]] = {}
    study = args.study
    edited = getattr(args, "edited", [])
    taken = [Path(study).expanduser(), *(getattr(args, "names", ()) if edited else ()), *edited]
    _verified(launch)
    new = {os.path.realpath(each) for each in taken}
    if differ := sum(os.path.realpath(each) not in new for each in _changed_since(launch)):
        going = "the fixed classes and " if edited else ""
        print(
            f"k4opt: going on with {going}the files the study was started with; {differ} of "
            f"{origin} changed since, and are not used",
            file=err,
        )
    software, kept = tuple(said["software"]), tuple(said["kept"])
    checkouts = {name: Checkout.from_dict(each) for name, each in said["checkouts"].items()}
    copy = _placement.Copied(
        root,
        said["workspace"],
        software,
        origin,
        counts,
        checkouts=checkouts,
        kept=kept,
        originals=said["originals"],
    )
    if not edited:
        return copy
    bar = _placement.progress_bar(err, root)
    return _placement.recopied(copy, find_root(study), unreachable, taken, bar)


def relocated(args: argparse.Namespace, copy: Any, cwd: Path) -> argparse.Namespace:
    """``args`` for the same command given elsewhere: its paths absolute (they were relative to
    ``cwd``), and the study where the ``copy`` of the workspace holds it."""
    from k4opt.execution._placement import moved

    def absolute(text: str) -> Path:
        return Path(os.path.abspath(cwd / Path(text).expanduser()))

    there = argparse.Namespace(**vars(args))
    given = absolute(args.study)
    copied = moved(given, copy)  # git may ignore the file: the copy does not hold it then
    there.study = str(copied if copied != given and copied.is_file() else given)
    there.output = str(absolute(args.output))
    return there


def argv_of(args: argparse.Namespace) -> list[str]:
    """The command line that is read as ``args``: the command, its positional arguments, then
    each option that was given, as ``--option=value``."""
    from k4opt.cli import build_parser

    commands = next(
        action
        for action in build_parser()._actions
        if isinstance(action, argparse._SubParsersAction)
    )
    parser = commands.choices[args.command]
    positional: list[str] = []
    options: list[str] = []
    for action in parser._actions:
        if isinstance(action, argparse._HelpAction):
            continue
        value = getattr(args, action.dest, None)
        if not action.option_strings:
            positional.append(str(value))
        elif isinstance(action, argparse._StoreTrueAction):
            options += [action.option_strings[-1]] if value else []
        elif isinstance(action, argparse._AppendAction):
            options += [f"{action.option_strings[-1]}={each}" for each in value or []]
        elif value is not None and value != action.default:
            # a memory as it was read, in bytes: a number alone would be read as gigabytes
            text = f"{value}B" if action.dest == "memory" else str(value)
            options.append(f"{action.option_strings[-1]}={text}")
    return [args.command, *positional, *options]


def memory(text: str) -> int:
    """``--memory``: how much memory every job may use, in bytes."""
    from k4opt.execution.profiles import memory_bytes

    try:
        return memory_bytes(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def runtime(text: str) -> int:
    """``--runtime``: how long one job may run, in seconds."""
    from k4opt.execution.profiles import runtime_seconds

    try:
        return runtime_seconds(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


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
    """``--workers``: a number, ``auto`` or ``inline``; the type of the
    option of every command that evaluates candidates."""
    if text in ("auto", "inline"):
        return text
    try:
        number = int(text)
    except ValueError:
        number = 0
    if number < 1:
        raise argparse.ArgumentTypeError(
            f"expected a number of workers, auto or inline, got {text!r}"
        )
    return number
