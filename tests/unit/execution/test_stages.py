"""The generation and simulation stages and their use by the evaluation bridge (fake ddsim)."""

from __future__ import annotations

import copy
import dataclasses
import errno
import hashlib
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from k4opt import edm4hep, program
from k4opt.ddsim import DdsimError
from k4opt.errors import EvaluationContractError
from k4opt.execution import _stages as stages_module
from k4opt.execution import _work
from k4opt.execution import stages as catalog
from k4opt.execution._conditions import StageContext, StageOutcome
from k4opt.execution._stages import (
    check_stages,
    input_files,
    make_stage,
    run_stage,
)
from k4opt.execution.errors import InfrastructureLossError
from k4opt.execution.results import Status
from k4opt.execution.stages import plan_stages
from k4opt.execution.statistics import realize, stage_seed
from k4opt.execution.tasks import GEOMETRY, Kind, Task, TaskId, plan_tasks, stage_task
from k4opt.frozen import thaw
from k4opt.problem import EvaluatorSpec, ProblemSpec, Sample, Stage, parse_problem
from k4opt.record.results import CandidateRecord, TaskResult
from tests.support import simulation
from tests.support.common import accepted
from tests.support.evaluate import evaluate_candidate
from tests.support.measurements import beside, entry, result_of
from tests.support.problems import EVENTS, SEED, run_in_order, statistics
from tests.support.simulation import events_with

CELL = "ecal_cell_size"


GENERATOR = {
    "particle": "gamma",
    "energy": {"value": 10, "unit": "GeV"},
    "direction": {"distribution": "uniform", "theta": [60, 120], "phi": [0, 360], "unit": "deg"},
}


SHOWER = "calo.single_particle_shower"
"""The binding of the shared problem's evaluator."""


@pytest.fixture(autouse=True)
def particle_gun(doc: dict[str, Any]) -> None:
    """The gun of these tests, whose provenance they compare."""
    doc["samples"]["gamma"]["generation"] = {"executor": "gun", **copy.deepcopy(GENERATOR)}


@pytest.fixture
def spec(doc: dict[str, Any]) -> ProblemSpec:
    return parse_problem(doc)


def context(spec: ProblemSpec, directory: Path | None = None) -> StageContext:
    """The stages of ``gamma`` as a candidate runs them: with the events and seeds of the tests'
    statistics."""
    opened = StageContext.of(spec, "gamma", directory)
    given = statistics(spec)
    stages = {name: realize(stage, spec, "gamma", given) for name, stage in opened.stages.items()}
    return replace(opened, stages=stages)


def with_stages(spec: ProblemSpec, **stages: Stage) -> StageContext:
    """The context of ``spec`` with some of its stages replaced."""
    return dataclasses.replace(context(spec), stages={**spec.samples["gamma"].stages, **stages})


def without_stages(doc: dict[str, Any]) -> ProblemSpec:
    """``doc`` measured by a measurement that reads no stage, without samples."""
    doc = copy.deepcopy(doc)
    del doc["samples"]
    doc["evaluators"][SHOWER] = entry("TradeOff", given={"x": 2.0})
    return parse_problem(doc)


def measuring(spec: ProblemSpec) -> ProblemSpec:
    """``spec`` measured by :class:`~tests.support.measured.Reader`, which reads the simulation of
    ``gamma``."""
    doc = spec.to_dict()
    doc["evaluators"] = {SHOWER: entry("Reader", {"events": "gamma"})}
    return parse_problem(doc)


@pytest.fixture
def measured_spec(spec: ProblemSpec) -> ProblemSpec:
    return measuring(spec)


def evaluate(spec: ProblemSpec, candidate: dict[str, Any], **kwargs: Any) -> CandidateRecord:
    """The bridge, with the problem's measurements, in the workspace the test's directory is."""
    kwargs.setdefault("directory", Path.cwd())
    return evaluate_candidate(spec, candidate, **kwargs)


@pytest.fixture(autouse=True)
def in_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The tests run in their directory, where their measurements are."""
    beside(tmp_path)
    monkeypatch.chdir(tmp_path)


def provenance(candidate: CandidateRecord) -> dict[str, Any]:
    """What each stage of the candidate recorded of how it ran, by stage, in plan order."""
    return {
        task.id.name: candidate.results[task.id].provenance
        for task in candidate.plan.of(Kind.STAGE)
    }


def stage(candidate: CandidateRecord, name: str) -> TaskResult:
    """The result of the stage ``name`` of ``gamma``, which the candidate planned."""
    result = candidate.stage(name, "gamma")
    assert result is not None
    return result


@pytest.fixture
def geometry(tmp_path: Path) -> Path:
    path = tmp_path / "compact.xml"
    path.write_text("<lccdd/>", encoding="utf-8")
    return path


def test_the_simulation_stage_runs_ddsim_from_the_problem(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    outcome = run_stage(
        context(spec),
        "simulation",
        inputs={"geometry": geometry},
        workdir=tmp_path / "run" / "simulation",
    )

    assert outcome.error is None
    assert outcome.outputs == {"events": tmp_path / "run/simulation/events.edm4hep.root"}
    assert set(outcome.artifacts) == {"stdout", "stderr", "command"}  # the logs, not the output
    assert outcome.provenance["returncode"] == 0
    ((argv, kwargs),) = fake.calls
    assert argv[0] == simulation.DDSIM
    assert argv[-1] == "--physics.list=FTFP_BERT"  # the problem's ddsim option
    assert f"--compactFile={geometry}" in argv
    # the events and the seed of the tests' statistics, the seed the stage's own of it
    seed = stage_seed(SEED, spec.samples["gamma"], "simulation")
    assert f"--numberOfEvents={EVENTS}" in argv and f"--random.seed={seed}" in argv
    assert "--gun.particle=gamma" in argv  # the problem's gun
    assert kwargs["cwd"] == tmp_path / "run" / "simulation"
    assert outcome.provenance["argv"] == tuple(argv)


@pytest.mark.parametrize(
    ("ddsim", "message"),
    [
        ({"returncode": 3, "stderr": "boom: bad geometry"}, "status 3"),
        ({"returncode": 3, "stderr": "boom: bad geometry"}, "boom"),
        ({"write_output": False}, "wrote no"),
    ],
)
def test_a_failed_ddsim_is_an_error_outcome_that_keeps_the_logs(
    spec: ProblemSpec,
    geometry: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ddsim: dict[str, Any],
    message: str,
) -> None:
    simulation.install(monkeypatch, **ddsim)
    outcome = run_stage(
        context(spec),
        "simulation",
        inputs={"geometry": geometry},
        workdir=tmp_path / "run" / "simulation",
    )
    assert message in (outcome.error or "")
    assert outcome.outputs == {}
    assert {"stdout", "stderr"} <= set(outcome.artifacts)


def test_ddsim_missing_from_the_environment_is_an_error_outcome(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    monkeypatch.setattr(program.shutil, "which", lambda name: None)
    outcome = run_stage(
        context(spec),
        "simulation",
        inputs={"geometry": geometry},
        workdir=tmp_path / "run" / "simulation",
    )
    assert "ddsim not found" in (outcome.error or "")


def test_ddsim_that_cannot_start_is_an_error_outcome(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise PermissionError("denied")

    monkeypatch.setattr(program, "execute", refuse)
    outcome = run_stage(
        context(spec),
        "simulation",
        inputs={"geometry": geometry},
        workdir=tmp_path / "run" / "simulation",
    )
    assert "denied" in (outcome.error or "")


def test_an_existing_simulation_directory_is_never_reused(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    (tmp_path / "run" / "simulation").mkdir(parents=True)
    with pytest.raises(DdsimError, match="already exists"):
        run_stage(
            context(spec),
            "simulation",
            inputs={"geometry": geometry},
            workdir=tmp_path / "run" / "simulation",
        )
    assert fake.calls == []


def test_a_valid_problem_passes_the_check(spec: ProblemSpec) -> None:
    assert check_stages(context(spec), "simulation") == ["generation", "simulation"]


def test_an_unknown_stage_is_rejected(spec: ProblemSpec) -> None:
    with pytest.raises(EvaluationContractError, match=r"unknown stage 'analysis'"):
        check_stages(context(spec), "analysis")


def test_simulation_needs_generation_and_provided_inputs_are_not_rerun() -> None:
    assert plan_stages("generation") == ["generation"]
    assert plan_stages("simulation") == ["generation", "simulation"]
    assert plan_stages("simulation", provided={"generation"}) == ["simulation"]
    assert plan_stages("simulation", provided={"simulation", "geometry"}) == []


def test_several_targets_plan_each_stage_once_in_pipeline_order() -> None:
    assert plan_stages("simulation", "generation", "simulation") == ["generation", "simulation"]
    assert plan_stages("generation", "simulation") == ["generation", "simulation"]
    assert plan_stages("generation", "simulation", provided={"generation"}) == ["simulation"]
    assert plan_stages() == []


def test_the_stages_take_everything_from_their_context(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The same stage can run for another context (a photon and a pion sample, say), each in
    # its own directory.
    fake = simulation.install(monkeypatch)
    photons = context(spec)
    pion = {**GENERATOR, "particle": "pi-", "momentum": GENERATOR["energy"]}
    del pion["energy"]
    pions = with_stages(
        spec,
        generation=Stage("generation", executor="gun", options=pion),
        simulation=Stage("simulation", executor="ddsim", events=7, seed=3),
    )
    first, first_events = make_stage(
        photons, "simulation", inputs={"geometry": geometry}, workdir=tmp_path / "a"
    )
    second, second_events = make_stage(
        pions, "simulation", inputs={"geometry": geometry}, workdir=tmp_path / "b"
    )
    (photon_argv, _), (pion_argv, _) = fake.calls
    assert "--gun.particle=gamma" in photon_argv and f"--numberOfEvents={EVENTS}" in photon_argv
    assert "--gun.particle=pi-" in pion_argv and "--numberOfEvents=7" in pion_argv
    assert "--random.seed=3" in pion_argv
    assert first_events == tmp_path / "a/events.edm4hep.root"
    assert second.outputs == {"events": second_events} and second.error is None
    assert (first.provenance["events_read"], second.provenance["events_read"]) == (EVENTS, 7)


def test_a_stage_whose_file_cannot_be_read_fails_with_the_reason(
    spec: ProblemSpec, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    # a generation file that vanished after the preflight: the stage fails, ddsim never runs
    missing = tmp_path / "gone.hepmc"
    broken = with_stages(spec, generation=Stage("generation", file=str(missing)))
    outcome, events = make_stage(broken, "generation", inputs={}, workdir=None)
    assert fake.calls == [] and events is None
    assert f"cannot read {missing}" in (outcome.error or "")
    assert outcome.provenance == {"file": str(missing)}


def test_a_failed_stage_blocks_only_the_tasks_that_read_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # stub stage types: two independent branches, the left one fails
    ran: list[str] = []

    def stub(name: str, error: str | None = None) -> Any:
        def run(context: StageContext, inputs: Any, workdir: Any) -> StageOutcome:
            ran.append(name)
            return StageOutcome(error=error)

        return stages_module._Runner(lambda context, provided: None, run)

    needs = {
        "left": (),
        "after_left": ("left",),
        "last": ("after_left",),
        "right": (),
        "after_right": ("right",),
    }
    monkeypatch.setattr(
        catalog,
        "_STAGES",
        {
            name: catalog.StageType(reads, {}, geometry=False, writes=False)
            for name, reads in needs.items()
        },
    )
    monkeypatch.setattr(
        stages_module,
        "_RUNNERS",
        {name: stub(name, "boom" if name == "left" else None) for name in needs},
    )

    def run(task: Task, reads: Any) -> TaskResult:
        if task.id.kind is not Kind.STAGE:
            return TaskResult(task.id, "done" if task.id == GEOMETRY else "valid")
        outcome, _ = make_stage(StageContext(), task.id.name, inputs={}, workdir=None)
        return TaskResult(task.id, "failed" if outcome.error else "done", outcome.error)

    readers = [
        EvaluatorSpec("on_left", stage="last", samples=("s",)),
        EvaluatorSpec("on_right", stage="after_right", samples=("s",)),
    ]
    plan = plan_tasks({"s": Sample("s")}, readers)
    results = run_in_order(plan, run)
    assert ran == ["left", "right", "after_right"]
    status = {task.label: (r.status, r.message) for task, r in results.items()}
    assert status == {
        "geometry": ("done", None),
        "s/left": ("failed", "boom"),
        "s/after_left": ("blocked", "not run: s/left failed"),
        "s/last": ("blocked", "not run: s/left failed"),  # the stage that failed, not the next
        "s/right": ("done", None),
        "s/after_right": ("done", None),
        "s/on_left": ("blocked", "not run: s/left failed"),
        "s/on_right": ("valid", None),
    }
    left = TaskId(Kind.STAGE, "left", "s")
    assert {task.label for task, r in results.items() if r.blocked_by == (left,)} == {
        "s/after_left",
        "s/last",
        "s/on_left",
    }


# --- generation: a particle gun or an event file ---


def test_a_particle_gun_provides_no_file_but_is_recorded(spec: ProblemSpec, tmp_path: Path) -> None:
    outcome = run_stage(context(spec), "generation", inputs={}, workdir=tmp_path)
    assert outcome.error is None and outcome.outputs == {}
    assert thaw(outcome.provenance["particle_gun"]) == GENERATOR


@pytest.fixture
def file_spec(doc: dict[str, Any], tmp_path: Path) -> ProblemSpec:
    (tmp_path / "events").mkdir()
    (tmp_path / "events" / "zh.hepmc").write_bytes(b"HepMC::Version 3\nevents\n")
    doc["samples"]["gamma"]["generation"] = {"file": "events/zh.hepmc"}
    # relative files are read from the directory of the problem file, tmp_path in these tests
    return parse_problem(doc)


def test_a_generation_file_is_given_hashed_and_resolved_from_the_problem_directory(
    file_spec: ProblemSpec, tmp_path: Path
) -> None:
    outcome, events = make_stage(
        context(file_spec, tmp_path), "generation", inputs={}, workdir=None
    )
    path = tmp_path / "events" / "zh.hepmc"
    assert outcome.error is None and events == path
    assert outcome.outputs == {"events": path}
    assert outcome.provenance == {
        "file": str(path),
        "bytes": path.stat().st_size,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }
    # given by the problem: it reads nothing
    reader = EvaluatorSpec("reader", stage="generation", samples=("gamma",))
    plan = plan_tasks(file_spec.samples, [reader])
    assert plan[stage_task("generation", "gamma")].given == "file"


def test_a_missing_generation_file_is_refused_before_anything_runs(
    file_spec: ProblemSpec, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    (tmp_path / "events" / "zh.hepmc").unlink()
    with pytest.raises(
        EvaluationContractError, match=r"samples\.gamma\.generation\.file: .* is not a file"
    ):
        check_stages(context(file_spec, tmp_path), "simulation")
    assert fake.calls == []


def test_a_context_without_generation_is_refused(spec: ProblemSpec) -> None:
    alone = StageContext({"simulation": spec.samples["gamma"].stages["simulation"]}, sample="gamma")
    with pytest.raises(
        EvaluationContractError, match=r"samples\.gamma\.generation: the sample has no"
    ):
        check_stages(alone, "simulation")


def test_simulation_reads_the_generation_file_instead_of_a_gun(
    file_spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    hepmc = tmp_path / "events" / "zh.hepmc"
    outcome = run_stage(
        context(file_spec, tmp_path),
        "simulation",
        inputs={"geometry": geometry, "generation": hepmc},
        workdir=tmp_path / "run" / "simulation",
    )
    assert outcome.error is None
    ((argv, _),) = fake.calls
    assert f"--inputFiles={hepmc}" in argv
    assert not any(a.startswith(("--gun", "--enableGun", "--skip")) for a in argv)


@pytest.mark.parametrize(
    ("particles", "options", "complete"),
    [
        ([1, 1, 1], {}, True),
        ([1, 1, 0], {}, False),
        ([0, 1, 1], {}, True),  # not where ddsim would have written it
        ([0, 1, 1], {"numberOfThreads": 3}, False),  # done before the events started before it
    ],
)
def test_a_simulation_whose_generation_file_ran_out_fails(
    file_spec: ProblemSpec,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    particles: list[int],
    options: dict[str, Any],
    complete: bool,
) -> None:
    # ddsim ends with status 0 there, and writes one more event, which holds nothing
    simulation.install(monkeypatch)
    given = context(file_spec, tmp_path)
    stage = replace(given.stages["simulation"], events=len(particles), options=options)
    given = replace(given, stages={**given.stages, "simulation": stage})
    one = simulation.Particle((0.0, 0.0, 1.0))
    events = [
        simulation.Event(MCParticles=simulation.Particles([one] * held)) for held in particles
    ]
    monkeypatch.setattr(edm4hep, "_frames", lambda path: events)
    hepmc = tmp_path / "events" / "zh.hepmc"
    file = tmp_path / "events.edm4hep.root"
    file.write_bytes(b"fake")
    _, error = stages_module._inspect_simulation(given, file, {"generation": hepmc})
    assert (error is None) is complete
    if error is not None:
        assert f"{hepmc} probably holds fewer events than" in error
    # a particle gun never runs out: what its events hold is the evaluators' to judge
    assert stages_module._inspect_simulation(given, file, {})[1] is None


# stages that a parsed problem never has, but a context built directly may
@pytest.mark.parametrize(
    ("stage", "error", "match"),
    [
        (
            Stage("simulation", executor="files", options={"files": "events.root"}),
            EvaluationContractError,
            r"samples\.gamma\.simulation\.files: .*events\.root: No such file or directory",
        ),
        (
            Stage("generation", executor="gun", options={**GENERATOR, "particle": ""}),
            DdsimError,
            "particle",
        ),
        (
            Stage("simulation", executor="ddsim", events=5, options={"numberOfEvents": 5}),
            DdsimError,
            "the events are the study's",
        ),
        (
            Stage("simulation", executor="ddsim", events=5, options={"physics.pdgfile": "no.tbl"}),
            EvaluationContractError,
            r"samples\.gamma\.simulation\.physics\.pdgfile: .*no\.tbl is not a file",
        ),
    ],
)
def test_misuse_raises_before_anything_is_created(
    spec: ProblemSpec,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stage: Stage,
    error: type[Exception],
    match: str,
) -> None:
    fake = simulation.install(monkeypatch)
    with pytest.raises(error, match=match):
        check_stages(with_stages(spec, **{stage.type: stage}), "generation", "simulation")
    assert fake.calls == [] and not (tmp_path / "run").exists()


def test_a_file_named_in_a_ddsim_option_is_passed_absolute_and_recorded(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    (tmp_path / "particles.tbl").write_bytes(b"pdg table")
    options = {"physics.pdgfile": "particles.tbl"}
    sim = Stage("simulation", executor="ddsim", events=3, options=options)
    ctx = dataclasses.replace(with_stages(spec, simulation=sim), root=tmp_path)
    check_stages(ctx, "simulation")
    outcome = run_stage(
        ctx, "simulation", inputs={"geometry": geometry}, workdir=tmp_path / "run" / "simulation"
    )
    ((argv, _),) = fake.calls
    assert argv[-1] == f"--physics.pdgfile={tmp_path / 'particles.tbl'}"
    assert outcome.provenance["files"] == {
        "physics.pdgfile": {
            "path": str(tmp_path / "particles.tbl"),
            "bytes": 9,
            "sha256": hashlib.sha256(b"pdg table").hexdigest(),
        }
    }


@pytest.mark.parametrize("when", ["before", "after"])
def test_a_ddsim_option_file_not_there_where_the_stage_runs_is_lost_never_a_failed_stage(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    # there when the session checked it: not seen where the stage runs (before ddsim reads it,
    # or after it did), it used to fail the stage, a verdict on the candidate
    simulation.install(monkeypatch)
    table = tmp_path / "particles.tbl"
    table.write_bytes(b"pdg table")
    simulate = stages_module.simulate

    def lapsing(**kwargs: Any) -> Any:
        run = simulate(**kwargs)
        table.unlink()
        return run

    if when == "after":
        monkeypatch.setattr(stages_module, "simulate", lapsing)
    sim = Stage("simulation", executor="ddsim", events=3, options={"physics.pdgfile": table.name})
    ctx = dataclasses.replace(with_stages(spec, simulation=sim), root=tmp_path)
    if when == "before":
        table.unlink()
    with pytest.raises(InfrastructureLossError, match=r"physics.pdgfile \(.*\) is not there"):
        run_stage(
            ctx,
            "simulation",
            inputs={"geometry": geometry},
            workdir=tmp_path / "run" / "simulation",
        )


def test_a_ddsim_option_file_that_changes_during_the_run_fails_the_stage(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    table = tmp_path / "particles.tbl"
    table.write_bytes(b"pdg table")
    simulate = stages_module.simulate

    def replacing(**kwargs: Any) -> Any:
        run = simulate(**kwargs)
        table.write_bytes(b"another table")
        return run

    monkeypatch.setattr(stages_module, "simulate", replacing)
    sim = Stage("simulation", executor="ddsim", events=3, options={"physics.pdgfile": table.name})
    ctx = dataclasses.replace(with_stages(spec, simulation=sim), root=tmp_path)
    outcome = run_stage(
        ctx, "simulation", inputs={"geometry": geometry}, workdir=tmp_path / "run" / "simulation"
    )
    assert outcome.error is not None and "physics.pdgfile" in outcome.error
    assert "changed while ddsim ran" in outcome.error
    # the record keeps the content that was there when ddsim started
    recorded = outcome.provenance["files"]["physics.pdgfile"]  # type: ignore[index]
    assert recorded["sha256"] == hashlib.sha256(b"pdg table").hexdigest()


def test_the_files_a_problem_names_are_those_its_stages_read(
    spec: ProblemSpec, tmp_path: Path
) -> None:
    options = {"physics.pdgfile": "particles.tbl"}
    sim = Stage("simulation", executor="ddsim", events=3, options=options)
    generation = Stage("generation", file="zh.hepmc")
    ctx = dataclasses.replace(
        with_stages(spec, generation=generation, simulation=sim), root=tmp_path
    )
    assert input_files(ctx, "simulation") == {
        "samples.gamma.generation.file": tmp_path / "zh.hepmc",
        "samples.gamma.simulation.physics.pdgfile": tmp_path / "particles.tbl",
    }
    assert input_files(ctx, "generation") == {
        "samples.gamma.generation.file": tmp_path / "zh.hepmc"
    }


# --- the bridge runs the required stage once and hands the file to the measurement ---


def test_the_bridge_runs_the_stage_and_gives_the_measurement_its_file(
    measured_spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    candidate = evaluate(
        measured_spec, {CELL: 6}, inputs={"geometry": geometry}, workdir=tmp_path / "run"
    )
    assert len(fake.calls) == 1
    events_file = accepted(tmp_path / "run", "samples/gamma/simulation") / "events.edm4hep.root"
    (record,) = candidate.records
    (item,) = record.request.roles["events"]
    assert item.artifacts["simulation"].path == events_file
    assert record.result.status is Status.VALID
    # the result is the measurement's own; the stage's files and record are the candidate's
    own = accepted(tmp_path / "run", f"evaluators/{SHOWER}")
    assert result_of(candidate, SHOWER)["files"] == {"mine": "read.txt"}
    assert (own / "read.txt").read_text() == events_file.name
    simulated = stage(candidate, "simulation")
    assert set(simulated.artifacts) == {"stdout", "stderr", "command"}  # its logs
    (events,) = simulated.made.values()
    assert (events.ref, events.path) == ("gamma/simulation#events", events_file)
    ran = simulated.provenance
    assert ran["returncode"] == 0 and ran["argv"][0] == simulation.DDSIM  # type: ignore[index]
    (read,) = candidate.plan.of(Kind.EVALUATOR)
    assert [need.label for need in read.needs] == ["geometry", "gamma/simulation"]
    assert read.directory == f"evaluators/{SHOWER}"


def test_a_reader_cannot_change_the_candidate_or_its_stages(
    measured_spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # an optimizer reads these records, so what each task and stage did must stay as recorded
    simulation.install(monkeypatch)
    candidate = evaluate(
        measured_spec, {CELL: 6}, inputs={"geometry": geometry}, workdir=tmp_path / "run"
    )
    simulated = stage(candidate, "simulation")
    mappings: list[Any] = [
        candidate.results,
        candidate.evaluations,
        simulated.provenance,
        simulated.artifacts,
    ]
    for mapping in mappings:
        with pytest.raises(TypeError):
            mapping[next(iter(mapping), "new")] = "changed"
    assert isinstance(simulated.provenance["argv"], tuple)


def test_a_failed_stage_blocks_the_measurement_which_never_runs(
    measured_spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch, returncode=3, stderr="boom")
    candidate = evaluate(
        measured_spec, {CELL: 6}, inputs={"geometry": geometry}, workdir=tmp_path / "run"
    )
    (record,) = candidate.records
    assert record.result.status is Status.BLOCKED
    assert record.result.message == "not run: gamma/simulation failed"
    assert record.result.artifacts == {}
    assert record.elapsed_seconds is None  # it was not called
    assert record.request.workdir is None and not (tmp_path / "run" / "evaluators").exists()
    # the stage carries the failure, with its logs
    simulated = stage(candidate, "simulation")
    assert {"stdout", "stderr"} <= set(simulated.artifacts)
    assert simulated.provenance["returncode"] == 3
    assert simulated.status == "failed" and "status 3" in (simulated.message or "")
    assert candidate.results[TaskId(Kind.EVALUATOR, SHOWER)].blocked_by == (
        stage_task("simulation", "gamma"),
    )


@pytest.mark.parametrize(
    ("found", "message"),
    [
        (2, f"incomplete simulation: 2 of {EVENTS} events"),
        (0, f"incomplete simulation: 0 of {EVENTS}"),
        (EVENTS + 1, f"incomplete simulation: {EVENTS + 1} of {EVENTS} events"),
    ],
)
def test_a_simulation_output_without_the_requested_events_fails_before_the_measurement(
    measured_spec: ProblemSpec,
    geometry: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    found: int,
    message: str,
) -> None:
    simulation.install(monkeypatch, events_with(*[[1]] * found))
    inputs = {"geometry": geometry}
    candidate = evaluate(measured_spec, {CELL: 6}, inputs=inputs, workdir=tmp_path / "run")
    (record,) = candidate.records
    assert record.result.status is Status.BLOCKED
    simulated = stage(candidate, "simulation")
    assert simulated.status == "failed" and message in (simulated.message or "")
    assert simulated.provenance["events_read"] == found


def test_an_unreadable_simulation_output_fails_before_the_measurement(
    measured_spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(path: Path) -> Any:
        raise RuntimeError("truncated file")

    simulation.install(monkeypatch)
    monkeypatch.setattr(edm4hep, "_frames", broken)
    candidate = evaluate(
        measured_spec, {CELL: 6}, inputs={"geometry": geometry}, workdir=tmp_path / "run"
    )
    assert candidate.records[0].result.status is Status.BLOCKED
    assert "cannot read events.edm4hep.root: RuntimeError: truncated file" in (
        stage(candidate, "simulation").message or ""
    )


def test_a_generation_file_problem_runs_generation_then_simulation_and_records_the_hash(
    file_spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    candidate = evaluate(
        measuring(file_spec),
        {CELL: 6},
        inputs={"geometry": geometry},
        workdir=tmp_path / "run",
        directory=tmp_path,
    )
    hepmc = tmp_path / "events" / "zh.hepmc"
    ((argv, _),) = fake.calls
    assert f"--inputFiles={hepmc}" in argv
    assert candidate.status is Status.VALID
    stages = provenance(candidate)
    assert list(stages) == ["generation", "simulation"]
    assert stages["generation"]["sha256"] == hashlib.sha256(hepmc.read_bytes()).hexdigest()


def _open_failing(monkeypatch: pytest.MonkeyPatch, path: Path, error: OSError) -> None:
    """Have opening ``path`` raise ``error``."""
    real_open = Path.open

    def failing(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self == path:
            raise error
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", failing)


def test_a_failed_generation_stops_before_simulation(
    file_spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    hepmc = tmp_path / "events" / "zh.hepmc"
    # gone since the session identified it: the problem's file, so the stage's failure
    _open_failing(monkeypatch, hepmc, FileNotFoundError("gone"))
    candidate = evaluate(
        measuring(file_spec),
        {CELL: 6},
        inputs={"geometry": geometry},
        workdir=tmp_path / "run",
        directory=tmp_path,
    )
    (record,) = candidate.records
    assert record.result.status is Status.BLOCKED
    assert record.result.message == "not run: gamma/generation failed"
    assert f"cannot read {hepmc}: gone" in (stage(candidate, "generation").message or "")
    assert fake.calls == []
    # the simulation stage is recorded as not run, with the reason
    simulated = stage(candidate, "simulation")
    assert (simulated.status, simulated.message) == ("blocked", "not run: gamma/generation failed")
    assert simulated.elapsed_seconds is None
    assert (candidate.message or "").endswith(f"; blocked: gamma/simulation, {SHOWER}")


def test_a_generation_file_the_filesystem_cannot_read_is_a_loss_never_a_failed_stage(
    file_spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # there, and not read (a permission that went with a token, an I/O error): nothing says the
    # candidate failed, so no stage is recorded as failed and nothing is blocked for it
    fake = simulation.install(monkeypatch)
    hepmc = tmp_path / "events" / "zh.hepmc"
    _open_failing(monkeypatch, hepmc, PermissionError(errno.EACCES, "Permission denied"))
    with pytest.raises(InfrastructureLossError, match=f"cannot read {hepmc}"):
        evaluate(
            measuring(file_spec),
            {CELL: 6},
            inputs={"geometry": geometry},
            workdir=tmp_path / "run",
            directory=tmp_path,
        )
    assert fake.calls == []


def test_the_request_carries_the_events_and_seed_of_its_stage(
    measured_spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    (record,) = evaluate(
        measured_spec, {CELL: 6}, inputs={"geometry": geometry}, workdir=tmp_path / "run"
    ).records
    (item,) = record.request.roles["events"]
    seed = stage_seed(SEED, measured_spec.samples["gamma"], "simulation")
    assert (item.events, item.seed) == (EVENTS, seed)


def test_a_measurement_without_a_stage_runs_none(
    doc: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    candidate = evaluate(without_stages(doc), {CELL: 6}, workdir=tmp_path)
    assert fake.calls == [] and provenance(candidate) == {}
    (record,) = candidate.records
    assert record.result.status is Status.VALID
    assert (record.request.events, record.request.inputs) == (None, {})


def test_the_home_and_the_variables_of_a_stage_s_paths_are_those_of_the_session_s_opening(
    monkeypatch: pytest.MonkeyPatch, doc: dict[str, Any], tmp_path: Path
) -> None:
    doc["samples"]["gamma"]["simulation"]["physics.pdgfile"] = "~/particle.tbl"
    doc["samples"]["gamma"]["reconstruction"] = {
        "executor": "k4run",
        "directory": "$K4OPT_TEST_CONFIG/CLDConfig",
        "options": "CLDReconstruction.py",
    }
    doc["evaluators"][SHOWER]["stage"] = "reconstruction"
    monkeypatch.setenv("HOME", str(tmp_path / "a"))
    monkeypatch.setenv("K4OPT_TEST_CONFIG", str(tmp_path / "config-a"))
    opened = StageContext.of(parse_problem(doc), "gamma", tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "b"))
    monkeypatch.setenv("K4OPT_TEST_CONFIG", str(tmp_path / "config-b"))
    assert opened.path("~/particle.tbl") == tmp_path / "a" / "particle.tbl"
    assert opened.path("$K4OPT_TEST_CONFIG/CLDConfig", variables=True) == (
        tmp_path / "config-a" / "CLDConfig"
    )
    # a variable the session did not take is left as written, never read now
    assert opened.path("$K4OPT_TEST_OTHER/x", variables=True) == tmp_path / "$K4OPT_TEST_OTHER/x"


def test_a_file_that_is_not_there_where_a_task_runs_is_no_verdict(
    doc: dict[str, Any], geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a task reads what another made, on a machine that does not see it (a batch node whose
    # filesystem lags, or lacks it): that says nothing about the file, and nothing about the
    # candidate. It used to fail the evaluation ("changed after it was made"), a verdict
    simulation.install(monkeypatch)
    spec = measuring(parse_problem(doc))
    doc = spec.to_dict()
    doc["evaluators"]["later"] = doc["evaluators"][SHOWER]
    calls: list[str] = []
    measure = _work.measure

    def removing(cls: Any, request: Any, *args: Any) -> Any:
        """The file it reads is gone once it was measured the first time."""
        result = measure(cls, request, *args)
        calls.append("called")
        if len(calls) == 1:
            request.roles["events"][0].artifacts["simulation"].path.unlink()
        return result

    monkeypatch.setattr(_work, "measure", removing)
    with pytest.raises(InfrastructureLossError, match="not there where the task ran"):
        evaluate(parse_problem(doc), {CELL: 6}, inputs={"geometry": geometry}, workdir=tmp_path)
    assert calls == ["called"]  # the one that read it was called; no later one was


def test_what_a_task_reads_is_looked_at_once_missing_or_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # before a task runs: a file made by another task, the geometry, and a file it is given to
    # read (supplied, which no task made) that are not there are named missing, never changed
    from k4opt.execution._files import Made, Tree
    from k4opt.execution._tasks import Observations, TaskSpec
    from k4opt.execution.results import Artifact
    from k4opt.execution.tasks import Task as Planned
    from k4opt.execution.tasks import stage_task

    run = tmp_path / "run"
    (run / "geometry").mkdir(parents=True)
    (run / "geometry" / "a.xml").write_text("a")
    (run / "geometry" / "b.xml").write_text("b")
    tree = Tree.of(run / "geometry")
    events = run / "events.root"
    events.write_bytes(b"events")
    simulation = stage_task("simulation", "gamma")
    made = Made.file(simulation, "events", events, hashed=True)
    supplied = tmp_path / "supplied.root"
    supplied.write_bytes(b"given")
    seen = Observations({made.artifact.ref: made.stat}, tree.stats, tree.hashes)
    spec = TaskSpec(
        "w",
        Planned(stage_task("reconstruction", "gamma"), (), "samples/gamma/reconstruction"),
        attempt="0" * 16,
        tree=Path("geometry"),
        watched=(Artifact(made.artifact.ref, Path("events.root"), 6, made.artifact.sha256),),
        inputs={"simulation": Path("events.root"), "given": supplied},
    )
    assert _work.reads(spec, run, seen) == ([], [])
    events.unlink()
    (run / "geometry" / "a.xml").unlink()
    (run / "geometry" / "b.xml").write_text("other")
    supplied.unlink()
    missing, changed = _work.reads(spec, run, seen)
    assert missing == ["geometry/a.xml", made.artifact.ref, f"its input given ({supplied})"]
    assert changed == ["geometry/b.xml"]
    # and the stage that would read them ends as a loss, before it runs anything
    with pytest.raises(InfrastructureLossError, match="not there where the task ran"):
        _work._stage(None, spec, run, seen, 0.0)  # type: ignore[arg-type]


def test_a_file_that_goes_while_an_evaluation_reads_it_is_no_verdict(tmp_path: Path) -> None:
    # read by the evaluator's own reader, by k4opt's look at its collections, or as the file of
    # a role of a combined evaluator: not there where it is read is the filesystem's, whether
    # a task made the file or it was supplied, and whether or not it is seen again afterwards
    from k4opt.errors import FileUnread
    from k4opt.execution._files import unless_read_lost
    from k4opt.execution._tasks import Observations, TaskSpec
    from k4opt.execution.results import Artifact, RoleInput
    from k4opt.execution.tasks import Task as Planned
    from k4opt.execution.tasks import evaluator_task

    gone = tmp_path / "events.root"
    with pytest.raises(InfrastructureLossError, match="not there where it was read"):
        unless_read_lost(FileUnread("cannot open", path=gone), "gamma/eval", {gone: "0" * 64})
    with pytest.raises(InfrastructureLossError, match="not there where it was read"):
        unless_read_lost(
            FileUnread("cannot open", path=gone), "gamma/eval", {gone: None}
        )  # supplied
    # a file of the evaluator's own choosing, which it was never given: its verdict is its own
    unless_read_lost(FileUnread("cannot open", path=tmp_path / "mine.root"), "gamma/eval", {})

    # the files of the roles of a combined evaluator are what it is given to read
    role_file = tmp_path / "run" / "sim.root"
    role_file.parent.mkdir()
    role_file.write_bytes(b"events")
    item = RoleInput.__new__(RoleInput)
    object.__setattr__(
        item,
        "artifacts",
        {"events": Artifact("gamma/simulation#events", Path("sim.root"), 6, None)},
    )
    spec = TaskSpec(
        "w",
        Planned(evaluator_task("combined"), (), "evaluators/combined"),
        attempt="0" * 16,
        roles={"signal": (item,)},
    )
    # several samples fill one role, each with a file of the same name: every one of them is
    # what it was given
    other = tmp_path / "run" / "other.root"
    other.write_bytes(b"events")
    second = RoleInput.__new__(RoleInput)
    again = Artifact("zz/simulation#events", Path("other.root"), 6, None)
    object.__setattr__(second, "artifacts", {"events": again})
    for each, sample in ((item, "gamma"), (second, "zz")):
        object.__setattr__(each, "sample", sample)
        object.__setattr__(each, "binding", None)
    spec = TaskSpec(
        "w",
        Planned(evaluator_task("combined"), (), "evaluators/combined"),
        attempt="0" * 16,
        roles={"signal": (item, second)},
    )
    assert _work.reads(spec, tmp_path / "run", Observations()) == ([], [])
    assert {path for _, path in _work._given(spec, tmp_path / "run")} == {role_file, other}
    role_file.unlink()
    missing, changed = _work.reads(spec, tmp_path / "run", Observations())
    assert missing == [f"its input signal/gamma/events ({role_file})"]
    assert changed == []
    # read by the measurement's reader: the first item's file is the filesystem's when it is not
    # there
    made_as = {path: None for _, path in _work._given(spec, tmp_path / "run")}
    for lost in (role_file,):
        with pytest.raises(InfrastructureLossError, match="not there where it was read"):
            unless_read_lost(FileUnread("cannot open", path=lost), "combined", made_as)
