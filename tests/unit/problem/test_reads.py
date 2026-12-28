"""The stage an evaluator reads, found in the text of its class: nothing here is imported."""

from __future__ import annotations

import io
import textwrap
from collections.abc import Callable
from pathlib import Path

import pytest

from k4opt.cli import main
from k4opt.problem import EvaluatorSpec, ProblemConfigError, Reference, read_problem
from k4opt.workspace import WorkspaceError

PROBLEM = """
schema_version: k4opt.problem/v1alpha1
geometry: g.xml
parameters: {x: {targets: {geometry: X}, type: integer, default: 2}}
samples:
  a: &gun
    generation:
      particle: gamma
      energy: {value: 1, unit: GeV}
      direction: {distribution: uniform, theta: [80, 100], phi: [0, 360], unit: deg}
    simulation: {}
  b: *gun
evaluators:
  size: {implementation: "evaluators/size.py:Size"}
  it: {implementation: "evaluators/it.py:It", %s}
  all: {implementation: "evaluators/size.py:Size", stage: simulation, samples: [a, b]}
"""
HEADER = """
import no_such_module  # never run
from k4opt.evaluation import Evaluator, Events, Results
from k4opt.evaluation import Events as Read
import k4opt.evaluation as ev
raise RuntimeError
"""
SIZE = "from k4opt.evaluation import Evaluator\nclass Size(Evaluator):\n    size: int = 1\n"

type Of = Callable[..., EvaluatorSpec]


@pytest.fixture
def of(tmp_path: Path) -> Of:
    """The evaluator ``it`` of a problem, with its ``entry`` there and the ``code`` of its file."""

    def made(code: str, entry: str = "samples: [a, b]") -> EvaluatorSpec:
        (tmp_path / ".k4opt-root").touch()
        (tmp_path / "evaluators").mkdir(exist_ok=True)
        (tmp_path / "evaluators" / "size.py").write_text(SIZE)
        (tmp_path / "evaluators" / "it.py").write_text(HEADER + textwrap.dedent(code))
        (tmp_path / "p.yaml").write_text(PROBLEM % entry)
        return read_problem(tmp_path / "p.yaml").evaluators[1]

    return made


@pytest.mark.parametrize(
    "code",
    [
        'class It(Evaluator):\n    events = Events("simulation", hits="SimCalorimeterHit")',
        'class It(ev.Evaluator):\n    events = ev.Events(stage="simulation", many=False)',
        'class It(Evaluator):\n    events = Read("simulation")',
        'class Base(Evaluator):\n    events = Events("simulation")\nclass It(Base):\n    pass',
        'class Base(Evaluator):\n    events = Events("generation")\n'
        'class It(Base):\n    events = Events("simulation")',
        'class It(Elsewhere):\n    events = Events("simulation")',
        'from k4opt.evaluation import *\nclass It(Evaluator):\n    events = Events("simulation")',
        "import k4opt.evaluation\nclass It(k4opt.evaluation.Evaluator):\n"
        '    events = k4opt.evaluation.Events("simulation")',
        "from k4opt import evaluation\nclass It(evaluation.Evaluator):\n"
        '    events = evaluation.Events("simulation")',
        # another library's names, and a class of the file
        "import other\nclass Mine:\n    Results = dict\nclass It(Evaluator):\n"
        "    baseline = Mine.Results()\n    results = other.Results()\n"
        '    events = Events("simulation")',
        # what a function or a class imports is no name of the file; what a condition does is one
        'class It(Evaluator):\n    from x import y as Read\n    events = Events("simulation")\n'
        "def unrelated():\n    from threading import Event as Events",
        "try:\n    from k4opt.evaluation import Events as E\nexcept ImportError:\n    pass\n"
        'class It(Evaluator):\n    events = E("simulation")',
    ],
)
def test_the_stage_is_that_of_the_events_the_class_reads(of: Of, code: str) -> None:
    it = of(code)
    assert (it.stage, it.samples) == ("simulation", ("a", "b"))


def test_a_class_that_reads_nothing_measures_the_candidate(of: Of) -> None:
    it = of("class It(Evaluator):\n    n: int = 1", "required: true")
    assert (it.stage, it.samples) == (None, ())
    with pytest.raises(ProblemConfigError, match=r"finds no Events in the text.*remove samples"):
        of("class It(Evaluator):\n    n: int = 1")


def test_the_samples_of_an_input_need_no_stage(of: Of) -> None:
    code = """
        class It(Evaluator):
            energies = Events("simulation", many=True)
            size = Results(metrics={"size": "mm"})
        """
    it = of(code, "inputs: {energies: {samples: [a, b]}, size: {evaluator: size}}")
    assert it.stage is None
    assert it.roles["energies"] == tuple(Reference(s, stage="simulation") for s in "ab")
    with pytest.raises(ProblemConfigError, match=r"inputs\.size: add evaluator:"):
        of(code, "inputs: {energies: {samples: [a, b]}, size: {sample: a}}")
    with pytest.raises(ProblemConfigError, match=r"no input 'energy' .* only energies, size; corr"):
        of(code, "inputs: {energy: {samples: [a, b]}, size: {evaluator: size}}")
    unsaid = code.replace('"simulation"', "STAGE")
    with pytest.raises(ProblemConfigError, match=r"energies is STAGE.*Add it to each input"):
        of(unsaid, "inputs: {energies: {samples: [a, b]}, size: {evaluator: size}}")
    said = "inputs: {energies: {samples: [a, b], stage: simulation}, size: {evaluator: size}}"
    assert of(unsaid, said).roles == it.roles
    with pytest.raises(ProblemConfigError, match="has the inputs energies, size; say what each"):
        of(code, "required: true")


@pytest.mark.parametrize(
    ("code", "why"),
    [
        ('S = "simulation"\nclass It(Evaluator):\n    events = Events(S)', "events is S, not a"),
        ("class It(Evaluator):\n    events = Events()", "events is missing"),
        ("class It(Elsewhere):\n    pass", "inherit it from Elsewhere, which is in another file"),
        ("class It(It):\n    pass", "inherit it from It, which is in another file"),
        ("from elsewhere import It", "does not define the class It"),
        ("from elsewhere import *", "does not define the class It"),
        ("It = made()", "does not define the class It"),
        ("if True:\n    class It(Evaluator): ...", "defines It only inside another block"),
    ],
)
def test_what_the_text_does_not_say_the_problem_must(of: Of, code: str, why: str) -> None:
    with pytest.raises(ProblemConfigError, match=f"cannot tell which stage.*{why}.*Add it here"):
        of(code)
    assert of(code, "stage: simulation, samples: [a]").stage == "simulation"
    assert of(code, "stage: null").stage is None


def test_a_stage_that_does_not_exist_and_a_file_that_is_not_there(of: Of, tmp_path: Path) -> None:
    with pytest.raises(ProblemConfigError, match=r"reads 'simulaton', which is no stage; there"):
        of('class It(Evaluator):\n    events = Events("simulaton")')
    with pytest.raises(ProblemConfigError, match=r"it\.implementation: .*define the class It$"):
        of("class Other(Evaluator):\n    pass")
    with pytest.raises(ProblemConfigError, match=r"is not valid Python: .*line \d+\)$"):
        of("class It(")
    (tmp_path / "evaluators" / "it.py").unlink()
    with pytest.raises(ProblemConfigError, match=r"it\.implementation: .*it\.py does not exist"):
        read_problem(tmp_path / "p.yaml")


def test_a_file_of_another_workspace_is_refused_when_the_problem_is_read(
    of: Of, tmp_path: Path
) -> None:
    of('class It(Evaluator):\n    events = Events("simulation")')
    other = tmp_path / "other"
    other.mkdir()
    (other / ".k4opt-root").touch()
    file = tmp_path / "evaluators" / "it.py"
    file.rename(other / "it.py")
    file.symlink_to(other / "it.py")
    with pytest.raises(WorkspaceError, match=r"evaluators/it\.py:It: .* belongs to the workspace"):
        read_problem(tmp_path / "p.yaml")


def test_the_class_of_a_module_is_found_without_importing_it(
    of: Of, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    of('class It(Evaluator):\n    events = Events("simulation")')
    monkeypatch.syspath_prepend(tmp_path / "evaluators")
    text = (tmp_path / "p.yaml").read_text()
    (tmp_path / "p.yaml").write_text(text.replace("evaluators/it.py:It", "it:It"))
    assert read_problem(tmp_path / "p.yaml").evaluators[1].stage == "simulation"
    (tmp_path / "p.yaml").write_text(text.replace("evaluators/it.py:It", "gone.away:It"))
    with pytest.raises(ProblemConfigError, match=r"no source file of the module gone\.away"):
        read_problem(tmp_path / "p.yaml")


def test_what_problem_resolve_prints_says_that_a_class_reads_nothing(
    of: Of, tmp_path: Path
) -> None:
    assert of("class It(Elsewhere):\n    pass", "stage: null").stage is None
    out = io.StringIO()
    assert main(["problem", "resolve", str(tmp_path / "p.yaml")], stdout=out) == 0
    (tmp_path / "p.yaml").write_text(out.getvalue())
    assert read_problem(tmp_path / "p.yaml").evaluators[1].stage is None
