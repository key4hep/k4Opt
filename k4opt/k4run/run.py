"""Run a ``k4run`` job once, from a copy of its directory, with its command, exit code, logs and
resolved options kept in the stage's directory.

The stage's directory holds what k4opt keeps of the run (the output ``events.edm4hep.root``, the
logs, ``k4run.json``, ``joboptions.txt`` and k4opt's own options file ``k4opt.opts.py``) and the
job's working directory ``job/``: a writable copy of the stage's ``directory`` (a reconstruction
such as CLD's runs only from its own directory: its Pandora settings name files relative to it),
or an empty directory, where whatever else the job writes (histograms, ``cdb.log``) stays.

A run and the dry run that stands for it prepare the job alike (:func:`_prepare`): the copy, the
stage's ``edits`` made in it (values of its XML files a parameter sets, :mod:`k4opt.xmlio`), and
k4opt's options file. An edit that cannot be made fails the run before k4run starts; the original
directory is never written.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from k4opt import program
from k4opt.errors import XmlError, exists, is_file, is_io_failure, realpath
from k4opt.frozen import Json
from k4opt.k4run.command import check_options, k4run_arguments, map_keys, wiring
from k4opt.k4run.errors import K4runError
from k4opt.k4run.joboptions import verify
from k4opt.terminal import duration
from k4opt.xmlio import Applied, Edit, apply_edits, identity

OUTPUT = "events.edm4hep.root"
"""The file the job writes (``IOSvc.Output``), in the stage's directory."""

JOB = "job"
"""The job's working directory, inside the stage's."""

LOG_FILES: Mapping[str, str] = {
    "stdout": "k4run.stdout.log",
    "stderr": "k4run.stderr.log",
    "command": "k4run.json",
    "joboptions": "joboptions.txt",
    "options": "k4opt.opts.py",
}
"""The files besides its output that a run keeps in the stage's directory, by role: the logs, the
command record (written once k4run ended), the job's resolved options (written by Gaudi as the job
starts) and k4opt's options file, which has Gaudi write them."""

DRY_RUN_TIMEOUT = 300.0
"""Seconds a dry run (:func:`dry_run`) may take: the job's options files run, nothing else."""


@dataclass(frozen=True, slots=True)
class ReconstructionRun:
    """What one ``k4run`` invocation left behind.

    ``error`` is ``None`` only if ``k4run`` exited with status 0, wrote ``output`` and its
    resolved options show that it read the geometry and the input k4opt gave it and wrote
    ``output``; otherwise it says what went wrong. ``returncode`` is ``None`` if the process never
    ran, or was killed because it ran out of time. ``files`` are those of :data:`LOG_FILES` that
    exist, by role, and ``edm4hep``, the output, if it exists. ``peak_memory_bytes`` is that of
    k4run (:attr:`k4opt.program.ProgramRun.peak_memory_bytes`), ``observed`` how it was observed
    and ``trace`` where its raw traces are (:attr:`k4opt.program.ProgramRun.trace`). ``edits``
    are the stage's edits as they were made in the job's copy of its directory, and ``edited``
    holds, by file (relative to it), its identity before (``source``) and as prepared
    (``prepared``); both are empty unless the job was prepared with all of them.
    ``infrastructure`` is true when ``error`` is the machine's, not k4run's: the job's directory
    could not be copied, k4run never ran or what it left could not be kept or read
    (:attr:`k4opt.program.ProgramRun.infrastructure`).
    """

    argv: tuple[str, ...]
    cwd: Path
    returncode: int | None
    output: Path
    files: Mapping[str, Path]
    error: str | None
    peak_memory_bytes: int | None = None
    observed: program.Observation = "none"
    trace: Path | None = None
    edits: tuple[Applied, ...] = ()
    edited: Mapping[str, Mapping[str, Json]] = field(default_factory=dict)
    infrastructure: bool = False


NO_PART = frozenset({".git", "__pycache__"})
"""What lies beside the files of a job and is none of them."""


def _no_part(entry: os.DirEntry[str]) -> bool:
    """Whether ``entry`` is in :data:`NO_PART`, or a directory that holds nothing else."""
    if entry.name in NO_PART:
        return True
    if not entry.is_dir(follow_symlinks=False):
        return False
    with os.scandir(entry.path) as entries:
        inside = list(entries)
    return bool(inside) and all(map(_no_part, inside))


def _left_out(directory: str, _: list[str]) -> set[str]:
    """What a copy of the ``directory`` of a job leaves out."""
    with os.scandir(directory) as entries:
        return {entry.name for entry in entries if _no_part(entry)}


def job_files(directory: Path) -> dict[str, Path]:
    """Every file below ``directory``, but for :data:`NO_PART`, by its path relative to it
    (``PandoraSettingsCLD/...``), sorted, as the job's copy of it holds them: links followed, as
    copying does, so a link to a directory elsewhere holds that directory's files. These files are
    all a copy holds, so that they identify it. Raises :class:`K4runError` for a link to a
    directory it lies in (``loop -> .``): its files would never end, nor would a copy of it; for
    a link that leads nowhere, which a copy cannot follow either; and for an empty directory,
    which a copy holds but no file identifies: a job that looks whether it is there would run
    otherwise than its files say."""
    found: dict[str, Path] = {}

    def walk(here: Path, relative: PurePosixPath, ancestors: frozenset[str]) -> None:
        real = realpath(here)
        if real in ancestors:
            raise K4runError(
                f"{here} is a link to a directory it lies in ({real}): its files, and a copy of "
                "them, would never end; remove the link"
            )
        with os.scandir(here) as entries:
            listed = sorted(entries, key=lambda entry: entry.name)
        if not listed and relative.parts:
            raise K4runError(
                f"{here} is an empty directory: a copy of {directory} holds it, but no file "
                "identifies it; put a file in it, or remove it"
            )
        for entry in listed:
            if _no_part(entry):
                continue
            path, inner = Path(entry.path), relative / entry.name
            if entry.is_dir(follow_symlinks=True):
                walk(path, inner, ancestors | {real})
            elif entry.is_file(follow_symlinks=True):
                found[inner.as_posix()] = path
            elif entry.is_symlink() and not exists(path):
                raise K4runError(
                    f"{path} is a link to {os.readlink(path)}, which does not exist: a copy of "
                    "the directory cannot follow it; remove the link"
                )

    walk(Path(directory), PurePosixPath(), frozenset())
    return dict(sorted(found.items()))


def _make_writable(root: Path) -> None:
    """Give the owner write permission throughout ``root``: a copy keeps the modes of its source,
    so a copy of a read-only tree (CVMFS) would not let the job write next to its own files."""

    def refuse(error: OSError) -> None:  # a directory not listed would stay read-only
        raise error

    # each directory as it is entered (a link to one is not), and each file in it, not a link
    for directory, _, files in os.walk(root, onerror=refuse):
        for path in [directory, *(os.path.join(directory, name) for name in files)]:
            mode = os.lstat(path).st_mode
            if not stat.S_ISLNK(mode):
                os.chmod(path, mode | stat.S_IWUSR)


def _prepare(
    workdir: Path,
    directory: Path | None,
    options_text: str,
    edits: Sequence[Edit],
    sources: Mapping[str, Mapping[str, Json]] | None,
) -> tuple[Path, tuple[Applied, ...], dict[str, dict[str, Json]]]:
    """The job of a run or a dry run, prepared in the new directory ``workdir``: the job's
    working directory (:func:`_stage`), ``edits`` made in it (its files, relative to
    ``directory``, each with the identity ``sources`` gives it, if any:
    :func:`k4opt.xmlio.apply_edits`) and k4opt's options file holding ``options_text``. Returns
    the working directory, the edits as made and the identities of the edited files. Raises
    :class:`K4runError` for an existing ``workdir`` or edits without a ``directory``,
    :class:`~k4opt.errors.XmlError` for an edit that cannot be made, :class:`OSError` if a file
    cannot be written."""
    if edits and directory is None:
        raise K4runError(
            "a value in a file of the job is set in the copy of its directory: name it"
        )
    job = _stage(workdir, directory)
    applied, edited = apply_edits(job, edits, sources) if edits else ((), {})
    (Path(os.path.abspath(workdir)) / LOG_FILES["options"]).write_text(options_text)
    return job, applied, {file: dict(found) for file, found in edited.items()}


def _changed_edits(job: Path, edited: Mapping[str, Mapping[str, Json]]) -> list[str]:
    """The files of ``edited`` that the job's working directory ``job`` no longer holds as they
    were prepared. Raises the :class:`OSError` of a filesystem that cannot give one now."""
    changed = []
    for file, found in edited.items():
        try:
            now: object = identity((job / file).read_bytes())
        except OSError as exc:
            if is_io_failure(exc):  # cannot be read now: no file the job changed
                raise
            now = None  # gone: the job removed it
        if now != found["prepared"]:
            changed.append(file)
    return changed


def _stage(workdir: Path, directory: Path | None) -> Path:
    """Make the new directory ``workdir`` with the job's working directory in it; raises
    :class:`K4runError` if ``workdir`` exists, :class:`OSError` if it cannot be made."""
    workdir = Path(os.path.abspath(workdir))
    try:
        workdir.mkdir(parents=True)
    except FileExistsError as exc:
        raise K4runError(f"{workdir} already exists; use a new directory") from exc
    job = workdir / JOB
    if directory is None:
        job.mkdir()
    else:
        shutil.copytree(directory, job, ignore=_left_out)
        _make_writable(job)
    return job


def _run_files(files: Sequence[Path], directory: Path | None) -> list[str]:
    """The options files as k4run is given them: inside the job's copy of ``directory`` by their
    path relative to it, otherwise by their absolute path."""
    if directory is None:
        return [os.path.abspath(file) for file in files]
    return [
        Path(os.path.abspath(file)).relative_to(os.path.abspath(directory)).as_posix()
        for file in files
    ]


_SET_KEY = r"""# the keys of map properties the stage sets; one the job does not is ignored
import ctypes
import re
from collections.abc import MutableMapping
from difflib import get_close_matches

from Gaudi.Configuration import allConfigurables

try:  # the types the components declare
    from GaudiConfig2._db import _DB as declared
except ImportError:
    declared = {}


def _type(settings, name):
    # what the map holds, as its C++ type says: a list or one value, and of what; None if Gaudi
    # does not say its type, False if it is one k4opt does not know
    try:
        kind = declared[settings.getType()]["properties"][name][0]
    except (AttributeError, KeyError):
        return None
    held = re.match(r"[\w:]*[mM]ap<\s*std::string\s*,\s*(std::vector<)?\s*([\w: ]+?)\s*[,>]", kind)
    return (held[1] is not None, held[2]) if held else False


INF = float("inf")


def _integer(kind):
    # the C type of an integer type of C++, which wraps a value it does not hold; None for another
    fixed = re.fullmatch(r"std::(u?int(?:8|16|32|64)_t|size_t)", kind)
    if fixed:
        return getattr(ctypes, "c_" + fixed[1].removesuffix("_t") + "_t" * (fixed[1] == "size_t"))
    words = kind.split()
    if not words or not set(words) <= {"signed", "unsigned", "short", "long", "int"}:
        return None
    size = "short" if "short" in words else "long" * words.count("long") or "int"
    return getattr(ctypes, "c_" + "u" * ("unsigned" in words) + size)


def _as(kind, value):
    # the value as the type holds it exactly, None if it cannot
    number = isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == "std::string":
        return str(value) if number or isinstance(value, str) else None
    if kind == "bool":
        return value if isinstance(value, bool) else None
    if not number:
        return None
    if kind in ("float", "double"):
        try:
            real = float(value)
        except OverflowError:
            return None
        held = ctypes.c_float(real).value if kind == "float" else real
        # a float rounds 0.1, but no whole number a double holds; too large or small is lost
        whole = isinstance(value, int) or (real.is_integer() and abs(real) < 2**53)
        lost = held in (INF, -INF) or abs(held - real) > 1e-7 * abs(real)
        return None if lost or (whole and held != value) else real
    integer = _integer(kind)
    return int(value) if integer and int(value) == value == integer(int(value)).value else None


def _set(component, name, key, value):
    if component not in allConfigurables:
        close = get_close_matches(component, list(allConfigurables), 3)
        raise SystemExit(f"k4opt: the job has no component {component}; close: {close}")
    settings = allConfigurables[component]
    held = getattr(settings, name, None)
    if not isinstance(held, MutableMapping):
        maps = [p for p, v in settings.getProperties().items() if isinstance(v, MutableMapping)]
        close = get_close_matches(name, maps, 3)
        raise SystemExit(f"k4opt: {component} has no map property {name}; close: {close}")
    if key not in held:
        close = get_close_matches(key, list(held), 3)
        raise SystemExit(f"k4opt: {component}.{name} has no key {key}; close: {close}")
    old = held[key]
    texts = isinstance(old, (list, tuple)) and all(isinstance(item, str) for item in old)
    found = _type(settings, name)
    if found is None and texts:
        found = True, "std::string"
    if not found:
        why = "k4opt does not know its type"
        if found is None:
            why = "Gaudi does not say of which type"
        raise SystemExit(
            f"k4opt: {component}.{name}[{key}] holds {old!r}, and {why}: k4opt cannot set it"
        )
    many, kind = found
    values = value if isinstance(value, list) else [value]
    made = [_as(kind, item) for item in values]
    if None in made or (isinstance(value, list) and not many):
        what = f"a list of {kind}" if many else f"one {kind}"
        flag = kind == "std::string" and any(isinstance(item, bool) for item in values)
        hint = " (write a boolean as the text the job reads, 'true')" if flag else ""
        raise SystemExit(f"k4opt: {component}.{name}[{key}] takes {what}, not {value!r}{hint}")
    held[key] = made if many else made[0]


"""


def _key_options(options: Mapping[str, Json]) -> str:
    """What k4opt's options file adds to set the keys of map properties ``options`` names."""
    keys = map_keys(options)
    calls = [
        f"_set({name.rpartition('.')[0]!r}, {name.rpartition('.')[2]!r}, {key!r}, {value!r})"
        for (name, key), value in keys.items()
    ]
    return "".join([_SET_KEY, *(f"{call}\n" for call in calls)]) if calls else ""


def _seed_options(seed: int | None) -> str:
    """What k4opt's options file adds to give the job's random numbers ``seed``: the seeds of
    Gaudi's random engine, of whichever type the job's ``RndmGenSvc`` names, from which Marlin
    processors take theirs, and of k4FWCore's ``UniqueIDGenSvc``; nothing without one."""
    if seed is None:
        return ""
    return (
        "\n# the stage's seed: of Gaudi's random engine, from which Marlin processors take\n"
        "# theirs, and of k4FWCore's UniqueIDGenSvc, from which functional algorithms derive an\n"
        "# event's\n"
        "from Configurables import RndmGenSvc, UniqueIDGenSvc\n"
        "from GaudiKernel.ConfigurableDb import getConfigurable\n\n"
        f'getConfigurable(RndmGenSvc().getProp("Engine"))("RndmGenSvc.Engine").Seeds = [{seed}]\n'
        f"UniqueIDGenSvc().Seed = {seed}\n"
    )


def _k4opt_options(
    options: Mapping[str, Json],
    seed: int | None,
    *,
    dump: Path | None = None,
    placeholder: Path | None = None,
) -> str:
    """k4opt's options file: of a run, which has Gaudi write the job's resolved options to
    ``dump``, or of a dry run, which writes its input ``placeholder``; then the stage's seed and
    the keys of map properties its ``options`` set, alike in both."""
    head = _dump_options(dump) if dump is not None else ""
    if placeholder is not None:
        head = _placeholder_options(placeholder)
    return head + _seed_options(seed) + _key_options(options)


def _dump_options(dump: Path) -> str:
    """k4opt's options file: Gaudi writes the job's resolved options to ``dump``."""
    return (
        "# written by k4opt, loaded after the job's options files: Gaudi writes the job's\n"
        "# resolved options, which k4opt checks and keeps\n"
        "from Configurables import JobOptionsSvc\n\n"
        f"JobOptionsSvc().DUMPFILE = {str(dump)!r}\n"
    )


def _placeholder_options(placeholder: Path) -> str:
    """k4opt's options file for a dry run: it writes ``placeholder``, an EDM4hep file of one empty
    event, before k4FWCore checks the input (it must exist, and a multithreaded job reads its
    first event to learn the collections), unless it exists."""
    if is_file(placeholder):
        return "# written by k4opt for a dry run, whose input of one empty event exists\n"
    return (
        "# written by k4opt for a dry run: an input of one empty event, which k4FWCore checks\n"
        "import podio\n"
        "from podio import root_io\n\n"
        f"_writer = root_io.Writer({str(placeholder)!r})\n"
        '_writer.write_frame(podio.Frame(), "events")\n'
        "del _writer\n"
    )


def reconstruct(
    *,
    files: Sequence[Path],
    directory: Path | None,
    compact: Path,
    input_file: Path,
    workdir: Path,
    options: Mapping[str, Json],
    data: Mapping[str, str] | None = None,
    seed: int | None = None,
    edits: Sequence[Edit] = (),
    sources: Mapping[str, Mapping[str, Json]] | None = None,
    timeout: float | None = None,
    started: Callable[[int], None] | None = None,
    die_with_parent: bool = False,
    executable: Path | None = None,
    observe: program.Observation = "none",
) -> ReconstructionRun:
    """Run ``k4run`` (``executable``, or the one found on ``PATH``) on the job's options ``files``
    (absolute, inside
    ``directory`` if it is given), reconstructing every event of ``input_file`` with the geometry
    ``compact``, in the new directory ``workdir``.

    ``options`` are the stage's (:data:`~k4opt.k4run.command.EXECUTOR_KEYS` and the job's
    arguments, see :func:`~k4opt.k4run.command.k4run_arguments`); ``data`` the absolute path of
    each argument its ``data`` names, as written there if ``None``; ``seed`` the stage's, which the
    job's random numbers are drawn from (its own, if ``None``). The job runs in ``workdir/job``,
    a writable copy of ``directory`` or an empty directory, with ``edits`` made in it (each file
    with the identity ``sources`` gives it; :func:`_prepare`): one that cannot be made fails the
    run before k4run starts, and so does an edited file the job changed while it ran, since the
    record could not say what the job read. ``workdir`` receives
    ``events.edm4hep.root`` and the files of :data:`LOG_FILES`. ``timeout`` limits the whole run,
    the copy of ``directory`` included: a ``k4run`` still running when it is over is killed with
    every process it started, and the run fails with its logs kept; ``started``,
    ``die_with_parent`` and ``observe`` are as for :func:`k4opt.program.run`. After the run, the
    job's resolved options must show that it read ``compact`` and ``input_file``, wrote the
    output and took ``seed`` (:func:`~k4opt.k4run.verify`). Raises :class:`K4runError` for
    unsupported options,
    a ``timeout`` that is not a positive number of seconds, or an existing ``workdir``.
    """
    check_options(options)
    problem = program.timeout_problem(timeout)
    if problem is not None:
        raise K4runError(problem)
    workdir = Path(os.path.abspath(workdir))
    compact, input_file = Path(os.path.abspath(compact)), Path(os.path.abspath(input_file))
    output = workdir / OUTPUT
    paths = {role: workdir / name for role, name in LOG_FILES.items()}

    applied: tuple[Applied, ...] = ()
    edited: dict[str, dict[str, Json]] = {}

    def made(
        argv: tuple[str, ...],
        returncode: int | None,
        error: str | None,
        run: program.ProgramRun | None = None,
        infrastructure: bool = False,
    ) -> ReconstructionRun:
        present = {role: path for role, path in paths.items() if is_file(path)}
        if is_file(output):
            present["edm4hep"] = output
        if run is None:
            return ReconstructionRun(
                argv,
                workdir / JOB,
                returncode,
                output,
                present,
                error,
                edits=applied,
                edited=edited,
                infrastructure=infrastructure,
            )
        return ReconstructionRun(
            argv,
            workdir / JOB,
            returncode,
            output,
            present,
            error,
            run.peak_memory_bytes,
            run.observed,
            run.trace,
            applied,
            edited,
            infrastructure,
        )

    began = time.monotonic()
    text = _k4opt_options(options, seed, dump=paths["joboptions"])
    try:
        job, applied, edited = _prepare(workdir, directory, text, edits, sources)
    except XmlError as exc:  # the copy stays, for a look at what could not be edited
        return made((), None, f"cannot prepare the reconstruction in {workdir}: {exc}")
    except OSError as exc:  # the copy of its directory: the filesystem's failure, not the job's
        failed = f"cannot prepare the reconstruction in {workdir}: {exc}"
        return made((), None, failed, infrastructure=True)
    remaining = None if timeout is None else timeout - (time.monotonic() - began)
    if timeout is not None and remaining is not None and remaining <= 0:
        return made((), None, f"copying the job's directory took longer than {duration(timeout)}")
    arguments = k4run_arguments(
        files=_run_files(files, directory),
        k4opt_options=paths["options"],
        compact=compact,
        input_file=input_file,
        output=output,
        options=options,
        data=data,
    )
    run = program.run(
        "k4run",
        arguments,
        workdir=workdir,
        cwd=job,
        logs=LOG_FILES,
        timeout=remaining,
        started=started,
        die_with_parent=die_with_parent,
        executable=executable,
        observe=observe,
    )
    error, infrastructure = run.error, run.infrastructure
    if error is not None and (run.returncode or 0) > 0 and not infrastructure:
        error = f"{error.partition(chr(10))[0]}\n{_said(run)}"
    # its limit is what the copy left of the reconstruction's
    killed = run.returncode is None and remaining is not None and run.argv
    if killed and timeout is not None and error and error.startswith("k4run ran longer than"):
        error = (
            f"k4run ran longer than the reconstruction's {duration(timeout)} (the copy of the "
            f"job's directory included) and was killed (logs in {workdir}):\n"
            + program.tail(run.stderr)
        )
    if error is None:
        geometry, input_argument = wiring(options)
        try:
            dumped = paths["joboptions"].read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            error = f"k4run finished but its resolved options cannot be read: {exc}"
            # it ran, and what it left cannot be read now: the machine's; or Gaudi wrote no
            # options, as it wrote no output: the job's
            infrastructure = is_io_failure(exc)
        else:
            error = verify(
                dumped,
                compact=compact,
                input_file=input_file,
                output=output,
                geometry=geometry,
                input_argument=input_argument,
                keys=map_keys(options),
                seed=seed,
            )
        if error is None:
            try:
                written = is_file(output)
            except OSError as exc:  # whether it wrote it cannot be said now: no verdict
                error = f"k4run finished, and {output} cannot be looked at: {exc}"
                infrastructure = True
            else:
                if not written:
                    error = f"k4run finished but wrote no {output.name} (logs in {workdir})"
    try:
        changed = _changed_edits(job, edited)
    except OSError as exc:  # what it was given cannot be read back now: it changed nothing known
        changed = []
        note = f"the files k4opt prepared for k4run in {job} cannot be read back: {exc}"
        error, infrastructure = note if error is None else f"{error}\n{note}", True
    if changed:
        note = (
            f"the job changed {', '.join(changed)}, which k4opt prepared for it in {job}: the "
            "record cannot say which configuration it read"
        )
        error = note if error is None else f"{error}\n{note}"
    return made(run.argv, run.returncode, error, run, infrastructure)


_GAUDI = re.compile(r"(\S+)\s+(?:ERROR|FATAL)\s+(.*)")
_FOLLOWS = {"ApplicationMgr", "EventLoopMgr", "ServiceManager"}
"""What says only that something failed, after what failed has said why."""
_CAUGHT = re.compile(r"(\S+ )?(std::)?exception( is caught)?\W*", re.IGNORECASE)
"""A message that says no more than that something was thrown."""
_NOISE = "Error in cling::AutoLoadingVisitor"
"""How ROOT begins what it says, in three lines, of a header that it does not need."""


def _said(run: program.ProgramRun) -> str:
    """Why k4run failed, as far as its logs tell: the end of what went to its standard error,
    then the last errors of the job's algorithms, which Gaudi writes to the standard output."""

    def lines(path: Path) -> list[str]:
        try:
            return path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []

    said = [
        (line, found[2])
        for line in lines(run.stdout)
        if (found := _GAUDI.match(line)) and found[1] not in _FOLLOWS
    ]
    errors = [line for line, message in said if not _CAUGHT.fullmatch(message)]
    errors = errors or [line for line, _ in said]
    told: list[str] = []
    skipped = 0
    for line in lines(run.stderr):
        skipped = 3 if line.startswith(_NOISE) else skipped
        if not skipped:
            told.append(line)
        skipped = max(skipped - 1, 0)
    return "\n".join([*told[-program.LOG_TAIL :], *errors[-5:]])


def dry_run(
    *,
    files: Sequence[Path],
    directory: Path | None,
    compact: Path,
    workdir: Path,
    options: Mapping[str, Json],
    data: Mapping[str, str] | None = None,
    seed: int | None = None,
    edits: Sequence[Edit] = (),
    sources: Mapping[str, Mapping[str, Json]] | None = None,
    placeholder: Path | None = None,
    timeout: float = DRY_RUN_TIMEOUT,
    executable: Path | None = None,
) -> str | None:
    """Why the job does not take its arguments, ``None`` if it does: ``k4run --dry-run`` with the
    arguments :func:`reconstruct` would give it, from a copy of ``directory`` in the new
    directory ``workdir``, on the geometry ``compact`` and the input ``placeholder``
    (``workdir/placeholder.edm4hep.root`` if ``None``), an EDM4hep file of one empty event that
    the job writes first unless it exists: dry runs that share one write it once. The job is
    prepared as :func:`reconstruct` prepares it, ``edits`` made in its copy (:func:`_prepare`), so
    its options files read what the run would. They run, a key of a map the job does not set is
    refused, the job's random engine is given ``seed``, and every argument is parsed, strictly;
    nothing is reconstructed. Raises :class:`K4runError` as :func:`reconstruct` does, and
    :class:`OSError` where the machine failed the dry run itself (its directory could not be
    prepared, k4run could not be started, it was killed from outside or ran out of its time): that
    is no answer of the job, and no reason, and nothing keeps it."""
    check_options(options)
    workdir = Path(os.path.abspath(workdir))
    if placeholder is None:
        placeholder = workdir / "placeholder.edm4hep.root"
    placeholder = Path(os.path.abspath(placeholder))
    mine = workdir / LOG_FILES["options"]
    text = _k4opt_options(options, seed, placeholder=placeholder)
    try:
        job, _, _ = _prepare(workdir, directory, text, edits, sources)
    except XmlError as exc:
        return f"cannot prepare the dry run in {workdir}: {exc}"
    except OSError as exc:  # the copy of its directory: the filesystem's failure, not the job's
        raise OSError(f"cannot prepare the dry run in {workdir}: {exc}") from exc
    arguments = k4run_arguments(
        files=_run_files(files, directory),
        k4opt_options=mine,
        compact=Path(os.path.abspath(compact)),
        input_file=placeholder,
        output=workdir / OUTPUT,
        options=options,
        data=data,
        dry_run=True,
    )
    run = program.run(
        "k4run",
        arguments,
        workdir=workdir,
        cwd=job,
        logs=LOG_FILES,
        timeout=timeout,
        executable=executable,
    )
    if run.error is None:
        return None
    if run.infrastructure:  # it never ran, or what it left could not be kept: no answer
        raise OSError(run.error)
    if run.returncode is None or not program.crashed(run.returncode):
        # out of time, or killed from outside (SIGKILL: most often the kernel, out of memory): the
        # job said nothing of its arguments, which a run elsewhere or later may still be told
        raise OSError(run.error)
    if run.returncode == 2:  # argparse: the last line says which argument
        lines = program.tail(run.stderr).splitlines()
        said = lines[-1] if lines else run.error
        if "unrecognized arguments: --IOSvc." in said:
            said += (
                " (the job does not use k4FWCore's IOSvc, through which k4opt gives it its input "
                "and output)"
            )
        elif "unrecognized arguments: --GeoSvc." in said:
            said += (
                " (the job has no GeoSvc; name the argument it takes the geometry by with "
                "geometry:)"
            )
        return f"the job does not take its arguments: {said}"
    return f"the job's options files fail to run: {run.error}"
