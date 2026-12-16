"""What the command lines that evaluate candidates share (``k4opt evaluate``, ``k4opt optimize``,
both of the optimization component, which reads the studies they run): the evaluator class of a
binding (``--evaluator``), and where the tasks run (``--on``, ``--workers``, ``--jobs``). The
execution component registers no command of its own."""

from __future__ import annotations

import argparse
import contextlib
import os
import stat
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal, TextIO

from k4opt.evaluation import EvaluationContractError, EvaluatorProtocol, load_evaluator
from k4opt.execution._where import Workers
from k4opt.execution.batch import LAUNCH_NAME, SCHEDULERS_NAME
from k4opt.execution.errors import RunError
from k4opt.terminal import Steps, Style, color, homed
from k4opt.workspace import find_root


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
) -> Workers:
    """Where the tasks of the command ``args`` was read for run: its profile (``--on``), with
    ``--workers``, or ``--jobs`` and ``--runtime``; ``default`` is the workers of this machine
    when nothing says.

    For a batch profile, what the profile leaves unsaid is settled first
    (:mod:`k4opt.execution._placement`): its environment, how long a job may run (asked at
    ``stdin`` if no option says), and a copy of the code where the batch system's machines would
    not see it. What will be used is printed on ``err``. This process then becomes the same
    command run in that environment (:mod:`k4opt.execution._restart`): it returns only in that
    process, which reads what was settled and settles nothing again. Raises
    :class:`~k4opt.execution.profiles.ProfileError` for a profile that is not there or options
    that do not fit it, and :class:`~k4opt.execution.RunError` where the jobs could not run."""
    from k4opt.execution import _entry, _kerberos, _placement, _restart, _where
    from k4opt.execution.batch import _relay
    from k4opt.execution.profiles import ProfileError, batch_of, local_workers, profile_named

    err, stdin = err or sys.stderr, stdin or sys.stdin
    _study_found(args, final=False)  # one that cannot be looked at: once the ticket is made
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
        _relay.claim()  # in a container: none of what runs the study is given its relay
        _where.contained(tuple(launch["container"]))
        # a study may run longer than a ticket lasts: made new while this process runs (in a
        # container, by the host, where the ticket is)
        if not _where.container():
            _kerberos.keep(err, stdin, ask=False)
        if _placement.LOCAL in launch:  # a batch study resumed on this machine, as it was started
            local: Workers = launch[_placement.LOCAL]["workers"]
            return local
        name = Path(args.output).name if getattr(args, "output", None) else None
        return batch_of(profile, args.jobs or int(launch["jobs"]), launch, name)
    entered = _entry.taken()
    if entered is not None:  # started again in what the profile runs on: as the host resolved it
        _entry.check_seen(entered)
        profile = entered.profile
        _where.contained(profile.container)
    else:
        profile = profile_named(args.on)
    # the options that do not fit the profile: said before a container or Key4hep is started
    if not profile.batch:
        for given, name in ((runtime, "--runtime"), (memory, "--memory")):
            if given is not None:
                raise ProfileError(
                    f"{name} is for a batch profile; {profile.name!r} runs on this machine"
                )
        workers = local_workers(profile, workers=args.workers, jobs=args.jobs, default=default)
    elif args.workers is not None:
        raise ProfileError(
            f"--workers is for this machine; {profile.name!r} runs batch jobs (--jobs)"
        )
    if not _where.container():  # its own Kerberos ticket, for as long as it runs
        _kerberos.keep(err, stdin, ask=entered is None)  # asked on the host, if at all
    _study_found(args, final=True)
    if entered is None and profile.entered:
        _enter(profile, args, err)  # returns only for a resume that runs on its own recipe
    if not profile.batch:
        if getattr(args, "resume", False) and getattr(args, "output", None) is not None:
            _resume_here(args, workers, err, steps)  # returns only for a study started here
        _relay.claim()  # runs the study here, started again no more: its tasks get no relay
        return workers
    if steps.live:  # what k4opt says, apart from the command it was given
        print(file=err)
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
    before = None if recorded is None else _placement.profile_of(recorded)
    scheduler = profile.scheduler
    # before anything is asked or copied: whether jobs can be submitted from this shell at all
    # (a container, a machine that does not submit there), before anything that depends on the
    # machine's filesystems is looked for; then where what is kept of them goes can be written
    scheduler.check(profile.settings or {}, None, None)
    unreachable = _unreachable(profile)
    early = profile
    if before is not None and not early.environment:  # its own: nothing of this shell's
        early = replace(early, environment=before.environment)
    if not early.environment or "directory" not in (early.settings or {}):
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
        steps.warn(
            "This stops when you log out. To keep it running, start it inside tmux:\n"
            "systemd-run --scope --user tmux new -s study"
        )
    unreachable = _unreachable(profile)
    copy: _placement.Copied | None
    if recorded is not None and before is not None:  # what the jobs run as then; where, as now
        profile = _placement.resumed(before, early, runtime=runtime, memory=memory)
        if not profile.limited:  # nothing says how long a job may run there: asked, never assumed
            profile = replace(
                profile, runtime=_placement.asked_runtime(stdin, err, scheduler.named)
            )
        _admitted(profile)
        copy = _recorded_copy(recorded, err)
    else:
        # what refuses the command is said before anything is asked; a resume of a study
        # without a launch (one started on this machine alone) is set up as a new start is
        if not getattr(args, "resume", False):
            _check_output(args, output, unreachable)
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
        workspace = find_root(args.study)
        copy = _placement.copied(
            workspace,
            output,
            unreachable,
            python=not profile.environment,
            bar=_placement.progress_bar(err, output.parent / _placement.SNAPSHOTS),
        )
        profile = _placement.settled(
            profile,
            unreachable=unreachable,
            python=None if copy is None else copy.python,
            root=None if copy is None else copy.root,
        )
        # what the environment derives from where it runs: found here, left out everywhere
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
    if recorded is not None and recorded.get("cwd"):  # where its recipe ran, wherever given now
        there = Path(recorded["cwd"])
    launch = _placement.launch_of(profile, capacity, copy, there)
    path = _placement.write_launch(launch, profile.directory)
    _started(steps, profile, there)
    _restart.restart(profile, argv_of(relocated(args, copy, here)), path, there)
    # under its recipe already: as it was settled
    return batch_of(profile, capacity, launch, output.name)


def _seen(path: Path) -> bool | OSError:
    """Whether ``path`` is a file, or why it could not be looked at (EOS or AFS, whose Kerberos
    ticket expired: the study's own is made from the key k4opt keeps, if it keeps one)."""
    try:
        return stat.S_ISREG(os.stat(path.expanduser()).st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError as exc:
        return exc


def _study_found(args: argparse.Namespace, *, final: bool) -> None:
    """Raise :class:`RunError` if the study file of ``args`` is not there: a resume of a study
    started with a launch runs from its copy, and the study file given may be gone, moved or
    renamed since. What could not be looked at is said only ``final``ly, once the study's own
    Kerberos ticket was made."""
    study, given = getattr(args, "study", None), getattr(args, "output", None)
    if study is None:
        return
    resumed = isinstance(given, str) and getattr(args, "resume", False)
    launch = Path(str(given)) / LAUNCH_NAME if resumed else None
    copied = _seen(launch) if launch is not None else False
    found = _seen(Path(study))
    if copied is True or found is True:
        return
    if isinstance(copied, OSError) or isinstance(found, OSError):
        if not final:
            return
        what, exc = (study, found) if isinstance(found, OSError) else (launch, copied)
        assert isinstance(exc, OSError)
        raise RunError(f"{what} cannot be read ({exc.strerror or exc})")
    given_in = homed(os.getcwd())
    raise RunError(f"{study}: no such study file (in {given_in}, where the command was given)")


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
    steps("setting up the jobs' environment here")
    try:
        _restart.check(profile, cwd)
    except BaseException:
        steps.done(ok=False)
        raise
    steps.done()


def _check_output(
    args: argparse.Namespace, output: Path, unreachable: Callable[[Sequence[Path]], list[str]]
) -> None:
    """Raise :class:`~k4opt.execution.RunError` for an ``output`` of a new batch study or
    evaluation that cannot be one: where the batch system's machines would not see it, or that
    holds something already (a new study's directory may be there, empty, or with what a start
    killed before its study was written left: where its jobs went)."""
    unseen = unreachable([output.parent])
    if unseen:
        raise RunError(
            f"{output} is on a disk of this machine, which the batch machines do not see; give "
            "an --output on a filesystem they share (at CERN: EOS, AFS)"
        )
    if not output.exists() and not output.is_symlink():
        return
    left = {LAUNCH_NAME, SCHEDULERS_NAME}
    if hasattr(args, "resume") and output.is_dir() and not set(os.listdir(output)) - left:
        return  # a new study's directory: empty, or as a killed start left it
    again = " or --resume the study there" if hasattr(args, "resume") else ""
    raise RunError(f"{output} exists already: give another --output{again}")


def _resume_here(args: argparse.Namespace, workers: Workers, err: TextIO, steps: Steps) -> None:
    """Resume on this machine's ``workers`` the study of ``args`` that was started on a batch
    profile (its ``launch.json`` says so): as the same command run in the environment and from
    the copy of its code it was started with, which its software was recorded under; where it
    runs is chosen anew at each resume, what it runs is the study's. Returns only for a study
    that was started on this machine (nothing to set up again)."""
    from k4opt.execution import _placement, _restart, _where

    output = Path(os.path.abspath(Path(args.output).expanduser()))
    recorded = _placement.read_launch(output / LAUNCH_NAME)
    if recorded is None:
        return
    before = _placement.profile_of(recorded)
    copy = _recorded_copy(recorded, err)
    launch = {
        **recorded,
        _placement.LOCAL: {"workers": workers},
        "container": list(_where.container()),
    }
    if not _where.container():  # in one, the host saw to them: its tickets are not seen here
        _placement.ensure_credentials(afs=str(before.directory).startswith("/afs/"))
    path = _placement.write_launch(launch, before.directory)
    steps.warn(f"resuming on this machine, as the study was started on profile {before.name!r}")
    here, there = _run_from(copy, output, lambda paths: [])
    if recorded.get("cwd"):  # where its recipe ran, wherever the resume is given
        there = Path(recorded["cwd"])
    _started(steps, before, there)
    _restart.restart(before, argv_of(relocated(args, copy, here)), path, there)


def _run_from(
    copy: Any, output: Path, unreachable: Callable[[Sequence[Path]], list[str]]
) -> tuple[Path, Path]:
    """The working directory the command was given in, and the one it runs in under its recipe,
    as its jobs do: the same place in the ``copy`` of the workspace, if one was made."""
    from k4opt.execution import _placement

    here = Path.cwd()
    there = _placement.moved(here, copy)
    if there != here and not there.is_dir():  # a directory the copy does not hold (git ignores)
        there = copy.root / copy.workspace
    if there == here and unreachable([here]):
        there = output.parent  # given from outside the workspace: nothing is read from here
    return here, there


def _unreachable(profile: Any) -> Callable[[Sequence[Path]], list[str]]:
    """What says why the machines of the batch system of ``profile`` would not see paths: those
    on a disk of this machine's own, whatever the batch system."""
    from k4opt.execution.batch import _mounts

    def unreachable(paths: Sequence[Path]) -> list[str]:
        return _mounts.local_paths(list(paths))

    return unreachable


def _verified(launch: Mapping[str, Any]) -> None:
    """Raise :class:`~k4opt.execution.RunError` unless the copy of its code a study was started
    with, as its ``launch`` says, is still there, whole and unchanged."""
    from k4opt.execution import _snapshot

    said = launch.get("snapshot")
    for kind in ("workspace", "python"):
        if said is not None and said[kind] is not None:
            _snapshot.verified(Path(said["root"]) / said[kind])


def _recorded_copy(launch: Mapping[str, Any], err: TextIO) -> Any:
    """The copy of its code a study was started with, as its launch says, which must still be
    there; says on ``err`` if the workspace it was taken from changed since."""
    from k4opt.execution import _placement, _snapshot

    said = launch.get("snapshot")
    if said is None:
        return None
    root = Path(said["root"])
    origin = None if said["origin"] is None else Path(said["origin"])
    counts: dict[str, tuple[int, int]] = {}
    _verified(launch)
    differ = 0
    if said["workspace"] is not None and origin is not None and origin.is_dir():
        with contextlib.suppress(OSError):  # only said: a checkout that cannot be read now
            differ = _snapshot.changed(root / said["workspace"], _snapshot.workspace_files(origin))
        if differ:
            print(
                f"k4opt: resuming with the code the study was started with; {differ} file(s) "
                f"of {origin} changed since, and are not used",
                file=err,
            )
    return _placement.Copied(root, said["workspace"], said["python"], origin, counts)


def relocated(args: argparse.Namespace, copy: Any, cwd: Path) -> argparse.Namespace:
    """``args`` for the same command given elsewhere: its paths absolute (they were relative to
    ``cwd``), and the study, the evaluators' files and the ``--input`` files where the ``copy``
    of the workspace holds them, if one was made."""
    from k4opt.execution._placement import moved

    def absolute(text: str) -> Path:
        return Path(os.path.abspath(cwd / Path(text).expanduser()))

    def held(text: str) -> Path:
        """From the copy where it holds the file (git may ignore one: it does not hold it)."""
        given = absolute(text)
        copied = moved(given, copy)
        return copied if copied != given and copied.is_file() else given

    there = argparse.Namespace(**vars(args))
    there.study = str(held(args.study))
    if getattr(args, "output", None) is not None:
        there.output = str(absolute(args.output))
    there.reuse = [str(absolute(each)) for each in getattr(args, "reuse", None) or []]
    inputs = []
    for assignment in getattr(args, "input", None) or []:
        label, separator, text = assignment.partition("=")
        if not (separator and text):
            inputs.append(assignment)
            continue
        inputs.append(f"{label}={held(text)}")
    if hasattr(args, "input"):
        there.input = inputs
    evaluators = []
    for binding, reference in getattr(args, "evaluator", None) or []:
        file, colon, name = reference.rpartition(":")
        if colon and file.endswith(".py"):
            reference = f"{held(file)}:{name}"
        evaluators.append((binding, reference))
    there.evaluator = evaluators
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
            positional.append(_text(value))
        elif isinstance(action, argparse._StoreTrueAction):
            options += [action.option_strings[-1]] if value else []
        elif isinstance(action, argparse._AppendAction):
            options += [f"{action.option_strings[-1]}={_text(each)}" for each in value or []]
        elif value is not None and value != action.default:
            # a memory as it was read, in bytes: a number alone would be read as gigabytes
            text = f"{value}B" if action.dest == "memory" else _text(value)
            options.append(f"{action.option_strings[-1]}={text}")
    return [args.command, *positional, *options]


def _text(value: object) -> str:
    """An argument's value as it is written: a pair as ``A=B`` (``--evaluator``)."""
    if isinstance(value, tuple):
        return "=".join(str(part) for part in value)
    return str(value)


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
