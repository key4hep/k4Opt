"""The generation and simulation stages and their use by the evaluation bridge (fake ddsim)."""

from __future__ import annotations

import copy
import dataclasses
import errno
import hashlib
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from k4opt import program
from k4opt.ddsim import DdsimError
from k4opt.evaluation import (
    EvaluationContractError,
    EvaluationFailed,
    EvaluationInvalid,
    EvaluationRecord,
    EvaluationRequest,
    EvaluationResult,
    Evaluator,
    Measurement,
    Status,
    edm4hep,
)
from k4opt.execution import _stages as stages_module
from k4opt.execution._conditions import StageContext, StageOutcome
from k4opt.execution._preflight import _request
from k4opt.execution._stages import (
    check_stages,
    input_files,
    make_stage,
    run_stage,
)
from k4opt.execution.errors import InfrastructureLossError
from k4opt.frozen import thaw
from k4opt.problem import EvaluatorSpec, ProblemSpec, Sample, Stage, parse_problem
from k4opt.problem import stages as catalog
from k4opt.problem.plan import GEOMETRY, Kind, Task, TaskId, plan_tasks, stage_task
from k4opt.problem.stages import plan_stages
from k4opt.problem.statistics import realize, stage_seed
from k4opt.record.results import CandidateRecord, TaskResult
from tests.support import simulation
from tests.support.common import accepted
from tests.support.evaluate import evaluate_candidate
from tests.support.evaluators import implementations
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
    sample = Sample("gamma", opened.stages)
    stages = {name: realize(stage, sample, given) for name, stage in opened.stages.items()}
    return replace(opened, stages=stages)


def with_stages(spec: ProblemSpec, **stages: Stage) -> StageContext:
    """The context of ``spec`` with some of its stages replaced."""
    return dataclasses.replace(context(spec), stages={**spec.samples["gamma"].stages, **stages})


def without_stages(doc: dict[str, Any], *, reads: str | None = None) -> ProblemSpec:
    """``doc`` whose evaluator reads ``reads`` (or nothing), with only the stages it needs."""
    doc = copy.deepcopy(doc)
    if reads is None:
        del doc["samples"], doc["evaluators"][SHOWER]["stage"]
    else:
        doc["evaluators"][SHOWER]["stage"] = reads
        doc["samples"]["gamma"] = {
            name: doc["samples"]["gamma"][name] for name in ("generation", reads)
        }
    return parse_problem(doc)


def evaluate(
    spec: ProblemSpec, candidate: dict[str, Any], evaluator: Any, **kwargs: Any
) -> CandidateRecord:
    """The bridge with ``evaluator``, a class or a watched instance, as the problem's only
    evaluator."""
    return evaluate_candidate(spec, candidate, implementations(evaluator), **kwargs)


def evaluate_one(
    spec: ProblemSpec, candidate: dict[str, Any], evaluator: Any, **kwargs: Any
) -> EvaluationRecord:
    """The record of ``evaluator``, the problem's only evaluator."""
    (record,) = evaluate(spec, candidate, evaluator, **kwargs).records
    return record


def record_task(record: EvaluationRecord) -> TaskId:
    """The evaluation of ``record``, of the evaluator of that name on ``gamma``."""
    return TaskId(Kind.EVALUATOR, record.evaluator_name, "gamma")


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


class Reader:
    """Evaluator that only reads the file of the stage it reads, and notes its name in a file of
    its own, ``mine``, when it has a directory."""

    name = "calo.single_particle_shower"
    version = "1"
    stage = "simulation"

    def __init__(self) -> None:
        self.calls: list[EvaluationRequest] = []

    def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
        self.calls.append(request)
        read = request.inputs["simulation"].name
        artifacts = {}
        if request.workdir is not None:
            artifacts["mine"] = request.workdir / "read.txt"
            artifacts["mine"].write_text(read)
        return EvaluationResult.valid(
            [
                Measurement("simulation", "a.rms", 1.0, unit="mm"),
                Measurement("simulation", "a.cells", 5),
            ],
            artifacts=artifacts,
            provenance={"read": read},
        )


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
    seed = stage_seed(SEED, "gamma", "simulation")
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
    pions = with_stages(
        spec,
        generation=Stage("generation", executor="gun", options={**GENERATOR, "particle": "pi-"}),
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


def test_a_supplied_stage_reads_nothing_even_where_the_problem_gives_the_stage_before_it(
    spec: ProblemSpec, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    requested = EVENTS  # the study's, which the supplied file holds
    simulation.install(monkeypatch, events_with(*[[1]] * requested))
    events_file = tmp_path / "mine.root"
    events_file.write_bytes(b"fake")
    # another evaluator reads generation, a file; the supplied simulation never needs it
    stages = {**spec.samples["gamma"].stages, "generation": Stage("generation", file="gone.hepmc")}
    readers = [
        EvaluatorSpec("a", stage="generation", samples=("gamma",)),
        EvaluatorSpec("b", stage="simulation", samples=("gamma",)),
    ]
    plan = plan_tasks(
        {"gamma": Sample("gamma", stages)},
        readers,
        {stage_task("simulation", "gamma")},
        references=(),
    )
    simulated = plan[stage_task("simulation", "gamma")]
    assert (simulated.needs, simulated.given) == ((), "supplied")
    assert plan[stage_task("generation", "gamma")] == Task(
        stage_task("generation", "gamma"), given="file"
    )
    outcome, events = make_stage(
        context(spec), "simulation", inputs={}, workdir=None, supplied=events_file
    )
    assert outcome.error is None and events == events_file
    assert outcome.provenance["provided"] == str(events_file)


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
    plan = plan_tasks({"s": Sample("s")}, readers, references=())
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
    # given by the problem, not supplied by the caller: it reads nothing
    reader = EvaluatorSpec("reader", stage="generation", samples=("gamma",))
    plan = plan_tasks(file_spec.samples, [reader], references=())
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
        assert f"{hepmc} holds fewer events than were asked of it" in error
    # a particle gun never runs out: what its events hold is the evaluators' to judge
    assert stages_module._inspect_simulation(given, file, {})[1] is None


# stages that a parsed problem never has, but a context built directly may
@pytest.mark.parametrize(
    ("stage", "error", "match"),
    [
        (
            Stage("simulation", file="events.root"),
            EvaluationContractError,
            r"samples\.gamma\.simulation\.file: .*events\.root is not a file",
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
    # a supplied simulation reads neither: it does not run, and nothing else needs the event file
    assert input_files(ctx, "simulation", provided={"simulation"}) == {}
    assert input_files(ctx, "simulation", provided={"generation"}) == {
        "samples.gamma.simulation.physics.pdgfile": tmp_path / "particles.tbl"
    }


# --- the bridge runs the required stage once and hands the file to the evaluator ---


def test_the_bridge_runs_the_stage_and_gives_the_evaluator_its_file(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    reader = Reader()
    candidate = evaluate(
        spec, {CELL: 6}, reader, inputs={"geometry": geometry}, workdir=tmp_path / "run"
    )
    assert len(fake.calls) == 1 and len(reader.calls) == 1
    events_file = accepted(tmp_path / "run", "samples/gamma/simulation") / "events.edm4hep.root"
    assert reader.calls[0].inputs["simulation"] == events_file
    (record,) = candidate.records
    assert record.request == reader.calls[0]
    result = record.result
    assert result.status is Status.VALID
    # the result is the evaluator's own; the stage's files and record are the candidate's
    own = accepted(tmp_path / "run", "samples/gamma/evaluators/calo.single_particle_shower")
    assert result.artifacts == {"mine": own / "read.txt"}
    assert result.provenance == {"read": events_file.name}
    simulated = stage(candidate, "simulation")
    assert set(simulated.artifacts) == {"stdout", "stderr", "command"}  # its logs
    (events,) = simulated.made.values()
    assert (events.ref, events.path) == ("gamma/simulation#events", events_file)
    ran = simulated.provenance
    assert ran["returncode"] == 0 and ran["argv"][0] == simulation.DDSIM  # type: ignore[index]
    (read,) = candidate.plan.of(Kind.EVALUATOR)
    assert [need.label for need in read.needs] == [
        "geometry",
        "gamma/generation",
        "gamma/simulation",
    ]
    directory = "samples/gamma/evaluators/calo.single_particle_shower"
    assert (read.id.sample, read.directory) == ("gamma", directory)


def test_a_reader_cannot_change_the_candidate_or_its_stages(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # an optimizer reads these records, so what each task and stage did must stay as recorded
    simulation.install(monkeypatch)
    candidate = evaluate(
        spec, {CELL: 6}, Reader(), inputs={"geometry": geometry}, workdir=tmp_path / "run"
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


def test_a_failed_stage_blocks_the_evaluator_which_never_runs(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch, returncode=3, stderr="boom")
    reader = Reader()
    candidate = evaluate(
        spec, {CELL: 6}, reader, inputs={"geometry": geometry}, workdir=tmp_path / "run"
    )
    (record,) = candidate.records
    assert reader.calls == []
    assert record.result.status is Status.BLOCKED
    assert record.result.message == "not run: gamma/simulation failed"
    assert record.result.measurements == ()
    assert record.elapsed_seconds is None  # it was not called
    assert record.request.workdir is None and not (tmp_path / "run" / "evaluators").exists()
    # the stage carries the failure, with its logs
    simulated = stage(candidate, "simulation")
    assert {"stdout", "stderr"} <= set(simulated.artifacts)
    assert simulated.provenance["returncode"] == 3
    assert simulated.status == "failed" and "status 3" in (simulated.message or "")
    assert candidate.results[record_task(record)].blocked_by == (stage_task("simulation", "gamma"),)


@pytest.mark.parametrize(
    ("label", "message"),
    [
        # a misspelled stage would name a task the plan never makes: the file would be dropped
        ("gamma/simulaton", "input 'gamma/simulaton': expected SAMPLE/STAGE"),
        ("pion/simulation", "input 'pion/simulation': expected SAMPLE/STAGE"),
        ("simulation", "input 'simulation': expected SAMPLE/STAGE"),
    ],
)
def test_an_input_that_names_no_stage_of_a_sample_is_refused(
    spec: ProblemSpec, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, label: str, message: str
) -> None:
    fake = simulation.install(monkeypatch)
    events_file = tmp_path / "mine.root"
    events_file.write_bytes(b"fake")
    with pytest.raises(EvaluationContractError, match=re.escape(message)):
        evaluate(spec, {CELL: 6}, Reader(), inputs={label: events_file}, workdir=tmp_path / "run")
    assert fake.calls == [] and not (tmp_path / "run").exists()


def test_an_input_of_a_stage_no_evaluator_reads_is_refused(
    spec: ProblemSpec, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    events_file = tmp_path / "mine.root"
    events_file.write_bytes(b"fake")
    # the simulation, supplied too, reads no generation: a generation file would go unread
    inputs = {"gamma/simulation": events_file, "gamma/generation": events_file}
    with pytest.raises(
        EvaluationContractError,
        match="input 'gamma/generation': no evaluator of the problem reads that stage of gamma",
    ):
        evaluate(spec, {CELL: 6}, Reader(), inputs=inputs, workdir=tmp_path / "run")
    assert fake.calls == [] and not (tmp_path / "run").exists()


def test_an_input_supplied_by_the_caller_skips_the_stage(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    requested = EVENTS  # the study's, which the supplied file holds
    fake = simulation.install(monkeypatch, events_with(*[[1]] * requested))
    events_file = tmp_path / "mine.root"
    events_file.write_bytes(b"fake")
    reader = Reader()
    candidate = evaluate(spec, {CELL: 6}, reader, inputs={"gamma/simulation": events_file})
    assert fake.calls == []
    assert reader.calls[0].inputs["simulation"] == events_file
    # not run, but identified: the file is recorded with its content hash, and generation,
    # which only the supplied simulation would have needed, does not appear
    assert provenance(candidate) == {
        "simulation": {
            "provided": str(events_file),
            "bytes": 4,
            "sha256": hashlib.sha256(b"fake").hexdigest(),
            "events_read": requested,
        }
    }
    # a simulation the caller supplied was not made with the candidate's geometry
    assert candidate.supplied == {"gamma/simulation"}
    assert not candidate.represents_candidate


def test_a_supplied_generation_still_represents_the_candidate(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    hepmc = tmp_path / "mine.hepmc"
    hepmc.write_bytes(b"HepMC::Version 3\n")
    candidate = evaluate(
        spec,
        {CELL: 6},
        Reader(),
        inputs={"geometry": geometry, "gamma/generation": hepmc},
        workdir=tmp_path / "run",
    )
    # the candidate's geometry was simulated; the events do not depend on it
    assert candidate.supplied == {"gamma/generation"} and candidate.represents_candidate


@pytest.mark.parametrize(
    ("supplied", "found", "message"),
    [
        (False, 2, f"incomplete simulation: 2 of {EVENTS} events"),
        (False, 0, f"incomplete simulation: 0 of {EVENTS}"),
        (False, EVENTS + 1, f"incomplete simulation: {EVENTS + 1} of {EVENTS} events"),
        # a file the caller supplies is never sliced: it must hold the events the study asks for
        (
            True,
            2,
            f"mine.root holds 2 events, but the study evaluates {EVENTS} of gamma; to evaluate "
            "this file, give events: {gamma: 2} in the study",
        ),
        (True, 0, f"mine.root holds 0 events, but the study evaluates {EVENTS} of gamma"),
    ],
)
def test_a_simulation_output_without_the_requested_events_fails_before_the_evaluator(
    spec: ProblemSpec,
    geometry: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    supplied: bool,
    found: int,
    message: str,
) -> None:
    simulation.install(monkeypatch, events_with(*[[1]] * found))
    reader = Reader()
    inputs = {"geometry": geometry}
    if supplied:
        inputs["gamma/simulation"] = tmp_path / "mine.root"
        inputs["gamma/simulation"].write_bytes(b"fake")
    candidate = evaluate(spec, {CELL: 6}, reader, inputs=inputs, workdir=tmp_path / "run")
    (record,) = candidate.records
    assert reader.calls == []
    assert record.result.status is Status.BLOCKED
    simulated = stage(candidate, "simulation")
    assert simulated.status == "failed" and message in (simulated.message or "")
    assert simulated.provenance["events_read"] == found


def test_an_unreadable_simulation_output_fails_before_the_evaluator(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(path: Path) -> Any:
        raise RuntimeError("truncated file")

    simulation.install(monkeypatch)
    monkeypatch.setattr(edm4hep, "_frames", broken)
    reader = Reader()
    candidate = evaluate(
        spec, {CELL: 6}, reader, inputs={"geometry": geometry}, workdir=tmp_path / "run"
    )
    assert reader.calls == []
    assert candidate.records[0].result.status is Status.BLOCKED
    assert "cannot read events.edm4hep.root: RuntimeError: truncated file" in (
        stage(candidate, "simulation").message or ""
    )


def test_an_evaluator_never_returns_blocked(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)

    class Claiming(Reader):
        def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
            return EvaluationResult(Status.BLOCKED, message="not my fault")

    with pytest.raises(EvaluationContractError, match="never returns a blocked result"):
        evaluate(spec, {CELL: 6}, Claiming(), inputs={"geometry": geometry}, workdir=tmp_path)


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (EvaluationFailed("disk on fire"), Status.FAILED),
        (EvaluationInvalid("no hits"), Status.INVALID),
    ],
)
def test_an_evaluator_that_raises_an_outcome_gets_that_result(
    spec: ProblemSpec,
    geometry: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    status: Status,
) -> None:
    simulation.install(monkeypatch)

    class Raising(Reader):
        def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
            raise error

    candidate = evaluate(
        spec, {CELL: 6}, Raising(), inputs={"geometry": geometry}, workdir=tmp_path / "run"
    )
    (record,) = candidate.records
    assert record.result.status is status
    assert record.result.message == str(error)
    assert record.result.measurements == ()
    assert record.elapsed_seconds is not None  # it was called
    assert stage(candidate, "simulation").status == "done"


def test_an_evaluator_may_return_plain_values(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)

    class Plain(Evaluator):
        name = "calo.single_particle_shower"
        version = "1"
        stage = "simulation"
        metrics = {"a.rms": "mm", "a.cells": "1"}

        def evaluate(self, request: EvaluationRequest) -> Any:
            return {"a.rms": 1.5, "a.cells": [4, 6]}

    record = evaluate_one(
        spec, {CELL: 6}, Plain(), inputs={"geometry": geometry}, workdir=tmp_path / "run"
    )
    assert record.result.status is Status.VALID
    rms, cells = record.result.measurements
    assert (rms.stage, rms.metric, rms.value, rms.unit) == ("simulation", "a.rms", 1.5, "mm")
    assert (cells.value, cells.uncertainty) == (5, 1)
    assert record.result.artifacts == {}  # the stage's files are the candidate's, not its own


def test_the_declared_defaults_reach_check_and_evaluate(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    seen: list[Any] = []

    class Tuned(Evaluator):
        name = "calo.single_particle_shower"
        version = "1"
        stage = "simulation"
        settings = {"collection": str, "threshold": 0.5}
        metrics = {"a.rms": "mm", "a.cells": "1"}

        @classmethod
        def check(cls, request: EvaluationRequest) -> None:
            seen.append(request.settings)
            super().check(request)

        def evaluate(self, request: EvaluationRequest) -> Any:
            seen.append(request.settings)
            return {"a.rms": 1.0, "a.cells": 5}

    record = evaluate_one(
        spec, {CELL: 6}, Tuned(), inputs={"geometry": geometry}, workdir=tmp_path / "run"
    )
    assert record.result.status is Status.VALID
    wanted = {"collection": "ECalBarrelCollection", "threshold": 0.5}
    assert seen == [wanted, wanted]
    assert record.request.settings == wanted  # the record shows the settings that were used


def test_the_bridge_runs_check_before_any_stage(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)

    class Picky(Reader):
        @classmethod
        def check(cls, request: EvaluationRequest) -> None:
            raise EvaluationContractError("unsupported settings")

    reader = Picky()
    with pytest.raises(EvaluationContractError, match="unsupported settings"):
        evaluate_one(
            spec, {CELL: 6}, reader, inputs={"geometry": geometry}, workdir=tmp_path / "run"
        )
    assert fake.calls == [] and reader.calls == []


def test_a_bad_metrics_declaration_fails_before_any_stage(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)

    class Unitless(Reader):
        metrics = {("simulation", "a.rms"): None}

    with pytest.raises(EvaluationContractError, match="unit must be"):
        evaluate_one(
            spec, {CELL: 6}, Unitless(), inputs={"geometry": geometry}, workdir=tmp_path / "run"
        )
    assert fake.calls == []


def test_other_exceptions_of_the_evaluator_are_errors_not_verdicts(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)

    class Buggy(Reader):
        def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
            raise ZeroDivisionError

    with pytest.raises(EvaluationContractError, match="failed: ZeroDivisionError") as info:
        evaluate_one(
            spec, {CELL: 6}, Buggy(), inputs={"geometry": geometry}, workdir=tmp_path / "run"
        )
    assert isinstance(info.value.__cause__, ZeroDivisionError)


def test_a_generation_file_problem_runs_generation_then_simulation_and_records_the_hash(
    file_spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    reader = Reader()
    candidate = evaluate(
        file_spec,
        {CELL: 6},
        reader,
        inputs={"geometry": geometry},
        workdir=tmp_path / "run",
        directory=tmp_path,
    )
    hepmc = tmp_path / "events" / "zh.hepmc"
    ((argv, _),) = fake.calls
    assert f"--inputFiles={hepmc}" in argv
    # an evaluator reads the files of every stage it needs, not only of the one it reads
    assert candidate.records[0].request.inputs["generation"] == hepmc
    assert reader.calls[0].inputs["simulation"].name == "events.edm4hep.root"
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
    reader = Reader()
    candidate = evaluate(
        file_spec,
        {CELL: 6},
        reader,
        inputs={"geometry": geometry},
        workdir=tmp_path / "run",
        directory=tmp_path,
    )
    (record,) = candidate.records
    assert record.result.status is Status.BLOCKED
    assert record.result.message == "not run: gamma/generation failed"
    assert f"cannot read {hepmc}: gone" in (stage(candidate, "generation").message or "")
    assert fake.calls == [] and reader.calls == []
    # the simulation stage is recorded as not run, with the reason
    simulated = stage(candidate, "simulation")
    assert (simulated.status, simulated.message) == ("blocked", "not run: gamma/generation failed")
    assert simulated.elapsed_seconds is None
    assert (candidate.message or "").endswith(
        "; blocked: gamma/simulation, gamma/calo.single_particle_shower"
    )


def test_a_generation_file_the_filesystem_cannot_read_is_a_loss_never_a_failed_stage(
    file_spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # there, and not read (a permission that went with a token, an I/O error): nothing says the
    # candidate failed, so no stage is recorded as failed and nothing is blocked for it
    fake = simulation.install(monkeypatch)
    hepmc = tmp_path / "events" / "zh.hepmc"
    _open_failing(monkeypatch, hepmc, PermissionError(errno.EACCES, "Permission denied"))
    reader = Reader()
    with pytest.raises(InfrastructureLossError, match=f"cannot read {hepmc}"):
        evaluate(
            file_spec,
            {CELL: 6},
            reader,
            inputs={"geometry": geometry},
            workdir=tmp_path / "run",
            directory=tmp_path,
        )
    assert fake.calls == [] and reader.calls == []


# --- a supplied generation file is authoritative (review finding) ---


def test_a_supplied_generation_file_replaces_the_particle_gun(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    hepmc = tmp_path / "mine.hepmc"
    hepmc.write_bytes(b"HepMC::Version 3\n")
    # the problem describes a gun, yet the caller's file is what is simulated; preflight agrees
    assert check_stages(context(spec), "simulation", provided={"generation"}) == ["simulation"]
    reader = Reader()
    candidate = evaluate(
        spec,
        {CELL: 6},
        reader,
        inputs={"geometry": geometry, "gamma/generation": hepmc},
        workdir=tmp_path / "run",
    )
    ((argv, _),) = fake.calls
    assert f"--inputFiles={hepmc}" in argv
    assert not any(a.startswith(("--gun", "--enableGun")) for a in argv)
    assert candidate.records[0].result.status is Status.VALID
    stages = provenance(candidate)
    assert list(stages) == ["generation", "simulation"]
    assert stages["generation"]["provided"] == str(hepmc)
    assert stages["generation"]["sha256"] == hashlib.sha256(hepmc.read_bytes()).hexdigest()
    assert "argv" in stages["simulation"]


def test_a_supplied_generation_file_needs_no_generation_in_the_problem(spec: ProblemSpec) -> None:
    alone = StageContext({"simulation": spec.samples["gamma"].stages["simulation"]})
    assert check_stages(alone, "simulation", provided={"generation"}) == ["simulation"]


def test_the_request_carries_the_events_and_seed_of_its_stage(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    reader = Reader()
    evaluate_one(spec, {CELL: 6}, reader, inputs={"geometry": geometry}, workdir=tmp_path / "run")
    seed = stage_seed(SEED, "gamma", "simulation")  # the seed the events were made from
    assert (reader.calls[0].events, reader.calls[0].seed) == (EVENTS, seed)


@pytest.mark.parametrize("given", ["supplied", "file"])
def test_events_no_seed_k4opt_knows_made_reach_their_readers_without_one(
    doc: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, given: str
) -> None:
    # a simulation the caller supplies, or the problem gives as a file, was not made from a seed
    # k4opt gave it: its readers are told none, never the seed it would have run with
    simulation.install(monkeypatch, events_with(*[[1]] * EVENTS))
    events_file = tmp_path / "mine.root"
    events_file.write_bytes(b"fake")
    if given == "supplied":
        reader = Reader()
        evaluate(parse_problem(doc), {CELL: 6}, reader, inputs={"gamma/simulation": events_file})
        # the study's events, which the file holds; no seed
        assert (reader.calls[0].events, reader.calls[0].seed) == (EVENTS, None)
    else:

        class Sized(Reader):
            # what the parameter sets: no stage depends on it
            settings = {"size": float, "collection": str}

        reader = Sized()
        doc["parameters"][CELL] = {
            "type": "continuous",
            "targets": {"evaluators": {SHOWER: "size"}},
        }
        doc["samples"]["gamma"] = {"simulation": {"file": str(events_file)}}
        evaluate(parse_problem(doc), {CELL: 6.0}, reader)
        assert (reader.calls[0].events, reader.calls[0].seed) == (None, None)  # the file's


class OwnWorkflow:
    """An evaluator with no ``stage``: it runs nothing from the framework."""

    name = "calo.single_particle_shower"
    version = "1"

    def __init__(self) -> None:
        self.seen: EvaluationRequest | None = None

    def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
        self.seen = request
        return EvaluationResult.valid(
            [
                Measurement("simulation", "a.rms", 1.0, unit="mm"),
                Measurement("simulation", "a.cells", 5),
            ]
        )


def test_an_evaluator_without_a_stage_runs_none(
    doc: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    own = OwnWorkflow()
    candidate = evaluate(without_stages(doc), {CELL: 6}, own, workdir=tmp_path)
    assert fake.calls == [] and provenance(candidate) == {}
    assert own.seen is not None and (own.seen.events, own.seen.inputs) == (None, {})


def test_an_evaluator_may_read_only_generation(
    doc: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = simulation.install(monkeypatch)
    (tmp_path / "events").mkdir()
    (tmp_path / "events" / "zh.hepmc").write_bytes(b"HepMC::Version 3\nevents\n")
    doc["samples"]["gamma"]["generation"] = {"file": "events/zh.hepmc"}
    file_spec = without_stages(doc, reads="generation")

    class NeedsGeneration(OwnWorkflow):
        stage = "generation"

    own = NeedsGeneration()
    # a file only has to be found and hashed: no geometry and no workdir are needed
    candidate = evaluate(file_spec, {CELL: 6}, own, directory=tmp_path)
    assert fake.calls == []  # no simulation
    assert list(provenance(candidate)) == ["generation"]
    assert own.seen is not None
    assert own.seen.inputs["generation"] == tmp_path / "events" / "zh.hepmc"  # resolved


# --- the request is the same for check() and evaluate(); results stay the evaluator's ---


class Checking(Reader):
    """Records what ``check()`` and ``evaluate()`` each receive (watched: see
    :func:`~tests.support.evaluators.implementations`)."""

    def __init__(self) -> None:
        super().__init__()
        self.checked: list[EvaluationRequest] = []

    @classmethod
    def check(cls, request: EvaluationRequest) -> None:
        cls.watched.checked.append(request)  # type: ignore[attr-defined]


def test_check_and_evaluate_receive_the_same_request_fields(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    checking = Checking()
    evaluate_one(spec, {CELL: 6}, checking, inputs={"geometry": geometry}, workdir=tmp_path / "run")
    # what the preflight builds (no inputs yet) against what evaluate() was given
    preflight = _request(context(spec), spec.evaluators[0])
    (evaluated,) = checking.calls
    assert (preflight.events, preflight.seed) == (EVENTS, stage_seed(SEED, "gamma", "simulation"))
    for field in ("settings", "events", "seed"):
        assert getattr(preflight, field) == getattr(evaluated, field)


class Colliding(Reader):
    """A reader that writes the files ``artifacts`` names in its directory, and returns them."""

    def __init__(self, artifacts: dict[str, str], provenance: dict[str, Any]) -> None:
        super().__init__()
        self.own_artifacts, self.own_provenance = artifacts, provenance

    def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
        assert request.workdir is not None
        made = {name: request.workdir / file for name, file in self.own_artifacts.items()}
        for path in made.values():
            path.write_text("its own")
        return EvaluationResult.valid(
            [
                Measurement("simulation", "a.rms", 1.0, unit="mm"),
                Measurement("simulation", "a.cells", 5),
            ],
            artifacts=made,
            provenance=self.own_provenance,
        )


def test_an_evaluator_keeps_its_own_artifacts_and_provenance_whatever_their_names(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # stages are recorded apart from the results, so no name of an evaluator can clash with them
    simulation.install(monkeypatch)
    claimed = {"stages": {"simulation": {"returncode": 0}}}
    candidate = evaluate(
        spec,
        {CELL: 6},
        Colliding({"simulation.edm4hep": "other.root"}, claimed),
        inputs={"geometry": geometry},
        workdir=tmp_path / "run",
    )
    (record,) = candidate.records
    own = accepted(tmp_path / "run", "samples/gamma/evaluators/calo.single_particle_shower")
    assert record.result.artifacts == {"simulation.edm4hep": own / "other.root"}
    assert thaw(record.result.provenance) == claimed
    events_file = accepted(tmp_path / "run", "samples/gamma/simulation") / "events.edm4hep.root"
    simulated = stage(candidate, "simulation")
    assert simulated.made["events"].path == events_file
    assert simulated.provenance["argv"][0] == simulation.DDSIM  # type: ignore[index]


class Returning(Reader):
    """A reader that returns the artifacts ``write`` makes in its directory, declaring
    ``declared``."""

    write: Any = None
    artifacts: Any = None

    def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
        result = super().evaluate(request)
        assert request.workdir is not None
        return dataclasses.replace(result, artifacts=self.write(request.workdir))


def returning(write: Any, declared: dict[str, str] | None = None) -> type[Returning]:
    return type("Returning", (Returning,), {"write": staticmethod(write), "artifacts": declared})


def written(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def outside(workdir: Path) -> dict[str, Path]:
    return {"plot": written(workdir.parent / "plot.txt")}


def linked(workdir: Path) -> dict[str, Path]:
    link = workdir / "plot.txt"
    link.symlink_to(written(workdir.parent / "elsewhere.txt"))
    return {"plot": link}


@pytest.mark.parametrize(
    ("write", "declared", "message"),
    [
        (outside, None, "artifact 'plot' (.*) is not in its own directory"),
        (linked, None, "artifact 'plot' (.*) is not in its own directory"),  # nor a link out
        (lambda w: {"plot": w}, None, "artifact 'plot' (.*) is not in its own directory"),
        (lambda w: {"plot": w / "gone.txt"}, None, "artifact 'plot' (.*) is no file it can read"),
        (lambda w: {"plot": w / "a"}, None, "no file it can read"),  # w / "a" is a directory
        (
            lambda w: {"plot": written(w / "plot.txt")},
            {"histogram": "counts"},
            "returned the artifact\\(s\\) plot, which it does not declare; it declares histogram",
        ),
        (
            lambda w: {},
            {"histogram": "counts"},
            "returned a valid result without its declared artifact\\(s\\) histogram",
        ),
    ],
)
def test_an_artifact_must_be_a_file_of_the_evaluation_and_as_declared(
    spec: ProblemSpec,
    geometry: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    write: Any,
    declared: dict[str, str] | None,
    message: str,
) -> None:
    simulation.install(monkeypatch)

    def making(workdir: Path) -> dict[str, Path]:
        (workdir / "a").mkdir()
        return dict(write(workdir))

    with pytest.raises(EvaluationContractError, match=message):
        evaluate(
            spec,
            {CELL: 6},
            returning(making, declared),
            inputs={"geometry": geometry},
            workdir=tmp_path / "run",
        )


def test_an_artifact_needs_a_directory_of_the_evaluation(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    requested = EVENTS  # the study's, which the supplied file holds
    simulation.install(monkeypatch, events_with(*[[1]] * requested))

    class Without(Reader):
        def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
            result = super().evaluate(request)
            return dataclasses.replace(result, artifacts={"plot": written(tmp_path / "p.txt")})

    events = tmp_path / "events.root"
    events.write_bytes(b"x")
    with pytest.raises(EvaluationContractError, match="has no directory of its own to write it"):
        evaluate(spec, {CELL: 6}, Without, inputs={"gamma/simulation": events})


def test_artifacts_are_checked_against_what_the_evaluator_declared_when_bound(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the record holds the declaration of the binding, so a later one cannot pass for it
    simulation.install(monkeypatch)

    def redeclaring(workdir: Path) -> dict[str, Path]:
        return {"histogram": written(workdir / "histogram.txt")}

    class Redeclaring(returning(redeclaring, {"plot": "a plot"})):  # type: ignore[misc]
        def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
            self.artifacts = {"histogram": "counts"}
            return super().evaluate(request)

    with pytest.raises(EvaluationContractError, match="histogram, which it does not declare"):
        evaluate(
            spec, {CELL: 6}, Redeclaring, inputs={"geometry": geometry}, workdir=tmp_path / "run"
        )


def test_units_are_checked_against_what_the_evaluator_declared_when_bound(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the record holds the declaration of the binding, so a later one cannot pass for it
    simulation.install(monkeypatch)

    class Redeclaring(Reader):
        metrics = {"a.rms": "mm", "a.cells": "1"}

        def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
            self.metrics = {"a.rms": "cm", "a.cells": "1"}
            return EvaluationResult.valid(
                [
                    Measurement("simulation", "a.rms", 0.1, unit="cm"),
                    Measurement("simulation", "a.cells", 5),
                ]
            )

    with pytest.raises(EvaluationContractError, match=r"has unit 'cm' but (.*) declares 'mm'"):
        evaluate(
            spec, {CELL: 6}, Redeclaring, inputs={"geometry": geometry}, workdir=tmp_path / "run"
        )


def test_a_failed_result_need_not_return_its_declared_artifacts(
    spec: ProblemSpec, geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)

    class Failing(Reader):
        artifacts = {"histogram": "counts"}

        def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
            return EvaluationResult.failed("nothing to count")

    candidate = evaluate(
        spec, {CELL: 6}, Failing, inputs={"geometry": geometry}, workdir=tmp_path / "run"
    )
    assert candidate.records[0].result.status is Status.FAILED


def test_a_file_that_changes_fails_the_tasks_that_read_it(
    doc: dict[str, Any], geometry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch)
    doc["evaluators"]["later"] = doc["evaluators"][SHOWER]  # one implementation, bound twice
    calls: list[str] = []

    class Appending(Reader):
        """Changes the file it reads, the first time it is called."""

        def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
            result = super().evaluate(request)
            calls.append("called")
            if len(calls) == 1:
                with request.inputs["simulation"].open("ab") as handle:
                    handle.write(b"more")
            return result

    candidate = evaluate_candidate(
        parse_problem(doc),
        {CELL: 6},
        {SHOWER: Appending, "later": Appending},
        inputs={"geometry": geometry},
        workdir=tmp_path,
    )
    first, later = candidate.records
    # the record could not say which bytes the first read, nor the later one what it would read
    assert first.result.status is Status.FAILED
    assert first.result.message == (
        "gamma/simulation#events changed while it ran, so the record cannot say what it read"
    )
    assert [m.metric for m in first.result.measurements] == ["a.rms", "a.cells"]  # diagnostics
    assert (later.result.status, later.result.message) == (
        Status.FAILED,
        "not run: gamma/simulation#events changed after it was made",
    )
    assert calls == ["called"] and later.elapsed_seconds is None


def test_an_evaluator_without_stages_keeps_its_own_provenance_and_artifacts(
    doc: dict[str, Any], tmp_path: Path
) -> None:
    evaluator = OwnWorkflow()
    candidate = evaluate(without_stages(doc), {CELL: 6}, evaluator, workdir=tmp_path)
    assert candidate.records[0].result.provenance == {} and provenance(candidate) == {}


def test_a_particle_gun_generation_needs_nothing_either(doc: dict[str, Any]) -> None:
    class NeedsGeneration(OwnWorkflow):
        stage = "generation"

    own = NeedsGeneration()
    candidate = evaluate(without_stages(doc, reads="generation"), {CELL: 6}, own)
    assert "generation" not in own.seen.inputs  # type: ignore[union-attr]
    gun = stage(candidate, "generation").provenance["particle_gun"]
    assert gun["particle"] == "gamma"  # type: ignore[index]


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
    doc["evaluators"]["later"] = doc["evaluators"][SHOWER]
    calls: list[str] = []

    class Removing(Reader):
        """The file it reads is gone once it was called the first time."""

        def evaluate(self, request: EvaluationRequest) -> EvaluationResult:
            result = super().evaluate(request)
            calls.append("called")
            if len(calls) == 1:
                request.inputs["simulation"].unlink()
            return result

    with pytest.raises(InfrastructureLossError, match="not there where the task ran"):
        evaluate_candidate(
            parse_problem(doc),
            {CELL: 6},
            {SHOWER: Removing, "later": Removing},
            inputs={"geometry": geometry},
            workdir=tmp_path,
        )
    assert calls == ["called"]  # the one that read it was called; no later one was


def test_what_a_task_reads_is_looked_at_once_missing_or_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # before a task runs: a file made by another task, the geometry, and a file it is given to
    # read (supplied, which no task made) that are not there are named missing, never changed
    from k4opt.evaluation import Artifact
    from k4opt.execution import _work
    from k4opt.execution._files import Made, Tree
    from k4opt.execution._tasks import Observations, TaskSpec
    from k4opt.problem.plan import Task as Planned
    from k4opt.problem.plan import stage_task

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
    from k4opt.evaluation import Artifact, EvaluationFailed, EvaluationRequest, RoleInput
    from k4opt.evaluation.errors import FileUnread
    from k4opt.execution import _work
    from k4opt.execution._files import unless_read_lost
    from k4opt.execution._tasks import Observations, TaskSpec
    from k4opt.problem.plan import Task as Planned
    from k4opt.problem.plan import evaluator_task

    gone = tmp_path / "events.root"
    with pytest.raises(InfrastructureLossError, match="not there where it was read"):
        unless_read_lost(FileUnread("cannot open", path=gone), "gamma/eval", {gone: "0" * 64})
    with pytest.raises(InfrastructureLossError, match="not there where it was read"):
        unless_read_lost(
            FileUnread("cannot open", path=gone), "gamma/eval", {gone: None}
        )  # supplied
    # a file of the evaluator's own choosing, which it was never given: its verdict is its own
    unless_read_lost(FileUnread("cannot open", path=tmp_path / "mine.root"), "gamma/eval", {})

    # k4opt's own look: the file is there when it begins, and goes as its collections are read
    supplied = tmp_path / "supplied.root"
    supplied.write_bytes(b"events")

    class Reading:
        stage = "simulation"
        collections = {"hits": object()}

    def vanishing(path: Path, read: Any, sha256: str | None = None, given: bool = False) -> Any:
        supplied.unlink()
        raise EvaluationFailed("cannot open the file")

    request = EvaluationRequest.__new__(EvaluationRequest)
    object.__setattr__(request, "inputs", {"simulation": supplied})
    object.__setattr__(request, "collections", {"hits": "ECalBarrelCollection"})
    patched = pytest.MonkeyPatch()
    patched.setattr(_work, "inspected", vanishing)
    patched.setattr(_work, "declared_collections", lambda evaluator: {"hits": object()})
    try:
        listed: dict[Any, Any] = {}
        with pytest.raises(InfrastructureLossError, match="not there where it is read"):
            _work.collection_error(Reading(), request, listed, {})
        assert listed == {}  # nothing kept of a look that says nothing
    finally:
        patched.undo()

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
    # several samples fill one role, each with a file of the same name; and the data the
    # problem gives the evaluator: every one of them is what it was given. All but the last
    # item of a role used to be forgotten, and the data never counted
    other = tmp_path / "run" / "other.root"
    other.write_bytes(b"events")
    second = RoleInput.__new__(RoleInput)
    again = Artifact("zz/simulation#events", Path("other.root"), 6, None)
    object.__setattr__(second, "artifacts", {"events": again})
    for each, sample in ((item, "gamma"), (second, "zz")):
        object.__setattr__(each, "sample", sample)
        object.__setattr__(each, "binding", None)
    data = tmp_path / "calibration.root"
    data.write_bytes(b"constants")
    folder = tmp_path / "tables"
    folder.mkdir()
    asked = EvaluationRequest.__new__(EvaluationRequest)
    object.__setattr__(asked, "data", {"calibration": data, "tables": folder})
    spec = TaskSpec(
        "w",
        Planned(evaluator_task("combined"), (), "evaluators/combined"),
        attempt="0" * 16,
        roles={"signal": (item, second)},
        request=asked,
    )
    assert _work.reads(spec, tmp_path / "run", Observations()) == ([], [])
    assert {path for _, path in _work._given(spec, tmp_path / "run")} == {
        role_file,
        other,
        data,
        folder,
    }
    role_file.unlink()
    data.unlink()
    missing, changed = _work.reads(spec, tmp_path / "run", Observations())
    assert missing == [
        f"its input signal/gamma/events ({role_file})",
        f"its data calibration ({data})",
    ]
    assert changed == []
    # read by the evaluator's reader: the first item's file, the data file, and a file below
    # a directory it was given are the filesystem's when they are not there
    made_as = {path: None for _, path in _work._given(spec, tmp_path / "run")}
    for lost in (role_file, data, folder / "table.root"):
        with pytest.raises(InfrastructureLossError, match="not there where it was read"):
            unless_read_lost(FileUnread("cannot open", path=lost), "combined", made_as)
