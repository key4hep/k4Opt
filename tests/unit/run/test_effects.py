"""Parameter effects in results.json: exact averages of a complete grid, a model's with a band where
a search measured only some combinations, and the measurements alone, with the reason, elsewhere."""

from __future__ import annotations

import itertools
import json
import os
import random
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from k4opt.run import effects, export
from k4opt.run.effects import Axis, Samples, analyzed, effects_of, reusable
from k4opt.run.export import write_export
from tests.unit.run.conftest import HEAD, RADIUS, SAMPLE, command
from tests.unit.run.test_inner import CUT, nested

FIXTURE = (
    Path(__file__).resolve().parents[3] / "studio" / "tests" / "fixtures" / "scan-effects.json"
)

SHAPE = '''
class Shape(Measurement):
    """A made-up size of the detector."""

    radius: float = Setting("mm")
    w: float = Setting(default=1)
    size = Metric("1", "a made-up size")

    def measure(self):
        return {"size": self.radius / 100 + self.w**2}
'''
SCAN = (
    f"{HEAD}{SAMPLE}measurements:\n"
    f"  shape: {{use: 'm.py:Shape', with: {{radius: {{geometry: {RADIUS}}}}}}}\n"
    f"  channels: {{use: 'm.py:Channels', with: {{radius: {{geometry: {RADIUS}}}}}}}\n"
    f"parameters:\n  r: {{sets: geometry.{RADIUS}}}\n  w: {{sets: measurements.shape.w}}\n"
    "scan: {r: {min: 390 mm, max: 410 mm, step: 10 mm}, w: [1, 2, 4]}\n"
)
GRID = SCAN.split("scan:")[0] + (
    "optimize:\n  parameters: {r: {min: 390 mm, max: 410 mm, step: 10 mm},"
    " w: {min: 0.5, max: 1.5, step: 0.5}}\n"
    "  objectives: [{minimize: shape.size}]\n  strategy: grid\n  confirm: {candidates: 0}\n"
)


def of(
    axes: Sequence[Axis], points: Sequence[Sequence[Any]], function: Callable[..., float]
) -> Samples:
    return Samples.merged(axes, [(tuple(p), function(*p), None) for p in points])


def unit(count: int) -> tuple[Axis, ...]:
    return tuple(Axis(f"x{i}", range=(0.0, 1.0)) for i in range(count))


def test_a_complete_grid_is_averaged_exactly() -> None:
    axes = (Axis("a", (1, 2)), Axis("b", ("x", "y", "z"), choices=True))
    values = {(1, "x"): 1.0, (1, "y"): 2.0, (1, "z"): 6.0, (2, "x"): 3.0, (2, "y"): 3.0}
    values[2, "z"] = 0.0
    found, problem = analyzed(of(axes, list(values), lambda *p: values[p]))
    assert problem is None and (found["status"], found["skill"]) == ("exact", None)
    a, b = found["one"]
    assert (a["grid"], a["mean"]) == ([1, 2], [3.0, 2.0])
    assert (b["grid"], b["mean"]) == (["x", "y", "z"], [2.0, 2.5, 3.0])
    (surface,) = found["two"]
    assert surface["parameters"] == ["a", "b"]
    assert surface["mean"] == [1.0, 2.0, 6.0, 3.0, 3.0, 0.0]  # the first parameter's rows


def test_the_band_of_an_exact_average_holds_the_middle_two_thirds_of_the_others() -> None:
    axes = (Axis("a", (0, 1)), Axis("b", tuple(range(25))))
    points = list(itertools.product((0, 1), range(25)))
    found, _ = analyzed(of(axes, points, lambda a, b: 100 * a + (7 * b) % 25))
    curve, other = found["one"]
    assert (curve["low"], curve["high"]) == ([4, 104], [20, 120])  # 17 of 25
    assert (other["low"][0], other["high"][0]) == (0, 100)


def test_a_search_of_a_part_of_the_combinations_is_predicted_with_a_band() -> None:
    pytest.importorskip("sklearn")
    rng = random.Random(1)
    points = [(rng.random(), rng.random()) for _ in range(120)]
    found, problem = analyzed(of(unit(2), points, lambda a, b: 1 + 2 * a + a * b))
    assert problem is None and found["status"] == "predicted" and found["skill"] > 0.9
    curve = found["one"][0]
    middle = len(curve["grid"]) // 2
    a = curve["grid"][middle]
    assert curve["mean"][middle] == pytest.approx(1 + 2 * a + a / 2, abs=0.02)
    assert curve["low"][middle] < curve["mean"][middle] < curve["high"][middle]
    assert curve["high"][middle] - curve["low"][middle] == pytest.approx(0.68 * a, abs=0.05)


def test_the_same_value_everywhere_is_flat_or_says_so() -> None:
    axes = (Axis("a", (1, 2)), Axis("b", ("x", "y"), choices=True))
    found, _ = analyzed(of(axes, list(itertools.product((1, 2), ("x", "y"))), lambda *_: 5.0))
    assert found["status"] == "exact" and [c["mean"] for c in found["one"]] == [[5.0, 5.0]] * 2
    points = [(random.Random(n).random(), n / 20) for n in range(20)]
    found, problem = analyzed(of(unit(2), points, lambda *_: 5.0))
    assert (found["status"], found["reason"], found["one"], problem) == (
        "measured",
        "constant",
        [],
        None,
    )


def test_a_choice_in_a_search_has_the_average_of_each_of_its_values() -> None:
    pytest.importorskip("sklearn")
    rng = random.Random(2)
    axes = (Axis("x", range=(0.0, 1.0)), Axis("c", ("a", "b", "c"), choices=True))
    points = [(rng.random(), rng.choice("abc")) for _ in range(90)]
    offset = {"a": 0.0, "b": 3.0, "c": 1.0}
    found, problem = analyzed(of(axes, points, lambda x, c: x + offset[c]))
    assert problem is None and found["status"] == "predicted"
    curve = found["one"][1]
    assert curve["grid"] == ["a", "b", "c"]
    assert [m - curve["mean"][0] for m in curve["mean"]] == pytest.approx([0, 3, 1], abs=0.1)


def test_a_model_that_predicts_too_little_is_not_shown_and_says_why() -> None:
    pytest.importorskip("sklearn")
    rng = random.Random(3)
    points = [(rng.random(), rng.random()) for _ in range(60)]
    noise = {point: rng.gauss(0, 1) for point in points}
    found, problem = analyzed(of(unit(2), points, lambda *p: noise[p]))
    assert problem is None and (found["status"], found["reason"]) == ("measured", "skill")
    assert found["skill"] is None or found["skill"] < effects.SHOWN
    assert found["one"] == [] and found["used"] == 60


def test_a_model_is_fitted_to_at_most_so_many_trials(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("sklearn")
    monkeypatch.setattr(effects, "MOST_TRIALS", 40)
    rng = random.Random(4)
    points = [(rng.random(), rng.random()) for _ in range(100)]
    found, _ = analyzed(of(unit(2), points, lambda a, b: a + 2 * b))
    assert (found["status"], found["used"], found["configurations"]) == ("predicted", 40, 100)


def test_without_scikit_learn_a_search_has_its_measurements_and_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(effects, "_surrogate", lambda: None)
    rng = random.Random(1)
    candidates = [
        candidate(n, {"x0": rng.random(), "x1": rng.random()}, objective=rng.random())
        for n in range(20)
    ]
    warned: list[str] = []
    found = effects_of(exported("search", candidates), warned.append)
    [quantity] = found["studies"][0]["quantities"]
    assert (quantity["status"], quantity["reason"]) == ("measured", "unavailable")
    assert quantity["one"] == [] and found["made_with"]["k4opt"]
    said, hint = warned
    assert said == "no predicted parameter effects of s: scikit-learn is missing or does not work"
    assert hint == effects.HINT


def test_a_scan_has_the_effects_of_each_value_it_measured_and_of_nothing_left_out() -> None:
    grid = list(itertools.product((1.0, 2.0, 3.0), (10, 20)))
    candidates = [
        candidate(n, {"x0": a, "x1": b}, measured={"m.v": a * b, "m.w": a})
        for n, (a, b) in enumerate(grid)
    ]
    candidates.append(candidate(6, {"x0": 1.0, "x1": 10}, outcome="failed"))
    found = effects_of(exported("scan", candidates, ranges=False))
    [study] = found["studies"]
    v, w = study["quantities"]
    assert (v["label"], v["status"], v["left_out"]) == ("m.v", "exact", {"failed": 1})
    assert v["one"][0]["mean"] == [15.0, 30.0, 45.0]
    assert w["two"][0]["mean"] == [1.0, 1.0, 2.0, 2.0, 3.0, 3.0]


def test_a_scan_over_a_range_is_exact_at_the_values_it_stepped_to(root: Path, run: Any) -> None:
    with (root / "m.py").open("a") as file:
        file.write(SHAPE)
    run(SCAN)
    data = json.loads((root / "runs" / "a" / "results.json").read_text())
    [study] = data["effects"]["studies"]
    size, channels = study["quantities"]
    assert (size["label"], size["status"]) == ("shape.size", "exact")
    [r, w] = size["one"]
    assert r["grid"] == [390.0, 400.0, 410.0] and w["grid"] == [1, 2, 4]
    assert r["mean"] == pytest.approx([3.9 + 7, 4.0 + 7, 4.1 + 7])
    assert channels["one"][1]["mean"] == pytest.approx([80.0] * 3)  # no matter the w
    if os.environ.get("K4OPT_STUDIO_FIXTURES"):
        FIXTURE.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")


def test_a_grid_search_over_stepped_ranges_is_exact_at_the_steps(root: Path, run: Any) -> None:
    with (root / "m.py").open("a") as file:
        file.write(SHAPE)
    run(GRID)
    data = json.loads((root / "runs" / "a" / "results.json").read_text())
    assert len(data["candidates"]) == 9
    [study] = data["effects"]["studies"]
    [size] = study["quantities"]
    assert (size["label"], size["status"]) == ("shape.size", "exact")
    [r, w] = size["one"]
    assert r["grid"] == [390.0, 400.0, 410.0] and w["grid"] == [0.5, 1.0, 1.5]
    assert w["mean"] == pytest.approx([4.0 + 0.25, 4.0 + 1, 4.0 + 2.25])


def test_a_scan_stopped_before_the_end_of_a_range_is_not_exact() -> None:
    grid = list(itertools.product((390.0, 400.0), (1, 2, 4)))
    candidates = [
        candidate(n, {"x0": r, "x1": w}, measured={"m.v": r / 100 + w})
        for n, (r, w) in enumerate(grid)
    ]
    data = exported("scan", candidates, ranges=False)
    data["parameters"][0] |= {"values": None, "range": [390.0, 410.0], "step": 10.0}
    [study] = effects_of(data)["studies"]
    [v] = study["quantities"]
    assert v["status"] != "exact"


def test_a_search_over_fine_steps_is_predicted_at_few_of_them() -> None:
    pytest.importorskip("sklearn")
    rng = random.Random(1)
    candidates = []
    for n in range(100):
        a, b = rng.randrange(10001) / 1000, rng.randrange(2001)
        candidates.append(candidate(n, {"x0": a, "x1": b}, objective=1 + a + a * b / 1000))
    data = exported("search", candidates)
    data["parameters"][0] |= {"range": [0.0, 10.0], "step": 0.001}
    data["parameters"][1] |= {"kind": "integer", "range": [0, 2000], "step": 1}
    [study] = effects_of(data)["studies"]
    [quantity] = study["quantities"]
    assert quantity["status"] in ("predicted", "limited") and quantity["reason"] is None
    a, b = (curve["grid"] for curve in quantity["one"])
    assert len(a) == len(b) == effects.CURVE and (a[0], a[-1], b[0], b[-1]) == (0, 10, 0, 2000)
    assert set(a) <= {i / 1000 for i in range(10001)} and all(type(v) is int for v in b)
    [surface] = quantity["two"]
    assert len(surface["mean"]) == effects.SURFACE**2


def test_a_complete_grid_over_many_steps_is_exact_at_each_of_them() -> None:
    grid = list(itertools.product(range(51), (1, 2)))
    candidates = [
        candidate(n, {"x0": a / 10, "x1": b}, measured={"m.v": a * b})
        for n, (a, b) in enumerate(grid)
    ]
    data = exported("scan", candidates, ranges=False)
    data["parameters"][0] |= {"values": None, "range": [0.0, 5.0], "step": 0.1}
    [study] = effects_of(data)["studies"]
    [v] = study["quantities"]
    curve = v["one"][0]
    assert v["status"] == "exact"
    assert curve["grid"] == [a / 10 for a in range(51)]  # not 0.30000000000000004
    assert curve["mean"] == [1.5 * a for a in range(51)]


def test_the_results_are_written_first_and_the_effects_after(root: Path, run: Any) -> None:
    with (root / "m.py").open("a") as file:
        file.write(SHAPE)
    run(SCAN)
    path = root / "runs" / "a" / "results.json"
    data = json.loads(path.read_text())
    path.write_text(json.dumps(data | {"effects": data["effects"] | {"made_from": "other"}}))
    write_export(path.parent, effects=False)  # as at once, also when a run is stopped
    assert json.loads(path.read_text())["effects"] is None
    write_export(path.parent)
    assert json.loads(path.read_text())["effects"] == data["effects"]


def test_effects_made_from_the_same_are_kept(
    root: Path, run: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    with (root / "m.py").open("a") as file:
        file.write(SHAPE)
    run(SCAN.replace("k4opt: 1\n", "k4opt: 1\ntitle: A scan\ndescription: What it asks.\n", 1))
    path = root / "runs" / "a" / "results.json"
    before = path.read_bytes()
    made: list[Samples] = []
    real = effects.analyzed
    monkeypatch.setattr(effects, "analyzed", lambda samples: made.append(samples) or real(samples))
    monkeypatch.setattr(effects, "made_with", lambda: {"k4opt": "elsewhere"})
    status: list[str] = []
    write_export(path.parent, effects=False)  # as each run writes it first, and then
    write_export(path.parent, status=status.append)
    code, _, err = command("publish", path.parent, "--to", root / "publication")
    assert code == 0, err
    data = json.loads(before)
    making = f"making the commands to run the candidates of {data['study']['id']} again"
    assert (made, status, path.read_bytes()) == ([], [making], before)
    # a candidate measured otherwise: they are made again
    data["candidates"][0]["measured"][0]["value"] += 1
    assert reusable(data["effects"], data) is None
    data["candidates"][0]["measured"][0]["value"] -= 1
    assert reusable(data["effects"], data) == data["effects"]
    assert reusable(data["effects"], data, room=100) is None
    path.write_text(json.dumps(data | {"effects": data["effects"] | {"made_from": "other"}}))
    status.clear()
    write_export(path.parent, status=status.append)
    assert made and status == ["computing the parameter effects of " + data["study"]["id"], making]


def test_the_commands_take_no_room_of_the_effects(
    root: Path, run: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    with (root / "m.py").open("a") as file:
        file.write(SHAPE)
    run(SCAN)
    path = root / "runs" / "a" / "results.json"
    data = json.loads(path.read_text())
    assert data["effects"] is not None
    large = {"commands": [], "folders": [], "files": {"a": "x" * 2**20}, "runs": {}}
    monkeypatch.setattr(export, "commands_of", lambda output: large)
    monkeypatch.setattr(export, "LARGEST", effects.size_of(data) + 2**11)
    told: list[str] = []
    write_export(path.parent, told.append)
    again = json.loads(path.read_text())
    # the effects keep their room, as in the snapshot k4opt publish makes without the commands
    assert again["effects"] == data["effects"] and again["commands"]["files"] == {}
    assert path.stat().st_size <= export.LARGEST and len(told) == 1


def test_effects_made_without_scikit_learn_are_made_again_with_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("sklearn")
    rng = random.Random(1)
    candidates = [
        candidate(n, {"x0": rng.random(), "x1": rng.random()}, objective=rng.random())
        for n in range(20)
    ]
    data = exported("search", candidates)
    with monkeypatch.context() as patched:
        patched.setattr(effects, "_surrogate", lambda: None)
        lacking = effects_of(data)
        assert reusable(lacking, data) == lacking
    assert reusable(lacking, data) is None


def test_a_run_stopped_while_its_effects_are_made_ends_without_them(
    root: Path, run: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def stopped(*_: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("k4opt.run.export.effects_of", stopped)
    with (root / "m.py").open("a") as file:
        file.write(SHAPE)
    (root / "a.yaml").write_text(SCAN)
    code, _, err = command("run", root / "a.yaml", "--workers", "inline")
    assert code == 0, err
    assert "parameter effects and commands skipped; the same k4opt run command makes them" in err
    data = json.loads((root / "runs" / "a" / "results.json").read_text())
    assert data["effects"] is None and len(data["candidates"]) == 9


def nested_scan() -> dict[str, Any]:
    """A scan of x0 and x1 with a scan of y0 and y1 inside each of its candidates."""
    grid = list(itertools.product((1.0, 2.0), (1.0, 2.0)))

    def inner(a: float) -> dict[str, Any]:
        found = [
            candidate(n, {"y0": c, "y1": d}, measured={"m.v": a * c + d})
            for n, (c, d) in enumerate(grid)
        ]
        return {"objectives": [], "candidates": found}

    outer = [
        candidate(n, {"x0": a, "x1": b}, measured={"m.v": a + b}) | {"inner": inner(a + b)}
        for n, (a, b) in enumerate(grid)
    ]
    data = exported("scan", outer, ranges=False)
    data["parameters"] += [
        {"name": name, "level": 1, "kind": "number", "values": [1.0, 2.0], "range": None}
        for name in ("y0", "y1")
    ]
    return data


def test_effects_too_large_lose_the_pairs_of_inner_searches_first() -> None:
    data = nested_scan()
    full = effects_of(data)
    assert len(full["studies"]) == 5 and all(s["quantities"][0]["two"] for s in full["studies"])
    warned: list[str] = []
    found = effects_of(data, warned.append, room=effects.size_of(full) - 1)
    entries = [study["quantities"][0] for study in found["studies"]]
    assert [bool(entry["two"]) for entry in entries] == [True, True, True, True, False]
    assert (entries[-1]["status"], entries[-1]["reason"]) == ("exact", "size")
    assert entries[-1]["one"]
    [said] = warned
    assert said == (
        "parameter effects of s: left out averages by two parameters inside candidates of 1 of 5"
        " quantities; results.json would be too large to open"
    )
    # with less room, all inside candidates go, then the study's own pairs
    expected = json.loads(json.dumps(full))
    for study in expected["studies"][1:]:
        study["quantities"][0] |= {"status": "measured", "reason": "size", "supported": None}
        study["quantities"][0] |= {"one": [], "two": []}
    small = effects.size_of(expected)
    found = effects_of(data, room=small)
    outer, *inner = [study["quantities"][0] for study in found["studies"]]
    assert all((e["status"], e["reason"], e["one"]) == ("measured", "size", []) for e in inner)
    assert (outer["status"], outer["reason"]) == ("exact", None) and outer["two"]
    found = effects_of(data, room=small - 1)
    outer = found["studies"][0]["quantities"][0]
    assert (outer["status"], outer["reason"], outer["two"]) == ("exact", "size", [])


def test_a_search_inside_each_candidate_is_averaged_at_its_own_level(root: Path, run: Any) -> None:
    with (root / "m.py").open("a") as file:
        file.write(CUT)
    run(nested())
    data = json.loads((root / "runs" / "a" / "results.json").read_text())
    assert data["effects"]["studies"] == []  # one parameter at each level: nothing to average
    # with both parameters tuned inside, each inner search has two, and is named as Studio names it
    second = data["candidates"][1]
    tuned = [p | {"level": 1} for p in data["parameters"]]
    found = effects_of(data | {"parameters": tuned, "candidates": [second]})
    assert [each["id"] for each in found["studies"]] == [
        f"{data['study']['id']}-{second['number']}"
    ]


def candidate(
    number: int,
    values: dict[str, Any],
    *,
    outcome: str = "complete",
    objective: float | None = None,
    measured: dict[str, float] | None = None,
) -> dict[str, Any]:
    return {
        "number": number,
        "outcome": outcome,
        "values": values,
        "objectives": [] if objective is None else [{"name": "m.v", "value": objective}],
        "measured": [
            {"name": name, "status": "valid", "value": value}
            for name, value in (measured or {}).items()
        ],
    }


def exported(kind: str, candidates: list[dict[str, Any]], ranges: bool = True) -> dict[str, Any]:
    """What results.json holds of a study of two parameters, x0 and x1."""
    seen = {name: sorted({c["values"][name] for c in candidates}) for name in ("x0", "x1")}
    return {
        "study": {"id": "s", "kind": kind},
        "parameters": [
            {
                "name": name,
                "level": 0,
                "kind": "number",
                "values": None if ranges else seen[name],
                "range": [0.0, 1.0] if ranges else None,
            }
            for name in ("x0", "x1")
        ],
        "objectives": [{"name": "m.v"}] if kind == "search" else [],
        "candidates": candidates,
    }
