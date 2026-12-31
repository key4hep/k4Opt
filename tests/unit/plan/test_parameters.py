"""What the parameters of a study change, and which mistakes in them are found."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import pytest

from k4opt.plan import Parameters, parameters_of
from k4opt.plan.formula import formula_of
from k4opt.study import StudyError, load
from k4opt.study.errors import Place
from k4opt.study.values import Interval, value_of
from tests.unit.study.conftest import WORKSPACE

type Read = Callable[..., Parameters]
HERE = Place("study.yaml", 1, 1)
REST = """\
measurements: {m: {use: 'm.py:M', with: {threshold: 1 keV}}}
samples:
  s: {particle: e-, energy: 1 GeV, theta: 90 deg}
"""


def read(study: Path) -> Parameters:
    document = load(study)
    return parameters_of(document)


@pytest.fixture
def parameters(workspace: Callable[..., Path]) -> Read:
    return lambda text, rest=REST, **files: read(workspace(study=text + rest, **files))


@pytest.fixture
def refused(workspace: Callable[..., Path]) -> Callable[..., StudyError]:
    def refuse(text: str, rest: str = REST, **files: str) -> StudyError:
        with pytest.raises(StudyError) as caught:
            read(workspace(study=text + rest, **files))
        return caught.value

    return refuse


def values(found: Parameters, **chosen: str | float) -> dict[str, str]:
    given = {name: value_of(value, HERE) for name, value in chosen.items()}
    return {name: str(value) for name, value in found.values(given)[0].items()}  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "study", sorted((WORKSPACE / "studies").glob("*.yaml")), ids=lambda p: p.stem
)
def test_the_examples_are_read(study: Path) -> None:
    read(study)


def test_formulas_follow_what_is_chosen() -> None:
    found = read(WORKSPACE / "studies" / "16_radii.yaml")
    chosen = {"r1": "12 mm", "gap12": "8.1 mm", "gap23": "0.9 cm", "pitch": "12 um"}
    all_values = values(found, **chosen)
    assert (all_values["r2"], all_values["r3"]) == ("20.1 mm", "29.1 mm")
    assert all_values["point_resolution"].startswith("3.4641016")
    assert [str(target) for target in found.each["r2"].targets] == ["geometry.VertexBarrel_r2"]
    [target] = found.each["point_resolution"].targets
    assert (target.kind, target.option, target.unit) == (
        "reconstruction",
        "VXDBarrelDigitiser.ResolutionU",
        "um",
    )
    assert found.each["r3"].moves and not found.each["r3"].varied
    # a configuration's parameters that the study does not use change nothing
    assert "cell_size" not in all_values and not found.each["cell_size"].moves


def test_a_candidate_beyond_a_limit_cannot_be_built(parameters: Read) -> None:
    found = parameters(
        "parameters:\n"
        "  r: {sets: geometry.r}\n"
        "  gap: {formula: 20 mm - r, sets: geometry.gap, min: 5 mm}\n"
        "  root: {formula: sqrt(gap - 6 mm)*sqrt(1 mm), sets: geometry.root}\n"
        "scan: {r: {min: 8 mm, max: 18 mm, step: 1 mm}}\n"
    )
    domain = found.levels[0]["r"]
    assert isinstance(domain, tuple) and len(domain) == 11
    assert found.values({"r": domain[0]})[1] == {}
    _, broken = found.values({"r": domain[-1]})
    assert broken == {
        "gap": "gap is 2 mm, below its min, 5 mm",
        "root": "sqrt(gap - 6 mm)*sqrt(1 mm) has no value for gap = 2 mm",
    }


def test_a_formula_is_exact_and_knows_units() -> None:
    def result(text: str, unit: str, **given: str | float) -> str:
        formula = formula_of(text, HERE)
        used = {name: value_of(value, HERE) for name, value in given.items()}
        assert formula.unit({name: value.unit for name, value in used.items()}) == unit  # type: ignore[union-attr]
        return str(formula.value(used, unit))  # type: ignore[arg-type]

    assert result("a + 0.1 mm", "mm", a="0.2 mm") == "0.3 mm"
    assert result("a+2*b", "mm", a="1 cm", b="1 mm") == "1.2 cm"
    assert result("-a * (b - 1) / 4", "mm", a="8 mm", b=3) == "-4 mm"
    assert result("a / b", "1", a="1 m", b="1 mm") == "1000"
    assert result("sqrt(a * a)", "mm", a="3 mm") == "3 mm"
    assert result("a * 50 %", "mm", a="3 mm") == "1.5 mm"
    assert result("a * b", "1", a="2 1/ab", b="3 fb") == "6000"
    assert result("a / b", "1/pb", a=6, b="2 pb") == "3 1/pb"
    assert formula_of("1e-3 * x1 + r2d2", HERE).names == ("x1", "r2d2")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("a + 1 deg", "a is in mm, and 1 deg in deg"),
        ("a * a", "a * a is in mm^2, which is no known unit"),
        ("a + 3", "a is in mm, and 3 in no unit"),
        ("a + 3mm", "'3mm' is not how a quantity is written"),
        ("a ** 2", "cannot compute 'a ** 2'"),
        ("sin(a)", "cannot compute 'sin(a)'"),
        ("a if a else 2 mm", "cannot compute 'a if a else 2 mm'"),
        ("a +", "cannot read 'a +'"),
        ("a.real", "cannot compute 'a.real'"),
        ("'a'", "cannot compute ''a''"),
        ("a + ξ0", "cannot read 'a + ξ0'"),
        (" + ".join(["a"] * 5000), f"'{'a + ' * 10}... (19,997 characters)' is too long"),
    ],
)
def test_what_no_formula_has(text: str, message: str) -> None:
    with pytest.raises(StudyError) as caught:
        formula_of(text, HERE).unit({"a": "mm"})
    assert caught.value.message == message


@pytest.mark.parametrize(
    ("given", "code", "message", "hint"),
    [
        (
            "parameters: {a: {sets: geometry.a, min: 1 mm}}\nscan: {a: [1 mm, 2 deg]}",
            "unit-wrong",
            "a is in mm at study.yaml:3, and in deg here: 2 deg",
            None,
        ),
        (
            "parameters: {a: {sets: geometry.a, min: 0}}\nscan: {a: [1 mm]}",
            "unit-wrong",
            "a is in mm at study.yaml:3, and without a unit here: 0",
            "write 0 mm",
        ),
        (
            "parameters: {a: {sets: geometry.a, min: 5 mm}}\nscan: {a: [4 mm, 6 mm]}",
            "value-outside",
            "a: 4 mm is below its min, 5 mm",
            None,
        ),
        (
            "parameters: {a: {sets: geometry.a, max: 5 mm, value: 6 mm}}",
            "value-outside",
            "a: 6 mm is above its max, 5 mm",
            None,
        ),
        (
            "parameters: {a: {sets: geometry.a, max: 5 mm, min: 6 mm}}",
            "value-outside",
            "max of a, 5 mm, is below its min, 6 mm",
            None,
        ),
        (
            "parameters: {a: {sets: geometry.x, value: 1 mm}, b: {sets: geometry.x, value: 1 mm}}",
            "place-shared",
            "a and b both set geometry.x",
            None,
        ),
        (
            "parameters: {a: {sets: 'reconstruction.D.P', value: 1}, "
            "b: {sets: ['reconstruction.D.P[x]'], value: 1}}",
            "place-shared",
            "a and b both set reconstruction.D.P[x]",
            None,
        ),
        (
            "parameters: {a: {sets: [geometry.x, geometry.x]}}",
            "place-shared",
            "a sets geometry.x twice",
            None,
        ),
        (
            "geometry: {use: X.xml, with: {x: 1 mm}}\n"
            "parameters: {a: {sets: geometry.x, value: 2 mm}}",
            "place-shared",
            "geometry.x is given here, and by the parameter a",
            "give it once",
        ),
        (
            "parameters: {a: {sets: samples.s.energy}}\nscan: {a: [1 GeV]}",
            "place-invalid",
            "a would change which events are asked for: samples.s.energy",
            "list the values in the sample s",
        ),
        (
            "parameters: {a: {sets: simulation.random.seed}}",
            "option-refused",
            "random.seed is an option that k4Opt sets itself",
            "random numbers: seed: at the top, and stream: in a sample",
        ),
        (
            "parameters: {a: {sets: simulation.enableDetailedShowerMode}}\n"
            "scan: {a: [true, false]}",
            "option-refused",
            "simulation.enableDetailedShowerMode: a parameter cannot set it: it is a flag, which "
            "ddsim cannot switch off on its command line",
            None,
        ),
        (
            "parameters: {a: {sets: samples.s.simulation.steeringFile, value: x.py}}",
            "option-refused",
            "simulation.steeringFile: --steeringFile is not supported: ddsim executes it as "
            "Python, which can change anything k4opt sets",
            None,
        ),
        (
            "parameters: {a: {sets: simulation.physics.list}}\nscan: {a: [1, 2]}",
            "option-refused",
            "simulation.physics.list: must be the name of a physics list, such as FTFP_BERT, "
            "got 1.0",
            None,
        ),
        (
            "parameters: {a: {sets: samples.t.simulation.x, value: 1}}",
            "reference-unknown",
            "there is no sample t",
            "known: s",
        ),
        (
            "parameters: {a: {sets: ECal_cell_size}}",
            "place-invalid",
            "ECal_cell_size is no place that a parameter can set",
            "geometry.CONSTANT, simulation.OPTION, reconstruction.ALGORITHM.PROPERTY, "
            "samples.NAME.simulation.OPTION or measurements.NAME.SETTING",
        ),
        (
            "parameters: {a: {sets: measurements.m.with.threshold}}",
            "place-invalid",
            "measurements.m.with.threshold: with is not part of a place",
            "write measurements.m.threshold",
        ),
        (
            "parameters: {a: {sets: reconstruction.D.P}}\nscan: {a: [1 mm]}",
            "unit-missing",
            "reconstruction.D.P takes a bare number, so say in which unit",
            "sets: {reconstruction.D.P: mm}, if the algorithm expects mm",
        ),
        (
            "parameters: {a: {}}\nscan: {a: [1 mm]}",
            "parameter-invalid",
            "a is varied, but sets nothing, and no formula uses it for what is set",
            "add sets: to a",
        ),
        (
            "parameters: {a: {}}\nscan: {b: [1 mm]}",
            "parameter-invalid",
            "there is no parameter b",
            "known: a",
        ),
        (
            "parameters: {a: {sets: geometry.a}}\nscan: {a: {min: 1 mm, max: 2 mm}}",
            "parameter-invalid",
            "a scan needs values of a, got {min: 1 mm, max: 2 mm}",
            "give a list, or add step:",
        ),
        (
            "parameters: {a: {sets: geometry.a}}\nscan: {a: [1 mm, 1000 um]}",
            "value-invalid",
            "1000 um is given twice",
            None,
        ),
        (
            "parameters: {a: {}, b: {formula: a + c, sets: geometry.b}, c: {}}\nscan: {a: [1 mm]}",
            "parameter-invalid",
            "the formula of b uses c, which has no value here",
            "give c a value:, or vary it",
        ),
        (
            "parameters: {b: {formula: a + 1, sets: geometry.b}}",
            "formula-invalid",
            "the formula of b uses a, which is no parameter",
            "known: b",
        ),
        (
            "parameters: {a: {formula: b}, b: {formula: 2 * a}}",
            "formula-invalid",
            "parameters follow from each other: a > b > a",
            None,
        ),
        (
            "parameters: {a: {formula: 3 mm, sets: geometry.a}}",
            "formula-invalid",
            "the formula of a uses no parameter",
            "write what it comes to as value:",
        ),
        (
            "parameters: {a: {}, b: {formula: 2 * a, sets: geometry.b}}\nscan: {b: [1 mm]}",
            "parameter-invalid",
            "b follows from its formula",
            "vary a",
        ),
        (
            "parameters: {a: {value: 1 mm}, b: {formula: 2 * a, value: 1 mm}}",
            "parameter-invalid",
            "b has a value and a formula",
            None,
        ),
        (
            "parameters: {a: {}, b: {formula: 2 * a, min: 1 deg, sets: geometry.b}}\n"
            "scan: {a: [1 mm]}",
            "unit-wrong",
            "b is in mm by its formula, got 1 deg",
            None,
        ),
        (
            "parameters: {a: {value: 1 mm}, b: {formula: 2 * a, min: 5 mm, sets: geometry.b}}",
            "value-outside",
            "b is 2 mm, below its min, 5 mm",
            None,
        ),
        (
            "parameters: {a: {sets: {reconstruction.D.P: deg}}}\nscan: {a: [1 mm]}",
            "unit-wrong",
            "reconstruction.D.P is given in deg, and a is in mm",
            None,
        ),
        (
            "parameters: {a: {sets: {reconstruction.D.P: mm}}}\nscan: {a: [1, 2]}",
            "unit-wrong",
            "reconstruction.D.P is given in mm, and a has no unit",
            None,
        ),
        (
            "parameters: {a: {sets: {reconstruction.D.P: mm}}}\nscan: {a: [x, y]}",
            "unit-wrong",
            "reconstruction.D.P is given in mm, and a is no quantity",
            None,
        ),
        (
            "parameters: {a: {sets: {reconstruction.D.P: '%'}}}\nscan: {a: [0.1, 0.2]}",
            "unit-wrong",
            "reconstruction.D.P is given in %, and a has no unit",
            None,
        ),
        (
            "parameters: {a: {value: 1 mm}, b: {formula: 2 * a, sets: {reconstruction.D.P: GeV}}}",
            "unit-wrong",
            "reconstruction.D.P is given in GeV, and b is in mm",
            None,
        ),
        (
            "parameters: {lambda: {}, b: {formula: 2 * lambda, sets: geometry.b}}",
            "formula-invalid",
            "lambda means something else in a formula",
            "if it is a parameter, give it another name",
        ),
        (
            "parameters: {a: {sets: geometry.a, min: 0.05}}\nscan: {a: [1 %, 10 %]}",
            "unit-wrong",
            "a is in % at study.yaml:3, and without a unit here: 0.05",
            "write 0.05 %, or 5 % if it is a share of 1",
        ),
        (
            "parameters: {a: {sets: geometry.a, min: 5}}\nscan: {a: [1 mm, 10 um]}",
            "unit-wrong",
            "a is in mm at study.yaml:3, and without a unit here: 5",
            None,
        ),
        (
            "parameters: {a: {value: 1 mm}, b: {sets: geometry.b, formula: 'a # + 2 mm'}}",
            "formula-invalid",
            "a formula has no comments",
            "write it above the parameter, as a comment of the file",
        ),
        (
            "parameters: {a: {sets: reconstruction.D.P}}\nscan: {a: [1 %]}",
            "unit-missing",
            "reconstruction.D.P takes a bare number, so say in which unit",
            "sets: {reconstruction.D.P: '%'}, if the algorithm expects %",
        ),
        (
            "parameters: {a: {sets: reconstruction.use}}\nscan: {a: [one.py, two.py]}",
            "place-invalid",
            "reconstruction.use is no option, so no parameter can change it",
            "write a study for each, and compare them",
        ),
        (
            "parameters: {sqrt: {sets: geometry.a}}",
            "name-invalid",
            "sqrt is the root in a formula: give the parameter another name",
            None,
        ),
    ],
)
def test_mistakes_are_found(refused, given: str, code: str, message: str, hint: str | None) -> None:  # type: ignore[no-untyped-def]
    error = refused(f"{given}\n")
    assert (error.code, error.message, error.hint) == (code, message, hint)
    assert error.place.file == "study.yaml"


@pytest.mark.parametrize(
    "own", ["simulation: {with: {cut: 1*mm}}", "simulation: {with: {cut: null}}"]
)
def test_a_sample_s_own_option_hides_a_parameter(refused, own: str) -> None:  # type: ignore[no-untyped-def]
    text = (
        "simulation: {with: {cut: 5*mm}}\n"
        "parameters: {a: {sets: simulation.cut}}\nscan: {a: [1 mm]}\n"
    )
    error = refused(text, REST.replace("90 deg}", f"90 deg, {own}}}"))
    assert error.code == "place-shared"
    assert error.message == "a does not reach the sample s, which sets simulation.cut itself"


def test_a_sample_with_another_job_needs_a_place_of_its_own(refused, parameters: Read) -> None:  # type: ignore[no-untyped-def]
    rest = REST.replace("90 deg}", "90 deg, reconstruction: other.py}")
    text = (
        "reconstruction: job.py\nparameters: {a: {sets: reconstruction.D.P}}\nscan: {a: [1, 2]}\n"
    )
    error = refused(text, rest)
    assert error.message == ("a does not reach the sample s, which has a reconstruction of its own")
    assert error.hint == "name the samples it is for: samples.NAME.reconstruction.D.P"
    own = parameters(text.replace("sets: rec", "sets: samples.s.rec"), rest)
    assert [target.of for target in own.each["a"].targets] == ["s"]


FILE = "{reconstruction.file: P/S.xml, xpath: \"//a[@n='x']\"}"


def test_a_value_in_a_file_of_the_job(parameters: Read) -> None:
    own = FILE.replace("reconstruction", "samples.s.reconstruction").replace("'x'", "'y'")
    found = parameters(
        f"reconstruction: {{use: job.py, directory: job}}\n"
        f"parameters: {{a: {{sets: [{FILE}, {own}], max: 5}}, "
        "b: {sets: {reconstruction.file: S.xml, xpath: //b, unit: um}}}\n"
        "scan: {a: [1, 2], b: [1 mm]}\n"
    )
    first, second = found.each["a"].targets
    assert (first.kind, first.of, first.file, first.option) == (
        "reconstruction",
        None,
        "P/S.xml",
        "//a[@n='x']",
    )
    assert str(second) == "samples.s.reconstruction.file P/S.xml at //a[@n='y']"
    [b] = found.each["b"].targets
    assert (b.file, b.unit) == ("S.xml", "um")


@pytest.mark.parametrize(
    ("given", "code", "message", "column"),
    [
        (
            FILE.replace("reconstruction", "simulation"),
            "place-invalid",
            "simulation.file: ddsim runs from no directory of its own, so no parameter sets its "
            "files",
            25,
        ),
        (
            FILE.replace("reconstruction", "geometry"),
            "place-invalid",
            "geometry.file is no place that a parameter can set",
            25,
        ),
        (
            FILE.replace("P/S.xml", "../S.xml"),
            "place-invalid",
            "'../S.xml': write the path plainly, without '.', '..' or '//'",
            25,
        ),
        (FILE.replace("//a[@n='x']", "//a["), "place-invalid", "'//a[' is no XPath", 55),
        (
            FILE + ", value: 1 mm",
            "unit-missing",
            "P/S.xml takes a bare number, so say in which unit",
            25,
        ),
        (
            "{reconstruction.file: S.xml, xpath: //a, mode: x}",
            "value-invalid",
            "parameters.a.sets takes {reconstruction.file: FILE, xpath: EXPRESSION}",
            65,
        ),
        (
            f"{FILE}, value: 1}}, b: {{sets: {FILE}, value: 2",
            "place-shared",
            "a and b both set reconstruction.file P/S.xml at //a[@n='x']",
            100,
        ),
    ],
)
def test_mistakes_in_a_value_in_a_file(
    refused, given: str, code: str, message: str, column: int
) -> None:  # type: ignore[no-untyped-def]
    text = (
        f"reconstruction: {{use: job.py, directory: job}}\nparameters: {{a: {{sets: {given}}}}}\n"
    )
    error = refused(text)
    assert (error.code, error.message.startswith(message)) == (code, True), error.message
    assert (error.place.line, error.place.column) == (3, column)


def test_a_search_inside_a_search(workspace: Callable[..., Path], parameters: Read) -> None:
    search = "strategy: grid, objectives: [{minimize: m.x}]"
    text = "parameters: {a: {sets: geometry.a}, b: {sets: reconstruction.D.b}}\noptimize: {"
    found = parameters(
        f"{text}{search}, parameters: {{a: {{min: 1 mm, max: 2 mm}}}}, "
        f"inner: {{{search}, parameters: {{b: [1, 2]}}}}}}\n"
    )
    assert [list(level) for level in found.levels] == [["a"], ["b"]]
    assert isinstance(found.levels[0]["a"], Interval)
    with pytest.raises(StudyError, match="a is varied in the search and in the one inside it"):
        parameters(
            f"{text}{search}, parameters: {{a: [1 mm]}}, "
            f"inner: {{{search}, parameters: {{a: [2 mm]}}}}}}\n"
        )


def test_texts_and_booleans_can_be_varied(parameters: Read) -> None:
    found = parameters(
        "parameters: {physics: {sets: simulation.physics.list}, on: {sets: reconstruction.D.On}}\n"
        "scan: {physics: [QGSP_BERT, FTFP_BERT], on: [true, false]}\n"
    )
    assert found.levels[0]["physics"] == ("QGSP_BERT", "FTFP_BERT")
    assert found.each["on"].unit is None


# --- the parameters of a study that names a problem -----------------------------------------------

PROBLEM = """\
geometry: {use: X.xml, with: {Layers: 40}}
parameters:
  cell: {sets: geometry.cell, min: 1 mm}
  open: {sets: measurements.shower.open}
  cut: {sets: measurements.shower.cut, value: 1 keV}
  threshold: {sets: measurements.shower.threshold}
  range: {sets: simulation.range, value: 1 mm}
  layers: {sets: geometry.Layers}
  radius: {sets: geometry.radius, value: 2 m}
  shell: {formula: radius + 1 mm, sets: measurements.shower.radius}
measurements: {shower: {use: 'm.py:M', with: {threshold: 1 keV}}}
samples: {photons: {particle: gamma, energy: 1 GeV, theta: 90 deg}}
"""
OWN = """\
measurements: {mine: {use: 'm.py:M', with: {threshold: 1 keV}}}
samples: {more: {particle: e-, energy: 1 GeV, theta: 90 deg}}
"""


@pytest.mark.parametrize(
    "given",
    [
        "scan: {cell: [2 mm]}",
        "scan: {open: [2 keV]}",
        "scan: {radius: [3 m]}",
        "parameters: {n: {}, c: {formula: 100 mm / n, sets: geometry.cell}}\nscan: {n: [10, 20]}",
        "parameters: {gap: {sets: geometry.gap}}\nscan: {gap: [3 mm]}",
        "parameters: {t: {sets: reconstruction.D.P}}\nscan: {t: [1, 2]}",
        "parameters: {t: {sets: measurements.mine.cut, value: 1 keV}}",
        "parameters: {t: {sets: samples.more.simulation.cut}}\nscan: {t: [1 mm]}",
        "parameters: {a: {}, gap: {formula: 2 * a, sets: geometry.gap}}\nscan: {a: [3 mm]}",
    ],
)
def test_a_study_of_a_problem_may(workspace: Callable[..., Path], given: str) -> None:
    read(workspace(problem=PROBLEM, study=f"problem: problem.yaml\n{given}\n{OWN}"))


@pytest.mark.parametrize(
    ("given", "message"),
    [
        (
            "parameters: {gap: {sets: geometry.gap, value: 3 mm}}",
            "gap changes geometry.gap in every candidate, which changes the problem",
        ),
        (
            "parameters: {o: {value: 1 mm}, gap: {formula: 0 * o + 3 mm, sets: geometry.gap}}",
            "gap changes geometry.gap in every candidate, which changes the problem",
        ),
        (
            "parameters: {n: {sets: geometry.Layers}}\nscan: {n: [10, 20]}",
            "geometry.Layers is fixed by the problem",
        ),
        (
            "parameters: {t: {sets: measurements.shower.threshold}}\nscan: {t: [1 keV]}",
            "measurements.shower.threshold belongs to the problem",
        ),
        (
            "parameters: {t: {sets: samples.photons.simulation.cut}}\nscan: {t: [1 mm]}",
            "samples.photons.simulation.cut belongs to the problem",
        ),
        (
            "parameters: {t: {sets: simulation.cut}}\nscan: {t: [1 mm]}",
            "simulation.cut changes the samples of the problem",
        ),
        ("scan: {cut: [5 keV]}", "cut changes measurements.shower.cut, which the problem says"),
        (
            "scan: {threshold: [5 keV]}",
            "threshold changes measurements.shower.threshold, which the problem says",
        ),
        ("scan: {range: [5 mm]}", "range changes simulation.range, which the problem says"),
        (
            "parameters: {d: {formula: 1 * cut, sets: {reconstruction.D.P: GeV}}}\n"
            "scan: {cut: [2 keV]}",
            "cut changes measurements.shower.cut, which the problem says",
        ),
        ("scan: {layers: [30]}", "layers changes geometry.Layers, which the problem says"),
    ],
)
def test_a_study_of_a_problem_may_not(refused, given: str, message: str) -> None:  # type: ignore[no-untyped-def]
    error = refused(f"problem: problem.yaml\n{given}\n", OWN, problem=PROBLEM)
    assert (error.code, error.message) == ("problem-fixed", message)
    assert error.place.file == "study.yaml"


def test_many_values_are_exact(parameters: Read) -> None:
    found = parameters(
        "parameters: {a: {sets: geometry.a}}\nscan: {a: {min: 0 mm, max: 1 mm, step: 0.1 mm}}\n"
    )
    domain = found.levels[0]["a"]
    assert isinstance(domain, tuple)
    assert [value.value for value in domain][3] == Decimal("0.3")  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "unused",
    [
        "r1: {sets: geometry.r1}, r2: {formula: r1 + 11 mm, sets: geometry.r2}",
        "r1: {min: 1 mm}, gap: {}, r2: {formula: r1 + gap, sets: geometry.r2}",
        "r1: {}, r2: {formula: 2 * r1, min: 10 mm, sets: {reconstruction.D.P: mm}}",
        "r1: {}, r2: {formula: r1 + 1 mm}, r3: {formula: r2 + 1 mm, sets: geometry.r3}",
        "r1: {sets: geometry.x}, r2: {sets: geometry.x}, r3: {sets: samples.gone.simulation.cut}",
    ],
)
def test_what_a_study_does_not_use_needs_no_unit(parameters: Read, unused: str) -> None:
    text = f"parameters: {{cell: {{sets: geometry.cell}}, {unused}}}\nscan: {{cell: [5 mm]}}\n"
    assert values(parameters(text), cell="5 mm") == {"cell": "5 mm"}


@pytest.mark.parametrize("n", [3, 6, 7, 9, 11, 13])
def test_rounding_puts_no_candidate_beyond_its_limit(parameters: Read, n: int) -> None:
    text = f"""parameters:
  total: {{value: 10 mm, sets: geometry.t}}
  layer: {{formula: total / {n}}}
  depth: {{formula: {n} * layer, min: 10 mm, max: 10 mm, sets: geometry.d}}
  rest: {{formula: total - {n} * layer, min: 0 mm, max: 0 mm, sets: geometry.r}}
  root: {{formula: sqrt({n}) * sqrt({n}) * total, max: {10 * n} mm, sets: geometry.s}}
"""
    assert values(parameters(text))["rest"] == "0 mm"


def test_a_formula_replaces_a_value_as_a_varied_parameter_does(parameters: Read) -> None:
    text = """parameters: {noise: {}, cut: {formula: 5 * noise, sets: measurements.m.threshold}}
scan: {noise: [1 keV, 2 keV]}
"""
    assert values(parameters(text), noise="2 keV") == {"noise": "2 keV", "cut": "10 keV"}


def test_a_formula_may_take_several_lines(parameters: Read) -> None:
    text = """parameters:
  a: {value: 1 mm}
  b:
    sets: geometry.b
    formula: |
      a
      + 2 mm
"""
    assert values(parameters(text))["b"] == "3 mm"


def test_only_a_parameter_with_a_value_stands_in_the_way(refused, parameters: Read) -> None:  # type: ignore[no-untyped-def]
    text = """parameters:
  t: {sets: 'reconstruction.D.P[x]'}
  u: {sets: samples.s.reconstruction.D.P}
scan: {t: [1, 2]}
"""
    parameters(text)
    error = refused(text.replace("D.P}", "D.P, value: 3}"))
    assert error.message == "t does not reach the sample s, where u sets it"


def test_a_value_where_nothing_varies_it_is_not_checked_where_something_does(
    parameters: Read,
) -> None:
    found = parameters(
        "parameters:\n"
        "  a: {value: 1 mm, sets: geometry.a}\n"
        "  b: {formula: 2 * a, min: 5 mm, sets: geometry.b}\n"
        "scan: {a: [3 mm, 4 mm]}\n"
    )
    assert found.values({})[0] == {}
    assert values(found, a="3 mm") == {"a": "3 mm", "b": "6 mm"}


def test_the_limits_of_a_place_hold_for_every_parameter(refused, parameters: Read) -> None:  # type: ignore[no-untyped-def]
    offered = "cell: {sets: geometry.cell, min: 0.5 mm, max: 9 mm}"
    error = refused(
        f"parameters: {{{offered}, c: {{sets: geometry.cell, min: 0.1 mm}}}}\n"
        "scan: {c: [0.2 mm]}\n"
    )
    assert error.message == "c: 0.2 mm is below its min, 0.5 mm"
    found = parameters(
        f"parameters: {{{offered}, n: {{}}, c: {{formula: 8 mm / n, sets: geometry.cell}}}}\n"
        "scan: {n: [1, 2, 20]}\n"
    )
    assert found.values({"n": value_of(20, HERE)})[1] == {"c": "c is 0.4 mm, below its min, 0.5 mm"}
    error = refused(
        f"parameters: {{{offered}, c: {{sets: geometry.cell}}}}\nscan: {{c: [2 deg]}}\n"
    )
    assert error.message == (
        "c sets geometry.cell as cell does, which has the min 0.5 mm: they do not fit together"
    )


def test_limits_are_those_of_what_the_place_receives(refused, parameters: Read) -> None:  # type: ignore[no-untyped-def]
    offered = "res: {sets: reconstruction.V.R, min: 5, max: 50}"
    um = f"parameters: {{{offered}, p: {{sets: {{reconstruction.V.R: um}}}}}}\n"
    um += "scan: {p: [VALUES]}\n"
    found = parameters(um.replace("VALUES", "0.01 mm, 50 um")).each["p"]
    assert (str(found.min), str(found.max)) == ("5 um", "50 um")
    assert refused(um.replace("VALUES", "4 um")).message == "p: 4 um is below its min, 5 um"
    percent = um.replace(": um", ": '%'")
    assert len(parameters(percent.replace("VALUES", "20 %")).levels[0]["p"]) == 1  # type: ignore[arg-type]
    assert refused(percent.replace("VALUES", "70 %")).message == "p: 70 % is above its max, 50 %"
    of_one = "a: {sets: simulation.cut, min: 1 mm}, b: {sets: samples.s.simulation.cut}"
    error = refused(f"parameters: {{{of_one}}}\nscan: {{b: [0.1 mm]}}\n")
    assert error.message == "b: 0.1 mm is below its min, 1 mm"


@pytest.mark.parametrize(
    ("offered", "scan", "message"),
    [
        (
            "sets: reconstruction.D.P, min: 0",
            "0.1 GeV",
            "without a unit at base.yaml:2, and in GeV",
        ),
        ("sets: geometry.a, min: 0.5 mm", "1", "in mm at base.yaml:2, and without a unit here: 1"),
        ("sets: reconstruction.D.P", "1 mm", "takes a bare number"),
        ("sets: {reconstruction.D.P: mm}", "1", "is given in mm, and a has no unit"),
    ],
)
def test_a_wrong_unit_is_found_where_the_study_says_it(  # type: ignore[no-untyped-def]
    refused, offered: str, scan: str, message: str
) -> None:
    base = f"parameters: {{a: {{{offered}}}}}\n"
    for own in (f"scan: {{a: [{scan}]}}", f"parameters: {{a: {{value: {scan}}}}}"):
        error = refused(f"include: base.yaml\n{own}\n", base=base)
        assert message in error.message
        assert error.place.file == "study.yaml"


@pytest.mark.parametrize("unit", ["deg", "rad", "mrad"])
@pytest.mark.parametrize("takes", ["deg", "rad", "mrad"])
def test_an_angle_at_its_limit_is_within_it(parameters: Read, unit: str, takes: str) -> None:
    sets = f"sets: {{reconstruction.D.Tilt: {takes}}}"
    for number in ("0.1", "0.3", "1.5707963267948966", "6", "22.5", "30", "60", "90"):
        angle = f"{number} {unit}"
        base = f"parameters: {{tilt: {{{sets}, min: {angle}, max: {angle}}}}}\n"
        study = f"parameters: {{t: {{{sets}}}}}\nscan: {{t: [{angle}]}}\n"
        parameters(f"include: base.yaml\n{study}", base=base)
