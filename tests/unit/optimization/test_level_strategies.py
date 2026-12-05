"""Each level of a nested study searched by a strategy of its own: built-in strategies in any
order, a strategy of one's own below the top, each study's own instance and seed, its state
committed and restored per study, and a tree that is resumed only whole or not at all."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt.optimization import OptimizationError, StudyResults, load_results
from k4opt.optimization._ledger import LEDGER_NAME
from k4opt.optimization._strategy import node_seed, session_seed
from tests.support import simulation, stack
from tests.support.evaluators import candidate_check, cell_count, trade_off
from tests.support.studies import optimize_problem
from tests.unit.optimization.conftest import RADIUS
from tests.unit.optimization.test_nested import (
    Stop,
    nested_problem,
    stop_at_settle,
    three_levels,
)

STEPPER = """
    import json
    from pathlib import Path

    from k4opt.optimization import EXHAUSTED, WAITING, Proposal

    CONTROL = Path(__file__).with_name("stepper.control")  # what a test makes fail, by study


    def failing(what, study):
        told = json.loads(CONTROL.read_text()) if CONTROL.is_file() else {}
        return told.get(what) == study


    class Stepper:
        \"\"\"Proposes ``xs`` in turn, one trial under way at a time, and keeps a state of its own:
        what it proposed, and what is under way.\"\"\"

        def __init__(self, context, *, xs):
            if failing("make", context.study):
                raise RuntimeError("cannot be made")
            self.study, self.seed, self.xs = context.study, context.seed, list(xs)
            self.next, self.open = 0, []

        def propose(self, trial):
            if self.open:
                return WAITING
            if self.next >= len(self.xs):
                return EXHAUSTED
            return Proposal({"x": self.xs[self.next]}, {"index": self.next})

        def proposed(self, trial, proposal):
            self.next = proposal.note["index"] + 1
            self.open.append(trial)

        def tell(self, trial, feedback):
            self.open.remove(trial)

        def checkpoint(self):
            return {"next": self.next, "open": self.open}

        def restore(self, state):
            if failing("restore", self.study):
                raise RuntimeError("cannot take it")
            self.next, self.open = state["next"], list(state["open"])
"""
XS = [1.5, 1.0, 2.0]


@pytest.fixture
def nested(write_problem: Callable[..., Path]) -> Path:
    """The nested problem of the nested tests (:func:`~tests.unit.optimization.test_nested.
    nested_problem`): the radius at the top, the setting ``x`` below."""
    return nested_problem(write_problem)


def levels(problem: Path, *, inner: dict[str, Any] | None = None, trials: int | None = 3) -> Path:
    """The nested problem with the inner level's strategy ``inner`` and its ``trials`` (none:
    a grid's every point)."""
    document = yaml.safe_load(problem.read_text())
    level = document["optimization"]["inner"]
    if inner is not None:
        level["strategy"] = inner
    if trials is None:
        level.pop("trials", None)
    else:
        level["trials"] = trials
    problem.write_text(yaml.safe_dump(document))
    return problem


def stepper(problem: Path) -> dict[str, Any]:
    """The inner strategy :data:`STEPPER`, written beside ``problem`` (in its workspace)."""
    (problem.parent / "stepper.py").write_text(textwrap.dedent(STEPPER), encoding="utf-8")
    return {"implementation": "stepper.py:Stepper", "seed": 9, "settings": {"xs": XS}}


def run(problem: Path, output: Path, trials: int, **kwargs: Any) -> StudyResults:
    named = {e["name"] for e in yaml.safe_load(problem.read_text())["evaluators"]}
    classes = [cls() for cls in (cell_count, candidate_check, trade_off)]
    return optimize_problem(
        problem,
        [cls for cls in classes if cls.name in named],
        output,
        trials=trials,
        **kwargs,
    )


def study_json(directory: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((directory / "study.json").read_text())
    return data


def inner_of(output: Path, number: int) -> Path:
    return output / "inner" / f"trial-{number:06d}"


# --- built-in strategies, in any order --------------------------------------------------------


def test_optuna_above_a_grid_tries_every_threshold_of_each_candidate(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("optuna")
    simulation.install(monkeypatch)
    problem = levels(nested, inner={"name": "grid"}, trials=None)
    output = tmp_path / "s"
    study = run(problem, output, 2, strategy="optuna", seed=1, grid={"x": XS})
    assert [t.status for t in study.trials] == ["valid", "valid"]
    top = study_json(output)
    assert (top["strategy"]["name"], top["strategy"]["sampler"]["seed"]) == ("optuna", 1)
    assert top["optimization"]["inner"]["strategy"] == {"name": "grid", "inherited": False}
    assert "trials" not in top["optimization"]["inner"]  # every point
    for trial in study.trials:
        inner = trial.inner
        assert inner is not None
        recorded = json.loads(json.dumps(inner.document["strategy"], default=dict))
        assert recorded == {"name": "grid", "values": {"x": XS}, "points": 3}
        assert [t.candidate["x"] for t in inner.trials] == XS
        assert inner.exhausted
        assert trial.candidate["x"] == 1.0  # the least seen
    assert load_results(output).to_dict() == study.to_dict()


def test_a_grid_above_optuna_seeds_each_inner_study_from_its_level_and_path(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("optuna")
    simulation.install(monkeypatch)
    problem = levels(nested, inner={"name": "optuna", "seed": 5}, trials=2)
    output = tmp_path / "s"
    study = run(problem, output, 2, strategy="grid", grid={RADIUS: [200.0, 300.0]})
    assert [t.candidate[RADIUS] for t in study.trials] == [200.0, 300.0]
    top = study_json(output)
    assert top["strategy"] == {"name": "grid", "values": {RADIUS: [200.0, 300.0]}, "points": 2}
    level = top["optimization"]["inner"]["strategy"]
    assert (level["name"], level["seed"], level["drawn"], level["inherited"]) == (
        "optuna",
        5,
        False,
        False,
    )
    seeds = []
    for trial in study.trials:
        inner = trial.inner
        assert inner is not None and len(inner.trials) == 2
        sampler = inner.document["strategy"]["sampler"]
        assert sampler["seed"] == node_seed(5, (trial.number,)) == session_seed(5, trial.number)
        seeds.append(sampler["seed"])
    assert len(set(seeds)) == 2  # siblings draw other random numbers


def test_three_levels_each_searched_by_a_strategy_of_its_own(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("optuna")
    simulation.install(monkeypatch)
    problem = three_levels(nested)
    document = yaml.safe_load(problem.read_text())
    document["optimization"]["inner"]["strategy"] = {"name": "grid"}
    del document["optimization"]["inner"]["trials"]
    document["optimization"]["inner"]["inner"]["strategy"] = {"name": "optuna", "seed": 3}
    problem.write_text(yaml.safe_dump(document))
    output = tmp_path / "s"
    study = run(problem, output, 1, strategy="optuna", seed=1, grid={"x": [1.5, 1.0]})
    (top,) = study.trials
    assert top.status == "valid"
    middle = top.inner
    assert middle is not None and middle.document["strategy"]["name"] == "grid"
    assert [t.candidate["x"] for t in middle.trials] == [1.5, 1.0]
    for trial in middle.trials:
        bottom = trial.inner
        assert bottom is not None
        sampler = bottom.document["strategy"]["sampler"]
        assert sampler["seed"] == node_seed(3, (0, trial.number))  # its path from the top
        assert bottom.scope.path == (0, trial.number)
    assert load_results(output).to_dict() == study.to_dict()


def test_an_inherited_strategy_seeds_its_studies_as_ever(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("optuna")
    simulation.install(monkeypatch)
    output = tmp_path / "s"
    study = run(nested, output, 2, seed=1)  # the inner level states none: Optuna, seed 1
    level = study_json(output)["optimization"]["inner"]["strategy"]
    assert (level["seed"], level["inherited"]) == (1, True)
    for trial in study.trials:
        assert trial.inner is not None
        # the parent's seed and the trial's number, as nested studies were always seeded
        assert trial.inner.document["strategy"]["sampler"]["seed"] == session_seed(1, trial.number)


def test_a_level_that_states_a_seeded_strategy_without_a_seed_draws_its_own(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("optuna")
    simulation.install(monkeypatch)
    problem = levels(nested, inner={"name": "optuna"}, trials=2)
    output = tmp_path / "s"
    run(problem, output, 1, seed=1)
    level = study_json(output)["optimization"]["inner"]["strategy"]
    assert level["drawn"] is True and level["inherited"] is False
    # the study file states none: a resume takes the drawn seed, and goes on
    assert run(problem, output, 2, resume=True).trials[1].status == "valid"


# --- a strategy of one's own below the top -----------------------------------------------------


def test_each_inner_study_has_its_own_instance_seed_and_state(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("optuna")
    stack.install(monkeypatch)
    problem = levels(nested, inner=stepper(nested), trials=3)
    output = tmp_path / "s"
    study = run(problem, output, 2, seed=1, workers=2)
    assert [t.status for t in study.trials] == ["valid", "valid"]
    states = set()
    for trial in study.trials:
        inner = inner_of(output, trial.number)
        node = study_json(inner)["strategy"]
        assert (node["name"], node["class"], node["seed"]) == (
            "custom",
            "Stepper",
            node_seed(9, (trial.number,)),
        )
        (state,) = (inner / "strategy").glob("*.json")  # its state, of its own
        states.add(state.read_bytes())
        assert [t.candidate["x"] for t in trial.inner.trials] == XS
    assert len(states) == 1  # alike, each of its own study: both proposed every x
    assert node_seed(9, (0,)) != node_seed(9, (1,))
    kept = json.loads(next((output / "software").glob("software-*.json")).read_text())
    assert sorted(kept["strategies"]) == ["1"]  # the level's code, kept for a rerun


def interrupted(tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """A study whose two inner studies (Stepper, each with a state committed) are both open
    when the run is killed: its problem and output."""
    pytest.importorskip("optuna")
    stack.install(monkeypatch)
    problem = levels(nested, inner=stepper(nested), trials=3)
    output = tmp_path / "s"
    with monkeypatch.context() as patched:
        stop_at_settle(1, 2)(patched)  # both inner studies under way
        with pytest.raises(Stop):
            run(problem, output, 2, seed=1, workers=2)
    (output / ".lock").unlink(missing_ok=True)
    for number in (0, 1):
        assert (inner_of(output, number) / LEDGER_NAME).is_file()
    return problem, output


def committed(output: Path) -> dict[str, bytes]:
    """Every ledger and committed state of the tree in ``output``, by path."""
    return {
        str(path.relative_to(output)): path.read_bytes()
        for path in sorted(output.rglob("*"))
        if path.is_file() and (path.name == LEDGER_NAME or path.parent.name == "strategy")
    }


def test_a_killed_tree_of_strategies_of_ones_own_goes_on_from_each_committed_state(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    problem, output = interrupted(tmp_path, nested, monkeypatch)
    study = run(problem, output, 2, resume=True)
    assert [t.status for t in study.trials] == ["valid", "valid"]
    for trial in study.trials:
        assert trial.inner is not None
        assert [t.candidate["x"] for t in trial.inner.trials] == XS  # each from its own state


@pytest.mark.parametrize("broken", ["missing", "corrupted", "restore", "make"])
def test_one_inner_study_that_cannot_go_on_refuses_the_resume_and_changes_nothing(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    problem, output = interrupted(tmp_path, nested, monkeypatch)
    second = inner_of(output, 1)
    (state,) = (second / "strategy").glob("*.json")
    second_id = study_json(second)["id"]
    control = nested.parent / "stepper.control"
    message = {
        "missing": "the state the study's strategy committed last is gone",
        "corrupted": "other bytes than its SHA-256",
        "restore": "could not restore the state it committed .*cannot take it",
        "make": "cannot be made",
    }[broken]
    if broken == "missing":
        state.unlink()
    elif broken == "corrupted":
        state.write_bytes(state.read_bytes().replace(b'"next":', b'"next" :'))
    else:
        control.write_text(json.dumps({broken: second_id}))
    before = committed(output)
    with pytest.raises(OptimizationError, match=message):
        run(problem, output, 2, resume=True)
    # nothing of the tree changed: not the top's ledger, not the first inner study's, whose
    # strategy was restored fine
    assert committed(output) == before
    assert not (output / ".lock").exists()  # nothing held
    if broken in ("restore", "make"):  # what was wrong, put right: the tree goes on
        control.unlink()
        study = run(problem, output, 2, resume=True)
        assert [t.status for t in study.trials] == ["valid", "valid"]


def test_an_inner_study_whose_first_ledger_line_was_cut_short_is_made_again_on_resume(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("optuna")
    simulation.install(monkeypatch)
    output = tmp_path / "s"
    with monkeypatch.context() as patched:
        stop_at_settle(1, 1)(patched)
        with pytest.raises(Stop):
            run(nested, output, 1, seed=1)
    (output / ".lock").unlink(missing_ok=True)
    inner = inner_of(output, 0)
    for path in inner.iterdir():  # as if killed while its ledger's first line was written
        if path.name not in ("study.json",):
            if path.is_dir():
                import shutil

                shutil.rmtree(path)
            else:
                path.unlink()
    (inner / LEDGER_NAME).write_bytes(b'{"seq":0,"event":"stu')
    study = run(nested, output, 1, resume=True)
    assert study.trials[0].status == "valid" and len(study.trials[0].inner.trials) == 3


# --- a resume goes on only with the strategy of every level as it was ---------------------------


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda s: s.update(seed=10), r"optimization\.inner\.strategy: its seed is 9, not 10"),
        (
            lambda s: s["settings"].update(xs=[1.0]),
            r"optimization\.inner\.strategy: its strategy's settings are",
        ),
    ],
)
def test_a_resume_with_another_strategy_below_the_top_is_refused(
    tmp_path: Path,
    nested: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: Callable[[dict[str, Any]], Any],
    message: str,
) -> None:
    problem, output = interrupted(tmp_path, nested, monkeypatch)
    document = yaml.safe_load(problem.read_text())
    change(document["optimization"]["inner"]["strategy"])
    problem.write_text(yaml.safe_dump(document))
    before = committed(output)
    with pytest.raises(OptimizationError, match=message):
        run(problem, output, 2, resume=True)
    assert committed(output) == before


def test_a_resume_after_the_inner_strategys_code_changed_is_refused(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    problem, output = interrupted(tmp_path, nested, monkeypatch)
    code = nested.parent / "stepper.py"
    code.write_text(code.read_text() + "\n# changed\n")
    # refused: by the study, or before it, by what imported the old code in this process
    changed = "the file of the strategy Stepper changed|stepper.py changed since this process"
    with pytest.raises(OptimizationError, match=changed):
        run(problem, output, 2, resume=True)


# --- readers --------------------------------------------------------------------------------------


def test_a_record_of_a_child_strategy_its_level_does_not_give_is_refused_when_read(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("optuna")
    simulation.install(monkeypatch)
    problem = levels(nested, inner={"name": "optuna", "seed": 5}, trials=2)
    output = tmp_path / "s"
    study = run(problem, output, 1, strategy="grid", grid={RADIUS: [200.0]})
    data = json.loads(study.to_json())
    assert StudyResults.from_dict(data).to_dict() == study.to_dict()  # its JSON form whole
    for change, message in (
        (lambda s: s["sampler"].update(seed=1), "is not its level's"),
        (
            lambda s: s["distributions"]["x"]["attributes"].update(high=100.0),
            "not the study's search domains",
        ),
    ):
        broken = json.loads(json.dumps(data))
        change(broken["trials"][0]["inner"]["study"]["strategy"])
        with pytest.raises(OptimizationError, match=message):
            StudyResults.from_dict(broken)


def test_optunas_distributions_are_recomputed_without_optuna_as_optuna_records_them(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("optuna")
    from k4opt.optimization._strategy import distributions

    simulation.install(monkeypatch)
    output = tmp_path / "s"
    study = run(nested, output, 1, seed=1)
    assert study.trials[0].inner is not None
    for read in (study, study.trials[0].inner):
        assert read.document["strategy"]["distributions"] == distributions(read.scope)


def test_a_tree_of_strategies_is_read_explained_and_exported_without_optuna_or_its_code(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("optuna")
    simulation.install(monkeypatch)
    problem = levels(nested, inner=stepper(nested), trials=3)
    output = tmp_path / "s"
    run(problem, output, 1, seed=1)
    study_file = problem.with_name(f"{problem.stem}.study.yaml")
    script = textwrap.dedent(
        f"""
        import importlib.abc, io, json, sys

        class Refuse(importlib.abc.MetaPathFinder):
            def find_spec(self, name, path, target=None):
                if name.split(".")[0] in ("optuna", "stepper"):
                    raise ImportError(f"{{name}} must not be imported")

        sys.meta_path.insert(0, Refuse())
        from k4opt.cli import main
        from k4opt.optimization import StudyResults, load_results, load_study

        load_study({str(study_file)!r})
        results = load_results({str(output)!r})
        StudyResults.from_dict(json.loads(results.to_json()))
        for argv in (["explain", {str(study_file)!r}, "--trials", "2"],
                     ["study", "show", {str(output)!r}],
                     ["study", "export", {str(output)!r}, "--format", "json"]):
            out, err = io.StringIO(), io.StringIO()
            assert main(argv, stdout=out, stderr=err) == 0, err.getvalue()
        assert not [m for m in sys.modules if m.split(".")[0] in ("optuna", "stepper")]
        print("ok")
        """
    )
    environment = os.environ | {"PYTHONPATH": os.pathsep.join(sys.path)}
    done = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, env=environment, check=False
    )
    assert done.returncode == 0 and done.stdout.strip() == "ok", done.stderr


# --- the tree's lifecycle -------------------------------------------------------------------------


def open_ledgers() -> list[str]:
    """The ledgers this process holds open."""
    found = []
    for fd in os.listdir("/proc/self/fd"):
        try:
            target = os.readlink(f"/proc/self/fd/{fd}")
        except OSError:
            continue
        if target.endswith(LEDGER_NAME):
            found.append(target)
    return found


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="needs /proc")
def test_a_resume_that_fails_once_its_tree_is_open_closes_every_ledger(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.execution import EvaluationSession

    problem, output = interrupted(tmp_path, nested, monkeypatch)
    reuse = EvaluationSession.reuse

    def refusing(self: Any, *args: Any, **kwargs: Any) -> Any:
        if kwargs.get("resumed"):  # what an earlier trial read changed since: after the tree
            raise OptimizationError("an input of a stage changed")
        return reuse(self, *args, **kwargs)

    before = open_ledgers()
    with monkeypatch.context() as patched:
        patched.setattr(EvaluationSession, "reuse", refusing)
        with pytest.raises(OptimizationError, match="an input of a stage changed"):
            run(problem, output, 2, resume=True)
    assert open_ledgers() == before  # the top's and both inner studies' closed
    assert [t.status for t in run(problem, output, 2, resume=True).trials] == ["valid", "valid"]


def test_the_records_a_resume_keeps_are_checked_against_each_other_before_anything_is_written(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.optimization import _tree as tree

    problem, output = write_problem(), tmp_path / "s"
    optimize_problem(
        problem, [trade_off()], output, trials=2, strategy="grid", grid={RADIUS: [200.0, 300.0]}
    )
    # as a session killed after both records were published, before the ledger kept them
    events = [json.loads(line) for line in (output / LEDGER_NAME).read_text().splitlines()]
    kept = [e for e in events if e["event"] not in ("recorded", "exhausted")]
    lines = [json.dumps(e | {"seq": seq}, separators=(",", ":")) for seq, e in enumerate(kept)]
    (output / LEDGER_NAME).write_text("\n".join(lines) + "\n")
    checked, real = [], tree.checked_record

    def watched(*args: Any) -> Any:
        checked.append((args[3].number, id(args[4])))
        return real(*args)

    monkeypatch.setattr(tree, "checked_record", watched)
    study = optimize_problem(problem, [trade_off()], output, more=0, resume=True)
    assert [t.status for t in study.trials] == ["valid", "valid"]
    # both checked before the session began, in number order, against one map of what they read
    assert [number for number, _ in checked] == [0, 1] and len({at for _, at in checked}) == 1


def test_inner_studies_that_propose_nothing_do_not_deepen_the_stack_trial_by_trial(
    tmp_path: Path, nested: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # each top trial's inner study ends at once: scheduling the next must not nest a call deeper
    simulation.install(monkeypatch)
    strategy = stepper(nested) | {"settings": {"xs": []}}
    problem = levels(nested, inner=strategy)
    radii = [200.0 + i for i in range(120)]
    depth = len(traceback.extract_stack())
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(depth + 150)  # some 100 more than the 120 trials would have needed
    try:
        study = run(problem, tmp_path / "s", len(radii), strategy="grid", grid={RADIUS: radii})
    finally:
        sys.setrecursionlimit(limit)
    assert [t.status for t in study.trials] == ["unscored"] * len(radii)
