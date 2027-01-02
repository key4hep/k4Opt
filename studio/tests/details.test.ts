// The details of the map: what they say of the study, where they lead in the results, and what they
// leave out.

import { readFileSync } from "node:fs";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { codeOf } from "../src/hub/link";
import { Details } from "../src/map/Details";
import { mapOf, thingsOf } from "../src/map/model";
import { gunOf } from "../src/map/TaskDetails";
import { placeAt, type Reader, tallyOf, tallyText } from "../src/map/trials";
import { levelsOf } from "../src/results/levels";
import { readResults } from "../src/results/read";

// biome-ignore lint/suspicious/noExplicitAny: files of any shape, changed at will
type Any = any;
const read = (name: string) =>
  JSON.parse(readFileSync(new URL(`fixtures/${name}.json`, import.meta.url)).toString());

function readerOf(data: Any, trials: [string, number | null][] = [], at?: string) {
  const top = readResults(data);
  const levels = levelsOf(top);
  const level = levels.get(at ?? top.id);
  if (level === undefined) throw new Error("no such study");
  const reader: Reader = {
    levels,
    level,
    trials: new Map(trials),
    onResults: () => {},
  };
  return { top, reader };
}

function pageOf(
  data: Any,
  key: string,
  trials: [string, number | null][] = [],
  shelf?: Reader["shelf"],
) {
  const { top, reader: own } = readerOf(data, trials);
  const reader = { ...own, shelf };
  const map = mapOf(top);
  if ("problem" in map) throw new Error(map.problem);
  const things = thingsOf(map.model);
  const thing = things.get(key);
  if (thing === undefined) throw new Error(`no ${key} among ${[...things.keys()]}`);
  const props = { model: map.model, thing, things, way: "both", reader };
  const html = renderToStaticMarkup(createElement(Details, props as Any));
  return { html, text: html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ") };
}

function keysOf(data: Any) {
  const map = mapOf(readResults(data));
  return "problem" in map ? [] : thingsOf(map.model).keys();
}

describe("the trial the details lead to", () => {
  const nested = read("nested");
  const inner = (n: number) => `${nested.study.id}-${nested.candidates[n].number}`;

  it("is the one selected in the results, else the first, and none where none is", () => {
    const grid = read("grid");
    const { top, reader } = readerOf(grid);
    expect(placeAt(reader, 0)?.trial?.pareto).toBe(true);
    expect(placeAt(readerOf(grid, [[top.id, 4]]).reader, 0)?.trial?.number).toBe(4);
    expect(placeAt(readerOf(grid, [[top.id, null]]).reader, 0)?.trial).toBeNull();
  });

  it("is, among the settings tried for a trial, the one that was chosen", () => {
    const { top, reader } = readerOf(nested);
    const place = placeAt(reader, 1);
    const above = placeAt(reader, 0);
    expect(place?.study.id).toBe(above?.trial?.inner?.id);
    expect(place?.trial?.number).toBe(above?.trial?.selected?.[1]);
    // another trial has settings of its own, and none selected has none
    const other = above?.trial?.number === 0 ? 1 : 0;
    expect(placeAt(readerOf(nested, [[top.id, other]]).reader, 1)?.study.id).toBe(inner(other));
    expect(placeAt(readerOf(nested, [[top.id, null]]).reader, 1)).toBeNull();
  });

  it("is, in the settings the results show, of the trial they were tried for", () => {
    // whatever was selected at the top before
    const { reader } = readerOf(nested, [[nested.study.id, 0]], inner(1));
    expect(placeAt(reader, 0)?.trial?.number).toBe(1);
    expect(placeAt(reader, 1)?.study.id).toBe(inner(1));
  });
});

describe("the details of a stage", () => {
  const grid = read("grid");

  it("count what ran, not what was planned", () => {
    const { text } = pageOf(grid, "0/pi0_50gev/simulation");
    expect(text).toContain("Execution statistics 4 runs, 8 reuses");
    expect(text).toMatch(/Particle π⁰ , 50 GeV , θ 80–100° , φ 0–360°/);
    expect(text).toContain("Physics list FTFP_BERT");
  });

  it("say nothing of a single trial, whichever is selected", () => {
    for (const [data, key] of [
      [grid, "0/pi0_50gev/reconstruction"],
      [read("nested"), "1/gamma/simulation"],
    ] as const) {
      const { text, html } = pageOf(data, key, [[data.study.id, 1]]);
      expect(html).not.toContain("<select");
      expect(text).toBe(pageOf(data, key, [[data.study.id, null]]).text);
    }
  });

  it("count what failed, and what never ran", () => {
    const study = structuredClone(grid);
    const tasks = Object.fromEntries(study.candidates[5].tasks.map((t: Any) => [t.label, t]));
    Object.assign(tasks["pi0_50gev/reconstruction"], { status: "failed", reused: false });
    tasks["pi0_50gev/pi0"].status = "blocked";
    const said = (key: string) => pageOf(study, key).text;
    expect(said("0/pi0_50gev/reconstruction")).toContain("12 runs (1 failed)");
    expect(said("0/pi0_50gev/pi0")).toContain("11 runs, 1 not run");
  });

  it("count every study of a level", () => {
    const { reader } = readerOf(read("nested"));
    const tally = tallyOf(reader.levels, 2, ["gamma/simulation"]);
    expect(tally).toEqual({ runs: 3, failed: 0, reuses: 9, missing: 0 });
    expect(tallyText(tally)).toBe("3 runs, 9 reuses");
    expect(tallyText({ runs: 1, failed: 1, reuses: 1, missing: 2 })).toBe(
      "1 run (1 failed), 1 reuse, 2 not run",
    );
  });

  it("say everything a gun is told", () => {
    const direction = { theta: 90, phi: [0, 6.28], unit: "rad", distribution: "cos(theta)" };
    const gun = { executor: "gun", particle: "tau-", energy: { value: 5, unit: "GeV" }, direction };
    expect(gunOf({ ...gun, vertex: [0, 0, 1] })).toEqual([
      "tau-",
      "5 GeV",
      "θ 90 rad",
      "φ 0–6.28 rad",
      "cos(theta)",
      "vertex 0, 0, 1",
    ]);
  });
});

describe("no line of the details is empty", () => {
  for (const name of ["grid", "nested", "synthetic", "quickstart"])
    it(`in ${name}`, () => {
      const data = read(name);
      const map = mapOf(readResults(data));
      if ("problem" in map) throw new Error(map.problem);
      for (const key of thingsOf(map.model).keys()) {
        const { html, text } = pageOf(data, key);
        expect(html, key).not.toMatch(/<dd><\/dd>|<ul><\/ul>|<dl><\/dl>|undefined|\[object/);
        expect(text, key).not.toMatch(/Unit none|Nothing\.| 0 in all|All [01] samples|Recorded /);
      }
    });
});

describe("the details of an objective", () => {
  it("lead to the results, and have a unit only if it has one", () => {
    const grid = read("grid");
    const { text } = pageOf(grid, "0/objective:pi0_50gev/pi0/pi0.resolved");
    expect(text).toContain("Maximize View in Results");
    expect(text).toContain("Measured by pi0 · PfoPi0 Metric pi0.resolved");
    expect(text).not.toContain("Unit");
    const synthetic = read("synthetic");
    expect(pageOf(synthetic, "0/objective:test.trade_off/a").text).toContain("Unit mm");
    expect(pageOf(synthetic, "0/constraint:test.trade_off/a").text).toContain("Accepted if ≤");
    Object.assign(grid, { candidates: [] });
    expect(pageOf(grid, "0/objective:pi0_50gev/pi0/pi0.resolved").text).not.toContain(
      "View in Results",
    );
  });
});

describe("what a measurement says of itself", () => {
  const grid = read("grid");
  const told = structuredClone(grid);
  const held = told.map.measurements.pi0;
  held.about = "Uses the pions <b>that</b> decayed into two photons.";
  held.metrics.find((m: { metric: string }) => m.metric === "pi0.resolved").about =
    "Share of these pions with both photons found.";
  const measurement = "0/pi0_50gev/pi0";
  const objective = [...keysOf(told)].find((key) => key.startsWith("0/objective")) ?? "";

  it("stands with the measurement and with what its metric decides, as plain text", () => {
    const { html, text } = pageOf(told, measurement);
    expect(html).toContain("Uses the pions &lt;b&gt;that&lt;/b&gt; decayed");
    expect(text).toContain("pi0.resolved Share of these pions with both photons found.");
    expect(pageOf(told, objective).text).toContain("Share of these pions with both photons found.");
  });

  it("is left out where it says nothing", () => {
    expect(pageOf(grid, measurement).html).not.toContain('class="about"');
    expect(pageOf(grid, objective).html).not.toContain('class="about"');
  });

  it("leads to k4OptHub only for the same code", () => {
    const { sha256 } = held;
    const shelf = (code: string) => ({
      measurements: new Map([[code, "measurements/pfo_pi0.py:PfoPi0"]]),
      onGo: () => {},
    });
    const link = "View in k4OptHub";
    expect(pageOf(grid, measurement, [], shelf(codeOf(sha256, "PfoPi0"))).text).toContain(link);
    expect(
      pageOf(grid, measurement, [], shelf(codeOf("0".repeat(64), "PfoPi0"))).text,
    ).not.toContain(link);
    expect(pageOf(grid, measurement).text).not.toContain(link);
  });
});
