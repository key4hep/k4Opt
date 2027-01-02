import { describe, expect, it } from "vitest";
import { type Attributes, draw, type Figure, firstAxes, quantitiesOf } from "../src/figure/draw";
import {
  imageDataOf,
  imageLayoutOf,
  layoutOf,
  linesOf,
  pointOf,
  withRoom,
  withSelection,
} from "../src/figure/figure";
import { readResults } from "../src/results/read";
import quickstart from "./fixtures/quickstart.json";

const color = (name: string) => `<${name}>`;
const results = readResults(quickstart);
const quantities = quantitiesOf(results);
const choice = { ...firstAxes(quantities), color: null };
const figure: Figure = draw(results, quantities, choice, color);

describe("the selected trial", () => {
  const data: Attributes[] = [
    { x: [0, 1], y: [0, 1], mode: "lines" }, // a line draws no trial
    {
      x: [5, 6],
      y: [7, 8],
      customdata: [
        ["other", 1],
        ["s", 4],
      ],
      marker: { symbol: "circle", size: 11, color: [1, 2], coloraxis: "coloraxis" },
    },
    {
      x: [9],
      y: [9],
      customdata: [["s", 1]],
      marker: { symbol: "x-thin-open", size: 9, color: "#f00" },
    },
  ];

  it("is found by its identity, not by its place", () => {
    expect(pointOf(data, ["s", 4])).toEqual({ curveNumber: 1, pointNumber: 1 });
    expect(pointOf(data, ["s", 1])).toEqual({ curveNumber: 2, pointNumber: 0 });
    expect(pointOf(data, ["s", 7])).toBeNull();
    expect(pointOf(data, null)).toBeNull();
  });

  it("is outlined as strongly where the filter leaves it out", () => {
    const faint = structuredClone(data);
    (faint[1]?.marker as Attributes).opacity = [1, 0.18];
    expect(withSelection(faint, ["s", 4], "#111").at(-1)).toMatchObject({ marker: { opacity: 1 } });
  });

  it("is outlined on its own mark, no larger, in its own shade, and the figure is left alone", () => {
    const before = structuredClone(data);
    expect(withSelection(data, ["s", 4], "#111").at(-1)).toMatchObject({
      x: [6],
      y: [8],
      marker: { size: 11, color: [2], coloraxis: "coloraxis", line: { color: "#111" } },
    });
    const open = withSelection(data, ["s", 1], "#111").at(-1);
    expect(open).toMatchObject({ x: [9], marker: { symbol: "x-thin-open", color: "#111" } });
    expect(withSelection(data, null, "#111")).toBe(data);
    expect(data).toEqual(before);
  });
});

describe("the surroundings of a figure", () => {
  it("leave its words to the page, and keep the zoom as the page asks", () => {
    const layout = layoutOf(figure, { color, dragmode: "pan", revision: "3/x/y" });
    expect(layout).toMatchObject({
      uirevision: "3/x/y",
      dragmode: "pan",
      paper_bgcolor: "<surface>",
      showlegend: false,
    });
    expect(layout.xaxis).not.toHaveProperty("title");
  });

  it("give the colors the ends the figure says", () => {
    const shaded = draw(results, quantities, { ...choice, color: choice.x }, color);
    const [cmin, cmax] = shaded.shades ?? [];
    expect(cmin).toBeLessThan(cmax ?? 0);
    const asked = { color, dragmode: "pan", revision: "" };
    expect(layoutOf(shaded, asked)).toMatchObject({ coloraxis: { cmin, cmax } });
    expect(imageLayoutOf(shaded, color)).toMatchObject({ coloraxis: { cmin, cmax } });
  });

  it("say everything in an image, which stands alone", () => {
    const part = draw(results, quantities, { ...choice, x: "parameter:ecal_cell_size" }, color);
    expect(imageLayoutOf(part, color)).toMatchObject({
      xaxis: { title: { text: "ECAL cell size [mm]" } },
      yaxis: { title: { text: "ecal_barrel.fired_cells, minimize" } },
      showlegend: true,
      annotations: [{ text: "Pareto front of its 2 objectives, projected on these axes" }],
    });
  });
});

it("shows every mark in full in the key of an image, also of a trace that starts with a faint one", () => {
  const kept = { matching: new Set([1]), showsExcluded: true };
  const { data } = draw(results, quantities, choice, color, kept);
  const front = imageDataOf(data).filter((trace) => trace.name === "on the Pareto front");
  expect(front).toMatchObject([
    { showlegend: false, marker: { opacity: [0.18, 1] } },
    { x: [null], marker: { opacity: 1 } },
  ]);
  expect(imageDataOf(figure.data)).toEqual(figure.data);
});

it("breaks a note into lines with room, and loses nothing of it", () => {
  const fits = (line: string) => line.length <= 12;
  expect(linesOf("2 of 8 trials match", fits)).toEqual(["2 of 8", "trials match"]);
  expect(linesOf("a gamma_10gev/calo.photon b", fits)).toEqual([
    "a",
    "gamma_10gev/",
    "calo.photon",
    "b",
  ]);
  expect(linesOf("short", fits)).toEqual(["short"]);
});

it("leaves room beside every line of a hover text, and its words as they are", () => {
  const [trace] = withRoom([{ hovertext: ["<b>trial 1</b>: feasible<br>a = 5 ± 0 mm"] }]);
  const [text = ""] = (trace?.hovertext ?? []) as string[];
  expect(text.split("<br>").every((line) => /^\u00a0\u00a0\S.*\S\u00a0\u00a0$/.test(line))).toBe(
    true,
  );
  expect(text.replaceAll("\u00a0", "")).toBe("<b>trial 1</b>: feasible<br>a = 5 ± 0 mm");
});
