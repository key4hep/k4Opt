import { describe, expect, it } from "vitest";
import {
  type Attributes,
  type Choice,
  draw,
  escaped,
  firstAxes,
  quantitiesOf,
  triedAxes,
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
  ["an inner study", nested, expected.inner],
] as [string, unknown, Any[]][])(
  "every figure of %s is the one k4opt draws",
  (name, data, figures) => {
    const top = readResults(data);
    const results = name === "an inner study" ? (top.trials[0]?.inner ?? top) : top;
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
            rank: trace.legendrank ?? null,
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
    const [first, , , , other] = data.candidates; // of 300 and 350 mm
    other.objectives[0].uncertainty = 340; // reaches lower and higher than any value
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
      data.candidates[trial].values.radius = choices[at];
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
    data.candidates[0].objectives[0].unit = "cm";
    const mixed = readResults(data);
    expect(() => draw(mixed, quantitiesOf(mixed), plain(axes), color)).toThrow(
      /^a is recorded in several units \(cm, mm\)/,
    );
  });

  it("takes nothing a file holds for markup", () => {
    const data: Any = structuredClone(synthetic);
    const marked_ = '<img src="x" onerror="alert(1)"> & b';
    data.objectives[0].name = marked_;
    for (const trial of data.candidates)
      if (trial.objectives[0]) trial.objectives[0].name = marked_;
    const marked = readResults(data);
    const found = quantitiesOf(marked);
    const [trace] = draw(marked, found, plain(firstAxes(found)), color).data.slice(-1) as Any[];
    expect(trace.hovertext[0]).toContain(
      "&lt;img src=&quot;x&quot; onerror=&quot;alert(1)&quot;&gt; &amp; b",
    );
    expect(trace.hovertext[0]).not.toContain("<img");
  });
});

describe("the settings tried for each trial", () => {
  const results = readResults(nested);
  const quantities = quantitiesOf(results);
  const [radius, threshold] = ["parameter:radius", "parameter:threshold"];
  const cells = quantities.find((q) => q.called === "ecal_barrel.mean_hit_cells")?.key ?? "";
  const cost = quantities.find((q) => q.called === "b")?.key ?? "";
  const drawn = (choice: Choice, matching?: number[]) =>
    draw(
      results,
      quantities,
      choice,
      color,
      matching ? { matching: new Set(matching), showsExcluded: true } : null,
      true,
    );
  const tried = (figure: ReturnType<typeof draw>): Any[] =>
    figure.data.filter((trace) => String(trace.uid).startsWith("tried"));
  const all = results.trials.flatMap((trial) => trial.inner?.trials ?? []);

  it("are drawn below the trials, each at the value of the trial it was tried for", () => {
    const figure = drawn(plain({ x: radius, y: cells }));
    const traces = tried(figure);
    expect(figure.data.slice(0, traces.length)).toEqual(traces);
    const ended = all.filter((trial) => ["complete", "infeasible"].includes(trial.outcome));
    expect(traces.flatMap((trace) => trace.x)).toHaveLength(ended.length);
    expect(new Set(traces.flatMap((trace) => trace.x))).toEqual(new Set([200, 300])); // none at 400 has a value
    expect(traces.every((trace) => trace.customdata === undefined)).toBe(true); // no trial of its own
    expect(traces[0].hovertext[0]).toMatch(/^<b>setting 0, tried for trial 0<\/b>: complete/);
    expect(figure.notes.at(-1)).toMatch(/^Small marks: the settings tried/);
  });

  it("are shaded on the scale of the trials", () => {
    const { data, shades } = drawn(plain({ x: radius, y: threshold, color: cells }));
    const [trace] = tried({ data } as Any);
    expect(trace.marker.coloraxis).toBe("coloraxis");
    expect(new Set(trace.y)).toEqual(new Set([0.5, 1]));
    for (const value of trace.marker.color) {
      if (!shades) break;
      expect(value).toBeGreaterThanOrEqual(shades[0]);
      expect(value).toBeLessThanOrEqual(shades[1]);
    }
  });

  it.each([
    ["with a unit", nested],
    ["without one", JSON.parse(JSON.stringify(nested).replaceAll('"1/mm"', "null"))],
  ])("have one color where only the trials above measure what shades them, %s", (_, data) => {
    const above = readResults(data);
    const choice = plain({ x: radius, y: threshold, color: cost });
    const figure = draw(above, quantitiesOf(above), choice, color, null, true);
    const traces = tried(figure);
    expect(traces.length).toBeGreaterThan(0);
    for (const { marker } of traces) {
      expect(marker.color).toMatch(/^#/);
      expect(marker.coloraxis).toBeUndefined();
    }
    const alone = draw(above, quantitiesOf(above), choice, color);
    expect([figure.shades, figure.titles.color]).toEqual([alone.shades, alone.titles.color]);
  });

  it("follow the trial they were tried for when it is left out, and keep the axes", () => {
    const whole = tried(drawn(plain({ x: radius, y: cells })));
    const part = tried(drawn(plain({ x: radius, y: cells }), [0]));
    expect(part.filter(isSeen).flatMap((trace) => trace.x)).toEqual([200, 200]);
    const places = (traces: Any[]) => traces.flatMap((trace) => trace.x).sort();
    expect(places(part)).toEqual(places(whole));
  });

  it("are not drawn unless asked for, nor on axes they have no value on", () => {
    expect(tried(draw(results, quantities, plain({ x: radius, y: cells }), color))).toEqual([]);
    const none = drawn(plain({ x: radius, y: cost }));
    expect(tried(none)).toEqual([]);
    expect(none.notes.at(-1)).toBe("No setting tried has values on these axes");
  });

  it("leave the place of a trial to the trial, where the axes are what it was set to", () => {
    const at = (x: string, y: string, trial: Any) =>
      [x, y].map((key) => quantities.find((q) => q.key === key)?.value(trial)).join();
    const trials = new Set(results.trials.map((trial) => at(radius, threshold, trial)));
    const traces = tried(drawn(plain({ x: radius, y: threshold })));
    const places = traces.flatMap((t) => t.x.map((x: number, i: number) => `${x},${t.y[i]}`));
    expect(places.length).toBeGreaterThan(0);
    expect(places.filter((place) => trials.has(place))).toEqual([]);
  });

  it("are on no Pareto front of a single objective", () => {
    const traces = tried(drawn(plain({ x: radius, y: cells })));
    expect(traces.flatMap((trace) => trace.hovertext).join()).not.toContain("Pareto front");
  });

  it("keep the axis they have values on", () => {
    const wanted = { x: radius, y: cells };
    expect(triedAxes(results, quantities, { x: radius, y: cost })).toEqual(wanted);
    expect(triedAxes(results, quantities, { x: cost, y: threshold })).toEqual({
      x: radius,
      y: threshold,
    });
  });

  it("ask for axes they have values on", () => {
    expect(triedAxes(results, quantities, { x: cells, y: cost })).toEqual({ x: radius, y: cells });
    const kept = { x: threshold, y: cells };
    expect(triedAxes(results, quantities, kept)).toEqual(kept);
    const flat = readResults(quickstart);
    const axes = firstAxes(quantitiesOf(flat));
    expect(triedAxes(flat, quantitiesOf(flat), axes)).toEqual(axes);
  });
});
