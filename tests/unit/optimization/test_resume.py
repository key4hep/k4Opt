"""Resuming a study: what it continues with, what makes it refuse, and the trials an interrupted
session left behind."""

from __future__ import annotations

import hashlib
import importlib
import importlib.abc
import importlib.util
import json
import os
import re
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

pytest.importorskip("optuna")

import optuna

from k4opt.evaluation import load_evaluator
from k4opt.execution import ProvenanceError
from k4opt.optimization import About, OptimizationError, _trials, load_results
from k4opt.optimization._ledger import LEDGER_NAME, LedgerWriter
from k4opt.optimization._study import check_record
from k4opt.optimization.about import correct
from k4opt.usercode import source_of
from tests.support import simulation
from tests.support.common import git, git_checkout, requires_git, tree_digest
from tests.support.evaluators import TRADE_OFF, cell_count, toy_significance, trade_off, yields
from tests.support.geometry import MINI_GEO
from tests.support.imports import FromFile
from tests.support.problems import add_targets
from tests.support.software import VIEW, lcg_view, republish
from tests.support.studies import budget, optimize_problem
from tests.support.tracing import needs_tracing
from tests.unit.optimization.conftest import (
    RADIUS,
    TRADE,
    Log,
    Told,
    endings,
    evaluator_from,
    ledger,
    left_running,
    problem_document,
    summary,
)


def run(problem: Path, output: Path, trials: int, **kwargs: Any) -> Any:
    evaluators = kwargs.pop("evaluators", None) or [trade_off()]
    return optimize_problem(
        problem, evaluators, output, **budget(trials, kwargs.get("resume", False)), **kwargs
    )


def test_a_resumed_study_continues_with_new_proposals_and_keeps_its_trials(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    first = run(problem, output, 3, seed=11)
    before = {p.name: tree_digest(p) for p in output.glob("trial-*")}
    resumed = run(problem, output, 2, resume=True)
    assert [t.number for t in resumed.trials] == [0, 1, 2, 3, 4]
    assert {p.name: tree_digest(p) for p in output.glob("trial-*") if p.name in before} == before
    # the resumed session does not replay the first one's proposals
    assert resumed.trials[3].candidate != first.trials[0].candidate
    # and proposes what the study would have if it had not stopped
    whole = run(problem, tmp_path / "whole", 5, seed=11)
    assert [t.candidate for t in resumed.trials] == [t.candidate for t in whole.trials]
    assert resumed.id == first.id and resumed.name == first.name
    # the same study, started again by itself, is another one
    assert run(problem, tmp_path / "again", 1, seed=11).id != first.id


def _edit(path: Path, change: Callable[[dict[str, Any]], None]) -> None:
    data = yaml.safe_load(path.read_text())
    change(data)
    path.write_text(yaml.safe_dump(data))


PROBLEM_CHANGES: dict[str, tuple[Callable[[dict[str, Any]], None], str]] = {
    "range": (
        lambda d: d["parameters"][RADIUS].update(range=[100.0, 500.0]),
        r"the study's search domains changed \(parameters\.[^:]*range: \[[^]]*\] before, "
        r"\[100\.0, 500\.0\] now\).*--reuse",
    ),
    "direction": (
        lambda d: d["objectives"][0].update(direction="maximize"),
        r"objectives changed \(objectives\[0\]\.direction: 'minimize' before, 'maximize' now\)",
    ),
    "limit": (
        lambda d: d.update(constraints=[{"metric": "a", "max": 9, "unit": "mm"}]),
        r"the study's constraints changed \(constraints: .* before, .* now\)",
    ),
    "settings": (
        lambda d: d["evaluators"][0].update(settings={"invalid_below": 1}),
        "evaluators changed",
    ),
}


def test_a_study_does_not_resume_with_its_parameters_in_another_order(tmp_path: Path) -> None:
    # candidates, the sampler and evaluators (test.trade_off reads the first value) follow it
    document = problem_document()
    document["parameters"]["world"] = {
        "targets": {"geometry": "Study_layers"},
        "type": "continuous",
        "range": [1.0, 2.0],
    }
    problem, output = tmp_path / "problem.yaml", tmp_path / "s"
    problem.write_text(yaml.safe_dump(document, sort_keys=False))
    run(problem, output, 1, seed=1)
    document["parameters"] = dict(reversed(document["parameters"].items()))
    problem.write_text(yaml.safe_dump(document, sort_keys=False))
    with pytest.raises(OptimizationError, match="the problem's parameters changed"):
        run(problem, output, 1, resume=True)


@pytest.mark.parametrize("change", sorted(PROBLEM_CHANGES))
def test_a_study_does_not_resume_with_another_problem(
    tmp_path: Path, write_problem: Callable[..., Path], change: str
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, 2, seed=1)
    before = tree_digest(output)
    edit, message = PROBLEM_CHANGES[change]
    _edit(problem, edit)
    with pytest.raises(OptimizationError, match=f"cannot resume trade-.*{message}"):
        run(problem, output, 1, resume=True)
    assert tree_digest(output) == before  # nothing changed, no lock left


def two_bindings(write_problem: Callable[..., Path]) -> Path:
    """``test.trade_off`` bound twice: as itself, and as ``strict``, which is invalid below 250
    mm, with an objective on the ``a`` of each."""
    strict = TRADE | {"as": "strict", "settings": {"invalid_below": 250.0}}
    return write_problem(
        evaluators=[TRADE, strict],
        objectives=[
            ("test.trade_off", "a", "minimize"),
            ("strict", "a", "maximize"),
        ],
    )


def _renamed(data: dict[str, Any]) -> None:
    """The second binding, the objective on it and the setting the parameter sets in it, under
    another name."""
    data["evaluators"][1]["as"] = "lenient"
    data["objectives"][1]["evaluator"] = "lenient"
    bindings = data["parameters"][RADIUS]["targets"]["evaluators"]
    bindings["lenient"] = bindings.pop("strict")


BINDING_CHANGES: dict[str, Callable[[dict[str, Any]], None]] = {
    "settings": lambda d: d["evaluators"][1]["settings"].update(invalid_below=300.0),
    "name": _renamed,
}


def test_a_study_of_two_bindings_of_one_implementation_resumes(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem, output = two_bindings(write_problem), tmp_path / "s"
    run(problem, output, 2, seed=3)
    resumed = run(problem, output, 1, resume=True)
    assert len(resumed.trials) == 3
    assert tuple(o.label for o in resumed.study.objectives) == (
        "test.trade_off/a",
        "strict/a",
    )
    study = json.loads((output / "study.json").read_text())
    # one code, bound twice: recorded for each binding, alike
    assert list(study["implementations"]) == ["test.trade_off", "strict"]
    assert study["implementations"]["strict"] == study["implementations"]["test.trade_off"]
    record = summary(output, 0)
    assert list(record["evaluations"]) == ["test.trade_off", "strict"]
    assert record["evaluations"]["strict"]["settings"]["used"]["invalid_below"] == 250.0


def test_two_classes_that_declare_the_same_name_and_version_are_kept_apart(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    """Two bindings, each of a class of its own that declares ``test.trade_off`` version 1: the
    study and its records keep the two apart by binding and class, never merged by what they
    declare, and a resume with the classes swapped is refused."""
    twin_file = tmp_path / "twin.py"
    twin_file.write_text(
        "from tests.support.trade_off import TradeOff\n\n\nclass Twin(TradeOff):\n"
        '    """The same declaration, another class."""\n'
    )
    original, twin = trade_off(), load_evaluator(f"{twin_file}:Twin")
    assert (twin.name, twin.version) == (original.name, original.version)
    problem, output = two_bindings(write_problem), tmp_path / "s"
    run(problem, output, 1, seed=3, evaluators={"test.trade_off": original, "strict": twin})
    study = json.loads((output / "study.json").read_text())
    implementations = study["implementations"]
    assert [(b, i["name"], i["class"]) for b, i in implementations.items()] == [
        ("test.trade_off", "test.trade_off", "TradeOff"),
        ("strict", "test.trade_off", "Twin"),
    ]
    assert summary(output, 0)["implementations"] == implementations
    before = tree_digest(output)
    swapped = {"test.trade_off": twin, "strict": original}
    with pytest.raises(OptimizationError, match="cannot resume"):
        run(problem, output, 1, resume=True, evaluators=swapped)
    assert tree_digest(output) == before


@pytest.mark.parametrize("change", sorted(BINDING_CHANGES))
def test_a_study_does_not_resume_when_one_binding_changes(
    tmp_path: Path, write_problem: Callable[..., Path], change: str
) -> None:
    problem, output = two_bindings(write_problem), tmp_path / "s"
    run(problem, output, 1, seed=3)
    before = tree_digest(output)
    _edit(problem, BINDING_CHANGES[change])
    with pytest.raises(OptimizationError, match=r"cannot resume trade-.*evaluators.* changed"):
        run(problem, output, 1, resume=True)
    assert tree_digest(output) == before


def test_a_problem_that_only_has_another_name_resumes(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, 1, seed=1)
    _edit(problem, lambda d: d.update(name="renamed"))
    assert len(run(problem, output, 1, resume=True).trials) == 2


def test_a_problem_that_only_has_other_titles_resumes(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, 1, seed=1)

    def titled(document: dict[str, Any]) -> None:
        document["parameters"][RADIUS]["title"] = "Inner radius"
        document["objectives"][0]["title"] = "First"

    _edit(problem, titled)
    resumed = run(problem, output, 1, resume=True)
    assert len(resumed.trials) == 2
    # the study's own titles, as study.json records them: what load_study reads back too
    assert resumed.problem == load_results(output).problem
    assert resumed.problem.parameters[0].title is None


def test_a_study_that_only_says_something_else_of_itself_resumes(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    _edit(problem, lambda d: d.update(about={"title": "First"}))
    run(problem, output, 1, seed=1)
    _edit(problem, lambda d: d.update(about={"title": "Second", "authors": ["Ada Example"]}))
    said: list[str] = []
    assert len(run(problem, output, 1, resume=True, warn=said.append).trials) == 2
    about = load_results(output).about
    assert about is not None and (about.title, about.authors) == ("First", ())  # as it was made
    notices = [message for message in said if "--about" in message]
    assert notices == [
        "the title, authors in the study file changed; to use what it says now, publish the study "
        f"with --about {problem.with_name(f'{problem.stem}.study.yaml')}"
    ]
    # what was corrected is what counts from then on: nothing is left to say
    correct(output, About("Second", "What does it ask?", ("tests",), ("Ada Example",)))
    said.clear()
    run(problem, output, 1, resume=True, warn=said.append)
    assert not [message for message in said if "--about" in message]


def test_a_study_resumes_only_with_the_files_its_geometry_reads_outside_its_root(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    # the mini geometry includes ${DD4hepINSTALL}/DDDetectors/compact/detector_types.xml
    types = tmp_path / "dd4hep" / "DDDetectors" / "compact" / "detector_types.xml"
    types.parent.mkdir(parents=True)
    types.write_text("<define/>")
    monkeypatch.setenv("DD4hepINSTALL", str(tmp_path / "dd4hep"))
    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, 1, seed=1)
    assert len(run(problem, output, 1, resume=True).trials) == 2
    types.write_text("<define>edited</define>")
    before = tree_digest(output)
    message = (
        r"cannot resume trade-.*the geometry's reference \$\{DD4hepINSTALL\}/DDDetectors/compact/"
        r"detector_types\.xml does not read the files the study read"
    )
    with pytest.raises(OptimizationError, match=message):
        run(problem, output, 1, resume=True)
    assert tree_digest(output) == before


def test_a_file_only_candidates_name_reads_alike_in_every_trial_of_a_study(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    model = tmp_path / "cad" / "b.stl"
    model.parent.mkdir()
    model.write_text("solid b")
    monkeypatch.setenv("CAD", str(model.parent))
    problem, output = write_problem(), tmp_path / "s"
    support = {
        "targets": {"geometry": "InnerTrackerSupportCAD.shape.ref"},  # cad/support.stl
        "type": "categorical",
        "choices": ["${CAD}/b.stl"],
    }
    _edit(problem, lambda d: d["parameters"].update(support=support))
    run(problem, output, 2, seed=1)
    read = {"path": str(model), "sha256": hashlib.sha256(b"solid b").hexdigest()}
    for number in (0, 1):
        geometry = summary(output, number)["geometry"]
        assert geometry["candidate_externals"] == {"${CAD}/b.stl": read}
        assert "${CAD}/b.stl" not in geometry["externals"]  # not in the unmodified geometry
    model.write_text("solid other")  # between two sessions, which the study identity cannot see
    # the session holds what the study's records read: refused before the candidate's stages ran
    message = (
        r"trial 2 stops the study.*\$\{CAD\}/b\.stl does not read the files it read for an "
        "earlier candidate"
    )
    with pytest.raises(OptimizationError, match=message):
        run(problem, output, 1, resume=True)
    assert endings(output)[2] == "error"
    model.write_text("solid b")  # the file the study read is back
    assert len(run(problem, output, 1, resume=True).trials) == 4


def test_a_file_below_the_root_only_candidates_reach_is_alike_in_every_trial_of_a_study(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    geo = tmp_path / "geo"
    shutil.copytree(MINI_GEO, geo)
    monkeypatch.setenv("K4GEO", str(geo))
    model = geo / "compact" / "det_v1" / "cad" / "alternative.stl"
    model.write_text("solid alternative")
    problem, output = write_problem(), tmp_path / "s"
    support = {
        "targets": {"geometry": "InnerTrackerSupportCAD.shape.ref"},  # cad/support.stl
        "type": "categorical",
        "choices": ["cad/alternative.stl"],
    }
    _edit(problem, lambda d: d["parameters"].update(support=support))
    run(problem, output, 2, seed=1)
    sha256 = hashlib.sha256(b"solid alternative").hexdigest()
    for number in (0, 1):  # not in the unmodified geometry: what each candidate copied
        candidate = summary(output, number)["geometry"]["candidate_files"]
        assert candidate == {"compact/det_v1/cad/alternative.stl": sha256}
    model.write_text("solid other")  # between two sessions, which the study identity cannot see
    before = tree_digest(output)
    message = r"cad/alternative\.stl, which the candidate of trial-000000 read, changed since"
    with pytest.raises(ProvenanceError, match=message):
        run(problem, output, 1, resume=True)
    assert tree_digest(output) == before  # refused before anything was written
    model.write_text("solid alternative")  # the file the study read is back
    assert len(run(problem, output, 1, resume=True).trials) == 3


def test_a_record_whose_candidate_copied_another_file_below_the_root_is_refused(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    geo = tmp_path / "geo"
    shutil.copytree(MINI_GEO, geo)
    monkeypatch.setenv("K4GEO", str(geo))
    (geo / "compact" / "det_v1" / "cad" / "alternative.stl").write_text("solid alternative")
    problem, output = write_problem(), tmp_path / "s"
    support = {
        "targets": {"geometry": "InnerTrackerSupportCAD.shape.ref"},
        "type": "categorical",
        "choices": ["cad/alternative.stl"],
    }
    _edit(problem, lambda d: d["parameters"].update(support=support))
    run(problem, output, 2, seed=1)
    path = output / "trial-000001" / "summary.json"
    data = json.loads(path.read_text())
    data["geometry"]["candidate_files"]["compact/det_v1/cad/alternative.stl"] = "0" * 64
    path.write_text(json.dumps(data))
    message = r"trial 1: .*cad/alternative\.stl is another file than for trial 0"
    with pytest.raises(OptimizationError, match=message):
        load_results(output)


def _copy_evaluator(directory: Path, comment: str = "") -> Any:
    source = Path(TRADE_OFF.partition(":")[0])
    directory.mkdir(parents=True)
    copy = directory / "trade_off.py"
    copy.write_text(source.read_text() + comment)
    return load_evaluator(f"{copy}:TradeOff")


def test_the_words_of_an_evaluator_are_recorded_and_free_to_change(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    evaluator, words = _copy_evaluator(tmp_path / "a"), tmp_path / "a" / "trade_off.md"
    words.write_text("---\ntitle: A trade-off\nmetrics: {width_of_it: How sharp}\n---\nOne sum.\n")
    log = Log()
    run(problem, output, 1, seed=1, evaluators=[evaluator], **log.kwargs())
    assert "trade_off.md, line 3: TradeOff has no metric 'width_of_it'" in "\n".join(log.warnings)
    recorded = (output / "study.json").read_bytes()
    said = json.loads(recorded)["implementations"]["test.trade_off"]["description"]
    assert said == {"title": "A trade-off", "summary": "One sum.", "metrics": {}}
    for number, text in enumerate(("Other words.", "---\n[\n---\n", None), start=2):
        words.unlink() if text is None else words.write_text(text)
        assert len(run(problem, output, 1, resume=True, evaluators=[evaluator]).trials) == number
        assert (output / "study.json").read_bytes() == recorded


def test_a_study_does_not_resume_with_other_evaluator_code(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, 1, seed=1, evaluators=[_copy_evaluator(tmp_path / "a")])
    edited = _copy_evaluator(tmp_path / "b", "# a helper changed\n")
    with pytest.raises(
        OptimizationError, match=r"evaluator 'test\.trade_off': .*trade_off\.py changed"
    ):
        run(problem, output, 1, resume=True, evaluators=[edited])


def test_a_study_does_not_resume_with_another_module_its_evaluator_imports(
    tmp_path: Path, write_problem: Callable[..., Path], request: pytest.FixtureRequest
) -> None:
    source = Path(TRADE_OFF.partition(":")[0])
    helper = "corrections_of_resume"
    request.addfinalizer(lambda: sys.modules.pop(helper, None))
    (tmp_path / "evaluators").mkdir()
    (tmp_path / "evaluators" / f"{helper}.py").write_text("scale = 1.0\n")
    copy = tmp_path / "evaluators" / "trade_off.py"
    copy.write_text(f"import {helper}\n" + source.read_text())
    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, 1, seed=1, evaluators=[load_evaluator(f"{copy}:TradeOff")])
    (tmp_path / "evaluators" / f"{helper}.py").write_text("scale = 2.0\n")
    # a new process loads it anew; here, a copy of it that Python has not imported yet
    del sys.modules[helper]
    again = tmp_path / "evaluators" / "trade_off_again.py"
    again.write_bytes(copy.read_bytes())
    edited = load_evaluator(f"{again}:TradeOff")
    with pytest.raises(
        OptimizationError,
        match=rf"evaluator 'test\.trade_off': the modules .*trade_off_again\.py imports changed: "
        rf"{helper}\.py",
    ):
        run(problem, output, 1, resume=True, evaluators=[edited])


def test_a_module_its_evaluator_imports_that_changes_during_a_study_stops_it(
    tmp_path: Path, write_problem: Callable[..., Path], request: pytest.FixtureRequest
) -> None:
    # one imported only when the evaluator runs would run the new code under the old identity
    helper = "edited_during_study"
    request.addfinalizer(lambda: sys.modules.pop(helper, None))
    (tmp_path / "evaluators").mkdir()
    (tmp_path / "evaluators" / f"{helper}.py").write_text("scale = 1.0\n")
    copy = tmp_path / "evaluators" / "trade_off.py"
    copy.write_text(f"import {helper}\n" + Path(TRADE_OFF.partition(":")[0]).read_text())

    def change(trial: Any) -> None:  # after the first trial, while the study runs
        (tmp_path / "evaluators" / f"{helper}.py").write_text("scale = 2.0\n")

    with pytest.raises(
        OptimizationError,
        match=rf"trial 1 stops the study.*{helper}\.py changed after the session loaded it",
    ):
        run(
            write_problem(),
            tmp_path / "s",
            3,
            seed=1,
            evaluators=[load_evaluator(f"{copy}:TradeOff")],
            progress=change,
        )


def test_a_study_does_not_resume_with_another_file_that_re_exports_its_evaluator(
    tmp_path: Path, write_problem: Callable[..., Path], request: pytest.FixtureRequest
) -> None:
    helper = "trade_off_defined_here"
    request.addfinalizer(lambda: sys.modules.pop(helper, None))
    (tmp_path / "evaluators").mkdir()
    (tmp_path / "evaluators" / f"{helper}.py").write_bytes(
        Path(TRADE_OFF.partition(":")[0]).read_bytes()
    )

    def wrapper(name: str, scale: int) -> Any:
        path = tmp_path / "evaluators" / f"{name}.py"
        path.write_text(f"from {helper} import TradeOff\n\nTradeOff.scale = {scale}\n")
        return load_evaluator(f"{path}:TradeOff")

    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, 1, seed=1, evaluators=[wrapper("wrapper", 2)])
    with pytest.raises(
        OptimizationError, match=r"evaluator 'test\.trade_off': .*wrapper_again\.py changed"
    ):
        run(problem, output, 1, resume=True, evaluators=[wrapper("wrapper_again", 3)])


def test_a_study_does_not_resume_with_another_module_that_re_exports_its_evaluator(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> None:
    implementation, wrapper = "trade_off_implemented", "trade_off_wrapper"
    request.addfinalizer(lambda: [sys.modules.pop(n, None) for n in (implementation, wrapper)])
    (tmp_path / f"{implementation}.py").write_bytes(Path(TRADE_OFF.partition(":")[0]).read_bytes())
    monkeypatch.syspath_prepend(str(tmp_path))

    def wrapped(scale: int) -> Any:  # as a new process loads the module the file holds now
        sys.modules.pop(wrapper, None)
        (tmp_path / f"{wrapper}.py").write_text(
            f"from {implementation} import TradeOff\n\nTradeOff.scale = {scale}\n"
        )
        return load_evaluator(f"{wrapper}:TradeOff")

    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, 1, seed=1, evaluators=[wrapped(2)])
    with pytest.raises(
        OptimizationError, match=rf"evaluator 'test\.trade_off': .*{wrapper}\.py changed"
    ):
        run(problem, output, 1, resume=True, evaluators=[wrapped(3)])


def test_a_study_stops_when_another_file_that_changes_its_evaluator_class_is_loaded(
    tmp_path: Path, write_problem: Callable[..., Path], request: pytest.FixtureRequest
) -> None:
    # both files give one class, which the second changes under the study's feet
    implementation = "trade_off_shared"
    request.addfinalizer(lambda: sys.modules.pop(implementation, None))
    (tmp_path / f"{implementation}.py").write_bytes(Path(TRADE_OFF.partition(":")[0]).read_bytes())
    for name, scale in (("wrapper_a", 2), ("wrapper_b", 3)):
        (tmp_path / f"{name}.py").write_text(
            f"from {implementation} import TradeOff\n\nTradeOff.scale = {scale}\n"
        )

    def load_b(trial: Any) -> None:  # after the first trial, while the study runs
        load_evaluator(f"{tmp_path / 'wrapper_b.py'}:TradeOff")

    with pytest.raises(
        OptimizationError,
        match=r"trial 1 stops the study.*its class was loaded again in this process, through "
        r".*wrapper_b\.py:TradeOff",
    ):
        run(
            write_problem(),
            tmp_path / "s",
            3,
            seed=1,
            evaluators=[load_evaluator(f"{tmp_path / 'wrapper_a.py'}:TradeOff")],
            progress=load_b,
        )


def test_a_study_refuses_an_evaluator_whose_executed_code_is_not_known(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> None:
    module = "trade_off_hooked"
    request.addfinalizer(lambda: sys.modules.pop(module, None))
    file = tmp_path / f"{module}.py"
    file.write_bytes(Path(TRADE_OFF.partition(":")[0]).read_bytes())
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(sys, "meta_path", [FromFile(module, file), *sys.meta_path])
    evaluator = load_evaluator(f"{module}:TradeOff")
    source = source_of(evaluator)
    assert source["sha256"] is not None and source["executed"] is False
    with pytest.raises(OptimizationError, match="the code it runs is not known to be the source"):
        run(write_problem(), tmp_path / "s", 1, seed=1, evaluators=[evaluator])
    assert not (tmp_path / "s").exists()


def test_a_study_stops_when_its_evaluator_module_is_reloaded(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> None:
    module = "trade_off_reloaded"
    request.addfinalizer(lambda: sys.modules.pop(module, None))
    file = tmp_path / f"{module}.py"
    file.write_text("SCALE = 2\n" + Path(TRADE_OFF.partition(":")[0]).read_text())
    monkeypatch.syspath_prepend(str(tmp_path))

    def reload(trial: Any) -> None:  # after the first trial, while the study runs
        file.write_text(file.read_text().replace("SCALE = 2", "SCALE = 31"))
        importlib.reload(sys.modules[module])

    with pytest.raises(
        OptimizationError, match=rf"trial 1 stops the study.*{module}\.py \(reloaded\) changed"
    ):
        run(
            write_problem(),
            tmp_path / "s",
            3,
            seed=1,
            evaluators=[load_evaluator(f"{module}:TradeOff")],
            progress=reload,
        )


UNITS = """
    import os
    from k4opt.evaluation import Evaluator, Events, Results

    class Probe(Evaluator):
        name, version = "test.trade_off", "1"
        x: float  # the candidate's value, which it sets
        # the same code, configured where it is imported to report in another unit
        metrics = {
            "a": os.environ.get("PYTEST_K4OPT_UNIT", "mm"),
            "b": "1/mm",
        }

        def evaluate(self):
            x = self.x
            return {"a": x, "b": 1 / x}
"""


def test_a_study_does_not_resume_with_metrics_in_other_units(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, 1, seed=1, evaluators=[evaluator_from(tmp_path / "e", "units", UNITS)])
    monkeypatch.setenv("PYTEST_K4OPT_UNIT", "cm")
    other = evaluator_from(tmp_path / "f", "units", UNITS)  # the same bytes, imported again
    with pytest.raises(OptimizationError, match=r"declares other metrics or units: .*'cm'"):
        run(problem, output, 1, resume=True, evaluators=[other])


ARTIFACTS = """
    import os
    from k4opt.evaluation import Evaluator, Events, Result, Results

    class Probe(Evaluator):
        name, version = "test.trade_off", "1"
        x: float  # the candidate's value, which it sets
        metrics = {"a": "mm", "b": "1/mm"}
        # the same code, configured where it is imported to name its file otherwise
        artifacts = (os.environ.get("PYTEST_K4OPT_ARTIFACT", "plot"),)

        def evaluate(self):
            x = self.x
            (name,) = self.artifacts
            path = self.workdir / "plot.txt"
            path.write_text(f"{x} {1 / x}")
            return Result({"a": x, "b": 1 / x}, artifacts={name: path})
"""


def test_a_study_does_not_resume_with_other_artifacts_declared(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    source = ARTIFACTS
    run(problem, output, 1, seed=1, evaluators=[evaluator_from(tmp_path / "e", "named", source)])
    assert summary(output, 0)["implementations"]["test.trade_off"]["artifacts"] == ["plot"]
    monkeypatch.setenv("PYTEST_K4OPT_ARTIFACT", "figure")
    other = evaluator_from(tmp_path / "f", "named", source)  # the same bytes, imported again
    with pytest.raises(OptimizationError, match=r"declares other artifacts: \['figure'\]"):
        run(problem, output, 1, resume=True, evaluators=[other])


@needs_tracing
def test_location_is_not_identity(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    geometry = tmp_path / "k4geo-a"
    shutil.copytree(MINI_GEO, geometry)
    monkeypatch.setenv("K4GEO", str(geometry))
    run(problem, output, 1, seed=1, evaluators=[_copy_evaluator(tmp_path / "a")])
    # the evaluator file, the problem, the k4geo tree and the study itself, all moved
    moved_geometry = tmp_path / "k4geo-b"
    geometry.rename(moved_geometry)
    monkeypatch.setenv("K4GEO", str(moved_geometry))
    (tmp_path / "elsewhere").mkdir()
    moved_problem = problem.rename(tmp_path / "elsewhere" / problem.name)
    moved_output = output.rename(tmp_path / "moved-study")
    evaluator = _copy_evaluator(tmp_path / "b")  # the same bytes
    log = Log()
    report = run(
        moved_problem, moved_output, 1, resume=True, evaluators=[evaluator], **log.kwargs()
    )
    assert [t.status for t in report.trials] == ["valid", "valid"]
    assert log.warnings == []
    # where the evaluator was loaded from is recorded, as what loads it again, but is no identity
    study = json.loads((moved_output / "study.json").read_text())
    reference = study["implementations"]["test.trade_off"]["source"]["reference"]
    assert reference == f"{tmp_path / 'a' / 'trade_off.py'}:TradeOff"
    assert summary(moved_output, 1)["implementations"]["test.trade_off"]["source"]["reference"] == (
        f"{tmp_path / 'b' / 'trade_off.py'}:TradeOff"
    )


def test_another_baseline_geometry_or_stack_refuses(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    geometry = tmp_path / "k4geo"
    shutil.copytree(MINI_GEO, geometry)
    monkeypatch.setenv("K4GEO", str(geometry))
    run(problem, output, 1, seed=1)
    monkeypatch.setenv("KEY4HEP_STACK", "/stack/2026-11-01")
    with pytest.raises(OptimizationError, match="the Key4hep build is unrecognized stack, not LCG"):
        run(problem, output, 1, resume=True)
    monkeypatch.setenv("KEY4HEP_STACK", str(VIEW))
    tracker = geometry / "compact" / "det_v1" / "tracker.xml"
    tracker.write_text(tracker.read_text().replace("</lccdd>", "<!-- edited --></lccdd>"))
    with pytest.raises(OptimizationError, match="the geometry the candidates start from changed"):
        run(problem, output, 1, resume=True)


def test_the_same_path_with_another_build_refuses(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    view = lcg_view(tmp_path / "cvmfs")
    monkeypatch.setenv("KEY4HEP_STACK", str(view))
    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, 1, seed=1)
    assert len(run(problem, output, 1, resume=True).trials) == 2  # the same build
    republish(view)
    before = tree_digest(output)
    message = (
        r"the Key4hep build is LCG devkey-head, built Sat Nov 14 04:17:32 2026, not LCG "
        r"devkey-head, built Sat Nov 7 04:17:32 2026"
    )
    with pytest.raises(OptimizationError, match=message):
        run(problem, output, 1, resume=True)
    assert tree_digest(output) == before


@pytest.mark.parametrize(
    "name",
    ["MARLIN_DLL", "G4LEDATA", "MY_SCALE", "LD_PRELOAD", "HOME", "XDG_CONFIG_HOME", "GIT_DIR"],
)
def test_a_variable_not_known_to_be_irrelevant_refuses_by_name(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    name: str,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))  # where settings are read without XDG_CONFIG_HOME
    monkeypatch.setenv(name, "as it was made")
    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, 1, seed=1)
    monkeypatch.setenv(name, "another value")
    message = rf"it ran on other software: the environment differs in {name} .*the way it was"
    with pytest.raises(OptimizationError, match=message):
        run(problem, output, 1, resume=True)
    monkeypatch.delenv(name)  # unset is no value either
    with pytest.raises(OptimizationError, match=rf"differs in {name} "):
        run(problem, output, 1, resume=True)


def test_a_variable_a_study_did_not_have_refuses_by_name(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, 1, seed=1)
    monkeypatch.setenv("MY_SCALE", "1.05")
    with pytest.raises(OptimizationError, match="differs in MY_SCALE "):
        run(problem, output, 1, resume=True)


@pytest.mark.parametrize(
    "name", ["OLDPWD", "SSH_CONNECTION", "XDG_SESSION_ID", "XDG_RUNTIME_DIR", "TMUX", "TMUX_PANE"]
)
def test_a_variable_known_to_be_irrelevant_does_not_refuse(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    name: str,
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, 1, seed=1)
    monkeypatch.setenv(name, f"{os.environ.get(name, '')}{os.pathsep}/somewhere/else")
    assert len(run(problem, output, 1, resume=True).trials) == 2


def test_a_local_library_rebuilt_in_place_refuses_the_resume_and_a_moved_one_does_not(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    lib = tmp_path / "install" / "lib"
    lib.mkdir(parents=True)
    (lib / "libDDMarlinPandora.so").write_bytes(b"ELF v1")
    monkeypatch.setenv("LD_LIBRARY_PATH", f"{lib}:{os.environ.get('LD_LIBRARY_PATH', '')}")
    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, 1, seed=1)
    moved = shutil.copytree(lib.parent, tmp_path / "elsewhere" / "install") / "lib"
    monkeypatch.setenv(
        "LD_LIBRARY_PATH", os.environ["LD_LIBRARY_PATH"].replace(str(lib), str(moved))
    )
    assert len(run(problem, output, 1, resume=True).trials) == 2  # the same build, elsewhere
    (moved / "libDDMarlinPandora.so").write_bytes(b"ELF v2")  # rebuilt in place
    where = re.escape(f"the files LD_LIBRARY_PATH leads to in {moved}")
    with pytest.raises(
        OptimizationError, match=rf"{where} \(written last: .*libDDMarlinPandora\.so.*\) changed"
    ):
        run(problem, output, 1, resume=True)


def test_two_runs_of_a_service_resume(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    # what every run of a systemd unit gets anew: without this, no such study could resume
    def service(run_id: str) -> None:
        monkeypatch.setenv("INVOCATION_ID", run_id)
        monkeypatch.setenv("JOURNAL_STREAM", f"8:{run_id}")
        monkeypatch.setenv("SYSTEMD_EXEC_PID", run_id)
        monkeypatch.setenv("MANAGERPID", run_id)

    problem, output = write_problem(), tmp_path / "s"
    service("1001")
    run(problem, output, 1, seed=1)
    service("2002")
    assert len(run(problem, output, 1, resume=True).trials) == 2


def _edit_study(output: Path, change: Callable[[dict[str, Any]], None]) -> None:
    path = output / "study.json"
    data = json.loads(path.read_text())
    change(data)
    path.write_text(json.dumps(data))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (
            lambda d: d["strategy"].update(version="4.9.0"),
            rf"made with Optuna 4\.9\.0, this is Optuna {re.escape(optuna.__version__)}: "
            r"install optuna==4\.9\.0",
        ),
        (lambda d: d["k4opt"].update(sha256="0" * 64), "k4opt's code changed"),
        (lambda d: d.update(identity="0" * 64), "does not hold together"),
        (
            lambda d: d["strategy"]["sampler"].update(n_startup_trials=5),
            "its recorded sampler is",
        ),
        (
            lambda d: d["strategy"]["sampler"].update(seed="7"),
            "the recorded sampler seed '7' is no seed",
        ),
        (lambda d: d["strategy"].update(name="annealing"), "records no strategy k4opt runs"),
        # a seed of its own, which the sampler would take: only the ledger tells
        (
            lambda d: d["strategy"]["sampler"].update(seed=7),
            r"its sampler .* is not its level's",
        ),
    ],
)
def test_other_software_than_the_study_was_made_with_refuses(
    tmp_path: Path, write_problem: Callable[..., Path], change: Any, message: str
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, 1, seed=1)
    _edit_study(output, change)
    with pytest.raises(OptimizationError, match=message):
        # a study that states no seed: it takes the drawn one, which only the ledger checks
        run(problem, output, 1, resume=True, strategy="optuna")


def test_resume_needs_a_study_and_a_study_needs_resume(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    with pytest.raises(
        OptimizationError, match=r"holds no study\.json, so there is no study to resume"
    ):
        run(problem, output, 1, resume=True)
    run(problem, output, 1, seed=1)
    with pytest.raises(OptimizationError, match="holds a study; go on with it with --resume"):
        run(problem, output, 1, seed=1)


@requires_git
def test_another_revision_of_an_evaluators_checkout_only_warns(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    source = Path(TRADE_OFF.partition(":")[0]).read_text()
    checkout = tmp_path / "evaluators"
    git_checkout(checkout, {"trade_off.py": source, "helper.py": "x = 1\n"})
    problem, output = write_problem(), tmp_path / "s"
    run(
        problem, output, 1, seed=1, evaluators=[load_evaluator(f"{checkout}/trade_off.py:TradeOff")]
    )
    (checkout / "helper.py").write_text("x = 2\n")
    git(checkout, "commit", "--quiet", "--all", "--message", "helper")
    # a new process would load it anew; here, from a second checkout at the new commit
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "--quiet", str(checkout), str(clone))
    log = Log()
    evaluator = load_evaluator(f"{clone}/trade_off.py:TradeOff")
    report = run(problem, output, 1, resume=True, evaluators=[evaluator], **log.kwargs())
    assert len(report.trials) == 2
    assert any("other files beside them may not be" in w for w in log.warnings)


# --- recovery --------------------------------------------------------------------------------


@pytest.mark.parametrize("directory", [False, True])
def test_a_trial_left_running_without_a_record_is_evaluated_again_under_its_number(
    tmp_path: Path, write_problem: Callable[..., Path], directory: bool
) -> None:
    # proposed, then its session was killed, with or without what it had begun: no trial is
    # spent on it, and its strategy hears of it once, when it ends with its result
    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, 2, seed=1)
    number = left_running(output, problem, directory)
    own = output / f"trial-{number:06d}"
    left = tree_digest(own) if directory else {}
    log = Log()
    report = run(problem, output, 1, resume=True, **log.kwargs())
    assert len(report.trials) == 4
    reported = [(t.number, t.status, t.recovered) for t in log.trials]
    assert reported == [(number, "valid", True), (3, "valid", False)]  # the one left, first
    recovered = report.trials[number]
    assert (recovered.status, recovered.recovered) == ("valid", True)
    assert endings(output)[number] == "recorded"
    proposed = ledger(output).entries[number].values
    assert {name: recovered.candidate[name] for name in proposed} == dict(proposed)
    after = tree_digest(own)  # what it left stays as it was, beside the new attempts
    assert {name: digest for name, digest in after.items() if name in left} == left


class Crash(BaseException):
    """A process killed between publishing a record and keeping it in the ledger."""


def test_a_trial_left_running_with_its_record_is_kept_with_it(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch, told: Told
) -> None:
    constraints = [{"metric": "a", "max": 350, "unit": "mm"}]
    problem, output = write_problem(constraints=constraints), tmp_path / "s"

    def crashing(*args: Any, **kwargs: Any) -> Any:
        raise Crash

    with monkeypatch.context() as patched:
        patched.setattr(LedgerWriter, "recorded", crashing)
        with pytest.raises(Crash):
            run(problem, output, 1, seed=1)
    assert endings(output) == [None]  # its record is published, the ledger does not hold it
    log = Log()
    report = run(problem, output, 1, resume=True, **log.kwargs())
    reported = [(t.number, t.status, t.recovered) for t in log.trials]
    assert reported == [(0, "valid", True), (1, "valid", False)]
    assert log.trials[0] == report.trials[0]  # reported as the study reports it
    record = summary(output, 0)
    metrics = {m["metric"]: m["value"] for m in record["metrics"]}
    (entry, _) = ledger(output).entries
    assert entry.ending.kind == "recorded" and entry.ending.record["id"] == record["id"]
    # the strategy of the resumed session was made with it as a live trial is told it
    (_, _, replayed) = told.opened[-1]
    (feedback,) = [feedback for kind, _, feedback in replayed if kind == "told"]
    assert feedback.values == (metrics["a"], metrics["b"])
    assert feedback.constraints == {"test.trade_off/a:max": metrics["a"] - 350}
    assert report.trials[0].recovered and report.trials[0].status == "valid"


def test_a_left_record_that_does_not_hold_up_refuses_the_resume(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    with monkeypatch.context() as patched:
        patched.setattr(_trials, "report", lambda *args, **kwargs: (_ for _ in ()).throw(Crash))
        with pytest.raises(Crash):
            run(problem, output, 1, seed=1)
    path = output / "trial-000000" / "summary.json"
    data = json.loads(path.read_text())
    data["assessment"]["feasible"] = False  # what its measurements do not give
    path.write_text(json.dumps(data))
    with pytest.raises(OptimizationError, match="its assessment is not the one its measurements"):
        run(problem, output, 1, resume=True)
    assert endings(output) == [None]  # left for a person


@pytest.mark.parametrize(
    ("change", "state"),
    [("remove", "cannot be read"), ("edit", "is not the record the ledger names")],
)
def test_a_finished_trial_keeps_the_record_its_ledger_names(
    tmp_path: Path, write_problem: Callable[..., Path], change: str, state: str
) -> None:
    settings = {"failed_below": 300}  # failed trials keep their records too
    problem = write_problem(
        evaluators=[{"name": "test.trade_off", "version": "1", "settings": settings}]
    )
    output = tmp_path / "s"
    run(problem, output, 3, seed=1)
    record = output / "trial-000001" / "summary.json"
    if change == "remove":
        record.unlink()
    else:
        record.write_text(record.read_text() + " ")  # the same content to JSON, other bytes
    before = tree_digest(output)
    with pytest.raises(OptimizationError, match=rf"trial 1: .*summary\.json {state}"):
        run(problem, output, 1, resume=True)
    assert tree_digest(output) == before


def _events(output: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (output / LEDGER_NAME).read_text().splitlines()]


def _write_events(output: Path, events: list[dict[str, Any]]) -> None:
    (output / LEDGER_NAME).write_text("".join(json.dumps(e) + "\n" for e in events))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("status", "trial 0: the ledger holds the status 'failed', but its record is 'valid'"),
        ("values", r"trial 0: trial-000000/summary\.json holds candidate"),
        ("sha256", r"trial 0: trial-000000/summary\.json is not the record the ledger names"),
        ("added", r"trial 2: trial-000002/summary\.json cannot be read \(it is gone\)"),
        ("twice", r"trials\.jsonl line \d+: trial 0 has ended already"),
        ("order", r"trials\.jsonl line \d+ is not event \d+ of the ledger"),
    ],
)
def test_a_finished_trial_holds_what_its_record_gives_or_the_resume_refuses(
    tmp_path: Path, write_problem: Callable[..., Path], change: str, message: str
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, 2, seed=1)
    events = _events(output)
    (proposed,) = [e for e in events if e["event"] == "proposed" and e["trial"] == 0]
    (recorded,) = [e for e in events if e["event"] == "recorded" and e["trial"] == 0]
    if change == "status":
        recorded["status"] = "failed"
    elif change == "values":  # what the strategy would learn from, its record left as it is
        proposed["values"][RADIUS] += 1.0
    elif change == "sha256":
        recorded["record"]["sha256"] = "0" * 64
    elif change == "added":  # values without any evaluation behind them
        made = {"id": "made-up", "sha256": "0" * 64}
        events.append(proposed | {"seq": len(events), "trial": 2})
        events.append(recorded | {"seq": len(events), "trial": 2, "record": made})
    elif change == "twice":
        events.append(recorded | {"seq": len(events), "status": "invalid"})
    else:
        events[2], events[3] = events[3], events[2]
    _write_events(output, events)
    before = tree_digest(output)
    with pytest.raises(OptimizationError, match=message):
        run(problem, output, 1, resume=True)
    assert tree_digest(output) == before
    with pytest.raises(OptimizationError, match=message):  # read back alike
        load_results(output)


def test_a_study_whose_setup_was_cut_short_resumes(
    tmp_path: Path, write_problem: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    with monkeypatch.context() as patched:  # killed once study.json is written
        patched.setattr(
            LedgerWriter, "create", lambda *args, **kwargs: (_ for _ in ()).throw(Crash)
        )
        with pytest.raises(Crash):
            run(problem, output, 1, seed=1)
    (output / ".lock").unlink(missing_ok=True)  # a kill leaves it
    assert (output / "study.json").is_file() and not (output / LEDGER_NAME).exists()
    report = run(problem, output, 1, resume=True)
    assert [t.status for t in report.trials] == ["valid"]
    assert endings(output) == ["recorded"]


def test_a_study_whose_ledger_is_gone_does_not_resume(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, 1, seed=1)
    (output / LEDGER_NAME).unlink()
    before = tree_digest(output)
    with pytest.raises(OptimizationError, match="has trials, but no ledger that holds them"):
        run(problem, output, 1, resume=True)
    assert tree_digest(output) == before


def test_a_trial_directory_of_no_trial_refuses_the_resume(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    run(problem, output, 1, seed=1)
    (output / "trial-000099").mkdir()
    with pytest.raises(OptimizationError, match=r"trial-000099 in .* belong.* to no trial"):
        run(problem, output, 1, resume=True)
    assert len(ledger(output).entries) == 1


# --- files the problem names -----------------------------------------------------------------

FILE_SIZE = """
    from k4opt.evaluation import Evaluator, Events, Results

    class Probe(Evaluator):
        name, version = "test.file_size", "1"
        events = Events("generation")
        x: float  # the candidate's value, which it sets
        metrics = {"generation.bytes": "B"}

        def evaluate(self):
            x = self.x
            return {"generation.bytes": self.events.path.stat().st_size + x / 1000}
"""


@pytest.fixture
def file_problem(tmp_path: Path, write_problem: Callable[..., Path]) -> Path:
    problem = write_problem(
        evaluators=[{"name": "test.file_size", "version": "1", "stage": "generation"}],
        objectives=[("generation.bytes", "minimize")],
    )
    (tmp_path / "zh.hepmc").write_text("HepMC::Version 3\n")
    _edit(problem, lambda d: d.update(samples={"gamma": {"generation": {"file": "zh.hepmc"}}}))
    return problem


def test_a_file_the_problem_names_that_changes_refuses_the_resume(
    tmp_path: Path, file_problem: Path
) -> None:
    sizes = evaluator_from(tmp_path / "evaluators", "file_size", FILE_SIZE)
    run(file_problem, tmp_path / "s", 1, seed=1, evaluators=[sizes])
    (tmp_path / "zh.hepmc").write_text("HepMC::Version 3\nE 0\n")  # the same path
    with pytest.raises(
        OptimizationError, match=r"samples\.gamma\.generation\.file: .*zh\.hepmc is not the"
    ):
        run(file_problem, tmp_path / "s", 1, resume=True, evaluators=[sizes])


def test_a_file_the_problem_names_that_changes_during_a_study_stops_it(
    tmp_path: Path, file_problem: Path
) -> None:
    sizes = evaluator_from(tmp_path / "evaluators", "file_size", FILE_SIZE)

    def change(trial: Any) -> None:  # after the first trial, while the study runs
        (tmp_path / "zh.hepmc").write_text("HepMC::Version 3\nE 1\n")

    with pytest.raises(
        OptimizationError, match=r"trial 1 stops the study.*changed after the session"
    ):
        run(file_problem, tmp_path / "s", 3, seed=1, evaluators=[sizes], progress=change)
    assert endings(tmp_path / "s") == ["recorded", None]  # nothing is known of the second
    assert not (tmp_path / "s" / "trial-000001").exists()


OTHER_DATA = r"'test\.trade_off' read other data .*: calibration"


CALIBRATED = """
    from pathlib import Path

    from k4opt.evaluation import Evaluator

    class Probe(Evaluator):
        name, version = "test.trade_off", "1"
        x: float
        calibration: Path
        metrics = {"a": "mm", "b": "1/mm"}

        def evaluate(self):
            return {"a": self.x * float(self.calibration.read_text()), "b": 1 / self.x}
"""


def test_a_trial_record_of_other_evaluator_data_than_the_study_is_refused(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    calibration = tmp_path / "calibration.txt"
    calibration.write_text("2.0")
    settings = {"calibration": str(calibration)}
    problem = write_problem(evaluators=[TRADE | {"settings": settings}])
    output = tmp_path / "s"
    calibrated = evaluator_from(tmp_path / "evaluators", "calibrated", CALIBRATED)
    run(problem, output, 1, seed=1, evaluators=[calibrated])
    study, record = json.loads((output / "study.json").read_text()), summary(output, 0)
    held = record["evaluations"]["test.trade_off"]["data"]["calibration"]
    assert (held["path"], held["bytes"]) == (str(calibration), 3)
    check_record(study, record, 0, record["candidate"])  # the study's own
    held["sha256"] = hashlib.sha256(b"7.0").hexdigest()  # evaluated with another calibration
    with pytest.raises(OptimizationError, match=OTHER_DATA):
        check_record(study, record, 0, record["candidate"])
    del record["evaluations"]["test.trade_off"]["data"]["calibration"]
    with pytest.raises(OptimizationError, match=OTHER_DATA):
        check_record(study, record, 0, record["candidate"])


def test_the_data_of_a_binding_named_like_the_data_of_another_is_its_own(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    # `test.trade_off.settings.other` is a binding of its own, no setting of `test.trade_off`
    calibration = tmp_path / "calibration.txt"
    calibration.write_text("2.0")
    settings = {"calibration": str(calibration)}
    problem = write_problem(evaluators=[TRADE | {"settings": settings}])
    output = tmp_path / "s"
    calibrated = evaluator_from(tmp_path / "evaluators", "calibrated", CALIBRATED)
    run(problem, output, 1, seed=1, evaluators=[calibrated])
    study, record = json.loads((output / "study.json").read_text()), summary(output, 0)
    identity = study["inputs"]["evaluators.test.trade_off.settings.calibration"]
    for label in ("settings.x", "settings.x/a.txt", "settings.calibration/a.settings.b"):
        study["inputs"][f"evaluators.test.trade_off.settings.other.{label}"] = identity
    check_record(study, record, 0, record["candidate"])


SAMPLE_CHANGES: dict[str, tuple[Callable[[dict[str, Any]], None], str]] = {
    "option": (
        lambda d: d["samples"]["pion"]["simulation"].update({"physics.list": "QGSP_BERT"}),
        "samples changed",
    ),
    "particle": (lambda d: d["samples"]["pion"]["generation"].update(particle="pi+"), "samples"),
    "measured": (lambda d: d["evaluators"][0].update(samples=["pion", "gamma"]), "evaluators"),
    "renamed": (
        lambda d: d.update(
            samples={"pions" if k == "pion" else k: v for k, v in d["samples"].items()},
            evaluators=[d["evaluators"][0] | {"samples": ["gamma", "pions"]}],
            objectives=[d["objectives"][0], d["objectives"][1] | {"sample": "pions"}],
        ),
        "samples, evaluators changed; the study's objectives changed",
    ),
}


def test_a_study_of_two_samples_resumes_and_refuses_another_sample(
    tmp_path: Path, sampled_problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch, simulation.events_with([1, 2], [3]))
    output = tmp_path / "s"
    run(sampled_problem, output, 1, seed=1, evaluators=[cell_count()])
    resumed = run(sampled_problem, output, 1, resume=True, evaluators=[cell_count()])
    assert [t.status for t in resumed.trials] == ["valid", "valid"]
    assert list(summary(output, 1)["samples"]) == ["gamma", "pion"]
    before = tree_digest(output)
    for change, (edit, message) in SAMPLE_CHANGES.items():
        original = sampled_problem.read_text()
        _edit(sampled_problem, edit)
        with pytest.raises(OptimizationError, match=f"cannot resume trade-.*{message}"):
            run(sampled_problem, output, 1, resume=True, evaluators=[cell_count()])
        sampled_problem.write_text(original)
        assert tree_digest(output) == before, change


def test_a_study_whose_sample_reads_a_moved_file_resumes(
    tmp_path: Path, sampled_problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a file is compared by content: where it is does not identify the study
    simulation.install(monkeypatch, simulation.events_with([1, 2], [3]))
    (tmp_path / "zh.hepmc").write_text("HepMC::Version 3\n")
    _edit(sampled_problem, lambda d: d["samples"]["pion"].update(generation={"file": "zh.hepmc"}))
    output = tmp_path / "s"
    run(sampled_problem, output, 1, seed=1, evaluators=[cell_count()])
    moved = tmp_path / "moved"
    moved.mkdir()
    for name in ("problem.yaml", "zh.hepmc"):  # the problem and the file it names, beside it
        (tmp_path / name).rename(moved / name)
    resumed = run(moved / "problem.yaml", output, 1, resume=True, evaluators=[cell_count()])
    assert [t.status for t in resumed.trials] == ["valid", "valid"]
    read = summary(output, 1)["samples"]["pion"]["stages"]["generation"]
    assert read["file"] == str(moved / "zh.hepmc")


COMBINED_CHANGES: dict[str, tuple[Callable[[dict[str, Any]], None], str]] = {
    "property": (
        lambda d: d["samples"]["bkg"]["properties"]["cross_section"].update(value=31),
        "samples changed",
    ),
    "role": (
        lambda d: d["evaluators"][1]["inputs"].update(
            backgrounds={"samples": ["sig", "bkg"], "evaluator": "test.yields"}
        ),
        "evaluators changed",
    ),
}

ROLES = """
    import os
    from k4opt.evaluation import Evaluator, Events, Results

    class Probe(Evaluator):
        name, version = "test.toy_significance", "1"
        luminosity_invab: float
        metrics = {"expected_significance": "1"}
        # the same code, configured where it is imported to read another metric
        metric = os.environ.get("PYTEST_K4OPT_METRIC", "selected.sum_weights")
        signal = Results(metrics={metric: "1"})
        backgrounds = Results(many=True)

        def evaluate(self):
            return {"expected_significance": 1.0}
"""


def test_a_study_of_a_combined_evaluator_resumes_and_refuses_other_roles_or_properties(
    tmp_path: Path, combined_problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch, simulation.events_with([1, 2], [3]))
    output = tmp_path / "s"
    evaluators = [toy_significance(), yields()]
    run(combined_problem, output, 1, seed=1, evaluators=evaluators)
    resumed = run(combined_problem, output, 1, resume=True, evaluators=evaluators)
    assert [t.status for t in resumed.trials] == ["valid", "valid"]
    before = tree_digest(output)
    for change, (edit, message) in COMBINED_CHANGES.items():
        original = combined_problem.read_text()
        _edit(combined_problem, edit)
        with pytest.raises(OptimizationError, match=f"cannot resume trade-.*{message}"):
            run(combined_problem, output, 1, resume=True, evaluators=evaluators)
        combined_problem.write_text(original)
        assert tree_digest(output) == before, change


def test_a_study_does_not_resume_with_other_roles_declared(
    tmp_path: Path, combined_problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    simulation.install(monkeypatch, simulation.events_with([1, 2], [3]))
    output = tmp_path / "s"
    probe = evaluator_from(tmp_path / "e", "roles", ROLES)
    run(combined_problem, output, 1, seed=1, evaluators=[probe, yields()])
    declared = summary(output, 0)["implementations"]["significance"]["roles"]
    assert declared["signal"]["metrics"] == {"selected.sum_weights": "1"}
    monkeypatch.setenv("PYTEST_K4OPT_METRIC", "generated.sum_weights")
    other = evaluator_from(tmp_path / "f", "roles", ROLES)  # the same bytes, other roles
    with pytest.raises(OptimizationError, match="evaluator 'significance' declares other inputs"):
        run(combined_problem, output, 1, resume=True, evaluators=[other, yields()])


def test_a_study_whose_parameter_sets_the_geometry_and_a_stage_resumes_configured_alike(
    tmp_path: Path, sampled_problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the radius sets the geometry and a ddsim option of both samples: every trial, before and
    # after the resume, simulates with the option its own value gives, and its record says so
    simulation.install(monkeypatch, simulation.events_with([1, 2], [3]))
    rangecut = {"option": "physics.rangecut", "samples": ["gamma", "pion"]}
    _edit(sampled_problem, lambda d: add_targets(d["parameters"][RADIUS], simulation=rangecut))
    output = tmp_path / "s"
    run(sampled_problem, output, 2, seed=1, evaluators=[cell_count()])
    resumed = run(sampled_problem, output, 1, resume=True, evaluators=[cell_count()])
    assert [t.status for t in resumed.trials] == ["valid"] * 3
    for trial in resumed.trials:
        record = summary(output, trial.number)
        radius = record["candidate"][RADIUS]
        for sample in ("gamma", "pion"):
            stage = record["samples"][sample]["stages"]["simulation"]
            assert stage["definition"]["physics.rangecut"] == radius
            assert f"--physics.rangecut={radius!r}" in stage["argv"]
            assert stage["varies"] == [RADIUS]
        assert record["geometry"]["changes"][0]["new_value"] == repr(radius)


# --- what a resume keeps of trials without a record ------------------------------------------


def rejecting(write_problem: Callable[..., Path], diagnostic: str | None = None) -> Path:
    """A problem whose radius has eight values, and whose evaluator rejects 250; with a
    ``diagnostic``, also a ``test.candidate_check`` of that name, which no objective reads."""
    check = {"name": "test.candidate_check", "version": "1"}
    return write_problem(
        parameter={
            "targets": {"geometry": "Study_radius"},
            "type": "categorical",
            "choices": [150, 250, *range(300, 600, 50)],
        },
        evaluators=[check | {"settings": {"rejects": 250}}]
        + ([check | {"as": diagnostic}] if diagnostic else []),
        objectives=[("test.candidate_check", "seen", "minimize")],
    )


def test_a_resumed_study_keeps_its_rejected_trials_rejected(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    from tests.support.evaluators import candidate_check

    problem, output = rejecting(write_problem), tmp_path / "s"
    first = run(problem, output, 3, seed=3, evaluators=[candidate_check()])
    before = {t.number: t.status for t in first.trials}
    assert "rejected" in before.values() and "valid" in before.values()
    resumed = run(problem, output, 1, resume=True, evaluators=[candidate_check()])
    after = {t.number: t.status for t in resumed.trials}
    assert {n: after[n] for n in before} == before  # as they were, each read back strictly
    assert len(after) == 4
    rejected = [t for t in resumed.trials if t.status == "rejected"]
    assert all(t.record is None and t.assessment is None for t in rejected)
    assert not set(resumed.pareto) & {t.number for t in rejected}


@pytest.mark.parametrize(
    ("by", "message"),
    [
        ("nothing", "which is neither a required evaluation of the problem"),
        # a diagnostic's check() rejecting the candidate only keeps that diagnostic from running
        ("spare", "'spare', which is neither a required evaluation"),
        ("test.candidate_check", "trial-000000 exists, though nothing of its candidate is created"),
    ],
)
def test_a_rejected_trial_is_read_strictly(
    tmp_path: Path, write_problem: Callable[..., Path], by: str, message: str
) -> None:
    from k4opt.frozen import FrozenMap
    from k4opt.optimization._ledger import Ending, Entry
    from k4opt.optimization._read import trial_result
    from k4opt.optimization._results import recorded_scope
    from k4opt.optimization._study import read_study

    problem, output = rejecting(write_problem, diagnostic="spare"), tmp_path / "s"
    run(problem, output, 1, seed=1, evaluators=[_checking()])
    document = read_study(output)
    ending = Ending("rejected", 0, 3, by=by, message="cannot measure 250")
    entry = Entry(0, 0, FrozenMap({RADIUS: 250}), FrozenMap({}), 2, None, ending)
    shutil.rmtree(output / "trial-000000", ignore_errors=True)
    if by == "test.candidate_check":  # all as k4opt keeps it, but a directory: it has none
        (output / "trial-000000").mkdir()
    with pytest.raises(OptimizationError, match=message):
        trial_result(output, document, recorded_scope(document), entry, {})


def _checking() -> Any:
    """``test.candidate_check``, which accepts the first candidate it is asked about here."""
    from tests.support.evaluators import candidate_check

    return candidate_check()


# --- the programs of the stack a study runs ----------------------------------------------------


def _ddsim_build(directory: Path, label: str) -> Path:
    """A copy of the fake stack's ``ddsim`` in ``directory``, told apart by ``label``."""
    from tests.support import stack

    directory.mkdir(parents=True)
    path = directory / "ddsim"
    path.write_text((stack.FAKE_STACK / "bin" / "ddsim").read_text() + f"# build {label}\n")
    path.chmod(0o755)
    return path


def _first_on_path(monkeypatch: pytest.MonkeyPatch, path: Path, base: str) -> None:
    import os

    monkeypatch.setenv("PATH", f"{path.parent}{os.pathsep}{base}")


def test_a_study_resumes_only_with_the_ddsim_it_ran(
    tmp_path: Path, sampled_problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    from tests.support import stack

    stack.install(monkeypatch)
    base = os.environ["PATH"]
    first = _ddsim_build(tmp_path / "a", "a")
    second = _ddsim_build(tmp_path / "b", "b")
    output = tmp_path / "s"
    _first_on_path(monkeypatch, first, base)
    run(sampled_problem, output, 1, seed=1, workers=1, evaluators=[cell_count()])
    document = json.loads((output / "study.json").read_text())
    assert document["programs"]["ddsim"]["path"] == str(first)
    # the same KEY4HEP_STACK, another build of ddsim first on PATH
    _first_on_path(monkeypatch, second, base)
    with pytest.raises(OptimizationError, match=f"ddsim is {second} .*, not {first} "):
        run(sampled_problem, output, 1, resume=True, workers=1, evaluators=[cell_count()])
    _first_on_path(monkeypatch, first, base)
    resumed = run(sampled_problem, output, 1, resume=True, workers=1, evaluators=[cell_count()])
    assert [t.status for t in resumed.trials] == ["valid", "valid"]
    # another PATH that finds the same ddsim: ROOT runs g++ through it, an evaluator anything
    monkeypatch.setenv("PATH", f"{os.environ['PATH']}{os.pathsep}{tmp_path / 'elsewhere'}")
    with pytest.raises(OptimizationError, match="differs in PATH"):
        run(sampled_problem, output, 1, resume=True, workers=1, evaluators=[cell_count()])


def test_a_record_that_ran_another_ddsim_than_its_study_is_refused(
    tmp_path: Path, sampled_problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.optimization._study import check_record

    simulation.install(monkeypatch)
    output = tmp_path / "s"
    run(sampled_problem, output, 1, seed=1, evaluators=[cell_count()])
    document = json.loads((output / "study.json").read_text())
    record = summary(output, 0)
    params = {RADIUS: record["candidate"][RADIUS]}
    assert check_record(document, record, 0, params) == []
    record["environment"]["observed"]["programs"] = {
        "ddsim": {"path": "/other/bin/ddsim", "bytes": 1, "sha256": "0" * 64}
    }
    with pytest.raises(OptimizationError, match="ran other programs than the study: ddsim is"):
        check_record(document, record, 0, params)


def test_a_record_that_ran_on_other_software_than_its_study_is_refused(
    tmp_path: Path, sampled_problem: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from k4opt.optimization._study import check_record

    simulation.install(monkeypatch)
    output = tmp_path / "s"
    run(sampled_problem, output, 1, seed=1, evaluators=[cell_count()])
    document = json.loads((output / "study.json").read_text())
    record = summary(output, 0)
    params = {RADIUS: record["candidate"][RADIUS]}
    assert check_record(document, record, 0, params) == []
    record["environment"]["observed"]["software"]["id"] = "0" * 64
    with pytest.raises(OptimizationError, match="ran on other software than the study"):
        check_record(document, record, 0, params)
