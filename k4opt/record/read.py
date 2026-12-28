"""Internal: a candidate's ``summary.json``, read back and checked before anything trusts it.

:func:`check_summary` checks a record against its problem as
:meth:`~k4opt.record.CheckedRecord.from_summary` documents: its form, that it was made for this
problem and candidate, its implementations and roles, each task's part against the plan the
problem gives (what it reads, whether and by what it is blocked, the parameters that reach it,
the files it made, named relative to the run directory in its own directory), what the
candidate configures (each stage's definition, each evaluator's settings, the attributes of the
geometry it changes, as :func:`~k4opt.problem.candidate.configure` makes them from the problem,
the candidate and the statistics it was evaluated with, each stage's events and seed included),
and the candidate's status, message, required tasks, diagnostics and metrics
recomputed from them. It returns each task as it is read back
(:class:`~k4opt.record.RecordedTask`: how it ended, its time and memory, an evaluation's own
measurements) and what the candidate's assessment is made from, which the caller judges as a
live evaluation is judged. It reads the record alone: no file the record names is opened, so an
old record stays readable without them.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple, cast

from k4opt.evaluation import (
    OUTPUT_NAME,
    Artifact,
    Declaration,
    EvaluationContractError,
    Measurement,
    Scalar,
    Status,
)
from k4opt.frozen import same_json, thaw
from k4opt.geometry import parse_reference
from k4opt.problem.candidate import (
    Configuration,
    check_replicate,
    configure,
    unseeded,
    validate_candidate,
)
from k4opt.problem.config import criteria_of
from k4opt.problem.contract import check_bindings, check_entries, check_result
from k4opt.problem.errors import CandidateError, ProblemConfigError
from k4opt.problem.models import (
    Criteria,
    MetricRef,
    ProblemSpec,
    Stage,
    canonical_reference,
    essential,
)
from k4opt.problem.plan import (
    ATTEMPT_ID,
    ATTEMPTS,
    GEOMETRY,
    Judging,
    Kind,
    Plan,
    TaskId,
    attempt_directory,
    evaluations,
    judged_plan,
    represents_candidate,
    stage_task,
)
from k4opt.problem.stages import STAGE_TYPES, counts_events, executors, stage_output
from k4opt.problem.statistics import Statistics, check_statistics
from k4opt.record.errors import RecordError
from k4opt.record.results import (
    DECLINED,
    DONE,
    PeakMemory,
    RecordedTask,
    TaskResult,
    candidate_message,
    candidate_status,
    check_recorded,
    diagnostics,
    measured,
    settle,
)
from k4opt.record.signature import (
    SIGNATURE,
    digest,
    geometry_identity,
    given_identity,
    made_identity,
    stage_document,
)
from k4opt.software import Software, SoftwareError

SUMMARY_SCHEMA = "k4opt.run/1"


type _Lookup = Callable[[MetricRef], Measurement | None]


def _measurement(m: Measurement | None) -> dict[str, object]:
    return {
        "value": None if m is None else m.value,
        "unit": None if m is None else m.unit,
        "uncertainty": None if m is None else m.uncertainty,
    }


def _plain(value: object) -> object:
    """``value`` as it reads back from JSON."""
    return json.loads(json.dumps(value, allow_nan=False))


def _mapping(value: object, where: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise RecordError(f"{where} must be a mapping, got {type(value).__name__}")
    return value


def seconds(value: object, where: str) -> float | None:
    """A time a record holds (an ``elapsed_seconds``): ``None``, or a finite number of seconds,
    zero or more; raises :class:`~k4opt.record.RecordError` for anything else."""
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
    ):
        raise RecordError(f"{where} is {value!r}, not a time in seconds")
    return value


def peak(value: object, where: str) -> PeakMemory | None:
    """A task's peak memory as a record holds it (``peak_memory_bytes``): ``None`` where it
    records none, or the bytes of the k4opt process that did its work and of the program a stage
    ran (``process``, ``program``), each a number of bytes or ``None``; raises
    :class:`~k4opt.record.RecordError` for anything else."""
    if value is None:
        return None
    if not isinstance(value, Mapping) or set(value) != {"process", "program"}:
        raise RecordError(f"{where} is no process and program: {value!r}")
    for key, count in value.items():
        if count is not None and (
            isinstance(count, bool) or not isinstance(count, int) or count < 0
        ):
            raise RecordError(f"{where}.{key} is no number of bytes")
    return PeakMemory(value["process"], value["program"])


def _where(task: TaskId) -> str:
    """Where the part of ``task`` is in a record: ``geometry``, ``samples.gamma.stages.simulation``,
    ``samples.gamma.evaluations.calo.photon``, ``evaluations.readout``."""
    if task == GEOMETRY:
        return "geometry"
    kind = "stages" if task.kind is Kind.STAGE else "evaluations"
    return (
        f"{kind}.{task.name}"
        if task.sample is None
        else f"samples.{task.sample}.{kind}.{task.name}"
    )


def _tasks(
    record: Mapping[str, object],
    plan: Plan,
    results: Mapping[TaskId, TaskResult],
    evaluators: Mapping[TaskId, _Evaluator],
) -> dict[str, RecordedTask]:
    """Each task of the record as it is read back, by label, in plan order: how it ended
    (``results``, checked), whether it is required, its time and peak memory, whether it reused
    another stage's output, and an evaluation's own measurements (``evaluators``, checked)."""
    tasks: dict[str, RecordedTask] = {}
    for task in plan.tasks:
        at = _where(task.id)
        if task.id == GEOMETRY:
            entry = _within(record, "geometry")
        elif task.id.sample is None:
            entry = _within(record, "evaluations", task.id.name)
        else:
            kind = "stages" if task.id.kind is Kind.STAGE else "evaluations"
            entry = _within(record, "samples", task.id.sample, kind, task.id.name)
        result = results[task.id]
        own = evaluators.get(task.id)
        recorded = RecordedTask(
            task.id,
            str(result.status),
            task.required,
            result.message,
            seconds(entry.get("elapsed_seconds"), f"{at}.elapsed_seconds"),
            peak(entry.get("peak_memory_bytes"), f"{at}.peak_memory_bytes"),
            task.id.kind is Kind.STAGE and entry.get("reused") is not None,  # checked: _reused
            () if own is None else tuple(own.measured.values()),
        )
        try:
            check_recorded(recorded, RecordError)
        except RecordError as exc:
            raise RecordError(f"{at}: {exc}") from None
        tasks[task.id.label] = recorded
    return tasks


def _list(value: object, where: str) -> list[object]:
    if not isinstance(value, list):
        raise RecordError(f"{where} must be a list, got {type(value).__name__}")
    return value


def _check_problem(spec: ProblemSpec, record: Mapping[str, object]) -> None:
    """The record must have been made for ``spec``; its ``name`` and titles (what a reader is
    shown) may differ."""
    definition = _mapping(
        _mapping(record.get("problem"), "problem").get("definition"), "definition"
    )
    plain = _plain(spec.to_dict())
    assert isinstance(plain, dict)
    expected, definition = essential(plain), essential(definition)  # in the problem's order
    keys = dict.fromkeys([*expected, *definition])
    # as JSON, as a study's identity sees them: True, 1 and 1.0 are three values
    differ = [k for k in keys if not same_json(definition.get(k), expected.get(k))]
    if differ:
        raise RecordError(f"it was made for another problem: its {', '.join(differ)} differ")


class _Fragment(NamedTuple):
    """A task's part of a record, as far as its status and dependencies read it."""

    status: str
    message: str | None
    reads: list[object]
    blocked_by: list[object]
    varies: list[object]


def _fragment(entry: Mapping[str, object], where: str, statuses: Collection[str]) -> _Fragment:
    status = entry.get("status")
    if not isinstance(status, str) or status not in statuses:
        raise RecordError(f"{where}: status {status!r} is none of {', '.join(statuses)}")
    message = entry.get("message")
    if message is not None and not isinstance(message, str):
        raise RecordError(f"{where}: message must be a string, got {message!r}")
    if status not in (DONE, Status.VALID) and not (message and message.strip()):
        raise RecordError(f"{where}: a task that is {status} needs a message saying why")
    reads = _list(entry.get("reads"), f"{where}: reads")
    causes = _list(entry.get("blocked_by"), f"{where}: blocked_by")
    return _Fragment(status, message, reads, causes, _list(entry.get("varies"), f"{where}: varies"))


@dataclass(frozen=True, slots=True)
class _Evaluator:
    """One evaluation of a record, as far as the assessment reads it."""

    status: Status
    message: str | None
    measured: Mapping[str, Measurement]  # its own measurements
    fragment: _Fragment  # its status, and the tasks it reads


def statistics_of(record: Mapping[str, object]) -> Statistics:
    """The statistics the record says its candidate was evaluated with (``statistics``), in the
    form records hold them; whether they fit its problem is :func:`_check_candidate`'s."""
    if "statistics" not in record:
        raise RecordError("it records no statistics (the events and seed it was evaluated with)")
    try:
        return Statistics.of(record["statistics"])
    except ProblemConfigError as exc:
        raise RecordError(f"statistics: {exc}") from None


def _check_candidate(
    spec: ProblemSpec, record: Mapping[str, object], supplied: Collection[TaskId]
) -> Configuration:
    """The record's candidate is one of the problem's, and its ``candidate_key`` is that
    candidate's, as a live evaluation validates and keys it; its configuration, as a live
    evaluation makes it with the statistics and the replicate the record says (each stage's
    events and seed derived from them, :func:`~k4opt.problem.statistics.stage_seed`), and no
    seed in a stage the caller ``supplied``, which k4opt did not make."""
    statistics = statistics_of(record)
    try:
        check_statistics(spec, statistics)
    except ProblemConfigError as exc:
        raise RecordError(f"its statistics do not fit its problem: {exc}") from None
    candidate = _mapping(record.get("candidate"), "candidate")
    try:  # a replicate is no replicate of what a caller supplied: refused as a live session does
        replicate = check_replicate(
            spec, record.get("replicate"), [task.label for task in supplied]
        )
    except CandidateError as exc:
        raise RecordError(str(exc)) from None
    try:  # the values are checked for their types and domains here
        values, key = validate_candidate(spec, cast(Mapping[str, Scalar], candidate))
        # the events and seeds of its statistics and replicate: a stage's definition holds them
        configuration = configure(spec, values, statistics, replicate)
    except CandidateError as exc:
        raise RecordError(f"its candidate is not one of the problem's: {exc}") from None
    configuration = unseeded(configuration, {(task.sample or "", task.name) for task in supplied})
    expected = [list(part) for part in key]
    if record.get("candidate_key") != expected:
        raise RecordError(
            f"candidate_key is {record.get('candidate_key')!r}, but its candidate is {expected!r}"
        )
    return configuration


def _implementations(spec: ProblemSpec, record: Mapping[str, object]) -> dict[str, Declaration]:
    """What the implementation of each binding of the record declares, by binding; they must be
    the problem's bindings, in its order, each naming its class and declaring what its entry says
    (:func:`~k4opt.problem.contract.check_entries`)."""
    implementations = _mapping(record.get("implementations"), "implementations")
    bindings = list(spec.bindings)
    if list(implementations) != bindings:
        raise RecordError(
            f"its implementations are of {list(implementations)}, but the problem binds {bindings}"
        )
    declared = {}
    for binding, entry in implementations.items():
        held = _mapping(entry, f"implementation of {binding!r}")
        name = held.get("name")
        if not isinstance(name, str) or not name:
            raise RecordError(f"implementation of {binding!r} names no evaluator: {name!r}")
        named = held.get("class")
        if not isinstance(named, str) or not named:
            raise RecordError(f"implementation of {binding!r} names no class: {named!r}")
        declared[binding] = Declaration.from_dict(name, entry, RecordError)
    check_entries(spec, declared, RecordError)
    return declared


def _in_run(value: object, directory: str | None, where: str) -> str:
    """A path a record names of a file in the run directory: relative to it, as it must be to
    stay true when the directory moves, and in ``directory``, the task's own."""
    text = _text(value, where)
    path = PurePosixPath(text)
    if path.is_absolute() or ".." in path.parts or path.as_posix() != text:
        raise RecordError(f"{where}: {text!r} is not a plain path relative to the run directory")
    if directory is None or path == PurePosixPath(directory) or not path.is_relative_to(directory):
        raise RecordError(f"{where}: {text!r} is not in the task's own directory {directory!r}")
    if not _is_attempt(directory) and path.relative_to(directory).parts[0] == ATTEMPTS:
        # a task named without its attempt: a record from before tasks ran in attempts, whose
        # files are never in one; one of an attempt must name it, and is checked against it
        raise RecordError(
            f"{where}: {text!r} is a file of an attempt, but the task names no attempt"
        )
    return text


def _is_attempt(directory: str) -> bool:
    """Whether ``directory`` is an attempt's own (``<task directory>/attempts/<attempt>``)."""
    parts = PurePosixPath(directory).parts
    return len(parts) >= 3 and parts[-2] == ATTEMPTS and bool(ATTEMPT_ID.fullmatch(parts[-1]))


def _own(directory: str | None, attempt: object, where: str) -> str | None:
    """The own directory of a task of a record whose directory is ``directory``, from the
    ``attempt`` it ran as (:func:`~k4opt.problem.plan.attempt_directory`), where its files must
    be; a record made before tasks ran in attempts names none, and the task's directory is its
    own."""
    if attempt is not None and directory is None:
        raise RecordError(f"{where}: attempt {attempt!r}, but the task has no directory to run in")
    if attempt is None or directory is None:
        return directory
    if not isinstance(attempt, str):
        raise RecordError(f"{where}: attempt {attempt!r} is no attempt id")
    try:
        return attempt_directory(directory, attempt)
    except ValueError as exc:
        raise RecordError(f"{where}: {exc}") from None


def _files(
    value: object, task: TaskId, directory: str | None, where: str, *, hashed: bool
) -> dict[str, Artifact]:
    """The files a task of a record made, by name: each named ``<task>#<name>``, in the task's
    own ``directory``, with its size, and with its SHA-256 exactly if such files are
    ``hashed``."""
    files: dict[str, Artifact] = {}
    for name, entry in _mapping(value, where).items():
        at = f"{where}.{name}"
        if not OUTPUT_NAME.fullmatch(name):  # the reference alone would split at its last '#'
            raise RecordError(f"{at}: {name!r} is no artifact name")
        item = _mapping(entry, at)
        ref = f"{task.label}#{name}"
        if item.get("ref") != ref:
            raise RecordError(f"{at}: ref {item.get('ref')!r}, not {ref!r}")
        path = _in_run(item.get("path"), directory, f"{at}.path")
        sha256 = item.get("sha256")
        if (sha256 is not None) != hashed:
            claim = "is hashed when it is made" if hashed else "is never hashed"
            raise RecordError(f"{at}: sha256 {sha256!r}, but such a file {claim}")
        try:
            files[name] = Artifact(
                ref, Path(path), cast(int, item.get("bytes")), cast(str | None, sha256)
            )
        except EvaluationContractError as exc:
            raise RecordError(f"{at}: {exc}") from None
    return files


def _reused(
    part: Mapping[str, object], task: TaskId, status: str, given: str | None, at: str
) -> bool:
    """Whether the stage ``task`` of a record reused the output of a stage with its signature:
    then it is ``done``, ran nothing (it was not given as a file), made nothing in its directory
    and kept no logs, and ``reused`` says where the output comes from (the record, the stage of
    the same type, its path in that run, its size and SHA-256), and the files of that stage's
    edits its program was not shown to read (``unverified``, if any)."""
    entry = part.get("reused")
    if entry is None:
        return False
    item = _mapping(entry, f"{at}: reused")
    if status != DONE or given is not None:
        raise RecordError(f"{at}: reused, but a stage that is {status} or given reuses nothing")
    source = item.get("task")
    if not isinstance(source, str) or source.partition("/")[2] != task.name:
        raise RecordError(f"{at}: reused the output of {source!r}, which is no {task.name}")
    for key in ("record", "run_dir", "path"):
        _text(item.get(key), f"{at}: reused.{key}")
    if not isinstance(item.get("sha256"), str):
        raise RecordError(f"{at}: reused an output without its SHA-256")
    attempt = item.get("attempt")  # what made it, if no record said so
    if attempt is not None and not (isinstance(attempt, str) and ATTEMPT_ID.fullmatch(attempt)):
        raise RecordError(f"{at}: reused.attempt {attempt!r} is no attempt id")
    if "observed" in item:
        observed = _mapping(item["observed"], f"{at}: reused.observed")
        if observed.get("footprint") is not None:
            _mapping(observed["footprint"], f"{at}: reused.observed.footprint")
    if item.get("footprint") is not None:
        footprint = _mapping(item["footprint"], f"{at}: reused.footprint")
        for key in ("path", "sha256"):
            _text(footprint.get(key), f"{at}: reused.footprint.{key}")
    held = item.get("unverified", [])
    if not isinstance(held, (list, tuple)) or not all(isinstance(file, str) for file in held):
        raise RecordError(f"{at}: reused.unverified must be a list of files, got {held!r}")
    try:
        Artifact(
            f"{source}#{stage_output(task.name)}",
            Path(str(item.get("path"))),
            cast(int, item.get("bytes")),
            cast(str | None, item.get("sha256")),
        )
    except EvaluationContractError as exc:
        raise RecordError(f"{at}: reused: {exc}") from None
    if part.get("outputs") or part.get("logs"):
        raise RecordError(f"{at}: reused, but it names files of its own")
    return True


_SHA256 = re.compile(r"[0-9a-f]{64}")


def _identity_of(value: object, where: str) -> dict[str, object]:
    """``{bytes, sha256}`` of a file a record identifies."""
    item = _mapping(value, where)
    size, sha256 = item.get("bytes"), item.get("sha256")
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        raise RecordError(f"{where}.bytes must be a size, got {size!r}")
    if not isinstance(sha256, str) or not _SHA256.fullmatch(sha256):
        raise RecordError(f"{where}.sha256 must be 64 hexadecimal digits, got {sha256!r}")
    return {"bytes": size, "sha256": sha256}


def _data_identity(value: object, where: str) -> dict[str, object]:
    """``{bytes, sha256}`` of a file an evaluator read beyond the stages; both ``null`` for one the
    session could not read (the evaluator reports that)."""
    item = _mapping(value, where)
    for key in ("bytes", "sha256"):
        if key not in item:
            raise RecordError(f"{where} names no {key}")
    if item["bytes"] is None and item["sha256"] is None:
        return {"bytes": None, "sha256": None}
    return _identity_of(item, where)


def _check_data(value: object, names: Sequence[str], called: bool, where: str) -> None:
    """What an evaluation's record says it read beyond the stages (``data``): nothing unless it
    was called; if it was, each file or directory that its settings ``names`` name, by setting
    and path, a file with its size and SHA-256, a directory with those of each file in it, by a
    plain path relative to it."""
    at = f"{where}: data"
    data = _mapping(value, at)
    expected = sorted(names) if called else []
    if sorted(data) != expected:
        raise RecordError(f"{at} names {sorted(data)}, but the evaluation read {expected}")
    for name, item in data.items():
        part = _mapping(item, f"{at}.{name}")
        path = _text(part.get("path"), f"{at}.{name}.path")
        if not path.startswith("/"):
            raise RecordError(f"{at}.{name}.path: {path!r} is not absolute")
        if "files" not in part:
            _data_identity(part, f"{at}.{name}")
            continue
        for inner, identity in _mapping(part.get("files"), f"{at}.{name}.files").items():
            relative = PurePosixPath(inner)
            if relative.is_absolute() or ".." in relative.parts or relative.as_posix() != inner:
                raise RecordError(f"{at}.{name}.files: {inner!r} is no path in the directory")
            _data_identity(identity, f"{at}.{name}.files.{inner}")


def _check_edits(
    part: Mapping[str, object], stage: Stage, status: str, prepared: bool, at: str
) -> None:
    """What a stage's record says of the values its candidate set in its files (``stage.edits``):
    nothing unless it was prepared with all of them, which a stage that ran (``prepared``: neither
    reused nor given) and is ``done`` was, and a ``failed`` one may have been (it failed after);
    then ``edits``, one for each of the stage's, in its order, of its file and expression, to its
    text, each of a value of its own, and ``edited``, the identity of each edited file before and
    as prepared, its source the file the stage's ``files`` identify, and whether the program
    opened it (``True``, ``False``, ``None``: not known). A ``done`` stage's program did not leave
    one unopened, which fails it, nor, observed at the ``files`` level, one of which that is not
    known. Where each value is and what it held need the file, which a
    record is read without: they are checked against the session that made it, and across the
    records of a study."""
    held = [key for key in ("edits", "edited") if key in part]
    if not held:
        if stage.edits and prepared and status == DONE:
            raise RecordError(f"{at}: done, but it says nothing of the values set in its files")
        return
    if len(held) == 1:
        raise RecordError(f"{at}: {held[0]} without {'edited' if held[0] == 'edits' else 'edits'}")
    if not stage.edits or not prepared or status not in (DONE, Status.FAILED):
        raise RecordError(
            f"{at}: edits, but a stage that is {status}, reused, given or sets no value in its "
            "files edits none"
        )
    edits = _list(part["edits"], f"{at}: edits")
    if len(edits) != len(stage.edits):
        raise RecordError(
            f"{at}: {len(edits)} edits, but its candidate sets {len(stage.edits)} value(s) in its "
            "files"
        )
    seen: dict[tuple[object, ...], int] = {}
    for index, (entry, edit) in enumerate(zip(edits, stage.edits, strict=True)):
        where = f"{at}: edits[{index}]"
        item = _mapping(entry, where)
        expected = {"file": edit.file, "xpath": edit.xpath, "new_value": edit.text}
        found = {key: item.get(key) for key in expected}
        if found != expected:
            raise RecordError(f"{where} is {found!r}, but its candidate sets {expected!r}")
        _text(item.get("location"), f"{where}.location")
        attribute = item.get("attribute")
        if attribute is not None:
            _text(attribute, f"{where}.attribute")
        line = item.get("line")
        if line is not None and (isinstance(line, bool) or not isinstance(line, int)):
            raise RecordError(f"{where}.line must be a line number, got {line!r}")
        if not isinstance(item.get("old_value"), str):
            raise RecordError(f"{where}.old_value must be a string, got {item.get('old_value')!r}")
        key = (edit.file, item.get("location"), attribute)
        if key in seen:
            raise RecordError(f"{where} sets the value edits[{seen[key]}] sets")
        seen[key] = index
    edited = _mapping(part["edited"], f"{at}: edited")
    files = list(dict.fromkeys(edit.file for edit in stage.edits))
    if sorted(edited) != sorted(files):
        raise RecordError(f"{at}: edited {sorted(edited)}, but it edits {sorted(files)}")
    # a stage prepared with its edits identified its job's files: each source must be one of them
    read = _mapping(part.get("files"), f"{at}: files")
    for file in files:
        where = f"{at}: edited.{file}"
        item = _mapping(edited[file], where)
        source = _identity_of(item.get("source"), f"{where}.source")
        _identity_of(item.get("prepared"), f"{where}.prepared")
        opened = item.get("opened")
        if opened is not None and not isinstance(opened, bool):
            raise RecordError(f"{where}.opened must be true, false or null, got {opened!r}")
        if opened is False and status == DONE:
            raise RecordError(f"{where}: its program never opened it, but the stage is done")
        if opened is None and status == DONE and _within(part, "observed").get("level") == "files":
            raise RecordError(
                f"{where}: whether its program opened it is not known, but the stage observed at "
                "the files level is done"
            )
        label = f"directory/{file}"
        if label not in read:
            raise RecordError(
                f"{where}: the stage identifies no files.{label}, the file its copy was made of"
            )
        original = _identity_of(read[label], f"{at}: files.{label}")
        if original != source:
            raise RecordError(
                f"{where}: its source is not the file the stage identifies as files.{label}"
            )


def _samples(spec: ProblemSpec, record: Mapping[str, object]) -> dict[str, Mapping[str, object]]:
    """The part of the record of each sample, which must be the problem's, in its order."""
    samples = _mapping(record.get("samples"), "samples")
    if list(samples) != list(spec.samples):
        raise RecordError(
            f"its samples are {list(samples)}, but the problem's are {list(spec.samples)}"
        )
    return {name: _mapping(part, f"samples.{name}") for name, part in samples.items()}


def _evaluations(
    spec: ProblemSpec,
    configuration: Configuration,
    record: Mapping[str, object],
    samples: Mapping[str, Mapping[str, object]],
    declared: Mapping[str, Declaration],
    plan: Plan,
) -> dict[TaskId, _Evaluator]:
    """Each evaluation of the record, in plan order, checked as a live result is: of the
    implementation the problem binds it to, with the settings the problem and its candidate give it
    (``configuration``) and the collections the problem gives it, its artifacts in the directory
    ``plan`` gives it, and what it returned against what its implementation declares
    (:func:`~k4opt.problem.contract.check_result`). Those of each sample are in
    its part of the record, those of the candidate in ``evaluations``, each by binding in plan
    order: those ``plan`` holds (a candidate of a level below the top runs only what its criteria
    read)."""
    held: dict[str | None, Mapping[str, object]] = {
        name: _mapping(part.get("evaluations"), f"samples.{name}.evaluations")
        for name, part in samples.items()
    }
    held[None] = _mapping(record.get("evaluations"), "evaluations")
    ids = {task.id for task in plan.tasks}
    planned = [
        (task, entry)
        for task, entry in evaluations(configuration.samples, configuration.evaluators)
        if task in ids
    ]
    for sample, found in held.items():
        expected = [entry.binding for task, entry in planned if task.sample == sample]
        if list(found) != expected:
            where = "its evaluations" if sample is None else f"samples.{sample}.evaluations"
            raise RecordError(f"{where} are {list(found)}, but its plan's are {expected}")
    evaluators: dict[TaskId, _Evaluator] = {}
    for task, spec_entry in planned:
        where = f"evaluator {task.label!r}"
        entry = _mapping(held[task.sample][spec_entry.binding], where)
        # as the problem wrote them; the settings used and the collections of roles the problem
        # leaves to their defaults depend on the evaluator's code, which a record is read without
        given = _plain(thaw(spec_entry.settings))
        recorded = _mapping(entry.get("settings"), f"{where}: settings").get("declared")
        if recorded != given:
            raise RecordError(
                f"{where}: settings.declared {recorded!r}, but the problem and its candidate give "
                f"{given!r}"
            )
        collections = _mapping(entry.get("collections"), f"{where}: collections")
        named = {role: collections.get(role) for role in spec_entry.collections}
        if named != dict(spec_entry.collections):
            raise RecordError(
                f"{where}: collections {named!r}, but the problem gives "
                f"{dict(spec_entry.collections)!r}"
            )
        if task.sample is None:
            roles = {role: [i.label for i in items] for role, items in spec_entry.roles.items()}
            if entry.get("roles") != roles:
                raise RecordError(
                    f"{where}: roles {entry.get('roles')!r}, but the problem's are {roles}"
                )
        fragment = _fragment(entry, where, set(Status))
        directory = plan[task].directory
        workdir = entry.get("workdir")
        ran_in = _own(directory, entry.get("attempt"), where)
        if workdir not in (None, ran_in):
            raise RecordError(f"{where}: workdir {workdir!r}, but its directory is {ran_in!r}")
        # a valid or invalid evaluation was called, in its directory, but for a diagnostic whose
        # check() rejected the candidate: invalid, and not run (a required one rejects it)
        called = fragment.status == Status.VALID or (
            fragment.status == Status.INVALID and plan[task].required
        )
        if workdir is None and called:
            raise RecordError(
                f"{where}: it is {fragment.status}, so it was called, yet has no workdir"
            )
        if workdir is None and fragment.status == Status.INVALID:
            _check_declined(entry, fragment, where)
        if entry.get("log") is not None:  # what its worker printed, in the attempt it ran as
            _in_run(entry.get("log"), ran_in, f"{where}: log")
        files = _files(entry.get("artifacts"), task, workdir, f"{where}: artifacts", hashed=True)
        if fragment.status == Status.BLOCKED and workdir is not None:
            raise RecordError(f"{where}: it is blocked, so it was never called, yet has a workdir")
        used = _mapping(_mapping(entry["settings"], where).get("used"), f"{where}: settings.used")
        files_of = []
        for name in declared[spec_entry.binding].files:
            if name not in used:
                raise RecordError(f"{where}: settings.used lacks the file {name}")
            if spec_entry.settings.get(name, used[name]) != used[name]:
                raise RecordError(
                    f"{where}: settings.used.{name} is {used[name]!r}, but the problem gives "
                    f"{spec_entry.settings[name]!r}"
                )
            if used[name] is not None:
                files_of.append(name)
        _check_data(entry.get("data"), files_of, workdir is not None, where)
        own: dict[str, Measurement] = {}
        for index, item in enumerate(_list(entry.get("measurements"), f"{where}: measurements")):
            at = f"{where}: measurements[{index}]"
            measurement = _measured(_mapping(item, at), at)
            if measurement.metric in own:
                raise RecordError(f"{at}: {measurement.metric} is measured twice")
            own[measurement.metric] = measurement
        status = Status(fragment.status)
        if status is Status.BLOCKED:
            if own:
                raise RecordError(
                    f"{where}: it is blocked, so it was never called, yet it measured"
                )
        else:  # what a live evaluation accepts of what it returned
            check_result(
                task,
                declared[spec_entry.binding],
                status,
                list(own.values()),
                list(files),
                RecordError,
            )
        evaluators[task] = _Evaluator(status, fragment.message, own, fragment)
    return evaluators


def _check_declined(entry: Mapping[str, object], fragment: _Fragment, where: str) -> None:
    """A diagnostic that is ``invalid`` without a directory is one whose ``check()`` rejected the
    candidate (:data:`~k4opt.record.results.DECLINED`): it was never called, so it holds that
    message and measured, made, printed and took nothing; :class:`RecordError` otherwise."""
    message = fragment.message or ""
    if not message.startswith(f"{DECLINED} (") or not message.endswith(")"):
        raise RecordError(
            f"{where}: it is invalid without a workdir, which only a diagnostic whose check() "
            f"rejected the candidate is, but its message is {message!r}"
        )
    ran = [key for key in ("measurements", "artifacts", "data") if entry.get(key)]
    ran += [
        key for key in ("log", "elapsed_seconds", "peak_memory_bytes") if entry.get(key) is not None
    ]
    if ran:
        raise RecordError(
            f"{where}: its check() rejected the candidate, so it was never called, yet it holds "
            f"{', '.join(ran)}"
        )


def _supplied(spec: ProblemSpec, record: Mapping[str, object]) -> list[TaskId]:
    """The stages the caller supplied, as the record lists them: distinct stages of the
    problem's samples (``gamma/simulation``), sorted."""
    supplied = _list(record.get("supplied"), "supplied")
    tasks = []
    for label in supplied:
        sample, _, stage = label.partition("/") if isinstance(label, str) else ("", "", "")
        if sample not in spec.samples or stage not in STAGE_TYPES:
            raise RecordError(
                f"supplied {supplied!r} must list stages of the problem's samples, as "
                f"SAMPLE/STAGE with a stage of {', '.join(STAGE_TYPES)}"
            )
        tasks.append(stage_task(stage, sample))
    labels = cast(list[str], supplied)
    if labels != sorted(set(labels)):
        raise RecordError(f"supplied {labels!r} must list each stage once, in sorted order")
    return tasks


_STAGE_STATUSES = (DONE, Status.FAILED, Status.BLOCKED)


def _check_counts(
    sample: str,
    stages: Mapping[str, object],
    configuration: Configuration,
    fragments: Mapping[TaskId, _Fragment],
) -> None:
    """Each stage of ``sample`` that is ``done`` and whose events are counted holds as many as it
    should, as a live evaluation refuses one that does not: a simulation the events its study
    asked for (``events`` of its definition, run, reused or supplied), at least one where none was
    asked (a file's); a reconstruction every event of the simulation it read: those asked for, or
    those its simulation's record counted. A stage that failed may hold any count, which says
    why."""
    asked = configuration.samples[sample].stages.get("simulation")
    expected: int | None = None if asked is None else asked.events
    for name, entry in stages.items():
        assert isinstance(entry, Mapping)
        if not counts_events(name) or fragments[stage_task(name, sample)].status != DONE:
            continue
        at = f"stage {sample}/{name!r}"
        found = entry.get("events_read")
        if isinstance(found, bool) or not isinstance(found, int) or found < 1:
            raise RecordError(
                f"{at}: events_read is {found!r}, but a stage that is done read events"
            )
        if expected is not None and found != expected:
            raise RecordError(
                f"{at}: events_read is {found}, but the stage is done and its study asked for "
                f"{expected} events of {sample}"
            )
        if expected is None:  # a file's: what follows it reads every event of it
            expected = found


def _results(
    spec: ProblemSpec,
    configuration: Configuration,
    record: Mapping[str, object],
    samples: Mapping[str, Mapping[str, object]],
    supplied: Collection[TaskId],
    evaluators: Mapping[TaskId, _Evaluator],
    plan: Plan,
) -> dict[TaskId, TaskResult]:
    """The status of each task of the record, in plan order, checked against the plan of the
    problem: what each task reads, which are blocked and by what, which parameters reach it, the
    definition of each stage as the candidate configures it, the files each stage made in its
    directory, and the attributes the geometry changed (:func:`_check_changes`)."""
    planned = [task.id for task in plan.of(Kind.STAGE)]
    unread = [task.label for task in supplied if task not in planned]
    if unread:
        raise RecordError(f"it supplied {', '.join(unread)}, which no evaluator reads")
    fragments: dict[TaskId, _Fragment] = {}
    for sample, part in samples.items():
        where = f"samples.{sample}.stages"
        stages = _mapping(part.get("stages"), where)
        made = [task.name for task in planned if task.sample == sample]
        if list(stages) != made:
            raise RecordError(f"{where} are {list(stages)}, but the problem makes {made}")
        for name, entry in stages.items():
            made_by = stage_task(name, sample)
            at = f"stage {made_by.label!r}"
            part = _mapping(entry, f"{where}.{name}")
            fragment = _fragment(part, at, _STAGE_STATUSES)
            fragments[made_by] = fragment
            definition = _plain(configuration.samples[sample].stages[name].to_dict())
            if part.get("definition") != definition:
                raise RecordError(
                    f"{at}: definition {part.get('definition')!r}, but the problem and its "
                    f"candidate make it {definition!r}"
                )
            directory = plan[made_by].directory  # None unless it runs and writes files
            if part.get("directory") != directory:
                raise RecordError(
                    f"{at}: directory {part.get('directory')!r}, but its directory is {directory!r}"
                )
            reuses = _reused(part, made_by, fragment.status, plan[made_by].given, at)
            own = _own(directory, part.get("attempt"), at)
            outputs = _files(part.get("outputs"), made_by, own, f"{at}: outputs", hashed=True)
            prepared = not reuses and plan[made_by].given is None
            _check_edits(
                part, configuration.samples[sample].stages[name], fragment.status, prepared, at
            )
            ran = fragment.status == DONE and directory and not reuses
            made = [stage_output(name)] if ran else []
            if list(outputs) != made:
                raise RecordError(
                    f"{at}: outputs {list(outputs)}, but a stage that is {fragment.status} "
                    f"{'makes ' + ', '.join(made) if made else 'makes none'} in its directory"
                )
            for role, path in _mapping(part.get("logs"), f"{at}: logs").items():
                _in_run(path, own, f"{at}: logs.{role}")
        _check_counts(sample, stages, configuration, fragments)
    geometry = _mapping(record.get("geometry"), "geometry")
    if geometry.get("varies") != list(plan[GEOMETRY].varies):
        raise RecordError(
            f"geometry: varies {geometry.get('varies')!r}, but the parameters that set it are "
            f"{list(plan[GEOMETRY].varies)!r}"
        )
    status = geometry.get("status")
    if status == DONE:
        own = _own(GEOMETRY.name, geometry.get("attempt"), "geometry")
        for key in ("compact", "manifest"):
            _in_run(geometry.get(key), own, f"geometry: {key}")
        _check_changes(spec, configuration, geometry.get("changes"))
        _check_set(spec, geometry)
        geometry_result = TaskResult(GEOMETRY, DONE)
    elif status == Status.FAILED:  # it ran out of time, or its worker died: nothing was made
        message = geometry.get("message")
        if not isinstance(message, str) or not message.strip():
            raise RecordError(f"geometry: failed, but its message is {message!r}")
        named = [key for key in _MADE if key in geometry]
        if named:
            raise RecordError(
                f"geometry: failed, but it names {', '.join(named)}, which only a geometry that "
                "was made has"
            )
        _own(GEOMETRY.name, geometry.get("attempt"), "geometry")  # the attempt it ran as, if any
        geometry_result = TaskResult(GEOMETRY, Status.FAILED, message)
    else:
        raise RecordError(f"geometry: status {status!r}, but a geometry is done or failed")
    fragments |= {task: e.fragment for task, e in evaluators.items()}
    for task in plan.tasks:
        if task.id == GEOMETRY:
            continue
        where = f"{task.id.kind} {task.id.label!r}"
        fragment = fragments[task.id]
        needs = [need.label for need in task.needs]
        if fragment.reads != needs:
            raise RecordError(
                f"{where} reads {fragment.reads}, but the problem has it read {needs}"
            )
        if fragment.varies != list(task.varies):
            raise RecordError(
                f"{where} varies with {fragment.varies}, but the parameters that reach it are "
                f"{list(task.varies)}"
            )
    ended = {GEOMETRY: geometry_result} | {
        task: TaskResult(task, fragment.status, fragment.message)
        for task, fragment in fragments.items()
    }
    causes = {task: fragment.blocked_by for task, fragment in fragments.items()}
    return settle(plan, ended, RecordError, causes)


_MADE = (
    "compact",
    "manifest",
    "fingerprint",
    "source_root",
    "changes",
    "set",
    "externals",
    "candidate_externals",
    "candidate_files",
)
"""What the record of a geometry that was made holds, of what it made and reads."""


def _check_set(spec: ProblemSpec, geometry: Mapping[str, object]) -> None:
    """What a record's geometry wrote for every candidate of the problem (``set``, absent for a
    problem that writes nothing): one entry for each of its values, in its order, of the target
    it names (in the canonical form a geometry looks it up by), to the text it gives, each of an
    attribute of its own. Where the attribute is and its unmodified value need the geometry: they
    are checked against the session that made it, and across the records of a study."""
    if not spec.geometry_values:
        if "set" in geometry:
            raise RecordError("geometry: set is recorded, but the problem writes nothing itself")
        return
    written = [
        _mapping(entry, f"geometry: set[{index}]")
        for index, entry in enumerate(_list(geometry.get("set"), "geometry: set"))
    ]
    if len(written) != len(spec.geometry_values):
        raise RecordError(
            f"geometry: set holds {len(written)} value(s), but the problem writes "
            f"{len(spec.geometry_values)}"
        )
    seen: dict[tuple[object, ...], int] = {}
    for index, (entry, (reference, text)) in enumerate(
        zip(written, spec.geometry_values.items(), strict=True)
    ):
        where = f"geometry: set[{index}]"
        target = parse_reference(canonical_reference(reference)).text
        expected = {"target": target, "new_value": text}
        found = {key: entry.get(key) for key in expected}
        if found != expected:
            raise RecordError(f"{where} is {found!r}, but the problem writes {expected!r}")
        for key in ("file", "locator", "attribute"):
            _text(entry.get(key), f"{where}.{key}")
        if not isinstance(entry.get("old_value"), str):
            raise RecordError(f"{where}.old_value must be a string, got {entry.get('old_value')!r}")
        attribute = tuple(entry.get(key) for key in ("file", "locator", "attribute"))
        if attribute in seen:
            raise RecordError(f"{where} writes the attribute set[{seen[attribute]}] does")
        seen[attribute] = index


def _check_changes(spec: ProblemSpec, configuration: Configuration, value: object) -> None:
    """The ``changes`` of a record's geometry: one for each geometry destination of the problem,
    in its order, by the parameter that sets it, of the target the destination names (in the
    canonical form a geometry looks it up by), to the text the candidate gives it, each of an
    attribute of its own. Where the attribute is and its unmodified value need the geometry,
    which a record is read without: they are checked against the session that made it, and
    across the records of a study."""
    changes = [
        _mapping(change, f"geometry: changes[{index}]")
        for index, change in enumerate(_list(value, "geometry: changes"))
    ]
    destinations = spec.geometry_destinations
    if len(changes) != len(destinations):
        raise RecordError(
            f"geometry: it changed {len(changes)} attribute(s), but the problem's parameters set "
            f"{len(destinations)}"
        )
    seen: dict[tuple[object, ...], int] = {}
    for index, (change, (parameter, destination), text) in enumerate(
        zip(changes, destinations, configuration.geometry, strict=True)
    ):
        where = f"geometry: changes[{index}]"
        target = parse_reference(destination.canonical_target).text
        expected = {"parameter": parameter.name, "target": target, "new_value": text}
        found = {key: change.get(key) for key in expected}
        if found != expected:
            raise RecordError(
                f"{where} is {found!r}, but the problem and its candidate give {expected!r}"
            )
        for key in ("file", "locator", "attribute"):
            _text(change.get(key), f"{where}.{key}")
        if not isinstance(change.get("old_value"), str):  # an attribute's text may be blank
            raise RecordError(
                f"{where}.old_value must be a string, got {change.get('old_value')!r}"
            )
        attribute = tuple(change.get(key) for key in ("file", "locator", "attribute"))
        if attribute in seen:
            raise RecordError(f"{where} changes the attribute changes[{seen[attribute]}] does")
        seen[attribute] = index


def _text(value: object, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RecordError(f"{where} must be a nonblank string, got {value!r}")
    return value


def _measured(item: Mapping[str, object], where: str) -> Measurement:
    fields: dict[str, Any] = {
        key: item.get(key) for key in ("metric", "value", "unit", "uncertainty")
    }
    try:
        return Measurement(**fields)
    except EvaluationContractError as exc:
        raise RecordError(f"{where}: {exc}") from None


_NAMED = ("evaluator", "sample", "metric", "label")


def _check_metrics(criteria: Criteria | None, record: Mapping[str, object], value: _Lookup) -> None:
    """Each entry of ``metrics`` names a metric of the objectives and constraints of
    ``criteria``, in order, and holds what its evaluator measured, or nothing if that evaluator
    is not valid."""
    entries = [
        _mapping(entry, f"metrics[{i}]")
        for i, entry in enumerate(_list(record.get("metrics"), "metrics"))
    ]
    found = [[entry.get(key) for key in _NAMED] for entry in entries]
    references = () if criteria is None else criteria.references
    wanted = [[ref.evaluator, ref.sample, ref.metric, ref.label] for ref in references]
    if found != wanted:
        raise RecordError(f"its metrics are {found}, but its criteria name {wanted}")
    for ref, entry in zip(references, entries, strict=True):
        measured = _measurement(value(ref))
        expected = {key: measured[key] for key in ("value", "unit", "uncertainty")}
        recorded = {key: entry.get(key) for key in expected}
        if recorded != expected:
            raise RecordError(
                f"metric {ref.label}: recorded {recorded}, but its evaluator measured {expected}"
            )


class Recorded(NamedTuple):
    """What a record that holds up says, but its assessment, which the caller makes from it
    (:class:`~k4opt.record.CheckedRecord`): the candidate's status and message, whether it
    represents its candidate, the ``criteria`` of the level it was made for, each task as it is
    read back (by label, in plan order) and the wall time of the whole evaluation."""

    status: Status
    message: str | None
    represents: bool
    criteria: Criteria | None
    tasks: dict[str, RecordedTask]
    elapsed_seconds: float | None


def _within(value: object, *keys: str) -> Mapping[str, object]:
    """The mapping at ``keys`` of ``value``; an empty one where there is none."""
    for key in keys:
        value = value.get(key) if isinstance(value, Mapping) else None
    return value if isinstance(value, Mapping) else {}


def _software(observed: Mapping[str, object]) -> str:
    """The id of the software the record says it ran on, once that is what its parts make."""
    try:
        return Software.from_dict(observed.get("software")).id
    except SoftwareError as exc:
        raise RecordError(str(exc)) from None


def _check_signatures(
    configuration: Configuration, record: Mapping[str, object], plan: Plan
) -> None:
    """Each stage that ran holds its signature (:mod:`k4opt.record.signature`), and that
    signature is what the record says the stage was made from: its definition, the geometry and
    the stages it read (each by its signature and the output it read), the files the problem
    names for it, the program it ran, the software
    and k4opt's code; its SHA-256 is that of its document. A blocked stage, and one given as a
    file, has none."""
    samples = cast(Mapping[str, Mapping[str, Any]], record["samples"])  # checked by _samples
    geometry = _mapping(record.get("geometry"), "geometry")
    observed = _within(record, "environment", "observed")
    programs = _within(observed, "programs")
    software = _software(observed)
    k4opt = _within(observed, "k4opt_source").get("sha256")
    for task in plan.of(Kind.STAGE):
        assert task.id.sample is not None
        sample, name = task.id.sample, task.id.name
        part = samples[sample]["stages"][name]
        at = f"stage {task.id.label!r}"
        held = part.get(SIGNATURE)
        if task.given is not None or part.get("status") == Status.BLOCKED:
            if held is not None:
                raise RecordError(f"{at}: a signature, but a stage that did not run has none")
            continue
        held = _mapping(held, f"{at}: {SIGNATURE}")
        document = _mapping(held.get("document"), f"{at}: {SIGNATURE}.document")
        if held.get("sha256") != digest(document):
            raise RecordError(f"{at}: its signature's SHA-256 is not that of its document")
        stage = configuration.samples[sample].stages[name]
        reads: dict[str, object] = {}
        for need in task.needs:
            if need == GEOMETRY:
                reads[need.name] = geometry_identity(geometry)
                continue
            assert need.sample is not None
            upstream = samples[need.sample]["stages"][need.name]
            if plan[need].given is not None:
                reads[need.name] = given_identity(upstream)
            else:  # the file it read: the output its upstream made, or the one it reused
                output = upstream.get("reused") or _within(upstream, "outputs").get(
                    stage_output(need.name)
                )
                reads[need.name] = made_identity(upstream.get(SIGNATURE), output)
        files = part.get("files")
        if not isinstance(files, Mapping):  # it ended before it read them: its document says
            files = _within(document, "files")
        executor = executors(name)[stage.executor or ""]
        expected = stage_document(
            name,
            stage,
            reads=reads,
            files=files,
            program=None if executor.program is None else programs.get(executor.program),
            software=software,
            k4opt=k4opt,
        )
        if _plain(expected) != _plain(dict(document)):
            differ = [key for key in expected if expected[key] != document.get(key)]
            raise RecordError(
                f"{at}: its signature says it was made from other {', '.join(differ)} than the "
                "record does"
            )


def check_summary(spec: ProblemSpec, summary: Mapping[str, object]) -> Recorded:
    """Check the run record ``summary`` (``summary.json`` as read back) against the problem
    ``spec`` as :meth:`~k4opt.record.CheckedRecord.from_summary` documents, all but its
    ``assessment``, which the caller recomputes from what this returns. Raises
    :class:`~k4opt.record.RecordError`."""
    record = _mapping(summary, "record")
    if record.get("schema") != SUMMARY_SCHEMA:
        raise RecordError(f"schema is {record.get('schema')!r}, not {SUMMARY_SCHEMA!r}")
    _check_problem(spec, record)
    criteria, diagnosed = _criteria(spec, record)
    supplied = _supplied(spec, record)
    configuration = _check_candidate(spec, record, supplied)
    _text(record.get("run_dir"), "run_dir")  # where it was made: provenance only
    declared = _implementations(spec, record)
    judged = () if criteria is None else (criteria,)
    check_bindings(spec, declared, RecordError, judged)
    samples = _samples(spec, record)
    plan = judged_plan(spec, Judging(criteria, diagnosed), supplied)
    evaluators = _evaluations(spec, configuration, record, samples, declared, plan)
    results = _results(spec, configuration, record, samples, supplied, evaluators, plan)
    _check_signatures(configuration, record, plan)
    required = [task.id.label for task in plan.tasks if task.required]
    if record.get("required") != required:
        raise RecordError(
            f"required is {record.get('required')!r}, but its objectives, constraints and "
            f"required evaluators make it {required!r}"
        )
    status = candidate_status(plan, results)
    if record.get("status") != status:
        raise RecordError(
            f"status is {record.get('status')!r}, but its tasks make it {status.value!r}"
        )
    message = candidate_message(plan, results)
    if record.get("message") != message:
        raise RecordError(
            f"message is {record.get('message')!r}, but its tasks make it {message!r}"
        )
    listed = [
        {"task": result.id.label, "status": result.status, "message": result.message}
        for result in diagnostics(plan, results)
    ]
    if record.get("diagnostics") != listed:
        raise RecordError(
            f"diagnostics are {record.get('diagnostics')!r}, but its tasks make them {listed!r}"
        )
    represents = represents_candidate(plan)
    if record.get("represents_candidate") is not represents:
        raise RecordError(
            f"represents_candidate is {record.get('represents_candidate')!r}, but its "
            f"required supplied stages make it {represents}"
        )

    tasks = _tasks(record, plan, results, evaluators)
    _check_metrics(criteria, record, lambda ref: measured(tasks, ref))
    elapsed = seconds(record.get("elapsed_seconds"), "elapsed_seconds")
    return Recorded(status, message, represents, criteria, tasks, elapsed)


def _criteria(spec: ProblemSpec, record: Mapping[str, object]) -> tuple[Criteria | None, bool]:
    """What the record says it is judged by (its ``criteria``, each a metric of an evaluation of
    the problem, or none for a standalone evaluation, which requires every evaluation) and
    whether the problem's other evaluations ran as diagnostics (``diagnosed``): which tasks it
    planned and required, and which metrics it names and judges."""
    if "criteria" not in record:
        raise RecordError("it records no criteria (null for a standalone evaluation)")
    try:
        raw = record["criteria"]
        criteria = None if raw is None else criteria_of(spec, raw)
    except ProblemConfigError as exc:
        raise RecordError(str(exc)) from None
    diagnosed = record.get("diagnosed")
    if not isinstance(diagnosed, bool):
        raise RecordError(f"diagnosed is {diagnosed!r}, not true or false")
    return criteria, diagnosed
