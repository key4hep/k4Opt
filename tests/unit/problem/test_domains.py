"""What a study searches of a parameter: its search domain, read (``domain_of``) and checked
against the problem (``check_domains``), and a value's membership (``in_domain``), apart from the
values the parameter takes (``validate_value``)."""

from __future__ import annotations

import re
from typing import Any

import pytest

from k4opt.problem import CandidateError, Domain, Parameter, ProblemConfigError, parse_problem
from k4opt.problem.candidate import in_domain, validate_value
from k4opt.problem.domains import check_domains, check_values, domain_of
from tests.support.problems import document

SHOWER = "calo.single_particle_shower"
CELL = Parameter("cell", "continuous", ())
LAYERS = Parameter("layers", "integer", ())
MODE = Parameter("mode", "categorical", (), choices=("fast", "slow", "safe"))
SCALE = Parameter("scale", "categorical", (), choices=(1, 2.5))


def read(parameter: Parameter, raw: object) -> Domain:
    return domain_of(parameter, raw, f"optimization.parameters.{parameter.name}")


@pytest.mark.parametrize(
    ("parameter", "raw", "domain"),
    [
        (CELL, {"range": [2.5, 20]}, Domain(range=(2.5, 20))),
        (LAYERS, {"range": [10, 60]}, Domain(range=(10, 60))),
        # a continuous parameter searched through a finite set: the problem is unchanged
        (CELL, {"values": [2.5, 5.1, 10]}, Domain(values=(2.5, 5.1, 10))),
        (LAYERS, {"values": [20, 40]}, Domain(values=(20, 40))),
        # a categorical parameter: all its choices, or some of them
        (MODE, {}, Domain(values=("fast", "slow", "safe"))),
        (MODE, None, Domain(values=("fast", "slow", "safe"))),
        (MODE, {"values": ["safe", "fast"]}, Domain(values=("safe", "fast"))),
    ],
)
def test_a_domain_is_an_interval_or_a_finite_set(
    parameter: Parameter, raw: object, domain: Domain
) -> None:
    found = read(parameter, raw)
    assert found == domain
    assert read(parameter, found.to_dict()) == found


@pytest.mark.parametrize(
    ("parameter", "raw", "message"),
    [
        (CELL, {}, "a continuous parameter needs range: [low, high] or values: [...]"),
        (LAYERS, None, "an integer parameter needs range"),
        (CELL, {"range": [1, 2], "values": [1]}, "needs one of range: (an interval) and"),
        (CELL, {"bounds": [1, 2]}, "unknown key(s) ['bounds']"),
        (CELL, [1, 2], "must be a mapping, got list"),
        (MODE, {"range": [1, 2]}, "range: a categorical parameter is searched by its values"),
        # a range
        (CELL, {"range": [8, 4]}, "low must be smaller than high, got [8, 4]"),
        (CELL, {"range": [4, 4]}, "low must be smaller than high"),
        (CELL, {"range": [1]}, "must be [low, high], got 1 item"),
        (CELL, {"range": [1, 2, 3]}, "must be [low, high], got 3 item"),
        (CELL, {"range": "1,2"}, "range: must be a list"),
        (CELL, {"range": [1, float("inf")]}, "range[1]: must be finite"),
        (CELL, {"range": [float("nan"), 1]}, "range[0]: must be finite"),
        (CELL, {"range": [True, 2]}, "range[0]: must be a number, got bool"),
        (CELL, {"range": ["1", 2]}, "range[0]: must be a number, got str"),
        (CELL, {"range": [10**400, 1.5]}, "low must be smaller than high"),
        # an integer parameter is searched in integers, exactly
        (LAYERS, {"range": [1, 3.5]}, "range[1]: must be an integer, got float"),
        (LAYERS, {"range": [1.0, 3]}, "range[0]: must be an integer, got float"),
        (LAYERS, {"range": [False, 3]}, "range[0]: must be an integer, got bool"),
        (LAYERS, {"values": [20, 40.5]}, "values[1]: not a value it takes: expected an integer"),
        # a set of values the parameter takes, each once, of one kind
        (MODE, {"values": ["fast", "turbo"]}, "values[1]: not a value it takes: 'turbo' is not"),
        (MODE, {"values": []}, "values: must list at least one value"),
        (MODE, {"values": ["fast", "fast"]}, "values[1]: duplicate value 'fast'"),
        (SCALE, {"values": [1, True]}, "values must all be of one kind"),
        (SCALE, {"values": [1, 2]}, "values[1]: not a value it takes: 2 is not one of [1, 2.5]"),
        (CELL, {"values": ["small"]}, "values[0]: not a value it takes: expected a number"),
    ],
)
def test_a_domain_holds_only_values_the_parameter_takes(
    parameter: Parameter, raw: object, message: str
) -> None:
    with pytest.raises(ProblemConfigError, match=re.escape(message)):
        read(parameter, raw)
    with pytest.raises(ProblemConfigError, match=re.escape(f"parameters.{parameter.name}")):
        read(parameter, raw)


def test_huge_integers_are_ordinary_ends_of_a_range() -> None:
    assert read(CELL, {"range": [1.5, 10**400]}).range == (1.5, 10**400)
    assert read(LAYERS, {"range": [-(10**400), 0]}).range == (-(10**400), 0)


def test_a_long_list_of_values_is_not_gone_through_for_each_value_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # every trial asks, so going through them would take the square of a long grid
    asked: list[object] = []

    def counted(parameter: Parameter, value: object) -> tuple[str, str]:
        asked.append(value)
        return validate_value(parameter, value)

    monkeypatch.setattr("k4opt.problem.candidate.validate_value", counted)
    in_domain(CELL, Domain(values=tuple(n / 8 for n in range(1000))), 5.125)
    assert asked == [5.125]


def test_a_long_list_of_choices_is_not_gone_through_for_every_value() -> None:
    class Counted(str):
        compared = 0

        def __eq__(self, other: object) -> bool:
            Counted.compared += 1
            return str.__eq__(self, other)

        __hash__ = str.__hash__

    names = [Counted(f"tile-{number}") for number in range(500)]
    many = Parameter("many", "categorical", (), choices=tuple(names))
    domain = read(many, {"values": [Counted(name) for name in names]})
    for name in names:
        in_domain(many, domain, Counted(name))
    assert Counted.compared < 10 * len(names)  # not the square of their number
    with pytest.raises(CandidateError, match="many: 'other' is not one of"):
        validate_value(many, "other")


def test_a_value_is_in_a_domain_by_its_range_or_its_values() -> None:
    interval, finite = Domain(range=(2.5, 20.0)), Domain(values=(2.5, 5.1))
    for value in (2.5, 10, 20.0):
        in_domain(CELL, interval, value)
    for value in (2.4, 20.5):
        with pytest.raises(CandidateError, match=r"is outside the range \[2.5, 20.0\]"):
            in_domain(CELL, interval, value)
    in_domain(CELL, finite, 5.1)
    with pytest.raises(CandidateError, match=r"cell: 7.0 is not one of \[2.5, 5.1\]"):
        in_domain(CELL, finite, 7.0)
    # 1, 1.0 and True are different values of a set; a value the parameter does not take is
    # refused as such, before the domain is looked at
    in_domain(SCALE, Domain(values=(1,)), 1)
    with pytest.raises(CandidateError, match="expected a number, got True"):
        in_domain(SCALE, Domain(values=(1,)), True)
    with pytest.raises(CandidateError, match=re.escape("scale: 1.0 is not one of [1]")):
        in_domain(SCALE, Domain(values=(1,)), 1.0)
    # so too of a set of numbers of a continuous parameter: the very values the study gives
    whole, floats = Domain(values=(1, 2, 3)), Domain(values=(1.0, 2.0))
    in_domain(CELL, whole, 2)
    in_domain(CELL, floats, 2.0)
    with pytest.raises(CandidateError, match=re.escape("cell: 2.0 is not one of [1, 2, 3]")):
        in_domain(CELL, whole, 2.0)
    with pytest.raises(CandidateError, match=re.escape("cell: 2 is not one of [1.0, 2.0]")):
        in_domain(CELL, floats, 2)
    in_domain(CELL, Domain(range=(1.0, 3.0)), 2)  # an interval holds numbers, whatever their type
    in_domain(MODE, Domain(values=("safe",)), "safe")
    with pytest.raises(CandidateError, match="'fast' is not one of \\['safe'\\]"):
        in_domain(MODE, Domain(values=("safe",)), "fast")


def test_a_value_outside_every_domain_is_still_one_the_parameter_takes() -> None:
    # intrinsic validity is the problem's: a direct evaluation may give any value of the kind
    assert validate_value(CELL, 1000.0) == ("num", "1e3")
    with pytest.raises(CandidateError):
        in_domain(CELL, Domain(range=(2.5, 20.0)), 1000.0)


# --- checked where the values go -----------------------------------------------------------


def problem(doc: dict[str, Any], **parameter: Any) -> Any:
    """``doc`` with the parameter ``x`` (continuous unless ``parameter`` says otherwise)."""
    doc["parameters"]["x"] = {"type": "continuous"} | parameter
    return parse_problem(doc)


def check(spec: Any, raw: object) -> None:
    (x,) = (p for p in spec.parameters if p.name == "x")
    check_domains(spec, {"x": domain_of(x, raw, "optimization.parameters.x")})


def test_a_domain_of_a_geometry_value_is_exact_as_a_double(doc: dict[str, Any]) -> None:
    spec = problem(doc, targets={"geometry": "X"})
    check(spec, {"range": [0, 2**53]})
    check(spec, {"values": [0.1, 2**53]})
    for raw in ({"range": [0, 2**53 + 1]}, {"values": [1.5, 2**60 + 1]}):
        with pytest.raises(ProblemConfigError, match=r"parameters\.x: the domain .* cannot hold"):
            check(spec, raw)
    integer = problem(doc, type="integer", targets={"geometry": "X"})
    with pytest.raises(ProblemConfigError, match="every integer beyond 2\\*\\*53"):
        check(integer, {"range": [0, 2**53 + 2]})


def test_a_domain_of_an_evaluator_setting_is_not_held_to_a_double(doc: dict[str, Any]) -> None:
    spec = problem(doc, type="integer", targets={"evaluators": {SHOWER: "n"}})
    check(spec, {"range": [0, 10**400]})  # the evaluator's contract decides what it takes


def test_a_stage_option_is_checked_at_both_ends_and_at_every_choice(doc: dict[str, Any]) -> None:
    del doc["samples"]["gamma"]["generation"]["energy"]
    spec = problem(doc, unit="GeV", targets={"generation": "energy"})
    check(spec, {"range": [1, 100]})
    check(spec, {"values": [10, 50]})
    for raw, end in (({"range": [-1, 100]}, "end -1"), ({"values": [10, 0]}, "value 0")):
        with pytest.raises(
            ProblemConfigError,
            match=re.escape(f"parameters.x: at its {end}, samples.gamma.generation.energy.value"),
        ):
            check(spec, raw)


def test_an_option_ddsim_reads_as_a_plain_number_takes_no_unit(doc: dict[str, Any]) -> None:
    target = {"simulation": "crossingAngleBoost"}
    doc["samples"]["gamma"]["generation"] = {"file": "events.hepmc"}
    spec = problem(doc, targets=target)
    check(spec, {"range": [0, 0.02]})
    with pytest.raises(ProblemConfigError, match=r"plain number in rad.*got 20"):  # meant in mrad
        check(spec, {"range": [0, 20]})


def test_a_held_value_is_checked_as_a_domain_of_one_value(doc: dict[str, Any]) -> None:
    # a study's fixed value, or a default it holds, goes where a searched value goes
    del doc["samples"]["gamma"]["generation"]["energy"]
    spec = problem(doc, unit="GeV", targets={"generation": "energy"})
    check_values(spec, {"x": 10.0}, "fixed")
    with pytest.raises(
        ProblemConfigError,
        match=re.escape("fixed.x: -10.0, samples.gamma.generation.energy.value"),
    ):
        check_values(spec, {"x": -10.0}, "fixed")
    exact = problem(document(), targets={"geometry": "X"})
    with pytest.raises(ProblemConfigError, match=re.escape("fixed.x: the value is written as")):
        check_values(exact, {"x": 2**53 + 1}, "fixed")
    with pytest.raises(ProblemConfigError, match=re.escape("fixed.x: expected a number")):
        check_values(exact, {"x": "big"}, "fixed")


def test_the_problem_alone_checks_no_domain(doc: dict[str, Any]) -> None:
    # a categorical value a stage would refuse is a value that exists: a study that searches it
    # is refused, one that searches the others is not
    del doc["samples"]["gamma"]["generation"]["particle"]
    spec = problem(
        doc, type="categorical", choices=["gamma", "-e"], targets={"generation": "particle"}
    )
    check(spec, {"values": ["gamma"]})
    with pytest.raises(ProblemConfigError, match="at its value '-e'"):
        check(spec, {})
