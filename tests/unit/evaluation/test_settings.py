"""The settings of an evaluator: what a class declares, what a problem gives it, and what a
parameter may set."""

from __future__ import annotations

import dataclasses
import decimal
import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any, ClassVar, Literal, Optional

import pytest

from k4opt.evaluation import (
    EvaluationContractError,
    Evaluator,
    Setting,
    check_bound,
    check_class,
    declared_settings,
    given_settings,
    load_evaluator,
    units,
)


class Tuned(Evaluator):
    name, version = "demo.tuned", "1"

    threshold: float = Setting(unit="GeV", min=0, about="Energy of a hit")
    layers: int
    scale: float = 1
    field: str = "layer"
    strict: bool = False
    mode: Literal["fast", "full"] = "fast"
    energies: tuple[float, ...] = Setting((10.0, 45.6), unit="GeV", above=0)
    windows: Mapping[str, float] = Setting({"low": 0.5}, max=1)
    cut: float | None = Setting(None, unit="mm")
    tilt: float = Setting(0.0, unit="rad")
    # neither has a type, so neither is a setting
    CORE = 20.0
    metrics = {"n": "1"}


GIVEN: dict[str, Any] = {"threshold": {"value": 70, "unit": "keV"}, "layers": 11}


def given(**settings: Any) -> Mapping[str, Any]:
    return given_settings(Tuned, GIVEN | settings)


def test_an_instance_has_its_settings_as_attributes_which_nothing_changes() -> None:
    tuned = Tuned(**given(energies={"value": [20, 5e4], "unit": "MeV"}, windows={"low": 1}))
    assert (tuned.threshold, tuned.layers, tuned.scale, tuned.mode) == (70e-6, 11, 1.0, "fast")
    assert isinstance(tuned.scale, float)
    assert (tuned.energies, tuned.windows, tuned.cut) == ((0.02, 50.0), {"low": 1.0}, None)
    with pytest.raises(dataclasses.FrozenInstanceError):
        tuned.layers = 12  # type: ignore[misc]
    with pytest.raises(TypeError):
        tuned.windows["low"] = 2  # type: ignore[index]


def test_a_subclass_has_the_settings_of_its_base() -> None:
    class More(Tuned):
        layers: int = 40
        rings: int

    assert given_settings(More, {"threshold": GIVEN["threshold"], "rings": 3})["layers"] == 40
    assert [*declared_settings(More)] == [*declared_settings(Tuned), "rings"]


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"layers": True}, "settings.layers must be an integer, got True"),
        ({"layers": 1.5}, "settings.layers must be an integer, got 1.5"),
        ({"scale": True}, "settings.scale must be a number, got True"),
        ({"scale": math.inf}, "settings.scale must be a number, got inf"),
        ({"scale": 10**400}, "settings.scale is too large a number"),
        ({"field": 3}, "settings.field must be a text, got 3"),
        ({"strict": 0}, "settings.strict must be true or false, got 0"),
        ({"mode": "slow"}, "settings.mode must be one of fast, full, got 'slow'"),
        ({"energies": {"value": 10, "unit": "GeV"}}, "settings.energies must be a list, got 10"),
        ({"windows": [1]}, r"settings.windows must be a mapping, got \[1\]"),
        ({"windows": {"low": 2}}, "settings.windows.low must be at most 1, got 2"),
        ({"scale": None}, "settings.scale must be a number, got None"),
        ({"layer": 1}, "Tuned has no setting 'layer'; did you mean 'layers'"),
        ({"CORE": 1.0}, "no setting 'CORE', but a constant; to make it one, write CORE: float ="),
        ({"zeta": 1}, "Tuned has no setting 'zeta'; it has threshold, layers"),
    ],
)
def test_what_a_setting_does_not_take_is_refused(changes: dict[str, Any], message: str) -> None:
    with pytest.raises(EvaluationContractError, match=message):
        given(**changes)


def test_a_setting_without_a_default_must_be_given_unless_a_parameter_sets_it() -> None:
    with pytest.raises(
        EvaluationContractError, match=r"threshold \(Energy of a hit\), layers must be given"
    ):
        given_settings(Tuned, {})
    assert "layers" not in given_settings(Tuned, {"threshold": GIVEN["threshold"]}, ["layers"])


@pytest.mark.parametrize("blank", ["", "  "])
def test_a_required_text_cannot_be_blank_but_an_optional_one_can(blank: str) -> None:
    class Named(Evaluator):
        name, version = "demo.named", "1"
        tree: str
        label: str = "x"

    with pytest.raises(EvaluationContractError, match=r"settings\.tree must not be blank"):
        given_settings(Named, {"tree": blank})
    assert given_settings(Named, {"tree": "t", "label": blank})["label"] == blank


# --- units -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (70, r"threshold \(Energy of a hit\) needs a unit, such as {value: 70, unit: GeV}; got 70"),
        ({"value": 70, "unit": "keV", "extra": 1}, "needs a unit"),
        ({"value": True, "unit": "keV"}, "must be a number, got True"),
        ({"value": math.inf, "unit": "keV"}, "must be a number, got inf"),
        ({"value": 10**320, "unit": "keV"}, r"\(Energy of a hit\): too large to express in GeV"),
        ({"value": 1e308, "unit": "TeV"}, "too large to express in GeV"),
        ({"value": 1e-300, "unit": "eV"}, "too small to express in GeV"),
        ({"value": 5e-324, "unit": "GeV"}, "too small to express in GeV"),
        ({"value": 70, "unit": "mm"}, r"unit must be one of energy \(eV, keV, MeV, GeV, TeV\)"),
        ({"value": 70, "unit": "kev"}, "unit must be one of energy"),
        ({"value": -1, "unit": "keV"}, r"must be at least 0 GeV, got -1e-06"),
    ],
)
def test_a_setting_with_a_unit_needs_a_number_and_a_unit_of_its_kind(
    value: Any, message: str
) -> None:
    with pytest.raises(EvaluationContractError, match=message):
        given(threshold=value)


def test_each_number_of_a_list_is_converted_and_checked() -> None:
    with pytest.raises(EvaluationContractError, match=r"{value: \[10, 50\], unit: GeV}"):
        given(energies=(10, 50))
    with pytest.raises(EvaluationContractError, match=r"energies\[1\] must be above 0 GeV, got 0"):
        given(energies={"value": [10, 0], "unit": "GeV"})


def test_a_conversion_is_exact_whatever_the_decimal_context() -> None:
    # an evaluator or a library it imports may narrow the context of the process
    with decimal.localcontext(prec=5):
        assert given(threshold={"value": 123.456789, "unit": "GeV"})["threshold"] == 123.456789
        assert units.convert(123.456789, "GeV", "MeV") == 123456.789
    assert given(threshold={"value": 10**310, "unit": "eV"})["threshold"] == 1e301
    assert given(threshold={"value": 0, "unit": "keV"})["threshold"] == 0.0


def test_an_angle_may_be_given_in_degrees_and_a_time_in_any_unit() -> None:
    assert given(tilt={"value": 180, "unit": "deg"})["tilt"] == math.pi
    assert units.convert(100, "mrad", "rad") == 0.1
    assert units.convert(math.pi, "rad", "deg") == 180
    assert units.convert(90, "deg", "mrad") == pytest.approx(500 * math.pi)
    assert (units.convert(30, "ps", "ns"), units.convert(1, "s", "ns")) == (0.03, 1e9)


# --- classes that cannot be ------------------------------------------------------------------


def declaring(**attributes: Any) -> type[Evaluator]:
    """A class with these settings, each ``(type, default)`` or a type."""
    body: dict[str, Any] = {"name": "demo.odd", "version": "1", "__annotations__": {}}
    for name, each in attributes.items():
        kind, *default = each if isinstance(each, tuple) else (each,)
        body["__annotations__"][name] = kind
        if default:
            body[name] = default[0]
    return type("Odd", (Evaluator,), body)


@pytest.mark.parametrize(
    ("setting", "message"),
    [
        (tuple[Path, ...], "Odd.x: a setting cannot be .*; use bool, int, float, str"),
        (Mapping[str, Path], "Odd.x: a setting cannot be"),
        ((Path, "table.csv"), r"Odd.x: write Path\('table.csv'\)"),
        ((Path, Setting(unit="mm")), "Odd.x: only a float"),
        (dict, "a setting cannot be"),
        (tuple[float, float], "a setting cannot be"),
        (int | str, "a setting cannot be"),
        ((int, "many"), "Odd.x must be an integer, got 'many'"),
        ((float, Setting(-1.0, min=0)), "Odd.x must be at least 0, got -1.0"),
        ((float, Setting(unit="furlong")), "Odd.x: unit must be one of eV, .*deg.*, got 'furlong'"),
        ((int, Setting(unit="mm")), "Odd.x: only a float, or a tuple of them, has a unit"),
        ((str, Setting(min=1)), "Odd.x: only a number has limits"),
        ((float, Setting(min="1")), "Odd.x: min must be a number"),  # type: ignore[call-overload]
        ((int, Setting(about=" ")), "Odd.x: about must be a text"),
    ],
)
def test_a_setting_that_no_problem_could_give_is_the_evaluators_mistake(
    setting: Any, message: str
) -> None:
    with pytest.raises(EvaluationContractError, match=message):
        declared_settings(declaring(x=setting))


def test_a_class_whose_settings_are_not_what_they_look_like_is_refused() -> None:
    with pytest.raises(EvaluationContractError, match="a default cannot be a list or a dict"):
        declaring(x=(list, [1]))
    with pytest.raises(EvaluationContractError, match=r"Odd\.metrics is k4opt's own and no"):
        declaring(metrics=(dict, {}))
    with pytest.raises(EvaluationContractError, match=r"Odd\.check is k4opt's own"):
        declaring(check=(bool, True))
    with pytest.raises(EvaluationContractError, match=r"write its type again .* scale: \.\.\. = 2"):

        class Silent(Tuned):
            scale = 2  # a dataclass would keep the default of the base

    with pytest.raises(EvaluationContractError, match=r"Made has an __init__\(\)"):

        class Made(Evaluator):
            def __init__(self) -> None: ...

    class Limited(Evaluator):
        cut: float = Setting(1.0, unit="GeV", above=0, about="a cut")

    dropped = (
        r"Again\.cut has a unit or limits .* cut: \.\.\. = Setting\(2\.0, unit='GeV', above=0\)"
    )
    with pytest.raises(EvaluationContractError, match=dropped):
        type("Again", (Limited,), {"__annotations__": {"cut": float}, "cut": 2.0})
    with pytest.raises(EvaluationContractError, match=r"= Setting\(unit='GeV', above=0\)"):
        type("Again", (Limited,), {"__annotations__": {"cut": float}})  # no default either
    with pytest.raises(EvaluationContractError, match=r"its type again .* = Setting\(2\.0, unit"):
        type("Again", (Limited,), {"cut": 2.0})

    class Wider(Limited):
        cut: float = Setting(2.0, unit="GeV")

    assert declared_settings(Wider)["cut"].default == 2.0

    with pytest.raises(EvaluationContractError, match=r"about is k4opt's own and no setting"):

        class Described(Evaluator):
            about: str = "what it measures"

    with pytest.raises(TypeError, match="unexpected keyword argument 'minimum'"):
        Setting(minimum=0)  # type: ignore[call-overload]

    class Constant(Tuned):
        table: ClassVar[tuple[int, ...]] = (1, 2)

    assert "table" not in declared_settings(Constant)


def test_types_written_as_text_are_read_too(tmp_path: Path) -> None:
    file = tmp_path / "postponed.py"
    file.write_text(
        "from __future__ import annotations\n"
        "from k4opt.evaluation import Evaluator, Setting\n\n\n"
        "class Postponed(Evaluator):\n"
        '    name, version = "demo.postponed", "1"\n'
        '    x: float = Setting(unit="mm")\n\n'
        "    def evaluate(self):\n"
        "        return {}\n"
    )
    cls = load_evaluator(f"{file}:Postponed")
    assert given_settings(cls, {"x": {"value": 1, "unit": "cm"}}) == {"x": 10.0}


# --- settings that parameters set ------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "values", "unit"),
    [
        ("threshold", float, "keV"),
        ("threshold", int, "TeV"),
        ("scale", float, None),
        ("scale", int, None),
        ("layers", int, None),
        ("field", str, None),
        ("strict", bool, None),
        ("mode", str, None),
        ("cut", float, "cm"),
        ("tilt", float, "deg"),
    ],
)
def test_a_parameter_sets_a_setting_its_values_fit(
    name: str, values: type, unit: str | None
) -> None:
    check_bound(Tuned, name, values, unit)


@pytest.mark.parametrize(
    ("name", "values", "unit", "message"),
    [
        ("layer", int, None, "Tuned has no setting 'layer'; did you mean 'layers'"),
        (
            "threshold",
            float,
            None,
            r"'threshold' needs a unit of energy \(eV, keV, MeV, GeV, TeV\), but the parameter's "
            "values are numbers without a unit",
        ),
        ("threshold", float, "mm", "but the parameter's values are numbers in mm"),
        ("threshold", str, None, "but the parameter's values are texts"),
        ("scale", float, "mm", "'scale' has no unit, but the parameter's values are numbers in mm"),
        ("scale", bool, None, "'scale' is a number, but the parameter's values are true or false"),
        ("layers", float, None, "'layers' is an integer, but the parameter's values are numbers"),
        ("field", int, None, "'field' is a text"),
        ("strict", int, None, "'strict' is true or false"),
        ("mode", int, None, "'mode' is one of fast, full"),
        ("windows", float, None, "'windows' is a mapping, which no parameter can set"),
        ("energies", float, "GeV", "'energies' is a list, which no parameter can set"),
    ],
)
def test_a_parameter_cannot_set_a_setting_its_values_do_not_fit(
    name: str, values: type, unit: str | None, message: str
) -> None:
    with pytest.raises(EvaluationContractError, match=message):
        check_bound(Tuned, name, values, unit)


@pytest.mark.parametrize("number", [10**400, -(10**400)])
def test_a_number_beyond_any_float_is_too_large(number: int) -> None:
    with pytest.raises(EvaluationContractError, match="too large to express in GeV"):
        given_settings(Tuned, GIVEN | {"threshold": {"value": number, "unit": "GeV"}})


def test_a_literal_lists_no_float() -> None:
    class Halves(Evaluator):
        half: Literal[0.5, 1.5]  # type: ignore[valid-type]

    with pytest.raises(EvaluationContractError, match="a setting cannot be"):
        declared_settings(Halves)


def test_a_declaration_that_is_incomplete_or_wrong_is_named() -> None:
    class Bare(Evaluator):
        windows: Mapping  # type: ignore[type-arg]

    with pytest.raises(EvaluationContractError, match=r"Bare\.windows: a setting cannot be"):
        declared_settings(Bare)

    for wrong in ([1], "1", True, math.inf):

        class Limited(Evaluator):
            cut: float = Setting(min=wrong)  # type: ignore[arg-type]

        with pytest.raises(EvaluationContractError, match=r"Limited\.cut: min must be a number"):
            declared_settings(Limited)


def test_settings_of_a_base_that_is_no_evaluator_are_refused() -> None:
    class Cuts:
        cut: float = 0.5

    class Limited:
        cut = Setting(0.5, unit="GeV")

    for base in (Cuts, Limited):
        with pytest.raises(EvaluationContractError, match=rf"write class {base.__name__}\(Evalu"):
            type("Mixed", (base, Evaluator), {})


def test_a_default_of_any_base_cannot_be_changed_without_its_type() -> None:
    class First(Evaluator):
        x: float = 1.0

    class Second(Evaluator):
        n: float = 3.0

    with pytest.raises(EvaluationContractError, match="n is a setting of its base: write its type"):
        type("Both", (First, Second), {"n": 9.0})


def test_bases_that_disagree_on_a_default_are_refused() -> None:
    class Base(Evaluator):
        cut: float = 1.0

    class Same(Base):
        window: float = 2.0

    class Other(Base):
        cut: float = 5.0

    assert declared_settings(type("Fine", (Other, Same), {}))["cut"].default == 5.0
    with pytest.raises(EvaluationContractError, match=r"cut: its bases declare it differently"):
        type("Mixed", (Same, Other), {})


def test_a_setting_that_is_none_in_a_base_is_refused() -> None:
    class Constant(Evaluator):
        cut = 0.5

    class Plain:
        cut = 7.0

    class Typed:
        cut: ClassVar[float] = 0.5

    class Base(Evaluator):
        cut: float = 1.0

    own = {"cut": 0.7, "__annotations__": {"cut": float}}
    for bases, its in (((Constant,), own), ((Plain, Evaluator), own), ((Plain, Base), {}),
                       ((Typed, Base), {})):  # fmt: skip
        said = rf"Mixed\.cut is a setting, but in its base .*{bases[0].__name__} it is none"
        with pytest.raises(EvaluationContractError, match=said):
            type("Mixed", bases, its)


def test_bases_that_disagree_on_a_unit_or_a_limit_are_refused() -> None:
    class Base(Evaluator):
        cut: float = Setting(3.0, unit="GeV")

    class Near(Base):
        pass

    class Far(Base):
        cut: float = Setting(3.0, unit="MeV", above=0)

    with pytest.raises(EvaluationContractError, match=r"cut: its bases declare it differently"):
        type("Diamond", (Near, Far), {})
    own = {"cut": 1.0, "__annotations__": {"cut": float}}
    with pytest.raises(EvaluationContractError, match="has a unit or limits in its base"):
        type("Diamond", (Near, Far), own)


def test_the_class_has_no_value_of_a_setting() -> None:
    class Counts(Evaluator):
        cut: float = 0.5
        width: float = Setting(1.0, unit="mm")

    class Sub(Counts):
        cut: float = 0.7

    for cls in (Counts, Sub):
        assert not hasattr(cls, "cut") and not hasattr(cls, "width")
    assert (Sub().cut, Sub().width, Counts().cut) == (0.7, 1.0, 0.5)


def test_check_must_be_a_method() -> None:
    its = {"name": "demo.x", "version": "1", "evaluate": lambda self: {}, "check": True}
    with pytest.raises(EvaluationContractError, match=r"Odd\.check must be a method"):
        check_class(type("Odd", (Evaluator,), its))


@pytest.mark.parametrize("method", ["evaluate", "check", "extra_metrics"])
@pytest.mark.parametrize("kind", [classmethod, staticmethod])
def test_a_method_that_would_not_see_the_settings_is_refused(method: str, kind: Any) -> None:
    its = {"name": "demo.blind", "version": "1", "evaluate": lambda self: {}}
    blind = type("Blind", (Evaluator,), its | {method: kind(lambda *_: {})})
    said = rf"Blind\.{method} would not see the settings.*remove the @{kind.__name__}"
    with pytest.raises(EvaluationContractError, match=said):
        check_class(blind)


def test_a_setting_without_a_type_is_refused() -> None:
    with pytest.raises(EvaluationContractError, match=r"cut needs a type: write cut: float ="):
        type("Untyped", (Evaluator,), {"cut": Setting(unit="GeV")})


def test_a_setting_that_a_base_made_a_constant_is_none() -> None:
    class Free(Evaluator):
        cut: float = 0.5

    class Held(Free):
        cut: ClassVar[float] = 0.6  # type: ignore[misc]

    other = type("Other", (Held,), {"cut": 0.7})
    assert declared_settings(other) == {} and other().cut == 0.7


def test_a_base_that_keeps_k4opt_from_its_subclasses_is_refused() -> None:
    class Registry(Evaluator):
        def __init_subclass__(cls) -> None:
            pass

    its = {"name": "demo.x", "version": "1", "evaluate": lambda self: {}}
    with pytest.raises(EvaluationContractError, match=r"must call super\(\)\.__init_subclass__"):
        check_class(type("Listed", (Registry,), its))


def test_an_evaluator_is_no_dataclass_of_its_own() -> None:
    @dataclasses.dataclass
    class Again(Evaluator):
        name, version = "demo.again", "1"
        cut: float = Setting(unit="GeV", above=0)

        def evaluate(self) -> Any:
            return {}

    with pytest.raises(EvaluationContractError, match="remove @dataclass"):
        check_class(Again)


@pytest.mark.parametrize("limits", [{"min": 10, "max": 5}, {"above": 5, "max": 5}])
def test_limits_that_no_value_is_within_are_refused(limits: dict[str, float]) -> None:
    its = {"n": Setting(**limits), "__annotations__": {"n": int}}
    with pytest.raises(EvaluationContractError, match="n: no value is within its limits"):
        declared_settings(type("Empty", (Evaluator,), its))


def test_a_type_reads_the_same_in_every_version_of_python() -> None:
    class Kinds(Evaluator):
        name, version, metrics = "demo.kinds", "1", {"n": "1"}
        a: float
        b: float | None = None
        c: Optional[int] = None  # noqa: UP045 - what Python 3.13 makes of some T | None
        d: Literal["x", "y"] | None = None
        e: tuple[float, ...] = ()
        f: Mapping[str, int] = Setting({})
        g: None | str = None  # noqa: RUF036

    assert [each.kind for each in declared_settings(Kinds).values()] == [
        "float",
        "float | None",
        "int | None",
        "Literal['x', 'y'] | None",
        "tuple[float, ...]",
        "Mapping[str, int]",
        "str | None",
    ]
