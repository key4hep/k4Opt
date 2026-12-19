import { describe, expect, it } from "vitest";
import {
  type Attributes,
  type Choice,
  draw,
  escaped,
  firstAxes,
  type Group,
  quantitiesOf,
} from "../src/figure/draw";
import { columnsOf } from "../src/results/columns";
import { readResults } from "../src/results/read";
import expected from "./figures.json";
import quickstart from "./fixtures/quickstart.json";
import synthetic from "./fixtures/synthetic.json";

// biome-ignore lint/suspicious/noExplicitAny: a test changes any part of an export
type Any = any;
const color = (name: string) => `#${name}`;
const plain = (choice: Partial<Choice> & { x: string; y: string }): Choice => ({
  color: null,
  hidden: new Set<Group>(),
  ...choice,
});

describe.each([
  ["quickstart", quickstart, expected.quickstart],
  ["synthetic", synthetic, expected.synthetic],
] as [string, unknown, Any[]][])(
  "every figure of %s is the one k4opt draws",
  (_, data, figures) => {
    const results = readResults(data);
    const quantities = quantitiesOf(results);

    it.each(figures.map((each) => [each.y, each.x, each.color, each.figure]))(
      "%s against %s, colored by %s",
      (y, x, by, figure) => {
        const found = draw(results, quantities, plain({ x, y, color: by }), color);
        const title = (text: string | null) => text && escaped(text);
        expect([found.titles.x, found.titles.y].map(title)).toEqual([figure.x, figure.y]);
        // "trial" in Python, where nothing else is called by a capital letter
        expect(title(found.titles.color)?.toLowerCase()).toEqual(figure.color?.toLowerCase());
        expect(found.notes).toEqual(figure.notes);
        const text = (values: unknown[], axis: Attributes) =>
          axis.type === "category" ? values.map(String) : values;
        expect(
          found.data.map((trace: Any) => ({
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
  const names = (choice: Choice) =>
    draw(results, quantities, choice, color).data.map((trace) => trace.name);

  it("hides the trials of an outcome, the line of the front with them", () => {
    expect(names(plain(axes))).toEqual([
      "Pareto front",
      "on the Pareto front",
      "feasible",
      "infeasible (a limit violated)",
    ]);
    expect(names(plain({ ...axes, hidden: new Set<Group>(["front", "feasible"]) }))).toEqual([
      "infeasible (a limit violated)",
    ]);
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
