"""A strategy of one's own: a class of the user's code, loaded as ``FILE.py:Class`` and made for a
study with its context and settings, proposes candidates and learns from what they measured; made
again from the study's ledger after an interruption, it is told every call it got before, in the
same order, and goes on where it was. Everything of it a study records is compared on a resume,
nothing that looks like a credential is recorded, and nothing of it is needed to read a study back.
"""

from __future__ import annotations

import io
import json
import os
import signal
import subprocess
import sys
import textwrap
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from k4opt import K4OptError
from k4opt.cli import main
from k4opt.optimization import OptimizationError, load_results, load_strategy
from k4opt.optimization._custom import Custom, differences
from tests.support.evaluators import TRADE_OFF, candidate_check, cell_count, trade_off
from tests.support.in_place import K4OPT
from tests.support.stack import alive, eventually
from tests.support.studies import optimize_problem, write_study
from tests.unit.optimization.conftest import GUN, PROBE, RADIUS, endings, evaluator_from

REPOSITORY = Path(__file__).resolve().parents[3]
COMPASS = REPOSITORY / "examples" / "workspace" / "strategies" / "compass.py"
SETTINGS = REPOSITORY / "examples" / "workspace" / "strategies" / "compass.yaml"
INVALID_BELOW = {"name": "test.trade_off", "version": "1", "settings": {"invalid_below": 250.0}}

RECORDER = """
    import json
    import os

    from k4opt.optimization import EXHAUSTED, WAITING, Proposal

    CALLS = []  # every call of every instance made in this process, as the log holds it


    class Recorder:
        \"\"\"Proposes the radii it is given, at most ``batch`` under way, and writes each call it
        gets to the file PYTEST_STRATEGY_LOG names, if any.\"\"\"

        def __init__(self, study, *, radii, batch=2):
            self.radii, self.batch, self.next, self.open = list(radii), batch, 0, set()
            self.log("made", None, [p.name for p in study.parameters])

        def propose(self, trial):
            if self.next >= len(self.radii):
                return WAITING if self.open else EXHAUSTED
            if len(self.open) >= self.batch:
                return WAITING
            return Proposal({"radius": self.radii[self.next]}, {"index": self.next})

        def proposed(self, trial, proposal):
            self.next = proposal.note["index"] + 1
            self.open.add(trial)
            self.log("proposed", trial, dict(proposal.values))

        def tell(self, trial, feedback):
            self.open.discard(trial)
            assessment = feedback.result.assessment
            self.log(
                "told",
                trial,
                {
                    "status": feedback.status,
                    "values": feedback.values,
                    "feasible": feedback.feasible,
                    "assessed": assessment is not None,
                    "objectives": None if assessment is None or assessment.objectives is None
                    else [o.value for o in assessment.objectives],
                },
            )

        def log(self, kind, trial, data):
            CALLS.append([kind, trial, data])
            if "PYTEST_STRATEGY_LOG" in os.environ:
                with open(os.environ["PYTEST_STRATEGY_LOG"], "a", encoding="utf-8") as log:
                    log.write(json.dumps([kind, trial, data]) + "\\n")
"""

PROMPTED = """
    from pathlib import Path

    from k4opt.optimization import EXHAUSTED, Proposal

    import STEPS as steps


    class Prompted:
        \"\"\"Proposes a radius as long as its prompt is, times ``scale``; when ``edit`` says so, it
        rewrites its prompt or its helper module as a trial ends.\"\"\"

        files = ("prompt",)

        def __init__(self, study, *, prompt, scale=10.0, edit=None):
            self.prompt, self.scale, self.edit = Path(prompt), scale, edit
            self.length = len(self.prompt.read_text())
            self.count = 0

        def propose(self, trial):
            if self.count >= 3:
                return EXHAUSTED
            if self.edit == "propose":  # as it decides
                self.prompt.write_text(self.prompt.read_text() + " and more")
            return Proposal({"radius": steps.STEP + self.length * self.scale + self.count})

        def proposed(self, trial, proposal):
            self.count += 1

        def tell(self, trial, feedback):
            if self.edit == "prompt":
                self.prompt.write_text(self.prompt.read_text() + " and more")
            elif self.edit == "helper":
                helper = Path(__file__).with_name("STEPS.py")
                helper.write_text("STEP = 1.0\\n")
"""


def strategy_file(directory: Path, source: str, name: str = "mine") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}.py"
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return path


def prompted_file(directory: Path, helper: str) -> Path:
    """``PROMPTED`` in ``directory``, its helper module beside it named ``helper`` (a process
    imports one module of a name: each test gives its own)."""
    code = strategy_file(directory, PROMPTED.replace("STEPS", helper), name=f"prompted_{helper}")
    (directory / f"{helper}.py").write_text("STEP = 100.0\n")
    return code


def calls_of(strategy: type) -> list[Any]:
    """Every call the instances of ``strategy`` made in this process got, in order."""
    return sys.modules[strategy.__module__].CALLS  # type: ignore[no-any-return]


def cli(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(list(argv), stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


# --- the example: compass search, as documented -------------------------------------------------


def test_the_compass_search_searches_by_what_it_measured_and_ends_by_itself(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem, output = write_problem(evaluators=[INVALID_BELOW]), tmp_path / "s"
    settings = yaml.safe_load(SETTINGS.read_text())
    study = write_study(problem, strategy=f"{COMPASS}:CompassSearch", settings=settings)
    argv = ("--evaluator", f"test.trade_off={TRADE_OFF}")
    code, _, err = cli("optimize", str(study), *argv, "--trials", "30", "--output", str(output))
    assert code == 0, err
    study = load_results(output)
    assert study.exhausted and len(study.trials) < 30  # it ended by itself
    radii = [t.candidate[RADIUS] for t in study.trials]
    assert len(set(radii)) == len(radii)  # never the same point twice
    # below 250 nothing is measured: never compared, never a center, so it stays above
    assert all(t.status == "invalid" for t in study.trials if t.candidate[RADIUS] < 250)
    best = min(float(t.candidate[RADIUS]) for t in study.trials if t.status == "valid")
    assert 250 <= best < 260
    # what study.json records: the class, its source, its settings; no location
    recorded = json.loads((output / "study.json").read_text())["strategy"]
    assert {k: recorded[k] for k in ("name", "class", "settings", "files")} == {
        "name": "custom",
        "class": "CompassSearch",
        "settings": {"step": 0.25, "min_step": 0.02},
        "files": {},
    }
    assert recorded["source"]["sha256"] and recorded["source"]["executed"] is True
    assert str(REPOSITORY) not in json.dumps(recorded)
    assert study.to_dict()["study"]["strategy"] == recorded  # the JSON form keeps it whole
    code, shown, _ = cli("study", "show", str(output))
    assert code == 0 and "CompassSearch, a strategy of its own (source" in shown
    # kept privately, for a rerun: its file
    (kept,) = (output / "software").glob("software-*.json")
    files = json.loads(kept.read_text())["strategies"]["0"]["files"]
    assert files["compass.py"]["kept"] == recorded["source"]["sha256"]


# --- what it is told, and when ----------------------------------------------------------------


def test_it_is_told_what_was_measured_and_never_a_value_no_evaluation_produced(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem = write_problem(
        evaluators=[
            {"name": "test.trade_off", "version": "1", "settings": {"invalid_below": 200.0}},
            {
                "name": "test.candidate_check",
                "version": "1",
                "settings": {"reject": 300},
                "required": True,  # its check rejects a candidate
            },
        ],
        objectives=[("test.trade_off", "analysis", "a", "minimize")],
        constraints=[
            {
                "stage": "analysis",
                "metric": "a",
                "max": 400,
                "unit": "mm",
                "evaluator": "test.trade_off",
            }
        ],
    )
    recorder = load_strategy(f"{strategy_file(tmp_path / 'code', RECORDER)}:Recorder")
    radii = [150.0, 300.0, 350.0, 500.0, 700.0]  # invalid, rejected, feasible, not, malformed
    optimize_problem(
        problem,
        [trade_off(), candidate_check()],
        tmp_path / "s",
        trials=5,
        strategy=recorder,
        strategy_settings={"radii": radii, "batch": 1},
    )
    told = {trial: data for kind, trial, data in calls_of(recorder) if kind == "told"}
    assert {n: told[n]["status"] for n in told} == {
        0: "invalid",
        1: "rejected",
        2: "valid",
        3: "valid",
        4: "malformed",
    }
    for data in told.values():
        if data["status"] != "valid":
            assert (data["values"], data["feasible"]) == (None, None)
    # an invalid trial has a record, assessed without objectives; the others none
    assert (told[0]["assessed"], told[0]["objectives"]) == (True, None)
    assert told[1]["assessed"] is told[4]["assessed"] is False
    assert tuple(told[2]["values"]) == (350.0,) and told[2]["objectives"] == [350.0]
    assert (told[2]["feasible"], told[3]["feasible"]) == (True, False)
    # the malformed proposal was told kept, as given, before it was told malformed
    assert ["proposed", 4, {RADIUS: 700.0}] in calls_of(recorder)


def test_a_reopened_strategy_is_told_every_call_again_in_order_after_the_study_was_killed(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    marks, log = tmp_path / "marks", tmp_path / "calls.jsonl"
    marks.mkdir()
    problem, output = write_problem(), tmp_path / "s"
    probe = evaluator_from(tmp_path / "evaluators", "probe", PROBE)
    never = str(marks / "never")
    told = {
        "marks": str(marks),
        # trial 1 ends before trial 0, which waits for trial 2 to start; 2 and 3 never end
        "await": {
            "trial-000000": str(marks / "trial-000002.started"),
            "trial-000002": never,
            "trial-000003": never,
        },
    }
    monkeypatch.setenv("PYTEST_K4OPT_PROBE", json.dumps(told))
    monkeypatch.setenv("PYTEST_STRATEGY_LOG", str(log))
    code = strategy_file(tmp_path / "code", RECORDER)
    radii = {"radii": [150.0, 200.0, 250.0, 300.0, 350.0, 400.0]}
    study = write_study(problem, strategy=f"{code}:Recorder", settings=radii)
    probed = f"test.trade_off={tmp_path / 'evaluators' / 'probe.py'}:Probe"
    command = [
        *(*K4OPT, "optimize", str(study)),
        *("--evaluator", probed, "--output", str(output)),
        *("--trials", "6", "--workers", "2"),
    ]
    process = subprocess.Popen(
        command,
        cwd=REPOSITORY,
        env=dict(os.environ),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        assert eventually(lambda: (marks / "trial-000003.started").exists(), timeout=120)
        process.send_signal(signal.SIGKILL)
        process.communicate(timeout=60)
    finally:
        process.kill()
    workers = [int(path.read_text()) for path in marks.glob("*.started")]
    assert all(eventually(lambda pid=pid: not alive(pid)) for pid in workers)
    (output / ".lock").unlink()  # nothing works on the study any more
    live = [json.loads(line) for line in log.read_text().splitlines()]
    assert [(kind, trial) for kind, trial, _ in live] == [
        ("made", None),
        ("proposed", 0),
        ("proposed", 1),
        ("told", 1),  # it ended first
        ("proposed", 2),
        ("told", 0),
        ("proposed", 3),
    ]
    monkeypatch.setenv("PYTEST_K4OPT_PROBE", json.dumps({"marks": str(marks)}))
    report = optimize_problem(
        problem,
        [probe],
        output,
        more=2,
        resume=True,
        workers=2,
        strategy=load_strategy(f"{code}:Recorder"),
        strategy_settings=radii,
    )
    after = [json.loads(line) for line in log.read_text().splitlines()][len(live) :]
    # made again from the ledger: every call it got live, in the same order, and nothing else
    # of the trials the killed session left without a result
    assert after[: len(live)] == live
    again = after[len(live) :]
    # those two are evaluated again under their numbers: each told once, as it ended, with its
    # result, never as interrupted, and never proposed again; then the study goes on
    told = {number: feedback for kind, number, feedback in again if kind == "told"}
    assert sorted(told) == [2, 3, 4, 5] and all(f["status"] == "valid" for f in told.values())
    assert [kind for kind, number, _ in again if number in (2, 3)] == ["told", "told"]
    assert [number for kind, number, _ in again if kind == "proposed"] == [4, 5]
    assert [(t.status, t.recovered) for t in report.trials] == [
        ("valid", False),
        ("valid", False),
        ("valid", True),
        ("valid", True),
        ("valid", False),
        ("valid", False),
    ]
    assert endings(output) == ["recorded"] * 6


# --- settings, files and credentials ----------------------------------------------------------


def test_a_file_a_setting_names_is_identified_by_its_content_and_watched(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    code = prompted_file(tmp_path / "code", "steps_identified")
    monkeypatch.chdir(tmp_path)
    (tmp_path / "prompts").mkdir()
    (tmp_path / "prompts" / "agent.md").write_text("propose wisely")  # 14 characters
    prompted = load_strategy(f"{code}:Prompted")
    problem, output = write_problem(), tmp_path / "s"
    settings = {"prompt": "prompts/agent.md", "scale": 10.0}  # relative to where it runs
    report = optimize_problem(
        problem, [trade_off()], output, trials=3, strategy=prompted, strategy_settings=settings
    )
    assert [t.candidate[RADIUS] for t in report.trials] == [240.0, 241.0, 242.0]
    recorded = json.loads((output / "study.json").read_text())["strategy"]
    assert recorded["settings"] == {"scale": 10.0}  # the file by its content, not where it is
    assert recorded["files"] == {
        "prompt": {"bytes": 14, "sha256": recorded["files"]["prompt"]["sha256"]}
    }
    assert "prompts" not in json.dumps(recorded)
    # another prompt is another study
    (tmp_path / "prompts" / "agent.md").write_text("propose boldly")
    with pytest.raises(OptimizationError, match="its strategy's prompt is not the file the study"):
        optimize_problem(
            problem,
            [trade_off()],
            output,
            more=1,
            resume=True,
            strategy=prompted,
            strategy_settings=settings,
        )


@pytest.mark.parametrize(
    ("edit", "message", "kept"),
    [
        # changed as it was told its first trial: stopped right then, before anything else
        ("prompt", r"asked nothing more: its prompt .* changed since", ["recorded"]),
        ("helper", r"asked nothing more: .*steps_helper.* changed since", ["recorded"]),
        # changed as it proposed: the proposal is not kept
        ("propose", r"proposal for trial 0 is not kept: its prompt .* changed since", []),
    ],
)
def test_a_strategy_whose_code_or_file_changes_during_a_session_is_asked_nothing_more(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    edit: str,
    message: str,
    kept: list[str],
) -> None:
    code = prompted_file(tmp_path / "code", f"steps_{edit}")
    prompt = tmp_path / "prompt.md"
    prompt.write_text("propose wisely")
    prompted = load_strategy(f"{code}:Prompted")
    output = tmp_path / "s"
    with pytest.raises(OptimizationError, match=message):
        optimize_problem(
            write_problem(),
            [trade_off()],
            output,
            trials=3,
            strategy=prompted,
            strategy_settings={"prompt": str(prompt), "edit": edit},
        )
    assert endings(output) == kept  # what it proposed before is kept, nothing after


DEFAULTED = """
    from pathlib import Path

    from k4opt.optimization import EXHAUSTED, Proposal


    class Defaulted:
        files = ("prompt",)

        def __init__(self, study, *, prompt=PROMPT):
            self.text = "" if prompt is None else Path(prompt).read_text()
            self.done = False

        def propose(self, trial):
            return EXHAUSTED if self.done else Proposal({"radius": 300.0})

        def proposed(self, trial, proposal):
            self.done = True

        def tell(self, trial, feedback): ...
"""


KEYWORDS = """
    from pathlib import Path

    from k4opt.optimization import EXHAUSTED, Proposal


    class Keywords:
        files = ("prompt",)

        def __init__(self, study, **settings):  # as a wrapper of another optimizer may
            self.text = Path(settings.get("prompt", "prompt.md")).read_text()

        def propose(self, trial):
            return EXHAUSTED

        def proposed(self, trial, proposal): ...

        def tell(self, trial, feedback): ...
"""


@pytest.mark.parametrize(
    ("source", "name"),
    [
        (DEFAULTED.replace("PROMPT", repr("prompt.md")), "Defaulted"),  # a default reads a file
        (DEFAULTED.replace("PROMPT", "None"), "Defaulted"),  # a default reads none
        (KEYWORDS, "Keywords"),  # no parameter of its own: it reads one all the same
    ],
)
def test_a_file_setting_must_be_given_for_the_study_to_identify_what_it_reads(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    source: str,
    name: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "prompt.md").write_text("propose wisely")
    strategy = load_strategy(f"{strategy_file(tmp_path / 'code', source)}:{name}")
    problem, output = write_problem(), tmp_path / "s"
    message = r"give its file settings prompt in its settings: the file each names, or null"
    with pytest.raises(OptimizationError, match=message):
        optimize_problem(problem, [trade_off()], output, trials=1, strategy=strategy)
    assert not output.exists()
    # given, it is identified; given as null, there is no file to identify
    assert Custom.of(strategy, {"prompt": None}).files == {}
    given = Custom.of(strategy, {"prompt": "prompt.md"})
    assert list(given.record()["files"]) == ["prompt"]
    assert given.files == {"prompt": tmp_path / "prompt.md"}


def test_settings_that_look_like_a_credential_are_refused_before_anything_is_created(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    recorder = load_strategy(f"{strategy_file(tmp_path / 'code', RECORDER)}:Recorder")
    settings = {"radii": [300.0], "api_key": "sk-ant-api03-0123456789abcdef"}
    with pytest.raises(
        OptimizationError, match=r"its setting api_key looks like it holds an API key"
    ):
        optimize_problem(
            write_problem(),
            [trade_off()],
            tmp_path / "s",
            trials=1,
            strategy=recorder,
            strategy_settings=settings,
        )
    assert not (tmp_path / "s").exists()


def test_a_key_rotated_between_two_sessions_does_not_refuse_the_resume(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder = load_strategy(f"{strategy_file(tmp_path / 'code', RECORDER)}:Recorder")
    problem, output, settings = write_problem(), tmp_path / "s", {"radii": [200.0, 300.0]}
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-first-key-0123456789")
    optimize_problem(
        problem, [trade_off()], output, trials=1, strategy=recorder, strategy_settings=settings
    )
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-second-key-9876543210")
    report = optimize_problem(
        problem,
        [trade_off()],
        output,
        more=1,
        resume=True,
        strategy=recorder,
        strategy_settings=settings,
    )
    assert [t.status for t in report.trials] == ["valid", "valid"]
    assert "sk-ant" not in (output / "study.json").read_text()


# --- what is refused ---------------------------------------------------------------------------

BROKEN = """
    from k4opt.optimization import Proposal

    NOT_A_CLASS = 3

    class Half:
        def propose(self, trial):
            return Proposal({"radius": 300.0})

    class Refusing:
        def __init__(self, study):
            raise ValueError("this study is not for me")

        def propose(self, trial): ...

        def proposed(self, trial, proposal): ...

        def tell(self, trial, feedback): ...
"""


@pytest.mark.parametrize(
    ("reference", "message"),
    [
        ("missing.py:Recorder", r"strategy file .*missing\.py does not exist"),
        ("broken.py:Nowhere", r"has no 'Nowhere'"),
        ("broken.py:NOT_A_CLASS", "NOT_A_CLASS is not a class: name the class of a strategy"),
        ("broken.py:Half", r"Half is not a strategy: it has no proposed\(\) method"),
        ("Recorder", r"strategy 'Recorder': expected FILE\.py:Class"),
    ],
)
def test_a_class_that_is_no_strategy_is_refused_as_it_is_loaded(
    tmp_path: Path, reference: str, message: str
) -> None:
    strategy_file(tmp_path, BROKEN, name="broken")
    if ":" in reference:
        reference = f"{tmp_path / reference.partition(':')[0]}:{reference.partition(':')[2]}"
    with pytest.raises(OptimizationError, match=message):
        load_strategy(reference)


def test_what_cannot_run_a_strategy_of_ones_own_is_refused_before_anything_is_created(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    code = strategy_file(tmp_path / "code", RECORDER)
    strategy_file(tmp_path / "code", BROKEN, name="broken")
    recorder = load_strategy(f"{code}:Recorder")
    refusing = load_strategy(f"{tmp_path / 'code' / 'broken.py'}:Refusing")
    problem, output = write_problem(), tmp_path / "s"

    cases: list[tuple[dict[str, Any], str]] = [
        (
            {"strategy": recorder, "strategy_settings": {"radii": [1], "nope": 2}},
            r"cannot be made with the settings \['nope', 'radii'\].*unexpected keyword",
        ),
        ({"strategy": recorder}, r"cannot be made with the settings none.*radii"),
        ({"strategy": refusing}, "could not be made for the study: ValueError: this study is not"),
        ({"strategy": recorder, "strategy_settings": {"radii": [1], "seed": 3}}, "unexpected"),
    ]
    for kwargs, message in cases:
        with pytest.raises(K4OptError, match=message):
            optimize_problem(problem, [trade_off()], output, trials=1, **kwargs)
        assert not output.exists(), kwargs


def test_a_strategy_of_ones_own_searches_its_level_and_a_grid_the_level_below(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.support import simulation

    simulation.install(monkeypatch)
    cells = ("test.cell_count", "simulation", "ecal_barrel.mean_hit_cells", "minimize")
    path = write_problem(
        evaluators=[
            {
                "name": "test.cell_count",
                "version": "1",
                "stage": "simulation",
                "collections": {"hits": "ECalBarrelCollection"},
            },
            {"name": "test.trade_off", "version": "1"},
        ],
        objectives=[cells],
    )
    document = yaml.safe_load(path.read_text())
    document["parameters"][RADIUS]["targets"] = {"geometry": "Study_radius"}
    document["parameters"]["x"] = {
        "type": "continuous",
        "range": [100.0, 600.0],
        "targets": {"evaluators": {"test.trade_off": "x"}},
    }
    simulation = {"executor": "ddsim"}
    gamma = {"generation": GUN | {"particle": "gamma"}, "simulation": simulation}
    document["samples"] = {"gamma": gamma}
    a = {"evaluator": "test.trade_off", "stage": "analysis", "metric": "a", "direction": "minimize"}
    document["optimization"] = {
        "parameters": [RADIUS],
        "inner": {"parameters": ["x"], "objective": a, "strategy": {"name": "grid"}},
    }
    path.write_text(yaml.safe_dump(document))
    recorder = load_strategy(f"{strategy_file(tmp_path / 'code', RECORDER)}:Recorder")
    study = optimize_problem(
        path,
        [cell_count(), trade_off()],
        tmp_path / "s",
        trials=2,
        strategy=recorder,
        strategy_settings={"radii": [300.0, 400.0]},
        grid={"x": [150.0, 250.0]},
        seed=11,
    )
    assert [t.status for t in study.trials] == ["valid", "valid"]
    top = json.loads((tmp_path / "s" / "study.json").read_text())
    assert (top["strategy"]["name"], top["strategy"]["seed"]) == ("custom", 11)
    levels = top["optimization"]
    assert (
        levels["strategy"]["class"] == "Recorder" and levels["inner"]["strategy"]["name"] == "grid"
    )
    for trial in study.trials:  # each inner study a grid of its own level, every point of it
        inner = trial.inner
        assert inner is not None and inner.document["strategy"]["name"] == "grid"
        assert [t.candidate["x"] for t in inner.trials] == [150.0, 250.0]


def test_a_resume_is_given_the_same_strategy_and_settings_or_refused(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    code = strategy_file(tmp_path / "code", RECORDER)
    recorder = load_strategy(f"{code}:Recorder")
    other = strategy_file(tmp_path / "other", RECORDER.replace("CALLS = []", "CALLS = [] # x"))
    changed = load_strategy(f"{other}:Recorder")
    renamed = strategy_file(tmp_path / "renamed", RECORDER.replace("class Recorder", "class Other"))
    problem, output, settings = write_problem(), tmp_path / "s", {"radii": [200.0, 300.0, 400.0]}
    optimize_problem(
        problem, [trade_off()], output, trials=1, strategy=recorder, strategy_settings=settings
    )

    def resume(**kwargs: Any) -> Any:
        return optimize_problem(problem, [trade_off()], output, more=1, resume=True, **kwargs)

    cases: list[tuple[dict[str, Any], str]] = [
        ({"strategy": "optuna"}, "it was made with the strategy Recorder, not optuna"),
        (
            {"strategy": recorder, "strategy_settings": {"radii": [500.0]}},
            r"its strategy's settings are \{'radii': \[200\.0, 300\.0, 400\.0\]\}, not",
        ),
        (
            {"strategy": changed, "strategy_settings": settings},
            "the file of the strategy Recorder changed",
        ),
        (
            {"strategy": load_strategy(f"{renamed}:Other"), "strategy_settings": settings},
            "it was made with the strategy Recorder, not Other",
        ),
    ]
    for kwargs, message in cases:
        with pytest.raises(OptimizationError, match=message):
            resume(**kwargs)
    assert endings(output) == ["recorded"]  # nothing changed
    report = resume(strategy=recorder, strategy_settings=settings)
    assert [t.candidate[RADIUS] for t in report.trials] == [200.0, 300.0]


@pytest.mark.parametrize("where", ["top", "inside"])
def test_a_study_keeps_to_the_modules_its_strategy_imports_from_elsewhere(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    where: str,
) -> None:
    """Run as a program: another process imports the modules as they are by then."""
    monkeypatch.setattr(sys, "path", [*sys.path])
    common = tmp_path / "common"
    common.mkdir()
    step, inner = common / f"step_{where}.py", common / f"inner_{where}.py"
    step.write_text(f"import inner_{where}\n")
    inner.write_text("SIZE = 1\n")
    source = textwrap.dedent(RECORDER)
    top = f"import sys\nsys.path.append({str(common)!r})\n"
    if where == "top":
        top += f"import step_{where}\n"
    else:
        call = "def propose(self, trial):\n"
        assert call in source
        source = source.replace(call, f"{call}        import step_{where}\n")
    code = strategy_file(tmp_path / "code", top + source, f"importing_{where}")
    problem, output = write_problem(), tmp_path / "s"
    settings = {"radii": [200.0, 300.0, 400.0]}

    def run(**kwargs: Any) -> Any:
        strategy = load_strategy(f"{code}:Recorder")
        given: dict[str, Any] = {"strategy": strategy, "strategy_settings": settings}
        return optimize_problem(problem, [trade_off()], output, **given, **kwargs)

    run(trials=1)
    source_ = json.loads((output / "study.json").read_text())["strategy"]["source"]
    assert sorted(source_["elsewhere"]) == [inner.stem, step.stem]
    assert str(tmp_path) not in json.dumps(source_)
    kept = [json.loads(path.read_text()) for path in (output / "software").glob("*.json")]
    modules = [entry["strategies"]["0"]["elsewhere"] for entry in kept if entry.get("strategies")]
    assert modules and all(each[inner.stem]["kept"] for each in modules)
    run(more=1, resume=True)
    inner.write_text("SIZE = 2\n")
    with pytest.raises(OptimizationError, match=f"changed.*{inner.stem}|{inner}.*changed"):
        run(more=1, resume=True)
    for module in (step.stem, inner.stem):  # as a new process
        sys.modules.pop(module, None)
    strategy = load_strategy(f"{code}:Recorder")
    now = Custom.of(strategy, settings)
    recorded = json.loads((output / "study.json").read_text())["strategy"]
    assert differences(recorded, now) == [
        f"the modules the strategy's file imports changed: {inner.stem}"
    ]


@pytest.mark.parametrize(
    "changed",
    [
        {"radii": [200.0, 300.0], "batch": 1.0},  # a float where an integer was
        {"radii": [200.0, 300.0], "batch": True},  # a boolean, which Python takes for 1
        {"radii": [200, 300], "batch": 1},  # integers deep in where floats were
    ],
)
def test_a_resume_with_settings_of_other_json_types_is_refused(
    tmp_path: Path, write_problem: Callable[..., Path], changed: dict[str, Any]
) -> None:
    recorder = load_strategy(f"{strategy_file(tmp_path / 'code', RECORDER)}:Recorder")
    problem, output = write_problem(), tmp_path / "s"
    settings = {"radii": [200.0, 300.0], "batch": 1}
    optimize_problem(
        problem, [trade_off()], output, trials=1, strategy=recorder, strategy_settings=settings
    )
    assert changed == settings  # equal to Python, other JSON: another strategy's settings
    with pytest.raises(OptimizationError, match="its strategy's settings are"):
        optimize_problem(
            problem,
            [trade_off()],
            output,
            more=1,
            resume=True,
            strategy=recorder,
            strategy_settings=changed,
        )
    assert endings(output) == ["recorded"]


def test_a_study_of_the_grid_is_not_resumed_with_a_strategy_of_ones_own(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    optimize_problem(
        problem, [trade_off()], output, trials=1, strategy="grid", grid={RADIUS: [300.0, 400.0]}
    )
    recorder = load_strategy(f"{strategy_file(tmp_path / 'code', RECORDER)}:Recorder")
    with pytest.raises(OptimizationError, match="made with the strategy grid, not one of its own"):
        optimize_problem(
            problem,
            [trade_off()],
            output,
            more=1,
            resume=True,
            strategy=recorder,
            strategy_settings={"radii": [500.0]},
        )


FAILING = """
    from k4opt.optimization import Proposal


    class Failing:
        def __init__(self, study, *, error="ValueError"):
            self.error = error

        def propose(self, trial):
            return Proposal({"radius": 300.0})

        def proposed(self, trial, proposal): ...

        def tell(self, trial, feedback): ...

        @property
        def exhausted(self):
            raise {"ValueError": ValueError, "AttributeError": AttributeError}[self.error](
                "invalid optimizer state"
            )
"""


@pytest.mark.parametrize("error", ["ValueError", "AttributeError"])
def test_a_strategy_that_cannot_say_whether_it_is_exhausted_stops_the_study(
    tmp_path: Path, write_problem: Callable[..., Path], error: str
) -> None:
    failing = load_strategy(f"{strategy_file(tmp_path / 'code', FAILING)}:Failing")
    message = rf"could not say whether it is exhausted: {error}: invalid optimizer state"
    with pytest.raises(OptimizationError, match=message):  # an error, not "nothing said"
        optimize_problem(
            write_problem(),
            [trade_off()],
            tmp_path / "s",
            trials=2,
            strategy=failing,
            strategy_settings={"error": error},
        )


STOPPING = """
    from k4opt.optimization import EXHAUSTED, Proposal


    class Stopping:
        \"\"\"Proposes one radius, and is done once it learnt how that trial ended.\"\"\"

        def __init__(self, study):
            self.exhausted = False
            self.asked = False

        def propose(self, trial):
            if self.asked:
                return EXHAUSTED
            return Proposal({"radius": 300.0})

        def proposed(self, trial, proposal):
            self.asked = True

        def tell(self, trial, feedback):
            self.exhausted = feedback.status == "valid"  # good enough: the search ends
"""


def test_a_search_that_ends_with_its_last_result_is_kept_exhausted(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    stopping = load_strategy(f"{strategy_file(tmp_path / 'code', STOPPING)}:Stopping")
    problem, output = write_problem(), tmp_path / "s"
    # its one trial is all the session asks for: it is never asked again, yet ended its search
    report = optimize_problem(problem, [trade_off()], output, trials=1, strategy=stopping)
    assert report.exhausted and load_results(output).exhausted
    events = [
        json.loads(line)["event"] for line in (output / "trials.jsonl").read_text().splitlines()
    ]
    assert events[-2:] == ["recorded", "exhausted"]
    resumed = optimize_problem(
        problem, [trade_off()], output, more=1, resume=True, strategy=stopping
    )
    assert resumed.exhausted and len(resumed.trials) == 1  # nothing more is proposed


READING = """
    from pathlib import Path

    from k4opt.optimization import EXHAUSTED, Proposal


    class Reading:
        \"\"\"Proposes one radius, and reads its prompt as it learns how the trial ended: the
        prompt says whether the search is done.\"\"\"

        files = ("prompt",)

        def __init__(self, study, *, prompt):
            self.prompt, self.asked, self.exhausted = Path(prompt), False, False

        def propose(self, trial):
            return EXHAUSTED if self.asked else Proposal({"radius": 300.0})

        def proposed(self, trial, proposal):
            self.asked = True

        def tell(self, trial, feedback):
            self.exhausted = "stop" in self.prompt.read_text()
"""

EDITING = """
    import os
    from pathlib import Path

    from k4opt.evaluation import Evaluator


    class Probe(Evaluator):
        \"\"\"test.trade_off, which rewrites the file PYTEST_EDITED names as it evaluates.\"\"\"

        name, version = "test.trade_off", "1"
        settings = {"x": float}
        metrics = {("analysis", "a"): "mm", ("analysis", "b"): "1/mm"}

        def evaluate(self, request):
            Path(os.environ["PYTEST_EDITED"]).write_text("go on, then stop")
            x = request.settings["x"]
            return {("analysis", "a"): x, ("analysis", "b"): 1 / x}
"""


def test_a_strategy_told_a_trial_after_its_prompt_changed_is_asked_nothing_more(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    prompt = tmp_path / "prompt.md"
    prompt.write_text("go on")
    monkeypatch.setenv("PYTEST_EDITED", str(prompt))  # edited while the trial runs
    reading = load_strategy(f"{strategy_file(tmp_path / 'code', READING)}:Reading")
    editing = evaluator_from(tmp_path / "evaluators", "editing", EDITING)
    problem, output = write_problem(), tmp_path / "s"
    settings = {"prompt": str(prompt)}
    with pytest.raises(OptimizationError, match=r"asked nothing more: its prompt .* changed since"):
        optimize_problem(
            problem, [editing], output, trials=1, strategy=reading, strategy_settings=settings
        )
    # the trial is kept as it ended; that the search ended, decided from another prompt, is not
    assert endings(output) == ["recorded"]
    events = [
        json.loads(line)["event"] for line in (output / "trials.jsonl").read_text().splitlines()
    ]
    assert "exhausted" not in events and not load_results(output).exhausted
    # with the prompt the study was made with, a resume goes on from the trial
    prompt.write_text("go on")
    resumed = optimize_problem(
        problem,
        [editing],
        output,
        more=0,
        resume=True,
        strategy=reading,
        strategy_settings=settings,
    )
    assert [t.status for t in resumed.trials] == ["valid"] and not resumed.exhausted


# --- reading back ------------------------------------------------------------------------------


def test_a_study_reads_back_without_its_strategy(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    code = strategy_file(tmp_path / "code", RECORDER, name="vanishing")
    recorder = load_strategy(f"{code}:Recorder")
    output = tmp_path / "s"
    optimize_problem(
        write_problem(),
        [trade_off()],
        output,
        trials=2,
        strategy=recorder,
        strategy_settings={"radii": [200.0, 300.0]},
    )
    code.rename(tmp_path / "gone.py")  # the strategy is nowhere any more
    script = textwrap.dedent(
        f"""
        import json, sys
        from k4opt.optimization import load_results
        study = load_results({str(output)!r})
        print(json.dumps([len(study.trials), study.to_dict()["study"]["strategy"]["class"]]))
        assert not [name for name in sys.modules if name.startswith("k4opt_user_")]
        """
    )
    found = subprocess.run(
        [sys.executable, "-c", script], cwd=tmp_path, capture_output=True, text=True, check=False
    )
    assert found.returncode == 0, found.stderr
    assert json.loads(found.stdout) == [2, "Recorder"]
    code, out, _ = cli("study", "export", str(output), "--format", "json")
    assert code == 0 and json.loads(out)["study"]["strategy"]["name"] == "custom"


def test_custom_strategy_construction_is_checked_for_its_kind(tmp_path: Path) -> None:
    recorder = load_strategy(f"{strategy_file(tmp_path / 'code', RECORDER)}:Recorder")
    custom = Custom.of(recorder, {"radii": [1]})
    assert custom.name == "Recorder" and dict(custom.settings) == {"radii": (1,)}
    assert custom.changed() == [] and custom.files == {}
