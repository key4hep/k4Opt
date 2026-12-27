"""Internal: how a reconstruction (a Gaudi job, ``k4run``) runs as a stage, and asks the job before
anything runs whether it takes what the stage gives it (its dry runs).

The job runs on the prepared geometry and every event of the simulation, from a private copy of
its ``directory`` in which the values parameters set in its files are written
(:func:`k4opt.k4run.reconstruct`). Its resolved options are checked to show that it read what it
was given, and its output, run or given, to hold every event it read. The files of its directory
are identified before it runs and again after (a change fails the stage), each edited copy by its
identity before and as prepared. Its runner is one entry of :mod:`k4opt.execution._stages`.
"""

from __future__ import annotations

import json
import shutil
import tempfile
from collections.abc import Collection, Mapping
from dataclasses import replace
from pathlib import Path

from k4opt import k4run
from k4opt.errors import exists, is_dir, is_file
from k4opt.evaluation import EvaluationContractError, EvaluationFailed, Scalar, count_events
from k4opt.execution._conditions import StageContext, StageOutcome, _variable_names
from k4opt.execution._files import inspected
from k4opt.execution.errors import InfrastructureLossError, RunError
from k4opt.frozen import Json, thaw
from k4opt.hashing import readable_identity
from k4opt.problem.candidate import configure
from k4opt.problem.models import Domain, FileDestination, ProblemSpec, Stage, StageDestination
from k4opt.problem.statistics import probing, stage_seed


def _variable_hint(context: StageContext, value: str) -> str:
    """Why the path ``value`` may not exist: an environment variable in it that was not set when
    the session opened."""
    unset = [name for name in _variable_names(value) if name not in context.variables]
    if not unset:
        return ""
    return f" (${', $'.join(unset)} not set: is the Key4hep environment set up?)"


def _job(context: StageContext, stage: Stage) -> tuple[list[Path], Path | None]:
    """``(files, directory)``: the absolute options files of the reconstruction ``stage`` and the
    directory the job runs from a copy of, ``None`` if it has none."""
    raw = stage.options.get(k4run.DIRECTORY)
    directory = None if raw is None else context.path(str(raw), variables=True)
    names = k4run.options_files(stage.options)
    if directory is not None:
        return [directory / name for name in names], directory
    return [context.path(name, variables=True) for name in names], None


def _data(context: StageContext, stage: Stage) -> dict[str, str]:
    """The absolute path of each argument the ``data`` of the reconstruction ``stage`` names, by
    argument, a trailing ``/`` kept: a job may append file names to it (ALLEGRO's
    ``--dataFolder``)."""
    return {
        name: str(context.path(value, variables=True)) + ("/" if value.endswith("/") else "")
        for name, value in k4run.data_arguments(stage.options).items()
    }


def _job_files(context: StageContext, stage: Stage) -> dict[str, Path]:
    """The files the reconstruction ``stage`` runs and reads, by where it names them: each file of
    its ``directory`` (``directory/PandoraSettingsCLD/PandoraSettingsDefault.xml``), which the job
    runs a copy of, or its ``options`` files (``options``, ``options[1]``), and each file its
    ``data`` names, read where it is: a file (``data.calibration``) or each file of a directory
    (``data.dataFolder/capacitances_ecalBarrelFCCee_theta.root``)."""
    files, directory = _job(context, stage)
    found: dict[str, Path]
    if directory is not None:
        found = {f"directory/{name}": path for name, path in k4run.job_files(directory).items()}
    elif len(files) == 1 and not isinstance(stage.options.get(k4run.OPTIONS), (list, tuple)):
        found = {"options": files[0]}
    else:
        found = {f"options[{index}]": path for index, path in enumerate(files)}
    for name, value in _data(context, stage).items():
        path = Path(value)
        if is_dir(path):
            found |= {f"data.{name}/{inner}": file for inner, file in k4run.job_files(path).items()}
        else:
            found[f"data.{name}"] = path
    return found


def _check_reconstruction(context: StageContext, provided: Collection[str]) -> None:
    stage = context.stages.get("reconstruction")
    where = context.where("reconstruction")
    if stage is None or stage.executor is None:
        raise EvaluationContractError(f"{where}: the sample has no reconstruction to run")
    k4run.check_options(stage.options, context.pending.get("reconstruction", ()))
    files, directory = _job(context, stage)
    # a filesystem that cannot say raises, here and below: no file or directory that is not there
    if directory is not None and not is_dir(directory):
        raw = str(stage.options[k4run.DIRECTORY])
        raise EvaluationContractError(
            f"{where}.directory: {directory} is not a directory{_variable_hint(context, raw)}"
        )
    for name, path in zip(k4run.options_files(stage.options), files, strict=True):
        if not is_file(path):
            within = f" in {directory}" if directory is not None else _variable_hint(context, name)
            raise EvaluationContractError(f"{where}.options: {path} is not a file{within}")
    written = k4run.data_arguments(stage.options)
    for name, value in _data(context, stage).items():
        if not exists(value):
            hint = _variable_hint(context, written[name])
            raise EvaluationContractError(
                f"{where}.data.{name}: {value.rstrip('/')} is no file or directory{hint}"
            )
    try:  # a link to a directory it lies in is refused here, before anything runs
        _job_files(context, stage)
    except k4run.K4runError as exc:
        raise EvaluationContractError(f"{where}: {exc}") from exc


def _all_there(stage: str, missing: Mapping[str, Path]) -> None:
    """Raise the :class:`~k4opt.execution.errors.InfrastructureLossError` of files ``stage``
    reads, by what names each, that are not there where it runs (``missing``), if any: each was
    there when the session checked it, or when the stage began, so one not seen now says
    nothing of the file, nor of the candidate."""
    if missing:
        named = ", ".join(f"{label} ({path})" for label, path in missing.items())
        raise InfrastructureLossError(f"{stage}: {named} is not there where it was read")


def _listed(context: StageContext, stage: Stage) -> dict[str, Path]:
    """The files of the job of ``stage`` (:func:`_job_files`) where it runs. They could be
    listed when the session opened: where they cannot be now (a directory with no file in it,
    a link that leads nowhere), not all of them are seen here, an
    :class:`~k4opt.execution.errors.InfrastructureLossError`."""
    try:
        return _job_files(context, stage)
    except k4run.K4runError as exc:
        raise InfrastructureLossError(
            f"reconstruction: the files of its job cannot be listed as before: {exc}"
        ) from None


def _run_reconstruction(
    context: StageContext, inputs: Mapping[str, Path], workdir: Path | None
) -> StageOutcome:
    stage = context.stages["reconstruction"]
    assert workdir is not None  # a stage that writes files has one
    files, directory = _job(context, stage)
    before = _listed(context, stage)
    read = {label: readable_identity(path) for label, path in before.items()}
    # listed, and not there to read: not seen where it runs, which says nothing of the file
    _all_there("reconstruction", {label: before[label] for label in read if read[label] is None})
    run = k4run.reconstruct(
        files=files,
        directory=directory,
        compact=inputs["geometry"],
        input_file=inputs["simulation"],
        workdir=workdir,
        options=stage.options,
        data=_data(context, stage),
        seed=stage.seed,
        edits=stage.edits,
        sources=context.sources.get("reconstruction"),
        timeout=context.timeout,
        started=context.started,
        die_with_parent=context.die_with_parent,
        executable=context.executable("k4run"),
        observe=context.observe,
    )
    # it ran in workdir/job, a copy of the directory; the record names workdir relative to the run
    provenance: dict[str, Json] = {
        "argv": run.argv,
        "returncode": run.returncode,
        "timeout": context.timeout,
    }
    error = run.error
    recorded: dict[str, Json] = {}
    changed = []
    # each file read before k4run ran, first: one not there now is not seen where it ran, which
    # says nothing of the file, nor of the candidate (whether or not its directory lists it)
    after = {label: readable_identity(path) for label, path in before.items()}
    _all_there("reconstruction", {label: before[label] for label in after if after[label] is None})
    listed = _listed(context, stage)
    _all_there("reconstruction", {label: before[label] for label in before if label not in listed})
    for label, path in listed.items():
        identity = read.get(label)
        recorded[label] = {"path": str(path), **(identity or {})}
        if identity is not None and after[label] != identity:
            changed.append(f"{label}: {path}")
    changed.extend(f"{label}: appeared" for label in sorted(recorded.keys() - read.keys()))
    if changed:
        note = (
            "the job's files changed or could not be read while k4run ran, so the record cannot "
            "say what it ran: " + ", ".join(changed)
        )
        error = note if error is None else f"{error}\n{note}"
    provenance["files"] = recorded
    prepared: dict[str, Path] = {}
    if run.edits:  # the job was prepared with every edit: what each changed, and in which file
        provenance["edits"] = tuple(edit.to_dict() for edit in run.edits)
        provenance["edited"] = {file: dict(found) for file, found in run.edited.items()}
        prepared = {file: run.cwd / file for file in run.edited}
    logs = {role: path for role, path in run.files.items() if role != "edm4hep"}
    if "options" in logs:  # what the stage sets that no argument says: who runs it again needs it
        provenance["options_file"] = readable_identity(logs["options"])
    outputs = {} if error is not None else {"events": run.output}
    return StageOutcome(
        outputs,
        logs,
        provenance,
        error,
        run.peak_memory_bytes,
        run.observed,
        run.trace,
        prepared,
        run.cwd,
        run.infrastructure,
    )


def _given(context: StageContext, stage: str) -> bool:
    """Whether ``stage`` is a file given to the task (supplied, or the problem's), not made."""
    return stage in context.supplied or context.files().get(stage) is not None


def _inspect_reconstruction(
    context: StageContext, path: Path, inputs: Mapping[str, Path]
) -> tuple[dict[str, Json], str | None]:
    """``(observations, error)`` for the EDM4hep file of the reconstruction stage: it holds every
    event of the simulation it read, if it read one here (not given as a file); one the caller
    supplies holds as many events as the study evaluates of the sample, if it says (a
    simulation the problem runs: never sliced, every event of it is read)."""
    try:
        # k4opt's own look: an unread file is no verdict, and one given to it (identified
        # just before) is known to be there
        count = inspected(path, count_events, given=_given(context, "reconstruction"))
        simulated = inputs.get("simulation")
        # the simulation it read was given to it: gone as it is counted is no verdict
        read = None if simulated is None else inspected(simulated, count_events, given=True)
    except EvaluationFailed as exc:
        return {}, str(exc)
    observed: dict[str, Json] = {"events_read": count}
    if read is not None and count != read:
        return observed, (
            f"incomplete reconstruction: {count} of the {read} simulated events in {path.name}"
        )
    expected, _ = context.conditions("reconstruction")
    if "reconstruction" in context.supplied and expected is not None and count != expected:
        return observed, (
            f"{path.name} holds {count} events, but the study evaluates {expected} of "
            f"{context.sample}; to evaluate this file, give events: {{{context.sample}: "
            f"{count}}} in the study"
        )
    if count == 0:
        return observed, f"{path.name} contains no events"
    return observed, None


def _variants(
    context: StageContext,
    spec: ProblemSpec,
    domains: Mapping[str, Domain],
    fixed: Mapping[str, Scalar],
    defaults: Mapping[str, Scalar],
) -> list[tuple[str, Stage]]:
    """The reconstruction of ``context``'s sample as a dry run tries it, each with what its
    parameters are, for messages: a base candidate (each parameter at its ``fixed`` value, else
    the first value of its search domain, else its default), then each parameter that sets an
    option of it or a value in its files at each other value its domain is tried at (the other
    end of its range, every other of its values), one at a time. Each is configured as a
    candidate of those values would be (:func:`configure`), so every destination of a parameter has
    its one value, as in any candidate. A reconstruction no parameter reaches is tried as the
    problem writes it, whatever the values. None if a parameter has no base value (a standalone
    evaluation, whose candidates are anyone's, is given no defaults) and one reaches it: each
    candidate's own dry run decides then (:func:`try_candidate`)."""
    first: dict[str, Scalar] = {}
    for parameter in spec.parameters:
        name = parameter.name
        if name in fixed:
            first[name] = fixed[name]
        elif name in domains:
            first[name] = domains[name].edges[0]
        elif name in defaults:
            first[name] = defaults[name]
    reaching = [
        parameter
        for parameter in spec.parameters
        if any(
            isinstance(destination, (StageDestination, FileDestination))
            and destination.stage == "reconstruction"
            and context.sample in destination.samples
            for destination in parameter.targets
        )
    ]

    assert context.sample is not None
    if not reaching:  # seeded as when it runs: k4opt gives every reconstruction a seed
        written = spec.samples[context.sample].stages["reconstruction"]
        return [("", replace(written, seed=stage_seed(0, context.sample, written.type)))]
    if len(first) < len(spec.parameters):
        return []

    def stage(values: Mapping[str, Scalar]) -> Stage:
        assert context.sample is not None
        configured = configure(spec, values, probing(spec))  # seeded, as when it runs
        return configured.samples[context.sample].stages["reconstruction"]

    variants: list[tuple[str, Stage]] = [("", stage(first))]
    if reaching:
        shown = ", ".join(f"parameters.{p.name} = {first[p.name]!r}" for p in reaching)
        variants[0] = (shown, variants[0][1])
    variants.extend(
        (f"parameters.{parameter.name} = {value!r}", stage({**first, parameter.name: value}))
        for parameter in reaching
        if parameter.name in domains and parameter.name not in fixed
        for value in domains[parameter.name].edges[1:]
    )
    return variants


class DryRuns:
    """The dry runs of a session's reconstructions (:func:`k4opt.k4run.dry_run`) on the geometry
    ``compact`` the problem starts from: what each distinct job said, so that none is asked
    twice, and the scratch directory they run in, made when the first runs and holding the
    placeholder input they share. :meth:`close` removes it; a later dry run makes a new one.
    ``untried`` holds the samples whose reconstruction the session could not try when it opened
    (:func:`try_reconstruction`), which each candidate's own dry run tries then."""

    def __init__(self, compact: Path) -> None:
        self.compact = compact
        self.untried: set[str] = set()
        self._said: dict[str, str | None] = {}
        self._scratch: Path | None = None
        self._tried = 0

    def said(self, context: StageContext, stage: Stage) -> str | None:
        """Why the job of the reconstruction ``stage`` of ``context``'s sample (its options and
        the values it sets in its files) does not take its arguments; ``None`` if it does.
        Raises :class:`OSError` where the machine failed the dry run (:func:`k4opt.k4run.
        dry_run`): the job gave no answer, and none is kept for it."""
        files, directory = _job(context, stage)
        # any seed is taken alike (k4opt's options file gives it, whatever its value): another
        # candidate's, study's or replicate's asks nothing new; a job is asked seeded, as it runs
        seeded = stage.seed is not None
        edits = [edit.to_dict() for edit in stage.edits]
        key = json.dumps(
            [[str(file) for file in files], str(directory), thaw(stage.options), edits, seeded],
            sort_keys=True,
        )
        if (unfound := context.unfound("k4run")) is not None:
            return unfound
        if key not in self._said:
            if self._scratch is None:
                self._scratch = Path(tempfile.mkdtemp(prefix="k4opt-dry-run-"))
            # a new directory for each try: one that failed leaves no answer, and is tried again
            self._tried += 1
            workdir = self._scratch / f"dry-run-{self._tried}"
            self._said[key] = k4run.dry_run(
                files=files,
                directory=directory,
                compact=self.compact,
                workdir=workdir,
                options=stage.options,
                data=_data(context, stage),
                seed=stage.seed,
                edits=stage.edits,
                sources=context.sources.get("reconstruction"),
                placeholder=self._scratch / "placeholder.edm4hep.root",
                executable=context.executable("k4run"),
            )
            shutil.rmtree(workdir, ignore_errors=True)  # a copy of the job: only its answer counts
        return self._said[key]

    def close(self) -> None:
        if self._scratch is not None:
            shutil.rmtree(self._scratch, ignore_errors=True)
            self._scratch = None


def try_reconstruction(
    context: StageContext,
    spec: ProblemSpec,
    runs: DryRuns,
    domains: Mapping[str, Domain] | None = None,
    fixed: Mapping[str, Scalar] | None = None,
    defaults: Mapping[str, Scalar] | None = None,
) -> None:
    """Raise :class:`EvaluationContractError` if the job of the reconstruction of ``context``'s
    sample does not take its arguments: a dry run (:class:`DryRuns`) for each of its variants
    (each end of the domain of a parameter that sets one of its options or a value in its files,
    which its options files may read). The ends do not decide every value between them (an
    argument of a few choices: CLD's ``cms``), so each candidate that sets an argument is tried as
    well (:func:`try_candidate`)."""
    variants = _variants(context, spec, domains or {}, fixed or {}, defaults or {})
    if not variants:
        assert context.sample is not None
        runs.untried.add(context.sample)
    for written, variant in variants:
        try:
            reason = runs.said(context, variant)
        except OSError as exc:  # the machine's failure: the session cannot say, and does not open
            raise RunError(
                f"{context.where('reconstruction')}: the job could not be tried: {exc}"
            ) from exc
        if reason is not None:
            raise EvaluationContractError(
                f"{context.where('reconstruction')}: {reason}"
                + (f" (with {written})" if written else "")
            )


def try_candidate(context: StageContext, pending: Collection[str], runs: DryRuns) -> str | None:
    """Why the job of the reconstruction of ``context``'s sample, as one candidate configures
    it (its arguments and the values it sets in its files), does not take its arguments, ``None``
    if it does or if no parameter sets one of its arguments (``pending``, as the problem writes
    the stage): then the session tried the ends of every domain when it opened. A candidate that
    sets only values in files is not asked: preflight runs in the session's one process, a dry
    run per candidate would hold up every worker, and a value between the ends that the job
    refuses fails its reconstruction instead. A sample the session could not try when it opened
    (``runs.untried``) is tried for every candidate. Raises :class:`OSError` where the machine
    failed the dry run: the job said nothing of the candidate."""
    if not pending and context.sample not in runs.untried:
        return None
    reason = runs.said(context, context.stages["reconstruction"])
    if reason is None or not pending:
        return reason
    shown = ", ".join(
        f"{option} = {context.stages['reconstruction'].options[option]!r}"
        for option in sorted(pending)
    )
    return f"{reason} (with {shown}, as the candidate sets them)"
