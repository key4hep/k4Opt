import { describe, expect, it } from "vitest";
import {
  type Attributes,
  type Choice,
  draw,
  escaped,
  firstAxes,
  quantitiesOf,
} from "../src/figure/draw";
import { columnsOf } from "../src/results/columns";
import { readResults } from "../src/results/read";
import expected from "./figures.json";
import nested from "./fixtures/nested.json";
import quickstart from "./fixtures/quickstart.json";
import synthetic from "./fixtures/synthetic.json";

// biome-ignore lint/suspicious/noExplicitAny: a test changes any part of an export
type Any = any;
const color = (name: string) => `#${name}`;
/** Whether a trace is drawn to be seen, not to keep the axes as wide as they are. */
const isSeen = (trace: Attributes) => trace.opacity !== 0;
const plain = (choice: Partial<Choice> & { x: string; y: string }): Choice => ({
  color: null,
  ...choice,
});

describe.each([
  ["quickstart", quickstart, expected.quickstart],
  ["synthetic", synthetic, expected.synthetic],
  ["an inner study", nested.trials[0]?.inner, expected.inner],
] as [string, unknown, Any[]][])(
  "every figure of %s is the one k4opt draws",
  (_, data, figures) => {
    const results = readResults(data);
    const quantities = quantitiesOf(results);

    it.each(figures.map((each) => [each.y, each.x, each.color, each.highlight, each.figure]))(
      "%s against %s, colored by %s, with %s highlighted",
      (y, x, by, highlight, figure) => {
        const kept = highlight && { matching: new Set<number>(highlight), showsExcluded: true };
        const found = draw(results, quantities, plain({ x, y, color: by }), color, kept);
        const title = (text: string | null) => text && escaped(text);
        expect([found.titles.x, found.titles.y].map(title)).toEqual([figure.x, figure.y]);
        // "trial" in Python, where nothing else is called by a capital letter
        expect(title(found.titles.color)?.toLowerCase()).toEqual(figure.color?.toLowerCase());
        // of trials left out, only Studio leaves unsaid that they have no place on the axes
        if (highlight === null) expect(found.notes).toEqual(figure.notes);
        const text = (values: unknown[], axis: Attributes) =>
          axis.type === "category" ? values.map(String) : values;
        expect(
          found.data.filter(isSeen).map((trace: Any) => ({
            name: trace.name,
            mode: trace.mode,
            trials: (trace.customdata ?? []).map(([study, number]: [string, number]) => {
              expect(study).toBe(results.id);
              return number;
            }),
            x: trace.x,
            y: trace.y,
            error_x: trace.error_x?.array ?? null,
            error_y: trace.error_y?.array ?? null,
            shape: trace.line?.shape ?? null,
            symbol: trace.marker?.symbol ?? null,
            shade: trace.marker?.coloraxis ? trace.marker.color : null,
            opacity: trace.marker?.opacity ?? null,
            hover: trace.hovertext ?? null,
          })),
        ).toEqual(
          figure.traces.map((trace: Any) => ({
            ...trace,
            x: text(trace.x, found.axes.x),
            y: text(trace.y, found.axes.y),
          })),
        );
      },
    );

    it("starts on the axes k4opt starts on", () => {
      const colored = figures.find((each) => each.color !== null);
      expect(firstAxes(quantities)).toEqual({ x: colored.x, y: colored.y });
    });
  },
);

describe("what a reader chooses beyond that", () => {
  const results = readResults(synthetic);
  const quantities = quantitiesOf(results);
  const axes = firstAxes(quantities);

  it("draws the trials left out faint or not at all, and leaves the front as it was found", () => {
    const front = results.trials.filter((trial) => trial.pareto).map((trial) => trial.number);
    const without = (showsExcluded: boolean) =>
      draw(results, quantities, plain(axes), color, {
        matching: new Set(front.slice(1)),
        showsExcluded,
      }).data;
    const numbers = (data: Attributes[]) =>
      data
        .filter(isSeen)
        .flatMap((trace: Any) => (trace.customdata ?? []).map((ref: Any) => ref[1]));
    const line = (data: Attributes[]) => data.find((trace) => trace.mode === "lines");
    expect(numbers(without(true))).toHaveLength(6);
    expect(line(without(true))).toEqual(line(draw(results, quantities, plain(axes), color).data));
    expect(numbers(without(false))).toEqual(front.slice(1));
    expect(line(without(false))).toBeUndefined(); // not a front of the trials left
  });

  it("keeps the axes as wide as without a filter, error bars and all", () => {
    const reach = (data: Attributes[]) => {
      const marks = data.filter((trace) => trace.mode === "markers") as Any[];
      return ["x", "y"].map((axis) => {
        const ends = marks.flatMap((trace) =>
          trace[axis].flatMap((value: number, at: number) => {
            const bar = trace[`error_${axis}`]?.array[at] ?? 0;
            return [value - bar, value + bar];
          }),
        );
        return [Math.min(...ends), Math.max(...ends)];
      });
    };
    const whole = reach(draw(results, quantities, plain(axes), color).data);
    for (const showsExcluded of [true, false]) {
      const kept = { matching: new Set<number>(), showsExcluded };
      expect(reach(draw(results, quantities, plain(axes), color, kept).data)).toEqual(whole);
    }
  });

  it("keeps the colors where they are, which are of the measured values alone", () => {
    const data: Any = structuredClone(synthetic);
    const [first, , , , other] = data.trials; // of 300 and 350 mm
    other.assessment.objectives[0].uncertainty = 340; // reaches lower and higher than any value
    const wide = readResults(data);
    const asked = plain({ x: "parameter:radius", y: "trial", color: axes.x });
    const shades = [true, false].map(
      (showsExcluded) =>
        draw(wide, quantitiesOf(wide), asked, color, {
          matching: new Set([first.number]),
          showsExcluded,
        }).shades,
    );
    expect(draw(wide, quantitiesOf(wide), asked, color).shades).toEqual([250, 400]);
    expect(shades).toEqual([
      [250, 400],
      [250, 400],
    ]);
  });

  it("says of the trials kept alone which have no place on the axes", () => {
    const notes = (matching: number[]) =>
      draw(results, quantities, plain(axes), color, {
        matching: new Set(matching),
        showsExcluded: true,
      }).notes;
    expect(notes([0, 2])).toEqual(["Not shown, without a value on these axes: 1 invalid"]);
    expect(notes([0])).toEqual([]);
  });

  it("draws an objective in the order the trials were proposed", () => {
    const found = draw(results, quantities, plain({ x: "trial", y: axes.y }), color);
    const front = found.data.find((trace) => trace.name === "on the Pareto front") as Any;
    expect(front.x).toEqual(front.customdata.map(([, number]: [string, number]) => number));
    expect(found.titles.x).toBe("Trial");
  });

  it("puts names to choose from in their order", () => {
    const { axes: scales } = draw(
      results,
      quantities,
      plain({ x: "parameter:radius", y: axes.y }),
      color,
    );
    expect(scales.x.categoryarray).toEqual(["250", "300", "350", "400", "450", "500"]);
  });

  it("gives choices that round alike a place and a name of their own", () => {
    const data: Any = structuredClone(synthetic);
    const choices = [10001, 10002, 0.12341, 0.12342];
    for (const [at, trial] of [0, 1, 4, 5].entries())
      data.trials[trial].candidate.radius = choices[at];
    const close = readResults(data);
    const found = draw(
      close,
      quantitiesOf(close),
      plain({ x: "parameter:radius", y: axes.y }),
      color,
    );
    expect(found.axes.x.categoryarray).toEqual([
      "0.12341",
      "0.12342",
      "250",
      "400",
      "10001",
      "10002",
    ]);
    const marks = found.data.filter((trace) => trace.mode === "markers") as Any[];
    const places = marks.flatMap((trace) => trace.x);
    expect(new Set(places).size).toBe(places.length); // no two trials of other choices share one
    const hovers = marks.flatMap((trace) => trace.hovertext).join();
    for (const choice of choices) expect(hovers).toContain(`radius = ${choice}<br>`);
    const column = columnsOf(close).find((each) => each.heading === "radius");
    expect(close.trials.slice(0, 2).map((trial) => column?.text(trial))).toEqual([
      "10001",
      "10002",
    ]);
  });

  it("refuses values in several units, by name", () => {
    const data: Any = structuredClone(synthetic);
    data.trials[0].assessment.objectives[0].unit = "cm";
    const mixed = readResults(data);
    expect(() => draw(mixed, quantitiesOf(mixed), plain(axes), color)).toThrow(
      /^a is recorded in several units \(cm, mm\)/,
    );
  });

  it("takes nothing a file holds for markup", () => {
    const data: Any = structuredClone(synthetic);
    data.study.optimization.objectives[0].title = '<a href="https://x.y">a</a> & b';
    const marked = readResults(data);
    const [trace] = draw(marked, quantitiesOf(marked), plain(axes), color).data.slice(-1) as Any[];
    expect(trace.hovertext[0]).toContain(
      "&lt;a href=&quot;https://x.y&quot;&gt;a&lt;/a&gt; &amp; b",
    );
    expect(trace.hovertext[0]).not.toContain("<a");
  });
});
