"""Internal: stages that are not run again, because a stage with the same signature made its output
already.

Two stages with equal signatures (:mod:`k4opt.record.signature`) were made from the same things,
so the output of one is the output the other would make: reusing it changes nothing a candidate
is evaluated with. The candidates of a study that vary only the reconstruction all simulate the
same events, and so do two samples defined alike.

:class:`Reuse` keeps, by signature, the outputs that can stand in for a stage: of the session's
own stages that ended ``done``, and of the stages that the records it is given hold
(:meth:`Reuse.index`: a study's earlier trials on a resume, or runs named by the caller). Only an
output whose SHA-256 is known is kept, and it is checked before each use: a file that changed or
went is skipped (the next one with its signature is tried), and the stage runs if none holds
up. A record is published only once every task of its candidate
ended, so an output listed in one was complete; an output of a stage of this session is kept once
the stage ended ``done``, pending until its candidate is published: it is dropped if the
candidate stops or is not published (:meth:`Reuse.withdraw`), and a candidate that reused it is
handed on only after that candidate ended, and published only if it was. While a stage runs
(:meth:`Reuse.start`), another with its signature waits for it, parked by the scheduler with no
slot of its own (:mod:`k4opt.execution._drive`), and then reuses its output, or runs itself if it
did not succeed: :class:`Reuse` knows which signatures run, and for which candidates (several, when
one may not wait for another), not who waits for them.

Where the records are is found apart from what is kept of them: :func:`run_directories` finds the
run directories below the directories it is given, at any depth (the trials of every level of a
nested study), and :meth:`Reuse.index` reads each record once. An output a record lists is hashed
only when a stage would reuse it, never before (:meth:`Reuse.find`).

A stage whose candidate has no record (its study was interrupted, its evaluation lost) serves as
well, from the file its coordinator kept beside its attempt once it accepted it
(:func:`~k4opt.execution._kept.keep_stage`), and is held to what a recorded one is
(:meth:`Reuse.recover`). What says where it comes from then names the attempt (``attempt``) and how
the stage was observed (``observed``), since no record does.

A reused stage's result names the file where it is, outside the candidate's directory, as a file
the caller supplies is named, and says where it comes from (``reused``: the record, the stage, its
path in that run, its size and SHA-256). The run directory, and the footprint of the stage that
made the output, are named relative to the run directory of the candidate that reused it when
they are of the same study (of this session, or of the study it resumes), so that a study moved
as a whole still resumes; those of another study keep their absolute path, which says they are
not the study's own (:func:`resolved`).

An output recorded by an earlier session serves only while what made it would still find what it
found: its stage's footprint (:mod:`k4opt.software.observe`) must hold, each file it read the same,
each directory the same names, no path it failed to find there now. That is checked once per
session, the first time the output would serve; from then on its undeclared inputs, and what it
looked for in vain, are watched as those of a stage of the session are, and a change to one stops
the session. An output of another
study (:meth:`Reuse.index` with ``across``) needs more: a complete footprint, observed at the
``files`` level, and no network connection, since what is not known is taken to differ. With equal
signatures both ran on the same software, its local builds included. A stage that copied events of
files ran no program, and its signature names all it read: it needs no footprint. A refused output
is skipped, as one that changed is, and the stage that runs instead says why
(:meth:`Reuse.refusal`).

A stage whose parameters set values in its files carries, with its output, the files of which its
program was not shown to have read them (``edited.<file>.opened`` ``null``: it was not observed at
the ``files`` level, as a session may be told). A session that observes files (:class:`Reuse`
``verified``) reuses no such output: its stage runs again, observed, whether the study made it in
an earlier session or not, so that a study resumed with a stricter observation is held to it. A
reused stage's record names those files (``reused.unverified``), so that every candidate that
depends on them says so.
"""

from __future__ import annotations

import errno
import json
import os
import socket
from collections.abc import Callable, Hashable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from k4opt.errors import is_file, is_io_failure
from k4opt.event_files import FILES
from k4opt.execution._files import Made, Observed, snapshot
from k4opt.execution._kept import KEPT, KeptStage, read_stage, stage_files
from k4opt.execution.batch import LAUNCH_NAME
from k4opt.execution.errors import RunError
from k4opt.execution.results import Artifact
from k4opt.execution.stages import stage_output
from k4opt.execution.tasks import ATTEMPT_ID, ATTEMPTS, Task
from k4opt.frozen import FrozenMap, Json
from k4opt.hashing import Stat, sha256_of
from k4opt.record.results import DONE, TaskResult
from k4opt.record.signature import SIGNATURE, digest
from k4opt.record.write import SUMMARY_NAME, SUMMARY_SCHEMA
from k4opt.software import SoftwareError
from k4opt.software.identity import IN_COPY
from k4opt.software.observe import Footprint, load

REUSED = "reused"
"""Where a reused stage's provenance says where its output comes from."""


def checkable_here(ran: object, mountinfo: str | None = None) -> Callable[[str], bool] | None:
    """What of the paths a stage that ran where ``ran`` says (its provenance, a host) looked
    at can be checked on this machine: ``None`` (all of them) for one that ran here, or says no
    host; for one that ran on another, a test that keeps what both machines see alike: neither
    the system's files (another release of the system may hold others) nor a disk of this
    machine's own."""
    host = ran.get("host") if isinstance(ran, Mapping) else None
    if not isinstance(host, str) or host == socket.gethostname():
        return None
    from k4opt.execution.batch._mounts import local_paths
    from k4opt.software.observe import undeclared

    if mountinfo is None:
        try:
            mountinfo = Path("/proc/self/mountinfo").read_text(encoding="utf-8")
        except OSError:
            mountinfo = ""
    told = mountinfo

    def here(path: str) -> bool:
        return undeclared(path) and not (told and local_paths([Path(path)], told))

    return here


def _launched(footprint: Path) -> Mapping[str, Any]:
    """The copies (``snapshot``) of the study whose stage the file ``footprint`` is of, as its
    ``launch.json`` says; empty for one that ran without. That is in the study's directory, any
    number of levels up (``inner/trial-000000`` of a nested one). A file of that name that is not
    k4opt's says nothing."""
    from k4opt.execution._placement import SCHEMA, read_launch

    for directory in footprint.parents:
        try:
            launch = read_launch(directory / LAUNCH_NAME)
        except RunError:  # another program's; without its own, a stage in a copy may run again
            continue
        if launch is not None and launch.get("schema") == SCHEMA:
            return launch.get("snapshot") or {}
    return {}


def _of_this_study(footprint: Footprint, before: Mapping[str, Any]) -> tuple[Footprint, set[str]]:
    """``footprint``, of a study that ran from the copies ``before``, with each path in a copy
    (:mod:`k4opt.execution._snapshot`) as the same path in this study's: that copy never changes,
    whatever became of the files it was made from. Also the paths that are so of this study, on
    whatever machine the stage ran.

    A study has one copy of its workspace. A build, or a directory of modules, is the one now copied
    from the same directory; other software is the same only in a copy of the same name, which is
    that of its content. What is in none of these is read with no identity, so that the footprint
    does not hold; so is a file that two of its paths lead to, if they were not alike."""
    from k4opt.execution._where import launched_with

    copies = (launched_with() or {}).get("snapshot") or {}
    originals = before.get("originals") or {}
    built = {original: name for name, original in (copies.get("originals") or {}).items()}
    read: dict[str, str | None] = {}
    ours: set[str] = set()

    def note(path: str, then: str | None) -> None:
        read[path] = then if read.get(path, then) == then else None

    def now(path: str) -> str | None:
        """Where ``path`` is in this study, ``None`` if nowhere, or if it is not compared."""
        found = IN_COPY.match(path)
        if found is None:
            return path
        name, below = found["name"], path[found.end() :]
        if found["kind"] == "workspace":
            to = copies.get("workspace")
        else:
            same = name if name in copies.get("software", ()) else None
            to = built.get(originals.get(name), same)
        at = None if to is None else f"{copies['root']}/{to}{below}"
        if at is None:
            note(path, None)
        ours.add(at or path)
        return at

    paths = {*footprint.read, *footprint.missing, *footprint.found, *footprint.denied}
    at = {path: there for path in sorted(paths) if (there := now(path)) is not None}

    def asked(of: Mapping[str, tuple[str, ...]]) -> dict[str, tuple[str, ...]]:
        said: dict[str, tuple[str, ...]] = {}
        for path, how in of.items():
            if path in at:
                said[at[path]] = tuple(dict.fromkeys([*said.get(at[path], ()), *how]))
        return said

    for path, then in footprint.read.items():
        if path in at:
            note(at[path], then)
    moved = replace(
        footprint,
        read=read,
        missing=tuple(at[path] for path in footprint.missing if path in at),
        found=asked(footprint.found),
        denied=asked(footprint.denied),
    )
    return moved, ours


@dataclass(frozen=True, slots=True)
class Source:
    """An output that stands in for any stage with its signature: the file ``path`` (absolute)
    with its ``bytes`` and ``sha256``, made by the stage ``task`` (``gamma/simulation``) of the
    candidate whose record is ``record``, in the run directory ``run_dir``, and the events found
    in it. One that a record of an earlier session holds says how its stage was ``observed``
    (as the record says) and where its footprint is (``footprint``: the file and its SHA-256),
    and whether it comes from another study (``across``); the files in which its stage's
    parameters set values that its program was not shown to read (``unverified``). One of a
    candidate that had no record when it was found names the ``attempt`` that made it, and its
    ``record`` is the id of the evaluation the attempt ran for."""

    path: Path
    bytes: int
    sha256: str
    record: str
    task: str
    run_dir: Path
    events_read: Json = None
    observed: Json = None
    footprint: tuple[Path, str] | None = None
    recorded: bool = False
    across: bool = False
    unverified: tuple[str, ...] = ()
    ran: Json = None  # where its stage ran, as its record says (its host)
    attempt: str | None = None
    # its stage ran no program: it copied events of files, all of which its signature names
    copied: bool = False
    # what its stage's signature says it ran on: the software's id, the SHA-256 of the
    # code of k4opt that runs stages
    software: Json = None
    k4opt: Json = None

    def never(self) -> str | None:
        """Why this output may never stand in for a stage, whatever changed since, by its record
        alone: of another study, one whose stage was not observed completely, or that used the
        network."""
        if self.copied or not (self.recorded and self.across):
            return None
        observed = self.observed if isinstance(self.observed, Mapping) else {}
        if not _known(observed):
            return "its stage was not observed at the files level, so what it read is not known"
        if observed.get("network"):
            return "its stage used the network, which no footprint can vouch for"
        return None

    def refused(self) -> str | None:
        """Why this output may not stand in for a stage now, ``None`` if it may: an output of an
        earlier session whose footprint no longer holds, or, from another study, one without a
        complete footprint or that used the network."""
        if self.copied or not self.recorded:
            return None
        if (never := self.never()) is not None:
            return never
        if self.footprint is None:
            return "its footprint is missing" if self.across else None
        path, sha256 = self.footprint
        try:
            if sha256_of(path) != sha256:
                return f"its footprint {path} is not the file its record names"
            # what its stage read where it ran: on another machine, what lies on its own disks
            # and its system's files are that machine's, not to be found the same here
            here = checkable_here(self.ran)
            footprint, ours = _of_this_study(load(path), _launched(path))
            changes = footprint.changes(
                where=None if here is None else lambda each: each in ours or here(each)
            )
        except (OSError, RunError, SoftwareError) as exc:
            return f"its footprint cannot be read: {exc}"
        if changes:
            return f"what its stage read differs now: {'; '.join(changes)}"
        return None

    def provenance(self, at: Path) -> dict[str, Json]:
        """What the provenance of a stage of the candidate in the run directory ``at`` that
        reused this output says of it: where it comes from, relative to ``at`` if it is of the
        same study, by its absolute path if it is of another (``across``)."""
        try:
            where = self.path.relative_to(self.run_dir).as_posix()
        except ValueError:
            where = str(self.path)
        reused: dict[str, Json] = {
            "record": self.record,
            "task": self.task,
            "run_dir": self._named(self.run_dir, at),
            "path": where,
            "bytes": self.bytes,
            "sha256": self.sha256,
            # from another study: admitted because its footprint held (Source.refused)
            "by_footprint": self.across and not self.copied,
        }
        if self.unverified:  # what every candidate that depends on it says
            reused["unverified"] = tuple(self.unverified)
        undeclared = self.observed.get("undeclared") if isinstance(self.observed, Mapping) else None
        if undeclared:  # what the output depends on: watched as what a stage of the session read
            reused["undeclared"] = undeclared
        if isinstance(self.ran, Mapping):  # where its stage ran: what it found was found there
            reused["ran"] = self.ran
        if self.attempt is not None:  # no record says how its stage was observed: this one does
            reused["attempt"] = self.attempt
            if isinstance(self.observed, Mapping):
                reused["observed"] = FrozenMap(
                    {key: value for key, value in self.observed.items() if key != "undeclared"}
                )
        if self.footprint is not None:  # what its stage found, for a resume to check again
            path, sha256 = self.footprint
            reused["footprint"] = FrozenMap({"path": self._named(path, at), "sha256": sha256})
        provenance: dict[str, Json] = {REUSED: FrozenMap(reused)}
        if self.events_read is not None:
            provenance["events_read"] = self.events_read
        return provenance

    def _named(self, path: Path, at: Path) -> str:
        """``path`` as the record of the run in ``at`` names it: relative to ``at``, in the
        study; absolute, of another study."""
        return str(path) if self.across else Path(os.path.relpath(path, at)).as_posix()


def _known(observed: Json) -> bool:
    """Whether every file a stage read is known, by how it was ``observed``."""
    if not isinstance(observed, Mapping):
        return False
    return observed.get("level") == "files" and observed.get("complete") is True


@dataclass(slots=True)
class Reuse:
    """The outputs that stand in for stages, by signature, and the signatures of the stages that
    run."""

    # every output recorded with a signature, by its file, in the order found: the first that
    # holds up serves
    _sources: dict[str, dict[Path, Source]] = field(default_factory=dict)
    # signature: the candidates whose stage with it runs, in the order they started it
    _running: dict[str, list[Hashable]] = field(default_factory=dict)
    # the signatures of the sources of this session's candidates not yet published, by record
    _unpublished: dict[str, set[str]] = field(default_factory=dict)
    _published: set[str] = field(default_factory=set)  # this session's records published
    # where the records read are, symlinks resolved: whether each was read as another study's
    _read: dict[Path, bool] = field(default_factory=dict)
    # why each output of an earlier session may not serve, None if it may: checked once, by its
    # file and whether it is another study's
    _verdicts: dict[tuple[Path, bool], str | None] = field(default_factory=dict)
    _refusals: dict[str, str] = field(default_factory=dict)  # signature: why its outputs did not
    # whether an output whose stage's edits were not shown to be read is refused (files observed)
    verified: bool = False

    def find(
        self, signature: str, usable: Callable[[Source], bool] | None = None
    ) -> tuple[Source, Stat] | None:
        """The output that stands in for a stage with ``signature``, checked now, with the stat
        it was checked at: watched from that stat (:func:`reused`), a file replaced since the
        check is told apart. The first, in the order they were kept, that is there with the size
        and SHA-256 recorded (and ``usable`` for whoever asks, if given), ``None`` if none is.
        One that is not is skipped, not forgotten: it is checked again at the next use (a stat,
        and a hash only if its stat changed), so a file that was out of reach for a while (a
        network mount) serves again once it is back."""
        for source in self._sources.get(signature, {}).values():
            if usable is not None and not usable(source):
                continue
            try:
                stat, now = snapshot(source.path)  # hashed again only if its stat changed
            except OSError:
                continue
            if now != {"bytes": source.bytes, "sha256": source.sha256}:
                continue
            if self.verified and source.unverified:
                self._refusals[signature] = (
                    f"{source.task} of {source.run_dir}: whether its program read "
                    f"{', '.join(source.unverified)}, in which parameters set values, is not known"
                )
                continue
            why = self._refused(source)
            if why is None:
                return source, stat
            self._refusals[signature] = f"{source.task} of {source.run_dir}: {why}"
        return None

    def made_in(self, run_dirs: Iterable[Path]) -> list[Source]:
        """The outputs kept that were made in one of ``run_dirs``."""
        wanted = {os.path.realpath(run) for run in run_dirs}
        kept = (source for sources in self._sources.values() for source in sources.values())
        return [source for source in kept if os.path.realpath(source.run_dir) in wanted]

    def _refused(self, source: Source) -> str | None:
        """:meth:`Source.refused`, asked once of each recorded output. That an output of this
        session may serve says nothing of it once its candidate stopped and it is found again as
        a recorded one (:meth:`recover`): never kept."""
        if not source.recorded:
            return source.refused()
        key = (source.path, source.across)
        if key not in self._verdicts:
            self._verdicts[key] = source.refused()
        return self._verdicts[key]

    def unknown(self) -> list[Source]:
        """The outputs of the study a session resumes of whose stages it is not known which files
        they read: whether one of those changed since cannot be told. They serve all the same,
        as the study's trials hold what was made of those files already."""
        kept = (source for sources in self._sources.values() for source in sources.values())
        return [
            source
            for source in kept
            if source.recorded and not (source.across or source.copied or _known(source.observed))
        ]

    def refusal(self, signature: str) -> str | None:
        """Why an output recorded with ``signature`` did not stand in for a stage, ``None`` if
        none was refused (:meth:`Source.refused`)."""
        return self._refusals.get(signature)

    def add(self, signature: str, source: Source) -> bool:
        """Keep ``source`` for the stages with ``signature``, after those kept already; whether
        it was not kept yet (by its file, where links to it lead). One of the study itself takes
        the place of the same file kept as another study's (``across``), as a directory named to
        be reused that holds the study has it: it needs no more than the study's own stages do."""
        sources = self._sources.setdefault(signature, {})
        file = Path(os.path.realpath(source.path))
        kept = sources.get(file)
        if kept is not None and (source.across or not kept.across):
            return False
        sources[file] = source
        return True

    def runners(self, signature: str) -> tuple[Hashable, ...]:
        """The candidates whose stage with ``signature`` runs, in the order they started it."""
        return tuple(self._running.get(signature, ()))

    def start(self, signature: str, key: Hashable) -> None:
        """A stage with ``signature`` of the candidate ``key`` was handed out to run."""
        self._running.setdefault(signature, []).append(key)

    def ended(self, signature: str, key: Hashable, source: Source | None) -> None:
        """The stage with ``signature`` of the candidate ``key`` ended, with ``source`` if it made
        an output that can stand in for others, pending until its record is published."""
        self._stopped(signature, key)
        if source is not None and self.add(signature, source):
            self._unpublished.setdefault(source.record, set()).add(signature)

    def pending(self, record: str) -> bool:
        """Whether ``record`` is of a candidate of this session whose outputs stand in for
        stages, but which is not published yet (and may never be)."""
        return record in self._unpublished

    def published(self, record: str) -> None:
        """The candidate whose record is ``record`` was published: its outputs stand for good."""
        self._unpublished.pop(record, None)
        self._published.add(record)

    def is_published(self, record: str) -> bool:
        """Whether this session published the record ``record``."""
        return record in self._published

    def withdraw(self, record: str) -> None:
        """The candidate whose record is ``record`` will not be published: its outputs stand in
        for no stage any more, since no record would say where they come from."""
        for signature in self._unpublished.pop(record, set()):
            sources = self._sources.get(signature, {})
            kept = {path: each for path, each in sources.items() if each.record != record}
            if kept:
                self._sources[signature] = kept
            else:
                self._sources.pop(signature, None)

    def forget(self, key: Hashable) -> list[str]:
        """The candidate ``key`` stopped: its outputs stand in for none (it will have no record),
        and the stages of the signatures it ran run no more; those signatures, whose waiting
        stages now run themselves."""
        if isinstance(key, str):
            self.withdraw(key)
        stopped = [signature for signature, runners in self._running.items() if key in runners]
        for signature in stopped:
            self._stopped(signature, key)
        return stopped

    def _stopped(self, signature: str, key: Hashable) -> None:
        """The stage with ``signature`` of the candidate ``key`` runs no more."""
        runners = self._running.get(signature, [])
        if key in runners:
            runners.remove(key)
        if not runners:
            self._running.pop(signature, None)

    def index(self, run_dirs: Iterable[Path], across: bool = True) -> int:
        """Keep the outputs of the stages that the records in ``run_dirs`` hold, each a run
        directory with a ``summary.json``, or, without one, the stages accepted there
        (:meth:`recover`); how many were kept, not yet checked. ``across`` says
        they are of another study, which an output serves only with what its footprint shows
        (:meth:`Source.refused`); not across, the records are of the study a session resumes,
        made with its software as the resume checked. A stage is kept
        if it is ``done`` and its record holds its signature, whose SHA-256 is that of its
        document, and its output; that output is hashed only when a stage would reuse it, and
        serves only if it is still there with that hash (:meth:`find`). Records that cannot be
        read or are of another schema, and stages without these, are left out. A record read
        once is not read again, whatever path reaches it (a symlink, or the directory it leads
        to): a published record never changes. Its outputs are kept where the first path that
        reached it puts them. Only one read as another study's is read once more as the study's
        own (:meth:`add`)."""
        kept = 0
        for run_dir in run_dirs:
            path = Path(run_dir)
            real = Path(os.path.realpath(path))
            if real in self._read and (across or not self._read[real]):
                continue
            if not (path / SUMMARY_NAME).is_file():  # it may hold more the next time
                kept += self.recover(path, across=across)
                continue
            self._read[real] = across
            for signature, source in _recorded(path):
                kept += self.add(signature, replace(source, across=across))
        return kept

    def recover(
        self, run_dir: Path, made_for: Mapping[str, Json] | None = None, across: bool = False
    ) -> int:
        """Keep the outputs of the stages accepted in the run directory ``run_dir``
        (:func:`~k4opt.execution._kept.read_stage`), whose candidate has no record: how many
        stages that adds, not yet checked. Each serves as a recorded one does (:meth:`find`),
        never with less. ``made_for`` is what their evaluation was made for (a study and a
        trial): one made for another is left out, so that a directory put there from another
        study is not taken for this study's own. No record is read, whatever lies there; what
        cannot be read is left out, and its stage runs."""
        kept = set()
        for file in stage_files(run_dir):
            stage = read_stage(file)
            if stage is None or not _made_for(stage.run, made_for):
                continue
            source = _recovered(stage)
            if source is not None and self.add(
                str(stage.signature["sha256"]), replace(source, across=across)
            ):
                kept.add(source.task)  # one stage, however many attempts made it
        return len(kept)


def _made_for(run: object, expected: Mapping[str, Json] | None) -> bool:
    """Whether what an evaluation was made for, ``run``, says all that is ``expected`` of it."""
    if expected is None:
        return True
    return isinstance(run, Mapping) and all(run.get(k) == v for k, v in expected.items())


def _recovered(stage: KeptStage) -> Source | None:
    """The output of an accepted stage, as a source; ``None`` if it was not hashed."""
    outcome, root = stage.outcome, stage.root
    output = outcome.made.get(stage_output(outcome.task.name))
    if output is None or output.sha256 is None:
        return None
    observed = outcome.provenance.get("observed")
    held = observed.get("footprint") if isinstance(observed, Mapping) else None
    sha256 = held.get("sha256") if isinstance(held, Mapping) else None
    file = outcome.artifacts.get("footprint")
    return Source(
        root / output.path,
        output.bytes,
        output.sha256,
        stage.workspace,
        outcome.task.label,
        root,
        outcome.provenance.get("events_read"),
        observed,
        (root / file, sha256) if file is not None and isinstance(sha256, str) else None,
        recorded=True,
        unverified=unverified(outcome.provenance.get("edited")),
        ran=stage.ran,
        attempt=stage.attempt,
        **_ran_on(stage.signature),
    )


def run_directories(directory: Path) -> list[Path]:
    """The run directories in ``directory``: itself, or those below it at any depth (the trials of
    a study, and of each study of a level below it), in path order. A run directory holds the
    summary of a k4opt run (:func:`is_run`), or a stage accepted in it
    (:func:`~k4opt.execution._kept.keep_stage`) if its candidate has none; nothing below one is
    looked at, but a file of that name that is no such summary (another program's) hides nothing
    below it. Symlinks are followed, and each directory is looked at once, wherever it is reached
    from."""
    if is_run(directory / SUMMARY_NAME):
        return [directory]
    found, seen = set(), set()
    for parent, children, files in os.walk(directory, followlinks=True):
        real = os.path.realpath(parent)
        if real in seen:  # reached already, through another link (or a link to itself)
            children.clear()
            continue
        seen.add(real)
        if SUMMARY_NAME in files and is_run(Path(parent) / SUMMARY_NAME):
            found.add(Path(parent))
            children.clear()  # a run directory holds no other
        elif any(name.endswith(KEPT) for name in files) and (run := _run_of(Path(parent))):
            if directory in (run, *run.parents):
                found.add(run)
            children.clear()  # nothing a task made is looked at
        children.sort()
    return sorted(found)


def _run_of(attempts: Path) -> Path | None:
    """The run directory of which ``attempts`` holds the attempts of a stage
    (``<run>/samples/<sample>/<stage>/attempts``), ``None`` if it is no such place."""
    above = attempts.parents
    if attempts.name != ATTEMPTS or len(above) < 4 or above[2].name != "samples":
        return None
    return above[3]


def is_run(path: Path, *, strict: bool = False) -> bool:
    """Whether ``path`` is the summary of a k4opt run: a JSON object of its schema. A file of
    that name that is not one (unreadable, another program's) makes no run directory. With
    ``strict``, the :class:`OSError` of a filesystem that cannot say is raised instead
    (:func:`k4opt.errors.is_io_failure`; not a refusal, which a directory of someone else's
    gives: none is there for whoever cannot look)."""
    try:
        if not (is_file(path) if strict else path.is_file()):
            return False
        data = json.loads(path.read_bytes())
    except OSError as exc:
        if strict and is_io_failure(exc) and exc.errno not in (errno.EACCES, errno.EPERM):
            raise
        return False
    except ValueError:
        return False
    return isinstance(data, Mapping) and data.get("schema") == SUMMARY_SCHEMA


def _recorded(run_dir: Path) -> list[tuple[str, Source]]:
    """The stages of the record in ``run_dir`` whose outputs can stand in for others, with their
    signatures."""
    try:
        summary = json.loads((run_dir / SUMMARY_NAME).read_bytes())
    except (OSError, ValueError):
        return []
    if not isinstance(summary, Mapping) or summary.get("schema") != SUMMARY_SCHEMA:
        return []
    record, samples = summary.get("id"), summary.get("samples")
    if not isinstance(record, str) or not isinstance(samples, Mapping):
        return []
    found = []
    for sample, part in samples.items():
        stages = part.get("stages") if isinstance(part, Mapping) else None
        for name, stage in (stages if isinstance(stages, Mapping) else {}).items():
            try:
                source = _source(run_dir, record, f"{sample}/{name}", stage)
            except (LookupError, TypeError, ValueError, AttributeError):
                continue  # not as a session writes it: no source
            if source is not None:
                found.append(source)
    return found


def _source(run_dir: Path, record: str, task: str, stage: object) -> tuple[str, Source] | None:
    """A recorded stage's signature and output, if it has both: it ran, is ``done`` and made
    its output in the run (a stage that itself reused one is no source: the one it reused is,
    which the record itself names if an earlier evaluation of its candidate made it there)."""
    if not isinstance(stage, Mapping) or stage.get("status") != DONE:
        return None
    attempt = None
    if (reused := stage.get(REUSED)) is not None:
        if not _holds_up(reused):
            return None
        attempt, record, task = reused["attempt"], reused["record"], reused["task"]
        if resolved(run_dir, reused["run_dir"]) != resolved(run_dir, "."):
            return None
        stage = _as_made(stage, reused)
    signature = stage.get(SIGNATURE)
    output = (stage.get("outputs") or {}).get(stage_output(task.partition("/")[2]))
    if not isinstance(signature, Mapping) or not isinstance(output, Mapping):
        return None
    document, sha256 = signature.get("document"), signature.get("sha256")
    if not isinstance(document, Mapping) or sha256 != digest(document):
        return None
    path, size, content = output.get("path"), output.get("bytes"), output.get("sha256")
    if not isinstance(path, str) or not isinstance(size, int) or not isinstance(content, str):
        return None
    if not _inside(path):
        return None
    observed = stage.get("observed")
    footprint = None
    if isinstance(observed, Mapping):
        file = (stage.get("logs") or {}).get("footprint")
        held = (observed.get("footprint") or {}).get("sha256")
        if isinstance(file, str) and _inside(file) and isinstance(held, str):
            footprint = (run_dir / file, held)
    source = Source(
        run_dir / path,
        size,
        content,
        record,
        task,
        run_dir,
        stage.get("events_read"),
        observed,
        footprint,
        recorded=True,
        unverified=unverified(stage.get("edited")) or tuple(stage.get("unverified", ())),
        ran=stage.get("ran"),
        attempt=attempt,
        **_ran_on(signature),
    )
    return str(sha256), source


def _ran_on(signature: Mapping[str, Any]) -> dict[str, Any]:
    """What a stage's ``signature`` says it ran on, and whether it ran a program at all, as
    :class:`Source` keeps it."""
    document = signature.get("document")
    document = document if isinstance(document, Mapping) else {}
    copied = (document.get("definition") or {}).get("executor") == FILES
    return {"copied": copied, **{key: document.get(key) for key in ("software", "k4opt")}}


def _holds_up(reused: object) -> bool:
    """Whether ``reused`` names, as a session writes it, the attempt of an earlier evaluation of its
    candidate that made the output, the record and task it made it for, how it was observed and
    the footprint inside the run directory it wrote."""
    if not isinstance(reused, Mapping):
        return False
    attempt, footprint = reused.get("attempt"), reused.get("footprint")
    observed = reused.get("observed", {})
    if not isinstance(attempt, str) or not ATTEMPT_ID.fullmatch(attempt):
        return False
    if not isinstance(observed, Mapping) or not isinstance(
        observed.get("footprint") or {}, Mapping
    ):
        return False
    if footprint is not None:
        if not isinstance(footprint, Mapping) or not isinstance(footprint.get("sha256"), str):
            return False
        path = footprint.get("path")
        if not isinstance(path, str) or not _inside(path):
            return False
    return all(isinstance(reused.get(key), str) for key in ("record", "task", "run_dir"))


def _as_made(stage: Mapping[str, Any], reused: Mapping[str, Any]) -> dict[str, Any]:
    """A recorded ``stage`` that ``reused`` what an earlier evaluation of its candidate made in
    the same run directory, as a record of that evaluation would have said it. Its footprint is
    the one ``reused`` names, whatever else is said of how it was observed."""
    output = stage_output(str(reused["task"]).partition("/")[2])
    footprint = reused.get("footprint")
    observed = {**reused.get("observed", {}), "undeclared": reused.get("undeclared", {})}
    if footprint is not None:
        held = observed.get("footprint") or {}
        observed["footprint"] = {**held, "sha256": footprint["sha256"]}
    return {
        SIGNATURE: stage.get(SIGNATURE),
        "outputs": {output: {key: reused.get(key) for key in ("path", "bytes", "sha256")}},
        "events_read": stage.get("events_read"),
        "logs": {} if footprint is None else {"footprint": footprint["path"]},
        "observed": observed,
        "unverified": reused.get("unverified", ()),
        "ran": reused.get("ran"),
    }


def _inside(path: str) -> bool:
    """Whether ``path`` names a file inside the run directory it is relative to."""
    return not Path(path).is_absolute() and ".." not in Path(path).parts


def made(task: Task, result: TaskResult, record: str, run_dir: Path | None) -> Source | None:
    """The output of the stage ``task`` of this session, which ended with ``result``, as a
    source for others: ``None`` unless it is ``done`` and made its output, hashed, in the run
    directory ``run_dir`` of the candidate whose record is ``record``."""
    if result.status != DONE or run_dir is None or REUSED in result.provenance:
        return None
    output = result.made.get(stage_output(task.id.name))
    if output is None or output.sha256 is None:
        return None
    events = result.provenance.get("events_read")
    return Source(
        output.path,
        output.bytes,
        output.sha256,
        record,
        task.id.label,
        run_dir,
        events,
        unverified=unverified(result.provenance.get("edited")),
        ran=result.provenance.get("ran"),
    )


def reused(task: Task, source: Source, stat: Stat, run_dir: Path) -> tuple[TaskResult, Observed]:
    """The result of the stage ``task`` of the candidate in ``run_dir`` whose output ``source``
    stands in for it, and what the coordinator watches of that file until the candidate ends, as
    of a file the stage made: from ``stat``, at which :meth:`Reuse.find` checked its hash, never
    one taken later, which could be that of another version of the file."""
    name = stage_output(task.id.name)
    artifact = Artifact(f"{task.id.label}#{name}", source.path, source.bytes, source.sha256)
    watched = Observed(FrozenMap({name: Made(artifact, stat)}))
    result = TaskResult(
        task.id,
        DONE,
        None,
        source.path,
        provenance=FrozenMap(source.provenance(run_dir)),
        elapsed_seconds=0.0,
    )
    return result, watched


def resolved(run_dir: Path, named: str) -> Path:
    """Where a path a reused stage's record names (``reused.run_dir``, ``reused.footprint.path``)
    is, for the record in ``run_dir``: relative to it, for a source of the same study; as it is,
    for one of another study (an absolute path)."""
    return Path(os.path.normpath(run_dir / named))


def unverified(edited: object) -> tuple[str, ...]:
    """The files of a stage's ``edited`` (as its provenance and record hold it) that its program
    was not shown to have opened: ``opened`` ``null``."""
    if not isinstance(edited, Mapping):
        return ()
    return tuple(
        str(file)
        for file, entry in edited.items()
        if isinstance(entry, Mapping) and entry.get("opened") is None
    )
