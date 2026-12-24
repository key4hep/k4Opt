import { describe, expect, it } from "vitest";
import { type Kept, quantitiesOf } from "../src/figure/draw";
import {
  axesOf,
  everyOf,
  faintOf,
  groupsOf,
  hasLines,
  heightAt,
  inOrder,
  isMarkAt,
  nearest,
  notesOf,
  parallelOf,
  parted,
  placeOf,
  placesOf,
  shadeOf,
  sharpnessOf,
  strengthOf,
  tickRoom,
  titleRoom,
  valueAt,
  wayOf,
} from "../src/figure/parallel";
import { rowsOf } from "../src/figure/parallelImage";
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
    expect(start(1, 9)).toEqual(["p0", "m0", "m1", "m2", "m3", "m4", "m5", "m6"]);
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

  it("tell values close together apart, in as many digits as it takes", () => {
    const ticksOf = (values: number[]) => {
      const data: Any = structuredClone(grid);
      for (const [at, trial] of data.trials.entries())
        trial.candidate.ecal_cell_size = values[at % values.length];
      const results = readResults(data);
      const quantities = quantitiesOf(results);
      const { axes, lines } = parallelOf(results, quantities, axesOf(quantities), null);
      for (const line of lines) {
        expect(line.places[0]).toBeGreaterThanOrEqual(0);
        expect(line.places[0]).toBeLessThanOrEqual(1);
      }
      return axes[0]?.ticks.map(({ text }) => text) ?? [];
    };
    expect(ticksOf([5, 5.00009, 5.0002])).toEqual(["5", "5.00005", "5.0001", "5.00015", "5.0002"]);
    // 0.3 / 0.1 is less than 3 to a computer, and 0.14 / 0.02 more than 7
    expect(ticksOf([0.3, 0.8])).toEqual(["0.3", "0.4", "0.5", "0.6", "0.7", "0.8"]);
    expect(ticksOf([0.06, 0.14])).toEqual(["0.06", "0.08", "0.1", "0.12", "0.14"]);
    expect(ticksOf([123456789, 123456791])).toEqual([
      "123456789",
      "123456789.5",
      "123456790",
      "123456790.5",
      "123456791",
    ]);
    // the next number there is: no round one parts them
    expect(ticksOf([5, 5.000000000000001])).toEqual(["5", "5.000000000000001"]);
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
    expect(valueAt({ ...axis, low: 5, high: 5 }, 0.6, 250)).toBe(5);
    const [low, high] = [5.000000000000002, 5.000000000000004]; // two numbers apart
    for (const place of [0.25, 0.5, 0.75, 0.9]) {
      const value = valueAt({ ...axis, low, high }, place, 250);
      expect(value).toBeGreaterThanOrEqual(low);
      expect(value).toBeLessThanOrEqual(high);
    }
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
  const placed = (keys: string[], width = 1000) =>
    placesOf(parallelOf(results, quantities, keys, null).axes, width, 300);
  const at = placed(axesOf(quantities));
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
    const more = wayOf(of(2, keys), placed(keys));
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
    // the selected one, faint or hidden, where they run together, and otherwise the nearer
    for (const showsExcluded of [true, false])
      for (const lines of [between.lines, [...between.lines].reverse()]) {
        const together = { ...parallel, lines };
        const only = { matching: new Set([4]), showsExcluded };
        expect(nearest(together, at, [middle, y(one)], only, 0)?.trial.number).toBe(0);
        expect(nearest(together, at, [middle, y(one)], only, 4)?.trial.number).toBe(4);
      }
    const near = { ...other, places: one.places.map((place) => Number(place) - 0.02) };
    const beside = { ...parallel, lines: [one, near] };
    const only = { matching: new Set([4]), showsExcluded: false };
    expect(nearest(beside, at, [middle, y(one)], only, 0)?.trial.number).toBe(0);
    expect(nearest(beside, at, [middle, y(near)], only, 0)?.trial.number).toBe(4);
  });

  it("is met as easily where it is steep, and not where it is not", () => {
    const parallel = parallelOf(results, quantities, axesOf(quantities), null);
    const [left = 0, right = 0] = at.xs;
    const steep = { ...of(0), places: [0, 1, 1] };
    const alone = { ...parallel, lines: [steep] };
    const slope = (at.bottom - at.top) / (right - left);
    const x = (left + right) / 2;
    const y = (at.top + at.bottom) / 2;
    const beside = 7 * Math.hypot(1, slope); // seven pixels from the line, and more above it
    expect(nearest(alone, at, [x, y + beside], null)).toBe(steep);
    expect(nearest(alone, at, [x, y + beside + 2 * slope + 2], null)).toBeNull();
    expect(nearest(alone, at, [left - 30, at.bottom], null)).toBeNull(); // it ends at the axis
  });

  it("comes before a mark beside it, where the pointer is on the line", () => {
    const parallel = parallelOf(results, quantities, axesOf(quantities), null);
    const [left = 0] = at.xs;
    const mark = { ...of(2), places: [0.5, null, null] };
    const flat = { ...of(0), places: [0.49, 0.49, 0.49] };
    const both = { ...parallel, lines: [mark, flat] };
    const [y, below] = [heightAt(at, 0.5), heightAt(at, 0.49)];
    expect(nearest(both, at, [left + 20, y], null)).toBe(flat);
    expect(nearest(both, at, [left, y], null)).toBe(mark);
    expect(nearest({ ...both, lines: [mark] }, at, [left + 15, y], null)).toBe(mark); // a finger
    expect(nearest({ ...both, lines: [mark] }, at, [left + 25, y], null)).toBeNull();
    // the end of a line that stops is no mark
    const stops = { ...mark, places: [0.5, 0.5, null] };
    const [, second = 0] = at.xs;
    expect(nearest({ ...both, lines: [stops] }, at, [second + 7, y], null)).toBe(stops);
    expect(nearest({ ...both, lines: [stops] }, at, [second + 12, y], null)).toBeNull();
    // and a line ends at its ends
    expect(nearest({ ...both, lines: [flat] }, at, [left - 7, below], null)).toBe(flat);
    expect(nearest({ ...both, lines: [flat] }, at, [left - 12, below], null)).toBeNull();
    const steep = { ...flat, places: [0.5, 0, 0] };
    expect(nearest({ ...both, lines: [steep] }, at, [left, y - 12], null)).toBeNull();
    // straight above its end, however near it would pass if it went on
    const narrow = { ...at, xs: [64, 104, 144] };
    const level = { ...flat, places: [0.6, 0.6, 0.6] };
    const pointer: [number, number] = [64, heightAt(at, 0.6) + 6.5];
    const lines = [{ ...flat, places: [0.6 - 26.5 / (at.bottom - at.top) + 0.2, 1, 1] }, level];
    expect(nearest({ ...both, lines }, narrow, pointer, null)).toBe(level);
    // a mark far off makes no line count that is too far as well
    const far = { ...flat, places: [0.5, 0.5, 0.5] };
    const aside: [number, number] = [left + 15, y + 12];
    expect(nearest({ ...both, lines: [mark, far] }, at, aside, null)).toBe(mark);
  });

  it("is a mark to be met on the only axis there is", () => {
    const keys = ["parameter:radius"];
    const parallel = parallelOf(results, quantities, keys, null);
    const one = placed(keys);
    const [x = 0] = one.xs;
    const line = of(2, keys);
    const y = heightAt(one, Number(line.places[0]));
    expect(nearest(parallel, one, [x + 5, y], null)?.trial.number).toBe(2);
    expect(nearest(parallel, one, [x - 60, y], null)).toBeNull();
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

  it("has no color, and the figure no scale, where no feasible trial has a value to color by", () => {
    const data: Any = structuredClone(grid);
    for (const trial of data.trials) Object.assign(trial, { outcome: "infeasible", pareto: false });
    const none = readResults(data);
    const all = quantitiesOf(none);
    const parallel = parallelOf(none, all, axesOf(all), shadeOf(all));
    expect(parallel.scale).toBeNull();
    expect(parallel.lines.map((line) => line.shade)).toEqual(Array(12).fill(null));
    expect(notesOf(none, parallel, null)).toEqual([
      "No colors by π⁰ photons resolved: no feasible trial has a value of it",
    ]);
  });

  it("is a mark within reach of a point where one value stands alone", () => {
    const [x = 0] = at.xs;
    const line = of(2);
    const y = heightAt(at, Number(line.places[0]));
    expect(isMarkAt(line, at, [x + 5, y - 5])).toBe(true);
    expect(isMarkAt(line, at, [x + 5, y - 20])).toBe(false);
    expect(isMarkAt(of(0), at, [x, heightAt(at, Number(of(0).places[0]))])).toBe(false);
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

it("puts what does not fit in a row of an image into the next", () => {
  expect(rowsOf([100, 100, 100], 400)).toEqual([[0, 1, 2]]);
  expect(rowsOf([300, 150, 100], 400)).toEqual([[0], [1, 2]]);
  expect(rowsOf([900, 100], 400)).toEqual([[0], [1]]);
  expect(rowsOf([], 400)).toEqual([]);
});

describe("what is written beside the axes", () => {
  const axis = (texts: string[]) => ({
    ...{ key: "", called: "", detail: "", choices: texts, low: 0, high: 1 },
    ticks: texts.map((text, at) => ({ at, text })),
  });

  it("has room at the sides of the figure, title and values", () => {
    const [short, long] = ["1", "a-rather-long-name"].map((text) =>
      placesOf([axis([text]), axis([]), axis([])], 1000, 300),
    );
    if (!short || !long) throw new Error("no places");
    expect(long.xs[0]).toBeGreaterThan((short.xs[0] ?? 0) + 40);
    for (const at of [short, long])
      for (const [index, x] of at.xs.entries()) {
        expect(x - titleRoom(at, index) / 2).toBeGreaterThanOrEqual(0);
        expect(x + titleRoom(at, index) / 2).toBeLessThanOrEqual(at.width);
      }
  });

  it("ends before the axis to its left, and what is taken hold of there", () => {
    const names = axis(["a-name-much-longer-than-there-is-room-for"]);
    const at = placesOf(Array(8).fill(names), 500, 300);
    for (const [index, x] of at.xs.entries()) {
      const before = index === 0 ? 0 : (at.xs[index - 1] ?? 0) + 22;
      expect(x - 8 - tickRoom(at, index)).toBeGreaterThanOrEqual(before);
      expect(tickRoom(at, index)).toBeGreaterThan(80);
    }
  });

  it("is not written over each other", () => {
    const many = axis(Array.from({ length: 100 }, (_, at) => `${at}`));
    const at = placesOf([many, many], 1000, 300);
    expect((at.bottom - at.top) / (100 / everyOf(many, at))).toBeGreaterThanOrEqual(14);
    expect(everyOf(axis(["a", "b"]), at)).toBe(1);
  });
});

it("draws a trial left out fainter than one that is kept, of however many", () => {
  for (const lines of [1, 30, 800, 10_000, 100_000])
    expect(faintOf(lines)).toBeLessThan(strengthOf(lines) / 2);
});

it("keeps a canvas within what a browser allows", () => {
  expect(sharpnessOf(1000, 400, 2)).toBe(2);
  const sharp = sharpnessOf(12_000, 400, 2);
  expect(12_000 * sharp).toBeLessThanOrEqual(16_000);
});

it("names in the key the groups that are drawn, and no others", () => {
  const results = readResults(synthetic);
  const quantities = quantitiesOf(results);
  const parallel = parallelOf(results, quantities, axesOf(quantities), null);
  expect(groupsOf(parallel, null)).toEqual(["front", "feasible", "infeasible", "none"]);
  const matching = new Set([0, 7]);
  expect(groupsOf(parallel, { matching, showsExcluded: true })).toHaveLength(4);
  expect(groupsOf(parallel, { matching, showsExcluded: false })).toEqual(["front", "feasible"]);
});
