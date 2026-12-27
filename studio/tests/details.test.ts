// The details of the map: which trial they show, what they say of it, and what they leave out.

import { readFileSync } from "node:fs";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { Details } from "../src/map/Details";
import { mapOf, thingsOf } from "../src/map/model";
import { gunOf } from "../src/map/TaskDetails";
import { placeAt, type Reader, tallyOf, tallyText, whyFirst } from "../src/map/trials";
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
    chosen: new Set(trials.map(([id]) => id)),
    onPick: () => {},
    onResults: () => {},
  };
  return { top, reader };
}

function pageOf(data: Any, key: string, trials: [string, number | null][] = []) {
  const { top, reader } = readerOf(data, trials);
  const map = mapOf(top);
  if ("problem" in map) throw new Error(map.problem);
  const things = thingsOf(map.model);
  const thing = things.get(key);
  if (thing === undefined) throw new Error(`no ${key} among ${[...things.keys()]}`);
  const props = { model: map.model, thing, things, way: "both", reader };
  const html = renderToStaticMarkup(createElement(Details, props as Any));
  return { html, text: html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ") };
}

describe("the trial the details show", () => {
  const nested = read("nested");
  const inner = (n: number) => nested.trials[n].inner.study.id;

  it("is the one selected in the results, else the first, and says why", () => {
    const grid = read("grid");
    const { top, reader } = readerOf(grid);
    const first = placeAt(reader, 0);
    expect(first?.trial?.pareto).toBe(true);
    expect(first && whyFirst(first)).toBe("The first on the Pareto front.");
    const picked = placeAt(readerOf(grid, [[top.id, 4]]).reader, 0);
    expect(picked?.trial?.number).toBe(4);
    expect(picked && whyFirst(picked)).toBeNull();
  });

  it("is, among the settings tried for a trial, the one that was chosen", () => {
    const { top, reader } = readerOf(nested);
    const place = placeAt(reader, 1);
    const above = placeAt(reader, 0);
    expect(place?.study.id).toBe(above?.trial?.inner?.id);
    expect(place?.trial?.number).toBe(above?.trial?.selected?.[1]);
    expect(place && whyFirst(place)).toBe("The setting that was chosen.");
    // another trial has settings of its own
    const other = above?.trial?.number === 0 ? 1 : 0;
    expect(placeAt(readerOf(nested, [[top.id, other]]).reader, 1)?.study.id).toBe(inner(other));
  });

  it("is, in the settings the results show, of the trial they were tried for", () => {
    // whatever was selected at the top before
    const { reader } = readerOf(nested, [[nested.study.id, 0]], inner(1));
    expect(placeAt(reader, 0)?.trial?.number).toBe(1);
    expect(placeAt(reader, 1)?.study.id).toBe(inner(1));
  });

  it("is none where none is selected, and none is one to select", () => {
    const { top, reader } = readerOf(nested, [[nested.study.id, null]]);
    expect(placeAt(reader, 0)).toMatchObject({ trial: null, isFirst: false });
    expect(placeAt(reader, 1)).toBeNull();
    const none: [string, null][] = [[top.id, null]];
    const outer = pageOf(nested, "0/gamma/simulation", none);
    expect(outer.html).toContain(
      '<option value="" disabled="" selected="">Select a trial</option>',
    );
    expect(outer.text).not.toMatch(/Execution (Ran|Reused|Not)|The first/);
    expect(outer.text).toContain("Execution statistics");
    // the settings of a step are those of a trial, to select first
    const step = pageOf(nested, "1/gamma/simulation", none);
    expect(step.text).toContain("Trial Select a trial");
    expect(step.text).toContain("Execution statistics");
    // none of the settings, of the trial shown
    const { reader: at } = readerOf(nested, [[inner(0), null]], inner(0));
    expect(placeAt(at, 0)?.trial?.number).toBe(0);
    expect(placeAt(at, 1)?.trial).toBeNull();
  });

  it("is named with every trial it was tried for, and what each of them set", () => {
    const { text } = pageOf(nested, "2/gamma/simulation", [[nested.study.id, 0]]);
    expect(text).toContain("For trial 0 › 1: Barrel radius 200 mm · Hit threshold 1 Setting");
  });

  it("says what was not chosen, where no setting was valid", () => {
    const study = structuredClone(nested);
    study.map.edges.push({
      kind: "sets",
      source: "1/choice:threshold",
      target: "0/gamma/simulation",
      what: "Tool.Parameters[Threshold]",
      parameter: "threshold",
    });
    const top = pageOf(study, "0/gamma/simulation", [[study.study.id, 2]]);
    expect(top.text).toContain("Cluster size not chosen · Hit threshold not chosen");
    expect(top.text).toContain("Threshold not chosen Tool Execution Not run");
    const step = pageOf(study, "1/gamma/simulation", [[study.study.id, 2]]);
    expect(step.text).toContain("The first setting.");
  });

  it("is missed on a stage alone, where a trial has no settings", () => {
    const none = (trial: Any) => {
      trial.inner = null;
    };
    const empty = (trial: Any) => {
      trial.inner.trials = [];
    };
    for (const change of [none, empty]) {
      const study = structuredClone(nested);
      change(study.trials[2]);
      const at: [string, number][] = [[study.study.id, 2]];
      const missed = "No settings are recorded for trial 2.";
      expect(pageOf(study, "1/gamma/simulation", at).text).toContain(missed);
      expect(pageOf(study, "2/gamma/simulation", at).text).toContain(missed);
      expect(pageOf(study, "1/gamma/test.cell_count", at).text).not.toContain("No settings");
    }
  });

  it("stays the one selected when it failed", () => {
    const grid = read("grid");
    const trial = grid.trials[5];
    trial.outcome = "failed";
    trial.pareto = false;
    trial.assessment = null;
    const task = trial.tasks["pi0_50gev/reconstruction"];
    Object.assign(task, { status: "failed", message: "k4run ended with 4", reused: false });
    trial.tasks["pi0_50gev/pi0"].status = "blocked";
    const page = pageOf(grid, "0/pi0_50gev/reconstruction", [[grid.study.id, 5]]);
    expect(page.html).toContain('<option value="5" selected="">5, failed</option>');
    expect(page.text).toContain("Execution Failed");
    expect(page.text).toContain("Message k4run ended with 4");
    expect(page.text).toContain("Execution statistics 12 runs (1 failed)");
    expect(pageOf(grid, "0/pi0_50gev/pi0").text).toContain("11 runs, 1 not run");
  });

  it("says so where no task of it was recorded", () => {
    const grid = read("grid");
    Object.assign(grid.trials[5], { outcome: "failed", tasks: {}, message: "rejected" });
    const page = pageOf(grid, "0/pi0_50gev/simulation", [[grid.study.id, 5]]);
    expect(page.text).toContain("Execution Not run Message rejected");
  });
});

describe("the details of a stage", () => {
  const grid = read("grid");

  it("count what ran, not what was planned", () => {
    const { text } = pageOf(grid, "0/pi0_50gev/simulation", [[grid.study.id, 4]]);
    expect(text).toContain("Execution Reused an earlier simulation");
    expect(text).toContain("Execution statistics 4 runs, 8 reuses");
    expect(text).toMatch(/Particle π⁰ , 50 GeV , θ 80–100° , φ 0–360°/);
    expect(text).toContain("Physics list FTFP_BERT");
  });

  it("give the value the trial sets in it, by the name of the option", () => {
    const { text } = pageOf(grid, "0/pi0_50gev/reconstruction", [[grid.study.id, 4]]);
    expect(text).toContain("ECalMipThreshold 0.5 MyDDMarlinPandora_10ns");
    expect(text).toContain("Options file CLDReconstruction.py");
  });

  it("give that value with every digit, and the summary of the trial rounded", () => {
    const close = structuredClone(grid);
    const [name] = Object.entries<Any>(close.trials[4].candidate).find(([, v]) => v === 0.5) ?? [];
    for (const [n, value] of [
      [4, 0.50001],
      [5, 0.50002],
    ] as const) {
      close.trials[n].candidate[name ?? ""] = value;
      const { text } = pageOf(close, "0/pi0_50gev/reconstruction", [[close.study.id, n]]);
      expect(text).toContain(`ECalMipThreshold ${value} MyDDMarlinPandora_10ns`);
      expect(text).toMatch(/Pandora ECAL hit threshold 0\.5 /);
    }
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
    const { text } = pageOf(grid, "0/objective:pi0_50gev/pi0/reconstruction/pi0.resolved");
    expect(text).toContain("Maximize View in Results");
    expect(text).toContain("Measured by pi0 · PfoPi0 Metric pi0.resolved");
    expect(text).not.toContain("Unit");
    const synthetic = read("synthetic");
    expect(pageOf(synthetic, "0/objective:test.trade_off/analysis/a").text).toContain("Unit mm");
    expect(pageOf(synthetic, "0/constraint:test.trade_off/analysis/a").text).toContain(
      "Accepted if ≤",
    );
    Object.assign(grid, { trials: [], pareto: [] });
    expect(
      pageOf(grid, "0/objective:pi0_50gev/pi0/reconstruction/pi0.resolved").text,
    ).not.toContain("View in Results");
  });
});
