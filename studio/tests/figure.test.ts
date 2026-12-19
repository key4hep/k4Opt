import { describe, expect, it } from "vitest";
import figures from "../src/examples/quickstart.figures.json";
import example from "../src/examples/quickstart.json";
import {
  belongs,
  type Figure,
  pointOf,
  surroundings,
  type View,
  withRoom,
  withSelection,
} from "../src/figure/figure";
import { readResults } from "../src/results/read";
import synthetic from "./fixtures/synthetic.json";

const views = figures.views as unknown as View[];
const results = readResults(example);
const view = views[0] as View;

describe("the bundled figures", () => {
  it("belong to the bundled result and to no other", () => {
    expect(views.map((each) => each.title)).toEqual([
      "Trade-off",
      "Angular residual",
      "Fired cells",
    ]);
    expect(belongs(views, results)).toBe(true);
    expect(belongs(views, readResults(synthetic))).toBe(false);
    const [first] = results.trials;
    expect(belongs(views, { ...results, trials: first ? [first] : [] })).toBe(false); // an older one
  });

  it("hold their numbers as plain lists, with the uncertainties of the result", () => {
    const [resolved] = results.objectives;
    for (const each of [view.light, view.dark]) {
      const trace = each.data.find((t) => t.customdata) as Record<string, never>;
      const recorded = results.trials.map((t) => t.objectives.get(resolved?.label ?? ""));
      expect(trace.x).toEqual(recorded.map((m) => m?.value));
      expect(trace.error_x).toMatchObject({ array: recorded.map((m) => m?.uncertainty), width: 0 });
    }
  });
});

describe("the selected trial", () => {
  const figure: Figure = {
    layout: {},
    data: [
      { x: [0, 1], y: [0, 1], mode: "lines" }, // a line draws no trial
      {
        x: [5, 6],
        y: [7, 8],
        customdata: [
          ["other", 1],
          ["s", 4],
        ],
        marker: { symbol: "circle", size: 11, color: "#00f" },
      },
      {
        x: [9],
        y: [9],
        customdata: [["s", 1]],
        marker: { symbol: "x-thin-open", size: 9, color: "#f00" },
      },
    ],
  };

  it("is found by its identity, not by its place", () => {
    expect(pointOf(figure, ["s", 4])).toEqual({ curveNumber: 1, pointNumber: 1 });
    expect(pointOf(figure, ["s", 1])).toEqual({ curveNumber: 2, pointNumber: 0 });
    expect(pointOf(figure, ["s", 7])).toBeNull();
    expect(pointOf(figure, null)).toBeNull();
  });

  it("is outlined on its own mark, no larger, and the figure is left as it is", () => {
    const before = structuredClone(figure);
    const filled = withSelection(figure, ["s", 4], "#111").at(-1);
    expect(filled).toMatchObject({ x: [6], y: [8], marker: { size: 11, color: "#00f" } });
    const open = withSelection(figure, ["s", 1], "#111").at(-1);
    expect(open).toMatchObject({ x: [9], marker: { symbol: "x-thin-open", color: "#111" } });
    expect(withSelection(figure, null, "#111")).toBe(figure.data);
    expect(figure).toEqual(before);
  });
});

it("gives a figure Studio's surroundings and keeps its axes and units", () => {
  type Layout = Record<string, unknown> & { xaxis: { title: { text: string } } };
  const given = view.light.layout as Layout;
  const layout = surroundings(view.light, {
    color: (name) => `<${name}>`,
    dragmode: "pan",
    revision: "3/0",
    isNarrow: false,
  }) as Layout;
  expect(given.xaxis.title.text).toContain("Angular residual [mrad], minimize<br>");
  expect(layout.xaxis.title.text).toBe("Angular residual [mrad], minimize");
  // the title of the vertical axis, upright above it, beside what the figure notes itself
  const notes = (given.annotations ?? []) as object[];
  expect(layout.annotations).toEqual([
    ...notes,
    expect.objectContaining({ text: "Fired cells, minimize", x: 0, y: 1 }),
  ]);
  expect(layout).toMatchObject({
    uirevision: "3/0",
    dragmode: "pan",
    paper_bgcolor: "<surface>",
  });
  expect(layout).not.toHaveProperty("title"); // the page names the study
});

it("leaves room beside every line of a hover text, and its words as they are", () => {
  const [trace] = withRoom([{ hovertext: ["<b>trial 1</b>: feasible<br>a = 5 ± 0 mm"] }]);
  const [text = ""] = (trace?.hovertext ?? []) as string[];
  expect(text.split("<br>").every((line) => /^\u00a0\u00a0\S.*\S\u00a0\u00a0$/.test(line))).toBe(
    true,
  );
  expect(text.replaceAll("\u00a0", "")).toBe("<b>trial 1</b>: feasible<br>a = 5 ± 0 mm");
});
