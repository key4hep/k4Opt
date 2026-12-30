"""What decides in a search, what is refused, and the most that one can cost."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest

from k4opt.plan import cost_of, plan_of
from k4opt.plan.cost import needed_again
from k4opt.plan.explain import explain, explained
from k4opt.plan.search import Formulas, number_of, ranges_of, value_at
from k4opt.strategy import Choice, Range
from k4opt.study import StudyError, load
from k4opt.study.reading import Map
from tests.unit.plan.conftest import BASE, Make, measures
from tests.unit.study.conftest import WORKSPACE

PARAMETERS = {"r": "geometry.x", "n": "measurements.b.layers"}


def searching(
    objectives: str = "{maximize: a.count}",
    constraints: str = "",
    *,
    varied: str = "r: {min: 1 mm, max: 5 mm}",
    strategy: str = "optuna",
    trials: str = "trials: 10",
    end: str = "confirm: {candidates: 0}",
    parameters: str = "",
) -> str:
    names = [name for name in PARAMETERS if f"{name}: " in varied]
    sets = "".join(f"  {name}: {{sets: {PARAMETERS[name]}}}\n" for name in names)
    limits = f"  constraints: [{constraints}]\n" * bool(constraints)
    return (
        BASE.replace("energy: 10 GeV", "energy: [1 GeV, 10 GeV]")
        + measures(a="Hits events: g", b="Hits events: g")
        + (parameters or f"parameters:\n{sets}")
        + f"optimize:\n  parameters: {{{varied}}}\n  objectives: [{objectives}]\n{limits}"
        + f"  strategy: {strategy}\n"
        + "".join(f"  {line}\n" for line in (trials, end) if line)
    )


HIGH = "{maximize: a.count, at: {energy: 10 GeV}}"


# --- the example studies --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("study", "candidates", "simulations", "events", "reconstructions", "idle"),
    [
        ("04_constrained", 40, 640, 320_000, 0, "44%"),
        ("08_background", 30, 3, 270_000, 3, None),
        ("09_independent", 20, 160, 640_000, 0, "62%"),
        ("11_reconstruction", 30, 0, 0, 30, None),
        ("12_results", 25, 700, 3_500_000, 700, None),
        ("14_large", 200, 10_400, 127_900_000, 5_600, "74%"),
        ("16_radii", 100, 2_800, 14_000_000, 2_800, None),
    ],
)
def test_the_example_searches_cost_at_most(
    study: str,
    candidates: int,
    simulations: int,
    events: int,
    reconstructions: int,
    idle: str | None,
) -> None:
    document = load(WORKSPACE / f"studies/{study}.yaml")
    search = document.data["optimize"]
    assert isinstance(search, Map)
    search["confirm"] = confirm = Map()
    confirm["candidates"] = 0
    cost = cost_of(plan_of(document))
    assert (cost.candidates, cost.simulations, cost.events) == (candidates, simulations, events)
    assert cost.reconstructions == reconstructions
    said = [f"{idle} of the events of each candidate are read by no objective or constraint"]
    assert [note.partition(" (")[0] for note in cost.notes] == (said if idle else [])


# --- what decides ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("study", "message", "hint"),
    [
        (searching(), "a.count has 2 values", "energy: 1 GeV; 10 GeV"),
        (searching("{minimize: a.cuont, at: {energy: 1 GeV}}"), "no metric a.cuont", "a.count"),
        (searching("{minimize: a.count, at: {energy: 12 GeV}}"), "12 GeV", ""),
        (searching(f"{HIGH}, {HIGH}"), "is given twice as an objective", None),
        (searching(HIGH, "{metric: a.count, at: every}"), "a constraint needs a limit", "min: "),
        (searching(HIGH, "{metric: a.count, max: 5}"), "a.count has 2 values", "or at: every"),
        (searching(HIGH, "{metric: a.count, at: every, min: 7, max: 5}"), "below its min", None),
        (searching(HIGH, "{metric: a.count, at: every, max: 5 mm}"), "mm", ""),
        (searching(HIGH, trials=""), "how many candidates", "trials:"),
        (searching(HIGH, strategy="opuna"), "there is no strategy opuna", "optuna, grid"),
        (searching(HIGH, strategy="{use: grid, with: {n: 3}}"), "grid has no setting n", None),
        (searching(HIGH, strategy="grid"), "a grid needs values of r", "add step:"),
        (searching(HIGH, end=""), "cannot be measured again", "confirm: {candidates: 0}"),
        (searching(HIGH, end="confirm: {candidates: 2}"), "cannot be measured again", None),
        (
            searching(HIGH, end="confirm: {candidates: 0, events_factor: 2}"),
            "events_factor says nothing",
            None,
        ),
        (searching(HIGH, end="confirm: false"), "takes the keys", "write {candidates: 0}"),
        (searching("a.count"), "takes the keys", "{minimize: MEASUREMENT.METRIC}"),
        (searching(HIGH, "a.count < 5"), "takes the keys", "{metric: MEASUREMENT.METRIC, max:"),
        (searching("{minimize: a.count, at: every}"), "takes names", "only a constraint has"),
        (searching(HIGH, varied="r: 1 - 5 mm"), "a list", "{min: 1 mm, max: 5 mm}"),
        (searching(HIGH, strategy="s.py:Own"), "a strategy of one's own", "optuna or grid"),
    ],
)
def test_what_a_search_cannot_do_is_refused(
    make: Make, study: str, message: str, hint: str | None
) -> None:
    with pytest.raises(StudyError) as caught:
        cost_of(make(study))
    assert message in caught.value.message, caught.value
    if hint is not None:
        assert hint in (caught.value.hint or "")


def test_what_objectives_and_limits_read_decides(make: Make) -> None:
    more = "  largest: {use: 'm.py:Sum', with: {a: b.count, b: b.count}}\n"
    study = searching(
        "{minimize: largest.total, at: {energy: 1 GeV}}",
        "{metric: a.count, at: {energy: 10 GeV}, min: 2}",
    ).replace("parameters:\n", f"{more}parameters:\n", 1)
    search = make(study).search
    assert search is not None
    assert search.deciding == {("largest", 0), ("b", 0), ("a", 1)}
    [limit] = search.limits
    assert (limit.goal, limit.distance(1.5), limit.distance(3), limit.size) == ("min 2", 0.5, -1, 2)
    converted = replace(limit, unit="rad", max=Decimal("0.010471975511965976"))
    assert converted.goal == "min 2 rad, max 0.010472 rad"


def test_what_a_person_reads_of_a_search(make: Make) -> None:
    plan = make(searching(HIGH, "{metric: a.count, at: every, min: 1, max: 9}"))
    cost = cost_of(plan)
    text = explain(plan, cost)
    assert "search, at most 10 candidates" in text and "Cost, at most\n" in text
    assert "  maximize      a.count at energy: 10 GeV\n" in text
    assert "  min 1, max 9  a.count at energy: 1 GeV\n" in text
    data = explained(plan, cost)
    assert data["kind"] == "search"
    search = data["search"]
    assert isinstance(search, dict)
    assert search["objectives"] == (
        {"metric": "a.count", "at": _at("10 GeV"), "unit": "1", "goal": "maximize"},
    )
    assert search["trials"] == 10


def _at(energy: str) -> dict[str, object]:
    return {"particle": "gamma", "energy": energy, "theta": "90 deg"}


# --- what it costs --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("varied", "strategy", "trials", "candidates", "simulations"),
    [
        ("r: {min: 1 mm, max: 5 mm}", "optuna", "trials: 10", 10, 20),
        ("r: [1 mm, 5 mm]", "optuna", "trials: 10", 2, 4),
        ("r: [1 mm, 5 mm], n: {min: 1, max: 9, step: 1}", "optuna", "trials: 10", 10, 4),
        ("n: {min: 1, max: 9, step: 1}", "grid", "", 9, 2),
        ("n: {min: 1, max: 9, step: 1}", "grid", "trials: 5", 5, 2),
    ],
)
def test_the_most_that_a_search_costs(
    make: Make, varied: str, strategy: str, trials: str, candidates: int, simulations: int
) -> None:
    text = searching(HIGH, varied=varied, strategy=strategy, trials=trials)
    cost = cost_of(make(text))
    assert (cost.candidates, cost.simulations) == (candidates, simulations)


def test_more_trials_than_candidates(make: Make) -> None:
    notes = cost_of(make(searching(HIGH, varied="r: [1 mm, 5 mm]"))).notes
    [note] = [each for each in notes if each.startswith("trials: 10, but")]
    assert "there are only 2 candidates; for all values in between" in note
    assert note.endswith("write r: {min: 1 mm, max: 5 mm}")


@pytest.mark.parametrize(
    ("varied", "again"),
    [
        ("r: {min: 1 mm, max: 5 mm}", False),  # hardly the same value twice
        ("r: [1 mm, 5 mm]", False),  # no candidate twice
        ("r: [1 mm, 5 mm], n: [1, 2]", True),
        ("n: [1, 2]", True),
    ],
)
def test_events_that_another_candidate_can_share(make: Make, varied: str, again: bool) -> None:
    plan = make(searching(HIGH, varied=varied))
    assert needed_again(plan) == ({("g", "simulation")} if again else set())


# --- what a strategy sees -------------------------------------------------------------------------


def test_a_strategy_sees_numbers_in_the_unit_of_the_study(make: Make) -> None:
    varied = "r: {min: 1 cm, max: 50 mm, step: 5 mm}"
    level = make(searching(HIGH, varied=varied)).parameters.levels[0]
    assert ranges_of(level) == {"r": Range("cm", 1, 5, 0.5)}
    assert str(value_at(level["r"], 1.5)) == "1.5 cm"
    level = make(searching(HIGH, varied="r: [1 cm, 5 mm]")).parameters.levels[0]
    assert ranges_of(level) == {"r": Choice("cm", (1, 0.5))}
    assert [str(value_at(level["r"], number)) for number in (1, 0.5)] == ["1 cm", "5 mm"]
    level = make(searching(HIGH, varied="r: {min: 1 cm, max: 5 cm}")).parameters.levels[0]
    value = value_at(level["r"], 1.234567)
    assert number_of(value, "cm") == 1.234567


def test_how_far_a_candidate_is_beyond_a_formula(make: Make) -> None:
    kept = "parameters:\n  r: {}\n  gap: {formula: 40 mm - r, min: 1 cm, sets: geometry.x}\n"
    plan = make(searching(HIGH, varied="r: [20 mm, 35 mm]", parameters=kept))
    formulas, domain = Formulas(plan.parameters), plan.parameters.levels[0]["r"]
    assert formulas.sizes == [1]
    distances = [formulas.distances({"r": value_at(domain, r)})[0] for r in (20, 35)]
    assert distances == pytest.approx([-1, 0.5])
