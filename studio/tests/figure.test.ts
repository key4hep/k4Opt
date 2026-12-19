import { describe, expect, it } from "vitest";
import figures from "../src/examples/quickstart.figures.json";
import quickstart from "../src/examples/quickstart.json";
import {
  belongs,
  type Figure,
  pointOf,
  surroundings,
  type View,
  withSelection,
} from "../src/figure/figure";
import { readResults } from "../src/results/read";
import synthetic from "./fixtures/synthetic.json";

const views = figures.views as unknown as View[];
const results = readResults(quickstart);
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
    const [residual] = results.objectives;
    for (const each of [view.light, view.dark]) {
      const trace = each.data.find((t) => t.customdata) as Record<string, never>;
      const recorded = results.trials.map((t) => t.objectives.get(residual?.label ?? ""));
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
  const layout = surroundings(view.light, (name) => `<${name}>`, "pan", "3/0") as Layout;
  const [called = "", source = ""] = given.xaxis.title.text.split("<br>");
  expect(called).toBe("Angular residual [mrad], minimize");
  expect(layout.xaxis.title.text).toContain(called);
  expect(layout.xaxis.title.text).toContain(source.replace(/<.*?>/g, ""));
  expect(layout).toMatchObject({
    uirevision: "3/0",
    dragmode: "pan",
    paper_bgcolor: "<surface>",
    legend: given.legend,
  });
  expect(layout).not.toHaveProperty("title"); // the page names the study
});
