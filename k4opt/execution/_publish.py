"""Internal: the record of a candidate whose tasks all ended, checked and published.

A candidate's ``summary.json`` is written only if it can say what the candidate was evaluated
with and what its files hold: nothing the session verifies changed while it ran
(:meth:`~k4opt.execution._baseline.Baseline.verify`), no file a task made changed after it was
made (what the coordinator watched of them, :class:`~k4opt.execution._files.Observed`), and the
references only its geometry names still read what they read when it started, as for every
candidate recorded meanwhile. Then the candidate is assessed against the objectives and
constraints (:mod:`k4opt.record.assess`), its record assembled from its task results
(:mod:`k4opt.record.write`) and written. Candidates are published one after another.
"""

from __future__ import annotations

import shutil
import socket
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from k4opt.errors import make_dirs
from k4opt.execution._baseline import (
    Baseline,
    FootprintGoneError,
    candidate_added,
    candidate_reads,
    plain,
    recorded_footprint,
)
from k4opt.execution._drive import _finish_plan, _Run
from k4opt.execution._files import GONE_LOOKS, local, settled_looks
from k4opt.execution._reuse import REUSED, resolved
from k4opt.execution._work import candidate_externals
from k4opt.execution.errors import (
    InfrastructureLossError,
    ProvenanceError,
    RunError,
    UnfencedLossError,
)
from k4opt.frozen import Json
from k4opt.jsonio import write_json
from k4opt.problem.models import ProblemSpec
from k4opt.problem.plan import GEOMETRY, Kind
from k4opt.problem.statistics import Statistics, counted
from k4opt.program import TRACE
from k4opt.record.assess import Assessment, assess
from k4opt.record.results import CandidateRecord, TaskResult
from k4opt.record.write import SUMMARY_NAME, assemble
from k4opt.software import Footprint, Local


@dataclass(frozen=True, slots=True)
class RunOutcome:
    """What one run produced: the candidate's record, the written summary and where it is, the
    fingerprint of the geometry it was evaluated with (provenance: candidates that differ only
    in what they set elsewhere, a ddsim option say, share it; ``None`` if its geometry was not
    made) and the candidate's assessment against the objectives and constraints."""

    candidate: CandidateRecord
    summary: Mapping[str, object]
    run_dir: Path
    geometry_fingerprint: str | None
    assessment: Assessment | None  # none for a standalone evaluation, judged by no criteria
    events: Mapping[str, tuple[object, object]]  # of each sample: those read and those asked for

    @property
    def summary_path(self) -> Path:
        return self.run_dir / SUMMARY_NAME


def events_read(
    spec: ProblemSpec, record: CandidateRecord, statistics: Statistics
) -> dict[str, tuple[object, object]]:
    """``(found, requested)`` of each sample whose events were counted: the events found in the
    output of the stage that makes as many as a study says
    (:func:`~k4opt.problem.statistics.counted`), and those ``statistics`` ask of it (``None`` for
    none)."""
    events: dict[str, tuple[object, object]] = {}
    for task in record.plan.of(Kind.STAGE):
        sample = task.id.sample
        assert sample is not None
        found = record.results[task.id].provenance.get("events_read")
        if found is not None and task.id.name == counted(spec.samples[sample]):
            events[sample] = (found, statistics.events.get(sample))
    return events


def observed_inputs(results: Iterable[TaskResult]) -> dict[str, Json]:
    """The undeclared inputs the stages read, by path, with their identity, as each stage's
    provenance says (:meth:`k4opt.software.Footprint.summary`), or what it reused says of the stage
    that made its output; none that could not be identified, which nothing could compare. Raises
    :class:`ProvenanceError` if two stages read a path as different files: it changed between
    them, and the candidate's stages were not made from one input."""
    found: dict[str, tuple[Json, str]] = {}
    for result in results:
        for key in ("observed", REUSED):
            part = result.provenance.get(key)
            undeclared = part.get("undeclared") if isinstance(part, Mapping) else None
            for path, then in undeclared.items() if isinstance(undeclared, Mapping) else ():
                if then is None:
                    continue
                first = found.setdefault(path, (then, result.id.label))
                if first[0] != then:
                    raise ProvenanceError(
                        f"{path} was not the same file for {first[1]} and {result.id.label}: it "
                        "changed between them, so the candidate's stages read different inputs"
                    )
    return {path: then for path, (then, _) in found.items()}


def looked_for(
    results: Iterable[TaskResult],
    local_entries: Sequence[Local],
    run_dir: Path,
    elsewhere: bool = False,
) -> tuple[set[tuple[str, str]], set[str]]:
    """The paths the stages looked for in vain outside the stack and the software
    (``local_entries``), each with every way it failed (:meth:`k4opt.software.Footprint.looked`),
    and the paths they made, as the footprint each depends on says: its own, kept in the run
    directory ``run_dir``, or that of the stage whose output it reused. Raises
    :class:`ProvenanceError` if one is not there as its stage's provenance says: what the stage
    looked for could not be checked; an
    :class:`~k4opt.execution.errors.InfrastructureLossError` if the candidate's own stage made
    one that is not seen here (:func:`_seen`). ``elsewhere``: the session ran its tasks on
    other machines, which a stage that reused an output, and says no host, is taken to have
    (:func:`seen_here`)."""
    looked: set[tuple[str, str]] = set()
    made: set[str] = set()
    for result in results:
        observed, reused = result.provenance.get("observed"), result.provenance.get(REUSED)
        source = reused.get("footprint") if isinstance(reused, Mapping) else None
        if "footprint" in result.artifacts and isinstance(observed, Mapping):
            held = observed.get("footprint")
            at = local(result.artifacts["footprint"], run_dir)
            sha256 = held.get("sha256") if isinstance(held, Mapping) else None
            found = _seen(at, sha256, result.id.label)
        elif isinstance(source, Mapping):
            at, sha256 = resolved(run_dir, str(source.get("path"))), source.get("sha256")
            found = recorded_footprint(at, sha256, result.id.label, _ADVICE)
        else:
            continue  # not observed at the files level, or its output reused from none
        # where it ran: its own stage's, or that of the stage whose output it reused
        ran = result.provenance.get("ran") or (
            reused.get("ran") if isinstance(reused, Mapping) else None
        )
        looked |= seen_here(found.looked(local_entries), ran, elsewhere=elsewhere)
        made.update(found.made)
    return looked, made


def seen_here(
    looked: set[tuple[str, str]],
    ran: object,
    mountinfo: str | None = None,
    *,
    elsewhere: bool = False,
) -> set[tuple[str, str]]:
    """What of ``looked`` (paths a stage looked for, :meth:`k4opt.software.Footprint.looked`)
    this process can check: all of it for a stage that ran on this machine; for one that ran on
    another (``ran``, its provenance, names the host: a batch system's job), what lies where
    both machines see the same files (a shared filesystem, CVMFS), never on a disk of this
    machine's own (``/opt``, ``/tmp``), which holds other files than that machine's did, by
    this machine's ``mountinfo`` (``/proc/self/mountinfo`` if ``None``)."""
    host = ran.get("host") if isinstance(ran, Mapping) else None
    if host == socket.gethostname() or (not isinstance(host, str) and not elsewhere):
        return looked  # this machine's, or one of a session that ran here: all of it
    # (a stage that reused an output says no host: elsewhere, if its session ran elsewhere)
    from k4opt.execution.batch._mounts import local_paths

    if mountinfo is None:
        try:
            mountinfo = Path("/proc/self/mountinfo").read_text(encoding="utf-8")
        except OSError:
            return looked  # where it cannot be told: all of it, as on one machine
    return {(path, how) for path, how in looked if not local_paths([Path(path)], mountinfo)}


_ADVICE = "the record could not say what the stage looked for"


def _seen(path: Path, sha256: object, stage: str) -> Footprint:
    """The footprint ``stage`` of this candidate just made at ``path``
    (:func:`~k4opt.execution._baseline.recorded_footprint`), read again while it is not there
    (as :data:`~k4opt.execution._files.GONE_LOOKS` says): made where the stage ran, it may not
    be seen at once where the record is written, which says nothing of it. Raises
    :class:`~k4opt.execution.errors.InfrastructureLossError` if it never is."""
    for pause in GONE_LOOKS:
        time.sleep(pause)
        try:
            return recorded_footprint(path, sha256, stage, _ADVICE)
        except FootprintGoneError:
            continue
    raise InfrastructureLossError(
        f"{stage}: its footprint {path} is not there where the candidate's record is written"
    )


def check_candidate_refs(run: _Run, baseline: Baseline, geometry: TaskResult) -> None:
    """Raise :class:`ProvenanceError` if a reference only the ``geometry`` of ``run`` names reads
    other files now than when the candidate started."""
    run_dir, externals = run.workspace.root, candidate_reads(geometry)
    assert run_dir is not None
    built = run.specs.get(GEOMETRY)  # the geometry's attempt's own directory
    own = GEOMETRY.name if built is None or built.own is None else built.own
    compact = baseline.problem.source.compact
    now = candidate_externals(compact, run_dir / own, run.own_refs, baseline.externals)
    if plain(now) != plain(externals):
        refs = dict.fromkeys([*externals, *now])
        changed = [ref for ref in refs if now.get(ref) != externals.get(ref)]
        raise ProvenanceError(
            f"geometry: {', '.join(changed)} does not read the files it read when the "
            "candidate started"
        )


def publish(run: _Run, baseline: Baseline, execution: Mapping[str, Json]) -> RunOutcome:
    """The record of the candidate ``run`` of a session that evaluates with ``baseline``,
    checked and written into its run directory; ``execution`` says how its tasks ran.

    Nothing is published, and nothing is remembered of the candidate, if what the session
    verifies changed while it ran, a file a task made is no longer what its record says (one
    that is not there is an :class:`~k4opt.execution.errors.InfrastructureLossError`), or a
    reference only its geometry names reads other files than for a candidate recorded meanwhile
    (or a file below the geometry's root only it reaches is another), or a stage would now find a
    path one of its stages, or of a candidate recorded before, looked for in vain, which no stage
    of the study made: that raises :class:`ProvenanceError`."""
    spec = baseline.spec
    run_dir = run.workspace.root
    assert run_dir is not None
    record = _finish_plan(run)
    assert run.prepared is not None
    for task in record.plan.of(Kind.STAGE):  # what a worker that died left of its traces
        ran = run.specs.get(task.id)
        if ran is not None and ran.own is not None:
            shutil.rmtree(run_dir / ran.own / TRACE, ignore_errors=True)
    geometry = record.results[GEOMETRY]
    externals, added = candidate_reads(geometry), candidate_added(geometry)
    try:
        elsewhere = execution.get("backend") == "batch"
        looked, made = looked_for(
            record.results.values(), baseline.software.local, run_dir, elsewhere
        )
        baseline.verify(made=made)  # the record names what the stages and evaluators read
        # in plan order, what is watched of the files each task that ran made
        watched = {t.id: run.observed[t.id] for t in record.plan.tasks if t.id in run.observed}
        try:
            looks = settled_looks(watched)
        except OSError as exc:  # the filesystem cannot say: no change of any file, no verdict
            raise InfrastructureLossError(
                f"what the candidate's tasks made cannot be checked: {exc.strerror or exc}"
                + (f" ({exc.filename})" if exc.filename else "")
            ) from None
        changed = [name for name, look in looks.items() if look == "changed"]
        if changed:
            raise ProvenanceError(
                f"{', '.join(changed)} changed after it was made, so the record could not "
                "say what it holds"
            )
        if looks:  # gone, each of them: not seen here, which says nothing of what was made
            raise InfrastructureLossError(
                f"{', '.join(looks)} is not there where the candidate's record is written, so "
                "the record could not say what it holds"
            )
        check_candidate_refs(run, baseline, geometry)
        # again, now: a candidate recorded while this one ran may have read other files
        baseline.check_read(externals, added)
        inputs = observed_inputs(record.results.values())
        baseline.check_observed(inputs)
        baseline.check_looked(looked, made)
    except RunError as exc:  # of the kind it is: a ProvenanceError stays one
        said = str(exc)
        where = f"(the candidate in {run_dir} was not recorded)"
        raise type(exc)(f"{said}\n{where}" if "\n" in said else f"{said} {where}") from None
    criteria = None if run.judging is None else run.judging.criteria
    assessment = None if criteria is None else assess(criteria, record)
    summary = assemble(
        run.workspace.id,
        baseline.path,
        spec,
        run.values,
        record,
        assessment,
        run_dir,
        baseline.taken,
        run.reference,
        baseline.process,
        run.prepared.configuration,
        execution,
        run.statistics,
        run.replicate,
        run.judging,
        identified={
            label: identity
            for label, (_, identity) in baseline.files.items()
            if label.startswith("evaluators.")
        },
    )
    try:
        make_dirs(run_dir)  # a geometry that was not made made none
        write_json(run_dir / SUMMARY_NAME, summary)
    except OSError as exc:  # the filesystem's failure: the candidate has no record, no verdict
        raise UnfencedLossError(f"cannot write summary in {run_dir}: {exc}") from exc
    baseline.remember(externals, added)
    baseline.remember_observed(inputs)
    baseline.remember_looked(looked, made)
    fingerprint = geometry.provenance.get("fingerprint")  # none for a geometry not made
    assert fingerprint is None or isinstance(fingerprint, str)
    events = events_read(spec, record, run.statistics)
    return RunOutcome(record, summary, run_dir, fingerprint, assessment, events)
