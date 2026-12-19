import { describe, expect, it } from "vitest";
import { type Kept, quantitiesOf } from "../src/figure/draw";
import {
  axesOf,
  hasLines,
  heightAt,
  inOrder,
  nearest,
  notesOf,
  parallelOf,
  parted,
  placeOf,
  placesOf,
  shadeOf,
  valueAt,
  wayOf,
} from "../src/figure/parallel";
import { exact } from "../src/results/format";
import { readResults } from "../src/results/read";
import grid from "./fixtures/grid.json";
import quickstart from "./fixtures/quickstart.json";
import synthetic from "./fixtures/synthetic.json";
import expected from "./parallel.json";

// biome-ignore lint/suspicious/noExplicitAny: a test changes any part of an export
type Any = any;

/** A made-up study of as many parameters and objectives as asked for. */
function wide(parameters: number, objectives: number) {
  const data: Any = structuredClone(grid);
  const { definition } = data.study.problem;
  const names = Array.from({ length: parameters }, (_, at) => `p${at}`);
  const [cell] = Object.values(definition.parameters);
  definition.parameters = Object.fromEntries(
    names.map((name) => [name, { ...(cell as object), title: undefined }]),
  );
  data.study.scope.searched = names;
  data.study.optimization.parameters = {};
  const [goal] = data.study.optimization.objectives;
  const of = (held: Any) =>
    Array.from({ length: objectives }, (_, at) => ({
      ...held,
      metric: `m${at}`,
      title: undefined,
    }));
  data.study.optimization.objectives = of(goal);
  for (const trial of data.trials) {
    trial.candidate = Object.fromEntries(names.map((name, at) => [name, trial.number + at]));
    trial.assessment.objectives = of(trial.assessment.objectives[0]);
  }
  return readResults(data);
}

describe.each([
  ["quickstart", quickstart, expected.quickstart],
  ["synthetic", synthetic, expected.synthetic],
  ["grid", grid, expected.grid],
] as [
  string,
  unknown,
  {
    trials: number[];
    colors: number[];
    isReversed: boolean;
    axes: { label: string; values: unknown[] }[];
  },
][])("the lines of %s", (_, data, figure) => {
  const results = readResults(data);
  const quantities = quantitiesOf(results);
  const lines = parallelOf(results, quantities, axesOf(quantities), null);

  it("run through the axes k4opt draws, but for how far a constraint is met", () => {
    const named = lines.axes.map(({ called, key }) => {
      const unit = results.trials.map(quantities.find((q) => q.key === key)?.unit ?? (() => null));
      const [held] = unit.filter((each) => each !== null);
      return held ? `${called} [${held}]` : called;
    });
    expect(named).toEqual(
      figure.axes.map(({ label }) => label).filter((label) => !label.startsWith("margin")),
    );
  });

  it("are colored as k4opt colors them: by the first objective, the better the stronger", () => {
    const key = shadeOf(quantities);
    const quantity = quantities.find((q) => q.key === key);
    const shaded = parallelOf(results, quantities, axesOf(quantities), key);
    const feasible = shaded.lines.filter((line) => line.trial.outcome === "feasible");
    expect(feasible.map((line) => quantity?.value(line.trial))).toEqual(figure.colors);
    expect(shaded.scale?.wanted).toBe(figure.isReversed ? "low" : "high");
    const best = (figure.isReversed ? Math.min : Math.max)(...figure.colors);
    for (const [at, line] of feasible.entries())
      if (figure.colors[at] === best) expect(line.shade).toBe(1);
  });

  it("have the values k4opt gives the feasible trials, each at its place", () => {
    const feasible = lines.lines.filter((line) => line.trial.outcome === "feasible");
    expect(feasible.map((line) => line.trial.number)).toEqual(figure.trials);
    for (const [at, axis] of lines.axes.entries()) {
      const quantity = quantities.find((q) => q.key === axis.key);
      const values = feasible.map((line) => quantity?.value(line.trial) ?? null);
      const shown = axis.choices ? values.map((value) => exact(value ?? "")) : values;
      // numbers a study lists are names in Python, side by side; here they keep their distances, so
      // that a range drawn along them is one
      const given = figure.axes[at]?.values ?? [];
      expect(shown).toEqual(axis.choices ? given : given.map(Number));
      for (const [each, line] of feasible.entries()) {
        const place = line.places[at] ?? Number.NaN;
        const value = values[each] ?? null;
        if (axis.choices) expect(axis.ticks[axis.choices.indexOf(value ?? "")]?.at).toBe(place);
        else expect(axis.low + place * (axis.high - axis.low)).toBeCloseTo(Number(value), 6);
      }
    }
  });
});

describe("the axes", () => {
  const start = (parameters: number, objectives: number) =>
    axesOf(quantitiesOf(wide(parameters, objectives))).map((key) => key.replace(/^.*[/:]/, ""));

  it("are at first those of every objective, and of the parameters there is room for", () => {
    expect(start(10, 3)).toEqual(["p0", "p1", "p2", "p3", "p4", "m0", "m1", "m2"]);
    expect(start(3, 2)).toEqual(["p0", "p1", "p2", "m0", "m1"]);
    expect(start(4, 9)).toEqual(["p0", "p1", "m0", "m1", "m2", "m3", "m4", "m5"]);
  });

  it("are worth it from three on", () => {
    expect(hasLines(quantitiesOf(wide(1, 1)))).toBe(false);
    expect(hasLines(quantitiesOf(wide(1, 2)))).toBe(true);
  });

  it("stand in one order, whichever is added last", () => {
    const quantities = quantitiesOf(wide(2, 2));
    const all = new Set([...quantities].reverse().map((q) => q.key));
    expect(inOrder(quantities, all).map((key) => key.replace(/^.*[/:]/, ""))).toEqual([
      "trial",
      "p0",
      "p1",
      "m0",
      "m1",
    ]);
  });

  it("reach from and to round numbers, and say them", () => {
    const results = readResults(grid);
    const quantities = quantitiesOf(results);
    const { axes } = parallelOf(results, quantities, axesOf(quantities), null);
    const [, , , channels] = axes;
    expect([channels?.low, channels?.high]).toEqual([0, 4e8]);
    expect(channels?.ticks.map(({ text }) => text)).toEqual([
      "0",
      "100 M",
      "200 M",
      "300 M",
      "400 M",
    ]);
    expect(channels?.detail).toBe("minimize ↓");
  });

  it("have one value in their middle, if it is the only one", () => {
    const data: Any = structuredClone(grid);
    for (const trial of data.trials) trial.candidate.ecal_cell_size = 5.1;
    const results = readResults(data);
    const quantities = quantitiesOf(results);
    const { axes, lines } = parallelOf(results, quantities, axesOf(quantities), null);
    expect(axes[0]?.ticks).toEqual([{ at: 0.5, text: "5.1" }]);
    expect(new Set(lines.map((line) => line.places[0]))).toEqual(new Set([0.5]));
  });

  it("leave out what is recorded in several units, and say it", () => {
    const data: Any = structuredClone(synthetic);
    data.trials[0].assessment.objectives[0].unit = "cm";
    const results = readResults(data);
    const quantities = quantitiesOf(results);
    const lines = parallelOf(results, quantities, axesOf(quantities), null);
    expect(lines.axes.map((axis) => axis.called)).toEqual(["radius", "b"]);
    expect(notesOf(results, lines, null)).toEqual([
      "a has no axis: it is recorded in several units",
    ]);
  });

  it("end a range at the roundest number within a pixel", () => {
    const axis = { key: "", called: "", detail: "", choices: null, ticks: [], low: 0, high: 4e8 };
    expect(valueAt(axis, 0.37512345, 250)).toBe(150000000);
    expect(valueAt(axis, 0.5015, 250)).toBe(200000000); // a pixel beside it
    expect(valueAt({ ...axis, high: 0.8 }, 0.6, 250)).toBe(0.48);
    for (const [low, high] of [
      [2.5, 20],
      [-3e-7, 1e-6],
      [1e9, 1e9 + 7],
    ] as const)
      for (const place of [0.123456, 0.5, 0.98765]) {
        const value = valueAt({ ...axis, low, high }, place, 250);
        expect(Math.abs(value - (low + place * (high - low)))).toBeLessThanOrEqual(
          ((high - low) / 250) * 1.001,
        );
      }
  });
});

describe("a line", () => {
  const results = readResults(synthetic);
  const quantities = quantitiesOf(results);
  const at = placesOf(3, 1000, 300);
  const of = (number: number, keys = axesOf(quantities)) => {
    const { lines } = parallelOf(results, quantities, keys, null);
    const line = lines.find((each) => each.trial.number === number);
    if (!line) throw new Error("no line");
    return line;
  };

  it("is in one piece where the trial has every value", () => {
    const { pieces, alone } = wayOf(of(0), at);
    expect([pieces.map((piece) => piece.length), alone]).toEqual([[3], []]);
  });

  it("ends where the trial has none, and is no line but a mark where one value stands alone", () => {
    const invalid = wayOf(of(2), at); // it has its radius alone
    expect(invalid.pieces).toEqual([]);
    expect(invalid.alone.map(([x]) => x)).toEqual([at.xs[0]]);
    const keys = ["trial", ...axesOf(quantities)];
    const more = wayOf(of(2, keys), placesOf(4, 1000, 300));
    expect([more.pieces.map((piece) => piece.length), more.alone]).toEqual([[2], []]);
  });

  it("is found where it runs, one that is kept before one that is not", () => {
    const parallel = parallelOf(results, quantities, axesOf(quantities), null);
    const [one, other] = [of(0), of(4)];
    const middle = ((at.xs[0] ?? 0) + (at.xs[1] ?? 0)) / 2;
    const y = (line: typeof one) =>
      heightAt(at, (Number(line.places[0]) + Number(line.places[1])) / 2);
    const found = (height: number, kept: Kept | null) =>
      nearest(parallel, at, [middle, height], kept)?.trial.number ?? null;
    expect(found(y(one) + 3, null)).toBe(0);
    expect(found(y(other), null)).toBe(4);
    const kept = { matching: new Set([4]), showsExcluded: true };
    expect(found(y(one), kept)).toBe(0); // faint, but there
    expect(found(y(one), { ...kept, showsExcluded: false })).toBeNull();
    const between = { ...parallel, lines: [one, { ...other, places: one.places }] };
    expect(nearest(between, at, [middle, y(one)], kept)?.trial.number).toBe(4);
  });

  it("is counted where it has no value on any axis shown", () => {
    const keys = axesOf(quantities).slice(1);
    const parallel = parallelOf(results, quantities, keys, null);
    expect(notesOf(results, parallel, null)).toEqual([
      "Not shown, without a value on these axes: 1 failed, 1 invalid",
    ]);
    const kept = { matching: new Set([0, 2]), showsExcluded: true };
    expect(notesOf(results, parallel, kept)).toEqual([
      "Not shown, without a value on these axes: 1 invalid",
    ]);
  });

  it("has a color between the lowest and the highest value, kept or not", () => {
    const [a] = quantities;
    const { lines, scale } = parallelOf(results, quantities, axesOf(quantities), a?.key ?? null);
    expect(scale).toEqual({ title: "a [mm], minimize", low: 250, high: 400, wanted: "low" });
    const shades = new Map(lines.map((line) => [line.trial.number, line.shade]));
    expect([0, 1, 6, 7].map((number) => shades.get(number))).toEqual([1 - 50 / 150, null, 1, 0]);
    const { faint, strong } = parted(lines, { matching: new Set([7]), showsExcluded: true });
    expect([strong.length, faint.length]).toEqual([1, lines.length - 1]);
  });
});

it("knows no place for what is no choice", () => {
  const axis = { key: "", called: "", detail: "", choices: ["a", "b"], ticks: [], low: 0, high: 1 };
  expect([placeOf(axis, "b"), placeOf(axis, "c"), placeOf(axis, null)]).toEqual([1, null, null]);
});
