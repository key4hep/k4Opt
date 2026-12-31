"""What decides in a search, what is refused, and the most that one can cost."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from k4opt.plan import Plan, cost_of, plan_of
from k4opt.plan.cost import needed_again
from k4opt.plan.explain import explain, explained
from k4opt.plan.proposals import number_of, proposed, ranges_of
from k4opt.plan.search import Formulas
from k4opt.strategy import Choice, Range
from k4opt.study import StudyError, load
from k4opt.study.values import Value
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
LOW = "{minimize: b.count, at: {energy: 1 GeV}}"


BOTH = "parameters:\n" + "".join(f"  {n}: {{sets: {at}}}\n" for n, at in PARAMETERS.items())


def inner(varied: str, *more: str, objectives: str = HIGH) -> str:
    """The section ``inner``, at the end of what :func:`searching` returns."""
    lines = [f"parameters: {{{varied}}}", f"objectives: [{objectives}]"]
    return "  inner:\n" + "".join(
        f"    {line}\n" for line in [*lines, *(more or ["strategy: grid"])]
    )


# --- the example studies --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("study", "candidates", "simulations", "events", "reconstructions", "idle"),
    [
        ("04_constrained", 40, 688, 344_000, 0, "44%"),
        ("05_nested", 8, 17, 3_400, 49, None),
        ("08_background", 30, 6, 540_000, 6, None),
        ("09_independent", 20, 184, 1_600_000, 0, "62%"),
        ("11_reconstruction", 30, 0, 0, 31, None),
        ("12_results", 25, 728, 3_640_000, 728, None),
        ("13_strategy", 40, 1_148, 5_740_000, 1_148, None),
        ("14_large", 200, 10_660, 131_097_500, 5_740, "74%"),
        ("16_radii", 100, 2_940, 14_700_000, 2_940, None),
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
        (
            searching(
                f"{HIGH[:-1]}, title: T}}, {LOW[:-1]}, title: T}}", end="confirm: {candidates: 2}"
            ),
            "the title T is given to two objectives",
            "give each its own",
        ),
        (searching(HIGH, "{metric: a.count, at: every}"), "a constraint needs a limit", "min: "),
        (searching(HIGH, "{metric: a.count, max: 5}"), "a.count has 2 values", "or at: every"),
        (searching(HIGH, "{metric: a.count, at: every, min: 7, max: 5}"), "below its min", None),
        (searching(HIGH, "{metric: a.count, at: every, max: 5 mm}"), "mm", ""),
        (searching(HIGH, trials=""), "how many candidates", "trials:"),
        (searching(HIGH, strategy="opuna"), "there is no strategy opuna", "optuna, grid"),
        (searching(HIGH, strategy="{use: grid, with: {n: 3}}"), "grid has no setting n", None),
        (searching(HIGH, strategy="grid"), "a grid needs values of r", "add step:"),
        (searching(HIGH, strategy="{use: grid, seed: 2}"), "grid draws no random numbers", None),
        (searching(f"{HIGH}, {LOW}", end=""), "several objectives have no single", "N}"),
        (searching(f"{HIGH}, {LOW}", end="confirm: {candidates: 1}"), "need at least 2", None),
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


@pytest.mark.parametrize(
    ("study", "message", "hint"),
    [
        (
            inner("n: [1, 2]", objectives=f"{HIGH}, {{maximize: b.count, at: {{energy: 1 GeV}}}}"),
            "has one objective",
            None,
        ),
        (
            inner("n: [1, 2]", "strategy: optuna"),
            "how many candidates",
            "trials: in optimize.inner",
        ),
        (inner("r: [1 mm]"), "r is varied in the search and in the one inside", None),
        (
            inner("n: [1, 2]", "strategy: grid", "inner: {}"),
            "unknown key optimize.inner.inner",
            None,
        ),
    ],
)
def test_what_a_search_inside_cannot_do_is_refused(
    make: Make, study: str, message: str, hint: str | None
) -> None:
    text = searching(HIGH, parameters=BOTH)
    with pytest.raises(StudyError) as caught:
        cost_of(make(text + study))
    assert message in caught.value.message, caught.value
    if hint is not None:
        assert hint in (caught.value.hint or "")


def test_a_search_inside_needs_other_events(make: Make) -> None:
    search = make(searching(HIGH, parameters=BOTH) + inner("n: [1, 2]")).search
    assert search is not None
    assert [use.name for use in search.uses] == ["search", "inner"]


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
        {
            "name": "a.count at energy: 10 GeV",
            "metric": "a.count",
            "at": _at("10 GeV"),
            "unit": "1",
            "title": None,
            "goal": "maximize",
        },
    )
    assert search["trials"] == 10


def test_an_objective_has_a_title_and_a_strategy_a_seed(make: Make) -> None:
    objective = "{maximize: a.count, at: {energy: 10 GeV}, title: Hits of a photon}"
    plan = make(searching(objective, strategy="{use: optuna, seed: 7}"))
    assert plan.search is not None and plan.search.seed == 7
    assert plan.search.objectives[0].title == "Hits of a photon"
    text = explain(plan, cost_of(plan))
    assert "  strategy  optuna, seed 7\n" in text
    assert "  maximize  a.count at energy: 10 GeV: Hits of a photon\n" in text


def test_a_person_reads_which_metrics_decide_and_what_runs_again(make: Make) -> None:
    plan = make(searching(LOW, parameters=BOTH) + inner("n: [1, 2]"))
    text = explain(plan, cost_of(plan))
    assert "    → count  [1]  ▲ maximize at energy: 10 GeV inside each candidate\n" in text
    assert "    → count  [1]  ▼ minimize at energy: 1 GeV\n" in text
    assert "    simulation  changes with r\n" in text
    assert "  confirm   the best again, on new events, with every measurement\n" in text
    data = explained(plan, cost_of(plan))
    assert data["samples"]["g"]["changes_with"] == {"simulation": ("r",)}  # type: ignore[index]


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
    assert needed_again(plan) == [{("g", "simulation")} if again else set()]


def test_events_that_candidates_inside_share(make: Make) -> None:
    plan = make(searching(HIGH, parameters=BOTH) + inner("n: [1, 2]"))
    assert needed_again(plan) == [set(), {("g", "simulation")}]
    more = inner("r: {min: 1 mm, max: 5 mm}", "strategy: optuna", "trials: 3")
    plan = make(searching(HIGH, varied="n: [1, 2]", parameters=BOTH) + more)
    assert needed_again(plan) == [set(), set()]


# --- what a strategy sees -------------------------------------------------------------------------


def test_a_strategy_sees_numbers_in_the_unit_of_the_study(make: Make) -> None:
    varied = "r: {min: 1 cm, max: 50 mm, step: 5 mm}"
    level = make(searching(HIGH, varied=varied)).parameters.levels[0]
    assert ranges_of(level) == {"r": Range("cm", 1, 5, 0.5)}
    assert [number_of(value, ranges_of(level)["r"]) for value in level["r"].values()] == [
        *(1 + 0.5 * i for i in range(9))
    ]
    level = make(searching(HIGH, varied="r: [1 cm, 5 mm]")).parameters.levels[0]
    assert ranges_of(level) == {"r": Choice("cm", (1, 0.5))}
    assert [number_of(value, ranges_of(level)["r"]) for value in level["r"]] == [1, 0.5]


def test_how_far_a_candidate_is_beyond_a_formula(make: Make) -> None:
    kept = "parameters:\n  r: {}\n  gap: {formula: 40 mm - r, min: 1 cm, sets: geometry.x}\n"
    plan = make(searching(HIGH, varied="r: [20 mm, 35 mm]", parameters=kept))
    formulas, domain = Formulas(plan.parameters), plan.parameters.levels[0]["r"]
    assert formulas.sizes == [1]
    distances = [formulas.distances({"r": r})[0] for r in domain]
    assert distances == pytest.approx([-1, 0.5])


# --- strategies of one's own ----------------------------------------------------------------------

OWN = """
from k4opt import Stop, Strategy

class Given(Strategy):
    \"\"\"Proposes what it is told to.\"\"\"
    constraints = True
    discrete = True
    x: float = 1.0
    kind: str = "value"

    def propose(self):
        print("what a class prints is no result")
        kinds = {
            "value": lambda: {"r": self.x},
            "wait": lambda: None,
            "stop": self.stop,
            "nothing": lambda: {},
            "more": lambda: {"r": self.x, "rr": 1},
            "text": lambda: {"r": "a"},
            "number": lambda: self.x,
            "slip": lambda: {"r": 1 / 0},
        }
        return kinds[self.kind]()

    def stop(self):
        raise Stop

class Simple(Strategy):
    def propose(self):
        return {name: each.min for name, each in self.parameters.items()}
"""
READS = """
from k4opt import Results, Strategy

class Reads(Strategy):
    values = Results()
"""


@pytest.fixture
def own(tmp_path: Path) -> None:
    (tmp_path / "s.py").write_text(OWN)
    (tmp_path / "reads.py").write_text(READS)


def first(plan: Plan) -> dict[str, Value] | None:
    """What the strategy proposes first."""
    assert plan.search is not None and plan.search.own is not None
    return proposed(plan.search, plan.search.own.cls, plan.parameters.levels[0])


def with_(settings: str, cls: str = "Given") -> str:
    return f"{{use: 's.py:{cls}', with: {{{settings}}}}}"


@pytest.mark.usefixtures("own")
@pytest.mark.parametrize(
    ("varied", "x", "value"),
    [
        ("{min: 1 cm, max: 5 cm}", 1.234567, "1.234567 cm"),
        ("{min: 1 cm, max: 5 cm}", 5.00000001, "5 cm"),  # as rounding makes it
        ("{min: 1 cm, max: 50 mm, step: 5 mm}", 1.5000000001, "1.5 cm"),
        ("[1 cm, 5 mm]", 0.5, "5 mm"),
        ("{min: 1 cm, max: 5 cm}", 5.1, "r = 5.1 cm, outside of 1 to 5 cm"),
        ("{min: 1 cm, max: 5 cm, step: 1 cm}", 1.5, "r = 1.5 cm, between two steps of 1 cm"),
        ("[1 cm, 5 mm]", 2, "r = 2.0, which is none of 1.0, 0.5 cm"),
    ],
)
def test_what_a_strategy_proposes_is_a_value_of_the_study(
    make: Make, varied: str, x: float, value: str
) -> None:
    plan = make(searching(HIGH, varied=f"r: {varied}", strategy=with_(f"x: {x}")))
    if value[0].isdigit():
        chosen = first(plan)
        assert chosen is not None and str(chosen["r"]) == value
        return
    with pytest.raises(StudyError, match="Given proposed") as caught:
        first(plan)
    assert value in caught.value.message


@pytest.mark.usefixtures("own")
@pytest.mark.parametrize(
    ("strategy", "message", "hint"),
    [
        (with_("kind: wait"), "waits (it returned None), and no trial is running", "raise Stop"),
        (with_("kind: nothing"), "proposed no value for r", None),
        (with_("kind: more"), "a value for rr, which is not searched; did you mean r?", None),
        (with_("kind: text"), "proposed r = 'a', which is no number", None),
        (with_("kind: number"), "proposed 1.0, which is no value for each parameter", None),
        (with_("kind: slip"), "Given: ZeroDivisionError: ", None),
        (with_("y: 1"), "Given takes no y", "known: x, kind"),
        (with_("x: a"), "x takes a number, got 'a'", None),
        (with_("x: {geometry: x}"), "x is a setting of a strategy, which knows no detector", None),
        ("s.py:Gone", "s.py has no 'Gone'", None),
        ("reads.py:Reads", "values is no setting, all that a strategy has", None),
        ("no.py:Gone", "no.py does not exist", "paths start at"),
    ],
)
def test_a_strategy_that_cannot_be_used(
    make: Make, strategy: str, message: str, hint: str | None
) -> None:
    with pytest.raises(StudyError) as caught:
        first(make(searching(HIGH, strategy=strategy)))
    assert message in caught.value.message
    assert hint is None or hint in str(caught.value.hint)


@pytest.mark.usefixtures("own")
@pytest.mark.parametrize(
    ("study", "what"),
    [
        (searching(f"{HIGH}, {HIGH.replace('10', '1')}", strategy="s.py:Simple"), "2 objectives"),
        (
            searching(HIGH, "{metric: a.count, at: every, max: 5}", strategy="s.py:Simple"),
            "constraints",
        ),
        (  # the limit of a formula reaches the strategy as a constraint
            searching(
                HIGH,
                strategy="s.py:Simple",
                parameters="parameters:\n  r: {}\n  gap: {formula: 40 mm - r, min: 1 cm, "
                "sets: geometry.x}\n",
            ),
            "the min or max of the formula gap",
        ),
        (searching(HIGH, varied="r: [1 mm, 5 mm]", strategy="s.py:Simple"), "a list or steps"),
    ],
)
def test_a_strategy_says_what_it_can_handle(make: Make, study: str, what: str) -> None:
    with pytest.raises(StudyError) as caught:
        make(study)
    assert f"Simple does not say that it can handle {what}" in caught.value.message
    assert "= True in the class" in str(caught.value.hint)
