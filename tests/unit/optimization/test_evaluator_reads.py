"""The files an evaluator reads without the problem naming them (a calibration beside its code): its
record names each with what it was, and a study never mixes trials that read two versions of one."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from k4opt.errors import K4OptError
from k4opt.optimization import OptimizationError
from k4opt.software.keep import INPUTS, kept_inputs
from k4opt.software.readiness import requirements
from tests.support.studies import optimize_problem
from tests.unit.optimization.conftest import RADIUS, evaluator_from, summary

CALIBRATED = """
import json
from pathlib import Path
from k4opt.evaluation import Evaluator

HERE = Path(__file__).parent
TOP = json.loads((HERE / "top.json").read_text())["scale"]

class Probe(Evaluator):
    name = "test.trade_off"
    version = "1"
    settings = {"x": float, "invalid_below": 0.0, "failed_below": 0.0}
    metrics = {("analysis", "a"): "mm", ("analysis", "b"): "1/mm"}

    def __init__(self):
        with open(HERE / "init.json", "rb") as handle:
            self.scale = TOP * json.load(handle)["scale"]

    def evaluate(self, request):
        scale = self.scale * json.loads((HERE / "inside.json").read_text())["scale"]
        Path(request.workdir, "own.txt").write_text("own")  # its own: no input
        Path(request.workdir, "own.txt").read_text()
        x = scale * request.settings["x"]
        return {("analysis", "a"): x, ("analysis", "b"): 1 / x}
"""

FILES = ("top.json", "init.json", "inside.json")


@pytest.fixture
def calibrated(tmp_path: Path) -> Any:
    """The evaluator, with its three calibration files beside it."""
    here = tmp_path / "evaluators"
    here.mkdir()
    for name in FILES:
        (here / name).write_text('{"scale": 1.0}')
    return evaluator_from(here, "calibrated", CALIBRATED)


def study(problem: Path, output: Path, probe: Any, **more: Any) -> Any:
    grid = {RADIUS: [200.0, 300.0]}
    return optimize_problem(problem, [probe], output, grid=grid, **more)


@pytest.mark.parametrize("workers", ["inline", 1])
def test_a_record_names_what_an_evaluator_read_and_the_study_keeps_a_copy(
    tmp_path: Path, write_problem: Callable[..., Path], calibrated: Any, workers: Any
) -> None:
    output = tmp_path / "s"
    study(write_problem(), output, calibrated, workers=workers)
    here = tmp_path / "evaluators"
    for number in (0, 1):
        read = summary(output, number)["evaluations"]["test.trade_off"]["observed"]["undeclared"]
        assert sorted(read) == sorted(str(here / name) for name in FILES)
        assert all(then.startswith("sha256:") for then in read.values())
    kept = {entry["path"] for entry in kept_inputs(output / "software")}
    assert {str(here / name) for name in FILES} <= kept


def test_what_a_rerun_needs_includes_what_an_evaluator_read(
    tmp_path: Path, write_problem: Callable[..., Path], calibrated: Any
) -> None:
    output = tmp_path / "s"
    study(write_problem(), output, calibrated)
    identity = json.loads((output / "study.json").read_text())
    index = output / "software" / INPUTS
    assert not [gap for gap in requirements(output, identity).gaps if INPUTS in gap]
    listed = json.loads(index.read_text())
    inside = str(tmp_path / "evaluators" / "inside.json")
    listed["inputs"] = [entry for entry in listed["inputs"] if entry["path"] != inside]
    index.write_text(json.dumps(listed))
    (gap,) = [gap for gap in requirements(output, identity).gaps if INPUTS in gap]
    assert gap == f"{INPUTS} does not list what the study read: {inside}"


@pytest.mark.parametrize("changed", FILES)
def test_a_study_is_not_resumed_once_a_file_its_evaluator_read_changed(
    tmp_path: Path, write_problem: Callable[..., Path], calibrated: Any, changed: str
) -> None:
    problem, output = write_problem(), tmp_path / "s"
    study(problem, output, calibrated, trials=1)
    file = tmp_path / "evaluators" / changed
    before = file.read_text()
    file.write_text('{"scale": 3.0}')
    with pytest.raises(K4OptError, match=f"{file}, read by the study's trials, changed"):
        study(problem, output, calibrated, resume=True)
    file.write_text(before)  # as it was: it goes on
    assert len(study(problem, output, calibrated, resume=True).trials) == 2


def test_a_study_stops_when_a_file_its_evaluator_reads_changes_while_it_runs(
    tmp_path: Path, write_problem: Callable[..., Path], calibrated: Any
) -> None:
    file = tmp_path / "evaluators" / "inside.json"

    def change(trial: Any) -> None:
        file.write_text('{"scale": 3.0}')

    with pytest.raises(OptimizationError, match=str(file)):
        study(write_problem(), tmp_path / "s", calibrated, progress=change)


IMPORTING = """
import sys
from pathlib import Path
from k4opt.evaluation import Evaluator
import {beside}

sys.path.append(str(Path(__file__).parents[1] / "common"))
{at_import}

class Probe(Evaluator):
    name = "test.trade_off"
    version = "1"
    settings = {{"x": float, "invalid_below": 0.0, "failed_below": 0.0}}
    metrics = {{("analysis", "a"): "mm", ("analysis", "b"): "1/mm"}}

    def evaluate(self, request):
        {inside}
        x = {module}.SCALE * request.settings["x"]
        return {{("analysis", "a"): x, ("analysis", "b"): 1 / x}}
"""


@pytest.mark.parametrize("workers", ["inline", 1])  # a worker finds the module in Python's cache
@pytest.mark.parametrize("where", ["at_import", "inside"])
def test_a_study_keeps_to_the_modules_its_evaluator_imports_from_elsewhere(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    where: str,
    workers: Any,
) -> None:
    monkeypatch.setattr(sys, "path", [*sys.path])
    monkeypatch.setattr(sys, "dont_write_bytecode", False)
    module, beside = f"elsewhere_{where}_{workers}", f"beside_{where}_{workers}"
    (tmp_path / "common").mkdir()
    (tmp_path / "evaluators").mkdir()
    (tmp_path / "evaluators" / f"{beside}.py").write_text("")
    file = tmp_path / "common" / f"{module}.py"
    file.write_text("SCALE = 1.0\n")
    imports = {"at_import": "", "inside": "", where: f"import {module}"}
    code = IMPORTING.format(module=module, beside=beside, **imports)
    probe = evaluator_from(tmp_path / "evaluators", "importing", code)
    problem, output = write_problem(), tmp_path / "s"
    study(problem, output, probe, workers=workers, trials=1)
    read = summary(output, 0)["evaluations"]["test.trade_off"]["observed"]["undeclared"]
    assert list(read) == [str(file)]  # the one beside it is part of its identity
    assert str(file) in {entry["path"] for entry in kept_inputs(output / "software")}
    file.write_text("SCALE = 3.0\n")
    with pytest.raises(K4OptError, match=f"{file}, read by the study's trials, changed"):
        study(problem, output, probe, resume=True, workers=workers)


@pytest.mark.parametrize("workers", ["inline", 1])
def test_a_study_keeps_to_the_compiled_modules_its_evaluator_imports(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    workers: Any,
) -> None:
    built = importlib.util.find_spec("_bisect")
    if built is None or not str(built.origin).endswith(".so"):
        pytest.skip("no compiled module to take a copy of")
    monkeypatch.setattr(sys, "path", [*sys.path])
    package, beside = f"compiled_{workers}", f"beside_compiled_{workers}"
    (tmp_path / "common" / package).mkdir(parents=True)
    (tmp_path / "evaluators").mkdir()
    (tmp_path / "evaluators" / f"{beside}.py").write_text("")
    file = tmp_path / "common" / package / "_bisect.so"
    shutil.copy(str(built.origin), file)
    at_import = f"import {package}._bisect\n\nclass Scale:\n    SCALE = 1.0\n"
    code = IMPORTING.format(module="Scale", beside=beside, at_import=at_import, inside="")
    probe = evaluator_from(tmp_path / "evaluators", "compiled", code)
    problem, output = write_problem(), tmp_path / "s"
    study(problem, output, probe, workers=workers, trials=1)
    read = summary(output, 0)["evaluations"]["test.trade_off"]["observed"]["undeclared"]
    assert list(read) == [str(file)]
    rebuilt = tmp_path / "rebuilt.so"
    rebuilt.write_bytes(file.read_bytes() + b"\0")
    rebuilt.replace(file)  # as a linker does: the one in memory stays whole
    with pytest.raises(K4OptError, match=f"{file}, read by the study's trials, changed"):
        study(problem, output, probe, resume=True, workers=workers)


@pytest.mark.parametrize("workers", ["inline", 1])
def test_a_module_that_changed_as_it_was_first_imported_is_never_taken_for_the_new_one(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    workers: Any,
) -> None:
    """Another attempt in the same process runs the module it holds, not the file."""
    monkeypatch.setattr(sys, "path", [*sys.path])
    module, beside = f"edited_{workers}", f"beside_edited_{workers}"
    (tmp_path / "common").mkdir()
    (tmp_path / "evaluators").mkdir()
    (tmp_path / "evaluators" / f"{beside}.py").write_text("")
    file = tmp_path / "common" / f"{module}.py"
    file.write_text("SCALE = 1.0\n")
    edit = f"import {module}; Path({str(file)!r}).write_text('SCALE = 10.0\\n')"
    edit = f"if {str(module)!r} not in sys.modules: {edit}\n        import {module}"
    code = IMPORTING.format(module=module, beside=beside, at_import="", inside=edit)
    probe = evaluator_from(tmp_path / "evaluators", "editing", code)
    problem, output = write_problem(), tmp_path / "s"
    with pytest.raises(K4OptError, match=f"{file} changed since"):
        study(problem, output, probe, workers=workers, trials=1)


@pytest.mark.parametrize("workers", ["inline", 1])
def test_every_trial_names_the_modules_its_evaluator_imports_whoever_imported_them_first(
    tmp_path: Path,
    write_problem: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    workers: Any,
) -> None:
    """Python opens a module once in a process: for ``check``, or for an earlier trial."""
    monkeypatch.setattr(sys, "path", [*sys.path])
    module, inner, beside = (f"{each}_{workers}" for each in ("first", "inner", "beside_first"))
    (tmp_path / "common").mkdir()
    (tmp_path / "evaluators").mkdir()
    (tmp_path / "evaluators" / f"{beside}.py").write_text("")
    files = [tmp_path / "common" / f"{name}.py" for name in (module, inner)]
    files[0].write_text(f"from {inner} import SCALE\n")
    files[1].write_text("SCALE = 1.0\n")
    code = IMPORTING.format(module=module, beside=beside, at_import="", inside=f"import {module}")
    code += f"\n    @classmethod\n    def check(cls, request):\n        import {module}\n"
    probe = evaluator_from(tmp_path / "evaluators", "checking", code)
    problem, output = write_problem(), tmp_path / "s"
    study(problem, output, probe, workers=workers, trials=2)
    for number in (0, 1):
        evaluated = summary(output, number)["evaluations"]["test.trade_off"]
        assert sorted(evaluated["observed"]["undeclared"]) == sorted(map(str, files))
    files[1].write_text("SCALE = 3.0\n")
    with pytest.raises(K4OptError, match=f"{files[1]}, read by the study's trials, changed"):
        study(problem, output, probe, resume=True, workers=workers)


CHANGING = """
import subprocess
from pathlib import Path
from k4opt.evaluation import Evaluator

TABLE = Path(__file__).with_name("table.txt")
{at_import}

def change(new):  # as someone else would
    subprocess.run(["sh", "-c", f"echo {{new}} > {{TABLE}}"], check=True)

class Probe(Evaluator):
    name = "test.trade_off"
    version = "1"
    settings = {{"x": float, "invalid_below": 0.0, "failed_below": 0.0}}
    metrics = {{("analysis", "a"): "mm", ("analysis", "b"): "1/mm"}}

    def evaluate(self, request):
        {evaluate}
        return {{("analysis", "a"): scale, ("analysis", "b"): scale}}
"""


def changing(tmp_path: Path, name: str, *evaluate: str, at_import: str = "") -> tuple[Path, Any]:
    """The table, which holds 1, and the evaluator that reads it and changes it."""
    here = tmp_path / "evaluators"
    here.mkdir()
    (here / "table.txt").write_text("1")
    body = "\n        ".join(evaluate)
    source = CHANGING.format(evaluate=body, at_import=at_import)
    return here / "table.txt", evaluator_from(here, name, source)


@pytest.mark.parametrize("workers", ["inline", 1])
@pytest.mark.parametrize("mode", ["r", "r+"])
def test_an_evaluation_is_repeated_if_what_it_read_changed_meanwhile(
    tmp_path: Path, write_problem: Callable[..., Path], workers: Any, mode: str
) -> None:
    table, probe = changing(
        tmp_path,
        f"once_{workers}_{mode[1:] and 'updates'}",
        f"with TABLE.open({mode!r}) as table:",
        "    scale = float(table.read())",
        "if scale == 1: change(200)",
    )
    (trial,) = study(write_problem(), tmp_path / "s", probe, trials=1, workers=workers).trials
    assert trial.status == "valid"
    assert set(trial.objectives.values()) == {200}  # all of it with the new one
    entry = summary(tmp_path / "s", 0)["evaluations"]["test.trade_off"]
    sha256 = hashlib.sha256(table.read_bytes()).hexdigest()
    assert entry["observed"]["undeclared"] == {str(table): f"sha256:{sha256}"}


@pytest.mark.parametrize(
    "change", ["change(f'{scale:.0f}0')", "TABLE.write_text(f'{scale:.0f}0')"], ids=["other", "own"]
)
def test_a_file_that_always_changes_as_it_is_read_is_no_verdict_on_a_candidate(
    tmp_path: Path, write_problem: Callable[..., Path], change: str
) -> None:
    name = f"always_{'own' if 'write' in change else 'other'}"
    table, probe = changing(tmp_path, name, "scale = float(TABLE.read_text())", change)
    said = f"{table} changed while it ran, so the record cannot say what it read"
    with pytest.raises(K4OptError, match=re.escape(said)):
        study(write_problem(), tmp_path / "s", probe)
    assert not list((tmp_path / "s").glob("trial-*/summary.json"))  # still to be evaluated


@pytest.mark.parametrize("workers", ["inline", 1])
@pytest.mark.parametrize("again", [True, False])
def test_an_evaluator_never_measures_with_two_versions_of_a_file(
    tmp_path: Path, write_problem: Callable[..., Path], workers: Any, again: bool
) -> None:
    second = "float(TABLE.read_text())" if again else "0"
    table, probe = changing(
        tmp_path,
        f"two_{workers}_{again}",
        "change(200)",
        f"scale = FIRST + {second}",
        at_import="FIRST = float(TABLE.read_text())",
    )
    with pytest.raises(K4OptError, match=f"{table} changed since the evaluator's module read it"):
        study(write_problem(), tmp_path / "s", probe, trials=1, workers=workers)
    assert not list((tmp_path / "s").glob("trial-*/summary.json"))


def test_a_file_changed_before_the_study_began_is_not_measured_with_as_it_was_imported(
    tmp_path: Path, write_problem: Callable[..., Path]
) -> None:
    table, probe = changing(
        tmp_path,
        "before",
        "scale = FIRST + float(TABLE.read_text())",
        at_import="FIRST = float(TABLE.read_text())",
    )
    table.write_text("200")
    with pytest.raises(K4OptError, match=f"{table} changed since the evaluator's module read it"):
        study(write_problem(), tmp_path / "s", probe, trials=1)


@pytest.mark.parametrize("workers", ["inline", 1])
@pytest.mark.parametrize(
    "how",
    [
        "newer than now",
        "as the evaluation runs",
        "to read and write",
        "made if absent",
        "after a failed rename",
    ],
)
def test_a_study_does_not_go_on_with_another_version_of_a_file_however_it_was_read(
    tmp_path: Path, write_problem: Callable[..., Path], workers: Any, how: str
) -> None:
    lines = ["scale = float(TABLE.read_text())"]
    if how == "to read and write":
        lines = ["with TABLE.open('r+') as table:", "    scale = float(table.read())"]
    elif how == "made if absent":
        lines = ["try: TABLE.open('x').close()", "except FileExistsError: pass", *lines]
    elif how == "after a failed rename":
        lines = [
            "try: TABLE.with_name('absent').replace(TABLE)",
            "except FileNotFoundError: pass",
            "change(200)",
            *lines,
        ]
    elif how == "as the evaluation runs":
        lines = ["change(200)", *lines]
    table, probe = changing(tmp_path, f"how_{how.replace(' ', '_')}_{workers}", *lines)
    if how == "newer than now":
        os.utime(table, (time.time() + 3600,) * 2)
    output = tmp_path / "s"
    study(write_problem(), output, probe, trials=1, workers=workers)
    entry = summary(output, 0)["evaluations"]["test.trade_off"]
    assert list(entry["observed"]["undeclared"]) == [str(table)]
    table.write_text("300")
    if how == "newer than now":
        os.utime(table, (time.time() + 3600,) * 2)
    with pytest.raises(K4OptError, match=f"{table}, read by the study's trials, changed"):
        study(write_problem(), output, probe, resume=True, workers=workers)
