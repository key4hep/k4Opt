"""Internal: the conditions the pipeline stages of a sample run under (:class:`StageContext`), and
what a stage left behind (:class:`StageOutcome`).

The stages of a sample take their conditions from its :class:`StageContext`, never from the
problem itself: the stages as one candidate configures them (an option a parameter sets is in
them, and the values it sets in their files), or, before any candidate, as the problem writes
them, with what parameters set pending. How each stage type runs in them is
:mod:`k4opt.execution._stages`.
"""

from __future__ import annotations

import contextlib
import os
import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from k4opt import event_files, k4run
from k4opt.ddsim import (
    FILE_OPTIONS,
)
from k4opt.event_files import EventFile
from k4opt.frozen import Json
from k4opt.hashing import file_identity
from k4opt.problem.models import ProblemSpec, Stage
from k4opt.problem.stages import (
    executors,
    stage_reads,
)
from k4opt.program import Observation, locate

_VARIABLE = re.compile(
    r"\$(?:\{(?P<braced>[A-Za-z_][A-Za-z0-9_]*)\}|(?P<bare>[A-Za-z_][A-Za-z0-9_]*))"
)


def _variable_names(value: str) -> list[str]:
    return [m["braced"] or m["bare"] for m in _VARIABLE.finditer(value)]


def _path_texts(stage: Stage) -> list[str]:
    """The paths ``stage`` names, as written: its ``file`` or ``files``, a file a ddsim option
    names (``physics.pdgfile``), a reconstruction's ``directory``, ``options`` and ``data``."""
    raw: list[object] = [stage.file]
    if stage.is_source:
        raw += event_files.texts(stage.options)
    elif stage.executor == "ddsim":
        raw += [stage.options.get(key) for key in FILE_OPTIONS]
    elif stage.executor == "k4run":
        data = stage.options.get(k4run.DATA)
        raw += [
            stage.options.get(k4run.DIRECTORY),
            stage.options.get(k4run.OPTIONS),
            *(data.values() if isinstance(data, Mapping) else ()),
        ]
    texts = [v for item in raw for v in (item if isinstance(item, (list, tuple)) else [item])]
    return [text for text in texts if isinstance(text, str)]


def stage_paths(stage: Stage) -> list[str]:
    """The paths ``stage`` names that are relative to the workspace: the options files of a
    reconstruction with a ``directory`` are relative to that, and part of it."""
    if stage.executor == "k4run" and k4run.DIRECTORY in stage.options:
        options = {key: v for key, v in stage.options.items() if key != k4run.OPTIONS}
        stage = replace(stage, options=options)
    return _path_texts(stage)


def _variables_named(stage: Stage) -> list[str]:
    """The environment variables the paths of ``stage`` name: those of a reconstruction, the
    only paths read with them (:meth:`StageContext.path`)."""
    if stage.executor != "k4run":
        return []
    return [name for text in _path_texts(stage) for name in _variable_names(text)]


@dataclass(frozen=True, slots=True)
class StageContext:
    """The conditions the pipeline stages of one sample run under: its ``stages``.

    ``pending`` holds, by stage, the options that parameters set, which ``stages`` then lack:
    those of a problem before any candidate. A candidate's context has its stages complete
    (:func:`~k4opt.problem.candidate.configure`) and nothing pending; only such a context runs.

    ``root`` is where a relative stage ``file`` (or a file named in an option, such as
    ``physics.pdgfile``) is read from: the root of the problem's workspace
    (:mod:`k4opt.workspace`), the current directory if it is ``None``. ``timeout`` is how many
    seconds a stage that runs a program (ddsim) may take before the program is killed and the
    stage fails; ``None`` for no limit. It is the stage
    task's (:attr:`~k4opt.execution._tasks.TaskSpec.timeout`), never the problem's.
    ``sample`` names the sample in messages and labels. ``variables`` holds the value of each
    environment variable a path of a stage names (a reconstruction's ``$CLDCONFIG``), and the
    home directory each ``~`` or ``~user`` a path starts with stands for (by that prefix), taken
    when the context was made, the session's opening: every candidate reads the files the session
    identified, wherever the variable or ``HOME`` points later. ``programs`` holds, by name, the
    executable each program a stage of it that runs (``ddsim``, ``k4run``) was found at then
    (:meth:`running`), where its links lead (:func:`k4opt.program.locate`), or ``None`` if none
    was found: every candidate runs that one, whatever ``PATH`` finds later, and a stage whose
    program was not found then fails (:meth:`unfound`), since its record could not say which
    program ran. A context made without a session (no ``programs``) looks for a program on
    ``PATH`` when it runs.

    ``observe`` is how closely the programs of its stages are observed
    (:data:`k4opt.program.Observation`), as the session found it can observe them.

    ``sources`` holds, by stage, the size and SHA-256 of each file of the directory it runs a copy
    of that parameters set values in (:func:`resolve_edits`), by its path relative to it, as the
    session identified it when it opened: a candidate's copy of the file must be that one before
    its values are set.

    ``event_files`` are the files the sample's events are read from, if one of its stages is
    (:func:`k4opt.event_files.find`), as they were found before the session opened: as many as
    the study reads. A file that appears later is none of them. ``None`` while nothing looked into
    them yet (:func:`~k4opt.execution.check_ready`).

    ``started`` and ``die_with_parent`` say how the process that runs a stage watches the
    program it starts (:func:`~k4opt.ddsim.simulate`): a worker process reports the program's
    process group, and has it die with the worker. They belong to that process alone and are
    never part of a description sent elsewhere.
    """

    stages: Mapping[str, Stage] = field(default_factory=dict)
    pending: Mapping[str, frozenset[str]] = field(default_factory=dict)
    root: Path | None = None
    timeout: float | None = None
    sample: str | None = None
    variables: Mapping[str, str] = field(default_factory=dict)
    programs: Mapping[str, str | None] = field(default_factory=dict)
    observe: Observation = "none"
    sources: Mapping[str, Mapping[str, Mapping[str, Json]]] = field(default_factory=dict)
    event_files: tuple[EventFile, ...] | None = None
    # the stages the caller supplies a file for (k4opt evaluate --input), which k4opt did not make
    supplied: frozenset[str] = frozenset()
    started: Callable[[int], None] | None = field(default=None, compare=False, repr=False)
    die_with_parent: bool = field(default=False, compare=False, repr=False)

    @classmethod
    def of(cls, spec: ProblemSpec, sample: str, root: Path | None = None) -> StageContext:
        """The stages of the sample ``sample`` of ``spec``, as it writes them, whose relative
        paths are relative to the workspace ``root``, with the environment variables their paths
        name as they are now."""
        stages = spec.samples[sample].stages
        named = {name for stage in stages.values() for name in _variables_named(stage)}
        variables = {name: os.environ[name] for name in sorted(named) if name in os.environ}
        for text in (text for stage in stages.values() for text in _path_texts(stage)):
            prefix = text.split("/", 1)[0]
            if prefix.startswith("~") and os.path.expanduser(prefix) != prefix:
                variables[prefix] = os.path.expanduser(prefix)
        return cls(stages, spec.pending(sample), root, sample=sample, variables=variables)

    def running(self, stages: Collection[str]) -> StageContext:
        """The same conditions, with the programs the ``stages`` that run (of those it has) found
        on ``PATH`` now (:attr:`programs`): only those, so that a program no stage runs plays no
        part in what a session identifies."""
        named = sorted(
            {program for name in stages if (program := _program(self, name)) is not None}
        )
        programs = {name: None if (found := locate(name)) is None else str(found) for name in named}
        return replace(self, programs=programs)

    def executable(self, program: str) -> Path | None:
        """The executable of ``program`` the session found (:attr:`programs`), ``None`` if it
        found none."""
        found = self.programs.get(program)
        return None if found is None else Path(found)

    def unfound(self, program: str | None) -> str | None:
        """Why a stage that runs ``program`` cannot run: the session looked for it when it
        opened and found none; ``None`` otherwise."""
        if program is None or program not in self.programs or self.programs[program] is not None:
            return None
        return (
            f"{program} was not found on PATH when the session opened (is the Key4hep "
            "environment set up?); a session runs only the programs it found then"
        )

    def configured(self, stages: Mapping[str, Stage]) -> StageContext:
        """The same conditions with the ``stages`` of one candidate, complete."""
        return replace(self, stages=stages, pending={})

    def where(self, stage: str) -> str:
        """Where the problem defines ``stage``: ``samples.<sample>.<stage>``."""
        return stage if self.sample is None else f"samples.{self.sample}.{stage}"

    def path(self, value: str, variables: bool = False) -> Path:
        """The absolute path ``value`` stands for, a relative one taken from ``root``; with
        ``variables``, ``$NAME`` and ``${NAME}`` stand for the environment variables of
        :attr:`variables` (``$CLDCONFIG/share/CLDConfig``), one it does not hold left as written.
        A leading ``~`` or ``~user`` is the home directory :attr:`variables` holds for it, taken
        when the session opened, never the one ``HOME`` says now."""
        if variables:
            value = _VARIABLE.sub(
                lambda m: self.variables.get(m["braced"] or m["bare"], m[0]), value
            )
        prefix, slash, rest = value.partition("/")
        if prefix.startswith("~") and prefix in self.variables:
            value = self.variables[prefix] + slash + rest
        path = Path(value)
        if path.is_absolute():
            return path
        return Path(os.path.abspath((self.root or Path.cwd()) / path))

    def files(self) -> dict[str, Path]:
        """The absolute path of every stage the problem gives as a file, by stage."""
        return {
            name: self.path(stage.file)
            for name, stage in self.stages.items()
            if stage.file is not None
        }

    def leaves(self) -> set[str]:
        """The stages made from files alone (:attr:`~k4opt.problem.models.Stage.is_source`)."""
        return {name for name, stage in self.stages.items() if stage.is_source}

    def read_from(self, name: str) -> list[tuple[int, int, int]]:
        """Which events the stage ``name`` stands for, of :attr:`event_files`
        (:func:`k4opt.event_files.parts`): those of a candidate, or, before any, all of them."""
        stage, files = self.stages[name], self.event_files or ()
        count = sum(file.events for file in files) if stage.events is None else stage.events
        return event_files.parts(files, stage.first_event or 0, count)

    def conditions(self, name: str | None) -> tuple[int | None, int | None]:
        """``(events, seed)`` of the events of the stage ``name``, ``None`` where it has none:
        those of the stage whose every event it processes, for an executor that takes none of
        its own (a reconstruction, of the simulation). The seed is that of the random numbers
        the events were made from, ``None`` where no seed is known to have made them: a stage
        read from files, one the caller supplies (:attr:`supplied`) and what processes either.
        The events of a supplied stage are those asked of it, which its file must hold."""
        stage = None if name is None else self.stages.get(name)
        if stage is None or name is None:
            return None, None
        if stage.executor is not None:
            executor = executors(name)[stage.executor]
            if not executor.events and executor.inside is None:
                events, seed = self.conditions(stage_reads(name)[0])
                return events, None if name in self.supplied else seed
        return stage.events, None if name in self.supplied else stage.seed


@dataclass(frozen=True, slots=True)
class StageOutcome:
    """What a stage left behind: its named outputs, its files and how it ran.

    ``outputs`` holds what later stages and evaluators read (``events``); ``artifacts`` the other
    files (logs, the command), never an output. ``error`` is ``None`` only if the stage did what
    it should; otherwise it says what failed. ``peak_memory_bytes`` is that of the program it ran
    (:attr:`~k4opt.ddsim.SimulationRun.peak_memory_bytes`), ``None`` if it ran none or it is not
    known. ``observed`` is how the program was observed, ``trace`` where its raw traces are and
    ``cwd`` where it ran, for whoever runs the stage to read
    (:func:`k4opt.software.observe.observe`). ``prepared`` holds each file k4opt prepared for the
    program (an edited file of its copy of a directory), by its name in the provenance's
    ``edited``: whoever reads the traces says whether the program opened it. ``infrastructure``
    is true when ``error`` is the machine's or its filesystem's, not the stage's: its program
    never ran, or what it left could not be kept or read. That says nothing about the candidate.
    """

    outputs: Mapping[str, Path] = field(default_factory=dict)
    artifacts: Mapping[str, Path] = field(default_factory=dict)
    provenance: Mapping[str, Json] = field(default_factory=dict)
    error: str | None = None
    peak_memory_bytes: int | None = None
    observed: Observation = "none"
    trace: Path | None = None
    prepared: Mapping[str, Path] = field(default_factory=dict)
    cwd: Path | None = None
    infrastructure: bool = False


def provided_provenance(path: Path) -> dict[str, Json]:
    """What is recorded for an input the caller supplied instead of running its stage."""
    provenance: dict[str, Json] = {"provided": str(path)}
    # an unusable file is the evaluator's to report; the record still names it
    with contextlib.suppress(OSError):
        provenance |= file_identity(path)
    return provenance


def _program(context: StageContext, stage: str) -> str | None:
    """The program of the stack the stage ``stage`` of ``context`` runs (``ddsim``), if any."""
    found = context.stages.get(stage)
    if found is None or found.executor is None:
        return None
    return executors(stage)[found.executor].program
