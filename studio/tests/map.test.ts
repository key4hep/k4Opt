import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { Details } from "../src/map/Details";
import { modelOf as detectorOf } from "../src/map/detectors";
import {
  arrowEnds,
  type Box,
  canFold,
  decidersOf,
  firstFolds,
  layDeck,
  NO_FOLDS,
  pipeOf,
  runWidth,
  setBeside,
  stageNamesOf,
} from "../src/map/layout";
import {
  alongOf,
  bestOf,
  eventsOf,
  idsOfStrip,
  isSame,
  linksOf,
  type Model,
  mapOf,
  nameOf,
  settingsOf,
  thingOf,
  thingsOf,
  trace,
  traceOf,
} from "../src/map/model";
import { tallyOf } from "../src/map/trials";
import { levelsOf } from "../src/results/levels";
import { readResults } from "../src/results/read";
import grid from "./fixtures/grid.json";
import mappedNested from "./fixtures/mapped-nested.json";
import mappedScan from "./fixtures/mapped-scan.json";
import nestedStudy from "./fixtures/nested.json";
import quickstart from "./fixtures/quickstart.json";
import synthetic from "./fixtures/synthetic.json";

// biome-ignore lint/suspicious/noExplicitAny: a test changes any part of an export
type Any = any;

/** The parameter `name` of `data`, as results.json holds it. */
const parameterOf = (data: Any, name: string) => data.parameters.find((p: Any) => p.name === name);

/** A parameter searched at the top level in two values, or fixed to 1 where `level` is `null`. */
const declared = (name: string, title: string, level: number | null = 0) => ({
  name,
  title,
  unit: null,
  role: level === null ? "fixed" : "searched",
  level,
  kind: "number",
  values: level === null ? null : [1, 2],
  range: null,
  value: level === null ? 1 : null,
});

function modelOf(data: unknown): Model {
  const map = mapOf(readResults(data));
  if (!("model" in map)) throw new Error(map.problem);
  return map.model;
}

/** Why the map of `data`, changed by `change`, is refused; its results still read. */
function refusal(change: (data: Any) => void): string {
  const data: Any = structuredClone(nestedStudy);
  change(data);
  const results = readResults(data);
  expect(results.trials).toHaveLength(nestedStudy.candidates.length);
  const map = mapOf(results);
  return "problem" in map ? map.problem : "not refused";
}

// mapped-*.json are written by k4opt (tests/unit/run/test_studymap.py)
describe("the map k4opt writes", () => {
  it("of a scan draws the points of a sample as one, with a task for each the trials ran", () => {
    const model = modelOf(mappedScan);
    const [pass] = model.passes;
    const [strip] = pass?.strips ?? [];
    expect([strip?.members, strip?.labels, strip?.unit]).toEqual([
      ["g_1", "g_2"],
      ["1", "2"],
      "GeV",
    ]);
    expect(strip?.stages.map((s) => [s.title, s.by, s.planned])).toEqual([
      ["simulation", "ddsim", "every candidate"],
    ]);
    expect(strip?.measurements.map((e) => [e.title, e.ids])).toEqual([
      ["hits", ["0/hits.1", "0/hits.2"]],
    ]);
    expect(model.params.map((p) => [p.name, p.level, p.sets])).toEqual([
      ["r", 0, ["InnerTracker_Barrel_radius_1"]],
      ["t", 0, ["threshold"]],
    ]);
    expect(model.geometry.varies.map((p) => p.name)).toEqual(["r"]);
    expect(model.metrics.get("hits")).toEqual([
      { metric: "count", unit: "", about: "hits per event" },
    ]);
    const results = readResults(mappedScan);
    for (const trial of results.trials)
      for (const task of trial.tasks) expect(model.map.nodes.has(`0/${task.label}`)).toBe(true);
    const tally = tallyOf(levelsOf(results), 0, ["hits.1"]);
    expect(tally.runs + tally.missing).toBe(results.trials.length);
    expect(tally.failed).toBeGreaterThan(0); // the thresholds that end the measurement
    expect([...thingsOf(model).keys()]).toContain("0/hits.1");
  });

  it("of a search inside each candidate hands the best cut up, and counts what it reused", () => {
    const model = modelOf(mappedNested);
    expect(model.passes.map((p) => [p.level, p.title, p.why])).toEqual([
      [1, "Optimize the t", "3 values for each r"],
      [0, "Measure", "with the best t"],
    ]);
    const [inner, top] = model.passes;
    expect(inner?.ends.map((e) => [e.kind, e.title, e.chooses.map((p) => p.name)])).toEqual([
      ["choice", "it.miss", ["t"]],
    ]);
    expect(top?.values.map((v) => [v.param.name, v.isChosen, v.from])).toEqual([
      ["t", true, "1/choice:t"],
    ]);
    expect(top?.ends.map((e) => [e.kind, e.label, e.unit, e.isUp])).toEqual([
      ["objective", "it.miss", "GeV", false],
    ]);
    expect(inner?.strips[0]?.stages[0]?.planned).toBe("once, shared by 3");
    expect(model.loops.map((l) => [l.title, l.why])).toEqual([["For each r", "2 values"]]);
    const levels = levelsOf(readResults(mappedNested));
    const tally = tallyOf(levels, 1, ["g/simulation"]);
    expect([tally.runs, tally.reuses]).toEqual([2, 4]); // once for each radius
    expect(chosen(model)).toEqual([1, 3]);
  });
});

/** What the choice of the search inside chose for each candidate above, in their order. */
const chosen = (model: Model) =>
  model.passes[0]?.ends.find((e) => e.kind === "choice")?.chosen.get("t");

describe("the map of a nested study", () => {
  const model = modelOf(nestedStudy);

  it("has a pass for each level, the deepest first, each choosing for the one above", () => {
    expect(model.passes.map((p) => [p.level, p.index, p.title])).toEqual([
      [2, 1, "Optimize the cluster size"],
      [1, 2, "Measure"],
      [0, 3, "Measure"],
    ]);
    const [deepest, middle, top] = model.passes;
    expect(deepest?.ends.map((e) => [e.kind, e.title, e.isUp])).toEqual([
      ["choice", "Cells hit", false],
    ]);
    expect(middle?.values.map((v) => [v.param.name, v.isChosen])).toEqual([["size", true]]);
    expect(top?.ends.map((e) => e.kind).sort()).toEqual(["constraint", "objective", "objective"]);
    expect(deepest?.why).toBe("2 values for each hit threshold");
    expect(middle?.why).toBe("with the best cluster size");
    expect(top?.why).toBe("with the best hit threshold and cluster size");
  });

  it("says what it repeats for each candidate", () => {
    expect(model.loops.map((l) => [l.level, l.title, l.why])).toEqual([
      [0, "For each barrel radius", "3 values"],
      [1, "For each hit threshold", "2 values"],
    ]);
  });

  it("counts no trials where the study does not say how many a level runs", () => {
    const data: Any = structuredClone(nestedStudy);
    data.map.levels[1].trials = null; // of the hit threshold: the study has 3 trials of its own
    const [deepest, middle, top] = modelOf(data).passes;
    expect(modelOf(data).loops.map((l) => l.why)).toEqual(["3 values", null]);
    expect(deepest?.why).toBe("2 values for each hit threshold");
    expect(deepest?.strips[0]?.stages[0]?.planned).toBe("once, shared");
    expect(middle?.strips[0]?.stages[0]?.planned).toBe("once, shared");
    expect(top?.strips[0]?.stages[0]?.planned).toBe("every candidate");
    data.map.levels[2].trials = null;
    expect(modelOf(data).passes[0]?.why).toBe("for each hit threshold");
    // the top one has as many as it recorded
    data.map.levels[0].trials = null;
    expect(modelOf(data).loops[0]?.why).toBe("3 values");
  });

  it("draws each loop around the steps it repeats, one within the other", () => {
    const isAround = (a: Box, b: Box) =>
      a.x < b.x && a.y < b.y && a.x + a.w > b.x + b.w && a.y + a.h > b.y + b.h;
    const levels = new Set(model.passes.map((p) => p.level));
    for (const folds of [NO_FOLDS, { ...NO_FOLDS, passes: levels }]) {
      const deck = layDeck(model, folds);
      const at = (key: string) => deck.boxes.find((b) => b.key === key) as Box;
      const [outer, inner] = [at("loop/0"), at("loop/1")];
      for (const box of deck.boxes) if (box !== outer) expect(isAround(outer, box)).toBe(true);
      expect(["pass/2", "pass/1"].every((key) => isAround(inner, at(key)))).toBe(true);
      expect(at("pass/0").y).toBeGreaterThan(inner.y + inner.h);
      // from what decides, back to the parameter the loop goes through
      const radius = at("parameter:radius");
      expect(deck.again?.text).toBe("next barrel radius");
      expect(deck.again?.end).toEqual([radius.x + radius.w / 2, radius.y + radius.h, -90]);
    }
  });

  it("says how often each stage runs anew, as the map plans it", () => {
    const planned = model.passes.map((p) => p.strips[0]?.stages.map((s) => [s.title, s.planned]));
    // the simulation is shared by every setting below a radius: the cell size sets no stage of it
    expect(planned).toEqual([
      [["simulation", "once, shared by 4"]],
      [["simulation", "once, shared by 2"]],
      [["simulation", "every candidate"]],
    ]);
  });

  it("traces a parameter to everything it decides, and an objective back to its parameters", () => {
    const radius = trace(model, ["parameter:radius"], "down");
    for (const id of [
      "0/geometry",
      "1/geometry",
      "2/geometry",
      "1/choice:threshold",
      "2/choice:size",
    ])
      expect(radius).toContain(id);
    const objective = model.passes.at(-1)?.ends.find((e) => e.kind === "objective");
    const back = trace(model, objective?.ids ?? [], "up");
    expect(back).toContain("parameter:radius");
    expect(back).toContain("1/choice:threshold");
  });

  it("can select every card and part it draws", () => {
    const things = thingsOf(model);
    for (const box of layDeck(model, NO_FOLDS).boxes)
      if (!["loop", "pass", "folded"].includes(box.kind)) expect(things.has(box.key)).toBe(true);
  });
});

describe("a study of one level", () => {
  it("draws no loop around a study of one level", () => {
    const model = modelOf(quickstart);
    expect(model.loops).toEqual([]);
    const deck = layDeck(model, NO_FOLDS);
    expect(deck.again).toBeNull();
    expect(deck.boxes.some((b) => b.kind === "loop")).toBe(false);
  });
});

describe("a map laid out", () => {
  const overlaps = (boxes: Box[]) => {
    const cards = boxes.filter((b) => b.kind !== "pass" && b.kind !== "loop");
    return cards.flatMap((a, i) =>
      cards
        .slice(i + 1)
        .filter((b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h)
        .map((b) => `${a.key} over ${b.key}`),
    );
  };

  it.each([
    ["quickstart", quickstart],
    ["nested", nestedStudy],
  ])("has no card over another: %s", (_, data) => {
    const model = modelOf(data);
    const pipes = new Set(model.passes.flatMap((p) => p.strips.map((s) => s.key)));
    const passes = new Set(model.passes.filter((p) => p.level > 0).map((p) => p.level));
    for (const folds of [NO_FOLDS, { ...NO_FOLDS, pipes }, { ...NO_FOLDS, pipes, passes }])
      expect(overlaps(layDeck(model, folds).boxes)).toEqual([]);
  });

  it("moves only what is below a pipeline that is folded, and back where it was when opened", () => {
    const model = modelOf(nestedStudy);
    const open = layDeck(model, NO_FOLDS);
    const [first] = model.passes[1]?.strips ?? [];
    const key = first?.key ?? "";
    const folded = layDeck(model, { ...NO_FOLDS, pipes: new Set([key]) });
    const at = (deck: typeof open, k: string) => deck.boxes.find((b) => b.key === k);
    const fold = at(open, key);
    for (const box of open.boxes)
      if (fold && box.y + box.h <= fold.y && box.kind !== "geometry" && box.level !== null)
        expect([box.key, at(folded, box.key)?.y]).toEqual([box.key, box.y]);
    expect(layDeck(model, NO_FOLDS)).toEqual(open);
  });

  it("starts folded only where the study would be too small to read, and folding helps", () => {
    const model = modelOf(quickstart);
    expect(firstFolds(model, 1920, 1080)).toEqual(NO_FOLDS);
    // what decides stands higher than its one pipeline: folded, the map would be no smaller
    const pipes = new Set(model.passes.flatMap((pass) => pass.strips.map((strip) => strip.key)));
    expect(layDeck(model, { ...NO_FOLDS, pipes }).h).toBe(layDeck(model, NO_FOLDS).h);
    expect(firstFolds(model, 500, 300).pipes.size).toBe(0);
    const nested = modelOf(nestedStudy);
    const small = firstFolds(nested, 500, 300);
    expect(small.passes.size).toBeGreaterThan(0);
    expect(layDeck(nested, small).h).toBeLessThan(layDeck(nested, NO_FOLDS).h);
  });

  it("is laid out as many times for many samples as for a few, to find what to fold", () => {
    const layouts = (samples: number) => {
      const data: Any = structuredClone(quickstart);
      const { samples: held } = data.map;
      const [first = ""] = Object.keys(held);
      const own = data.map.nodes.filter(
        (n: Any) => n.sample === first && ["stage", "measurement"].includes(n.kind),
      );
      const ids = new Set(own.map((n: Any) => n.id));
      const inner = data.map.edges.filter((e: Any) => ids.has(e.target));
      for (let k = 1; k < samples; k++) {
        const renamed = (value: Any) =>
          JSON.parse(
            JSON.stringify(value)
              .replaceAll(`/${first}/`, `/s${k}/`)
              .replaceAll(`"${first}"`, `"s${k}"`),
          );
        held[`s${k}`] = { ...held[first], title: `Sample ${k}` };
        data.map.nodes.push(...own.map(renamed));
        data.map.edges.push(...inner.map(renamed));
      }
      const model = modelOf(data);
      expect(model.passes[0]?.strips).toHaveLength(samples);
      // every layout reads the loops of the study, as often each time
      let reads = 0;
      const { loops } = model;
      Object.defineProperty(model, "loops", {
        get: () => {
          reads += 1;
          return loops;
        },
      });
      expect(firstFolds(model, 1600, 900).pipes.size).toBeGreaterThan(0);
      return reads;
    };
    expect(layouts(200)).toBe(layouts(20));
  });

  it("starts with what there is room for open", () => {
    const model = modelOf(nestedStudy);
    const keys = model.passes.flatMap((pass) => pass.strips.map((strip) => strip.key));
    // the more room, the less is folded; what is open never makes the map outgrow its frame
    const sizes = [700, 1000, 1300, 1600].map((h) => {
      const folds = firstFolds(model, 1920, h);
      const deck = layDeck(model, folds);
      if (folds.passes.size === 0)
        expect((h - 150) / (deck.h - deck.y)).toBeGreaterThanOrEqual(0.72);
      return folds.passes.size * keys.length + folds.pipes.size;
    });
    expect(sizes).toEqual([...sizes].sort((a, b) => b - a));
    expect(sizes.at(-1)).toBe(0);
    // however small the frame, a pipeline that takes no more of the map open is open
    const small = firstFolds(model, 500, 300);
    for (const key of small.pipes) {
      const pipes = new Set([...small.pipes].filter((k) => k !== key));
      const isShown = layDeck(model, small).boxes.some((b) => b.key === key);
      if (isShown)
        expect(layDeck(model, { ...small, pipes }).h).toBeGreaterThan(layDeck(model, small).h);
    }
  });

  it("draws one wire for every edge it shows, from a part to another", () => {
    const model = modelOf(nestedStudy);
    const deck = layDeck(model, NO_FOLDS);
    const drawn = new Set(deck.wires.flatMap((w) => w.pairs.map(([a, b]) => `${a} ${b}`)));
    const sets = model.map.edges.filter((e) => e.kind === "measures");
    for (const edge of sets) expect(drawn).toContain(`${edge.source} ${edge.target}`);
  });
});

describe("a map that does not hold together is refused, and the results still open", () => {
  it.each<[string, (data: Any) => void, RegExp]>([
    ["is missing", (d) => delete d.map, /the file holds none/],
    [
      "has two nodes of one id",
      (d) => d.map.nodes.push({ ...d.map.nodes[0] }),
      /two of its nodes are parameter:radius/,
    ],
    [
      "has an edge to no node",
      (d) => d.map.edges.push({ kind: "reads", source: "0/geometry", target: "0/nothing" }),
      /an edge ends at 0\/nothing/,
    ],
    [
      "goes round in a circle",
      (d) =>
        d.map.edges.push({
          kind: "reads",
          source: "0/gamma/test.cell_count",
          target: "0/geometry",
        }),
      /go round in a circle/,
    ],
    [
      "names a sample it does not describe",
      (d) => {
        d.map.nodes.find((n: Any) => n.sample).sample = "nothing";
      },
      /of the sample nothing, which the map does not describe/,
    ],
    [
      "has a node of a kind Studio does not know",
      (d) => {
        d.map.nodes[0].kind = "detector";
      },
      /of no kind Studio knows/,
    ],
    [
      "is larger than Studio draws",
      (d) => {
        for (let i = 0; i < 2001; i++) d.map.nodes.push({ ...d.map.nodes[3], id: `0/extra${i}` });
      },
      /Studio draws up to 2000/,
    ],
    [
      "has no nodes or edges at all",
      (d) => {
        d.map.nodes = [];
        d.map.edges = [];
      },
      /holds no node of the parameter radius/,
    ],
    [
      "has no geometry at a level",
      (d) => {
        d.map.nodes = d.map.nodes.filter((n: Any) => n.id !== "1/geometry");
        d.map.edges = d.map.edges.filter(
          (e: Any) => e.source !== "1/geometry" && e.target !== "1/geometry",
        );
      },
      /holds no geometry at level 1/,
    ],
    [
      "sets something by a parameter the study does not declare",
      (d) => {
        d.map.edges.find((e: Any) => e.kind === "sets").parameter = "width";
      },
      /by no parameter the study declares/,
    ],
  ])("when it %s", (_, change, message) => expect(refusal(change)).toMatch(message));
});

describe("the text of a map", () => {
  it("is never markup: a title is read as it is", () => {
    const data: Any = structuredClone(quickstart);
    data.parameters[0].title = "<img src=x onerror=alert(1)>";
    const model = modelOf(data);
    expect(model.params[0]?.title).toBe("<img src=x onerror=alert(1)>");
  });
});

/** The nested study with a second sample, `gamma2`, whose tasks are those of `gamma`, changed by
 * `change`, and said to be alike. */
function twin(change: (node: Any) => void = () => {}): Any {
  const data: Any = structuredClone(nestedStudy);
  const blind = (id: string) =>
    id
      .split("/")
      .map((part) =>
        part === "gamma" ? "gamma2" : part.replace(/^(objective|constraint):gamma$/, "$1:gamma2"),
      )
      .join("/");
  data.map.samples.gamma2 = structuredClone(data.map.samples.gamma);
  const own = new Set(
    data.map.nodes.filter((n: Any) => n.sample === "gamma").map((n: Any) => n.id),
  );
  const copies = data.map.nodes
    .filter((n: Any) => own.has(n.id))
    .map((n: Any) => ({
      ...n,
      id: blind(n.id),
      name: n.name && blind(n.name),
      sample: "gamma2",
      ...(n.inside ? { inside: blind(n.inside) } : {}),
    }));
  for (const copy of copies) change(copy);
  data.map.nodes.push(...copies);
  data.map.edges.push(
    ...data.map.edges
      .filter((e: Any) => own.has(e.source) || own.has(e.target))
      .map((e: Any) => ({ ...e, source: blind(e.source), target: blind(e.target) })),
  );
  data.map.alike = [["gamma", "gamma2"]];
  return data;
}

describe("alike samples", () => {
  it("are drawn as one, each with its own number of events", () => {
    const model = modelOf(
      twin((node) => {
        if (node.events) node.events *= 2;
      }),
    );
    const [strip] = model.passes.at(-1)?.strips ?? [];
    expect(strip?.members).toEqual(["gamma", "gamma2"]);
    expect(strip?.events).toEqual([4, 8]);
    expect(eventsOf(strip?.events ?? [])).toBe("4 to 8 events");
    expect(eventsOf([200, 200])).toBe("200 events each");
    expect(eventsOf([2000])).toBe("2,000 events");
    expect(eventsOf([null])).toBeNull();
  });

  it("are drawn one by one where the map says they differ in anything", () => {
    for (const change of [
      (node: Any) => {
        if (node.kind === "measurement") node.required = false;
      },
      (node: Any) => {
        if (node.kind === "stage" && node.name === "simulation") node.given = "file";
      },
    ]) {
      const model = modelOf(twin(change));
      expect(model.passes.at(-1)?.strips.map((s) => s.members)).toEqual([["gamma"], ["gamma2"]]);
    }
    const set = twin();
    set.map.edges.push({
      kind: "sets",
      source: "parameter:radius",
      target: "0/gamma2/simulation",
      what: "x",
      parameter: "radius",
    });
    expect(modelOf(set).passes.at(-1)?.strips).toHaveLength(2);
  });
});

describe("a choice", () => {
  it("counts what it chose for every trial of the pass above, also those not kept above", () => {
    const model = modelOf(nestedStudy);
    const size = model.passes[0]?.ends.find((e) => e.kind === "choice");
    const chosen = size?.chosen.get("size") ?? [];
    expect([5, 10].map((v) => chosen.filter((c) => isSame(c, v)).length)).toEqual([2, 2]);
    const threshold = model.passes[1]?.ends.find((e) => e.kind === "choice");
    expect(threshold?.chosen.get("threshold")).toHaveLength(
      nestedStudy.candidates.filter((t: Any) => t.selected !== null).length,
    );
  });

  it("counts names and true or false as they are, not as numbers", () => {
    const data: Any = structuredClone(nestedStudy);
    Object.assign(parameterOf(data, "size"), { kind: "categorical", values: ["A", "B"] });
    const named = (study: Any) => {
      for (const trial of study.candidates) {
        if ("size" in trial.values) trial.values.size = trial.values.size === 5 ? "A" : "B";
        if (trial.inner) named(trial.inner);
      }
    };
    named(data);
    const choice = modelOf(data).passes[0]?.ends.find((e) => e.kind === "choice");
    const chosen = choice?.chosen.get("size") ?? [];
    expect(["A", "B"].map((v) => chosen.filter((c) => isSame(c, v)).length)).toEqual([2, 2]);
    expect(isSame(0.1 + 0.2, 0.3)).toBe(false); // never merged by rounding
  });
});

describe("what a part depends on", () => {
  it("is the part that stands for each task, not the sample that holds it", () => {
    const model = modelOf(nestedStudy);
    const things = thingsOf(model);
    expect(thingOf(things, "0/gamma/simulation")?.title).toBe("simulation");
    expect(thingOf(things, "0/gamma/generation")?.title).toBe("generation, within simulation");
    expect(thingOf(things, "0/gamma/test.cell_count")?.kind).toBe("measurement");
    expect(thingOf(things, "0/geometry")?.kind).toBe("geometry");
  });
});

describe("a parameter handed from pass to pass", () => {
  const model = modelOf(nestedStudy);
  const things = thingsOf(model);
  const down = (key: string) => {
    const thing = things.get(key);
    if (!thing) throw new Error(`no ${key}`);
    return traceOf(model, thing, "down");
  };

  it("leads to what its own value sets, through the choice that hands it on", () => {
    const threshold = down("parameter:threshold");
    expect(threshold).toContain("0/test.candidate_check");
    expect(threshold).toContain("1/choice:threshold");
    expect(threshold).not.toContain("0/gamma/test.cell_count");
    expect([...threshold].some((id) => id.includes("objective"))).toBe(false);
  });

  it("as a chosen value, leads to what that value sets alone", () => {
    const threshold = down("0/value/threshold");
    expect(threshold).toContain("0/test.candidate_check");
    expect(threshold).not.toContain("0/gamma/test.cell_count");
    expect(threshold).not.toContain("0/value/size");
    const size = down("0/value/size");
    expect(size).toContain("0/gamma/test.cell_count");
    expect(size).not.toContain("0/test.candidate_check");
    expect(size).not.toContain("0/value/threshold");
  });

  it("is what a choice depends on, besides what measures the settings", () => {
    const choice = things.get("1/choice:threshold");
    if (!choice) throw new Error("no choice");
    expect(traceOf(model, choice, "up")).toContain("parameter:threshold");
  });
});

describe("alike samples of different particles or no energies", () => {
  it("read by their titles, or names, under a sign of how many they are", () => {
    const pions = twin();
    const { samples } = pions.map;
    samples.gamma2.generation.particle = "pi0";
    samples.gamma2.title = "10 GeV π⁰";
    const [strip] = modelOf(pions).passes.at(-1)?.strips ?? [];
    expect([strip?.labels, strip?.unit, strip?.glyph]).toEqual([
      ["10 GeV γ", "10 GeV π⁰"],
      "",
      "2",
    ]);

    const plain = twin();
    for (const sample of Object.values<Any>(plain.map.samples)) delete sample.generation.energy;
    const [unnamed] = modelOf(plain).passes.at(-1)?.strips ?? [];
    expect(unnamed?.labels).toEqual(["gamma", "gamma2"]); // one title for both: their names
  });
});

describe("a stage that does not run itself", () => {
  it("says where its output comes from, not how often it runs", () => {
    const data: Any = structuredClone(nestedStudy);
    data.map.nodes.find((n: Any) => n.id === "0/gamma/simulation").given = "file";
    const [stage] = modelOf(data).passes.at(-1)?.strips[0]?.stages ?? [];
    expect([stage?.planned, stage?.fresh]).toEqual(["from a file", null]);
  });
});

describe("a study with many controls over what runs", () => {
  it("is as wide as every card it has", () => {
    const data: Any = structuredClone(grid);
    for (let k = 0; k < 8; k++) {
      const name = `extra_${k}`;
      data.parameters.push(declared(name, `Extra ${k}`));
      data.map.nodes.push({
        id: `parameter:${name}`,
        kind: "parameter",
        level: 0,
        name,
      });
      data.map.edges.push({
        kind: "sets",
        source: `parameter:${name}`,
        target: "0/pi0_50gev/reconstruction",
        what: `X${k}`,
        parameter: name,
      });
      const deck = layDeck(modelOf(data), NO_FOLDS);
      const right = Math.max(...deck.boxes.map((b) => b.x + b.w));
      expect(right).toBeLessThanOrEqual(deck.w);
      const decide = deck.heads.find((h) => h.text === "Decide")?.x ?? 0;
      for (const box of deck.boxes.filter((b) => b.kind === "param" && b.level !== null))
        expect(box.x + box.w).toBeLessThan(decide); // over what runs, clear of what decides
    }
  });
});

describe("objectives of samples alike", () => {
  it("are called as the results call them: with their sample where the title alone is not enough", () => {
    const data = twin();
    data.map.samples.gamma2.title = "50 GeV γ";
    const ends = modelOf(data).passes.at(-1)?.ends ?? [];
    expect(
      ends
        .filter((e) => e.kind === "objective")
        .map((e) => e.title)
        .sort(),
    ).toEqual(["Cells hit · 10 GeV γ", "Cells hit · 50 GeV γ", "Cost"]);
  });
});

describe("what decides on alike samples", () => {
  /** A study of two alike samples, each with the same objective and the same constraint. */
  const paired = (change: (second: Any, data: Any) => void = () => {}) => {
    const data = twin();
    data.map.samples.gamma2.title = "50 GeV γ";
    const of = (kind: string) =>
      data.map.nodes.find((n: Any) => n.kind === kind && n.sample === "gamma2");
    change({ objective: of("objective"), constraint: of("constraint") }, data);
    return modelOf(data);
  };
  const top = (model: Model) => {
    const pass = model.passes.at(-1);
    if (!pass) throw new Error("no pass");
    return pass;
  };
  const cards = (model: Model, folds = NO_FOLDS) =>
    decidersOf(top(model), folds)
      .map((item) => ("ends" in item ? [item.title, item.kind, ...item.names] : [item.title]))
      .sort();

  it("shares a card, called without the sample, with a row for each", () => {
    expect(cards(paired())).toEqual([
      ["Cells hit", "constraint", "10 GeV γ", "50 GeV γ"],
      ["Cells hit", "objective", "10 GeV γ", "50 GeV γ"],
      ["Cost"],
    ]);
  });

  it("has a card each where the samples are shown each, and shares one again where they fold", () => {
    const model = paired();
    const stacks = new Set(top(model).strips.map((s) => s.key));
    const each = { ...NO_FOLDS, stacks };
    expect(cards(model, each)).toHaveLength(5);
    expect(cards(model, { ...each, pipes: stacks })).toEqual(cards(model));
  });

  it.each([
    ["title", "Hits"],
    ["direction", "maximize"],
  ])("has a card each where they ask something else: another %s", (key, value) => {
    const model = paired((second) => {
      second.objective[key] = value;
    });
    expect(top(model).groups.map((g) => g.kind)).toEqual(["constraint"]);
  });

  it("has a card each where the limits differ, or the samples are not alike", () => {
    const limits = paired((second) => {
      second.constraint.max = 70;
    });
    expect(top(limits).groups.map((g) => g.kind)).toEqual(["objective"]);
    expect(modelOf(nestedStudy).passes.flatMap((p) => p.groups)).toEqual([]);
  });

  it("has a best trial for each sample", () => {
    const model = paired((_, data) => {
      // what the second sample reached is the opposite of the first
      for (const { objectives } of data.candidates) {
        const own = objectives.find((o: Any) => o.name.startsWith("gamma/"));
        if (own)
          objectives.push({
            ...own,
            name: own.name.replace("gamma/", "gamma2/"),
            value: -own.value,
          });
      }
    });
    const group = top(model).groups.find((g) => g.kind === "objective");
    const [a, b] = (group?.ends ?? []).map((end) => bestOf(model, end));
    expect(a).not.toBeNull();
    expect(b).not.toBeNull();
    expect(a?.number).not.toBe(b?.number);
  });

  it("gets one arrow, that stands for each of them", () => {
    const model = paired();
    const deck = layDeck(model, NO_FOLDS);
    for (const group of top(model).groups) {
      const into = deck.wires.filter((w) => w.pairs.some(([, b]) => group.ids.includes(b)));
      expect(into).toHaveLength(1);
      expect(into[0]?.pairs.map(([, b]) => b).sort()).toEqual([...group.ids].sort());
    }
  });

  it("is selected together or one by one, and a link leads to the one", () => {
    const model = paired();
    const things = thingsOf(model);
    for (const group of top(model).groups) {
      expect(things.get(group.key)?.ids).toEqual(group.ids);
      for (const end of group.ends) expect(thingOf(things, end.key)?.key).toBe(end.key);
    }
  });

  it("folds to its heading, and moves no card over another", () => {
    const model = paired();
    const items = model.passes.flatMap((p) => decidersOf(p, NO_FOLDS));
    const ends = new Set(items.filter((i) => canFold(model, i)).map((i) => i.key));
    expect(ends.size).toBeGreaterThan(2);
    const open = layDeck(model, NO_FOLDS).boxes;
    const folded = layDeck(model, { ...NO_FOLDS, ends }).boxes;
    for (const key of ends) {
      const [a, b] = [open, folded].map((boxes) => boxes.find((box) => box.key === key)?.h ?? 0);
      expect(b).toBeLessThan(a ?? 0);
    }
    const column = folded.filter((b) => b.kind === "end" || b.kind === "ends");
    for (const a of column)
      for (const b of column)
        expect(a === b || a.y + a.h <= b.y || b.y + b.h <= a.y || a.level !== b.level).toBe(true);
  });
});

describe("a map with many parameters beside its geometry", () => {
  it("holds every card within its height and width", () => {
    const data: Any = structuredClone(quickstart);
    for (let k = 0; k < 6; k++) {
      const name = `extra_${k}`;
      data.parameters.push(declared(name, `Extra ${k}`));
      data.map.nodes.push({
        id: `parameter:${name}`,
        kind: "parameter",
        level: 0,
        name,
      });
      data.map.edges.push({
        kind: "sets",
        source: `parameter:${name}`,
        target: "0/geometry",
        what: `X${k}`,
        parameter: name,
      });
      for (const data_ of [data, nestedStudy]) {
        const deck = layDeck(modelOf(data_), NO_FOLDS);
        for (const box of deck.boxes) {
          if (box.kind === "loop") continue; // around all of them
          expect(box.y).toBeGreaterThanOrEqual(0);
          expect(box.y + box.h).toBeLessThanOrEqual(deck.h);
          expect(box.x + box.w).toBeLessThanOrEqual(deck.w);
        }
      }
    }
  });
});

describe("the wires of a value a pass takes", () => {
  it.each(["0/value/size", "0/value/threshold", "1/value/size"])(
    "are traced as the value is: from the choice that gives it, into what it sets: %s",
    (key) => {
      const model = modelOf(nestedStudy);
      const deck = layDeck(model, NO_FOLDS);
      const value = thingsOf(model).get(key);
      if (!value) throw new Error(`no ${key}`);
      const on = (way: "up" | "down" | "both") => {
        const lit = traceOf(model, value, way);
        return deck.wires
          .filter((w) => w.pairs.some(([a, b]) => lit.has(a) && lit.has(b)))
          .map((w) => w.key)
          .filter((wire) => wire.endsWith(`|${key}`))
          .sort();
      };
      expect(on("up")).toEqual([`v|${key}`]);
      expect(on("down")).toEqual([`c|${key}`]);
      expect(on("both")).toEqual([`c|${key}`, `v|${key}`]);
    },
  );
});

describe("the controls of a pass", () => {
  it("stand clear of its heading, also over its first stage", () => {
    const data: Any = structuredClone(nestedStudy);
    data.map.edges.push({
      kind: "sets",
      source: "parameter:threshold",
      target: "1/gamma/simulation",
      what: "physics.rangecut",
      parameter: "threshold",
    });
    const deck = layDeck(modelOf(data), NO_FOLDS);
    for (const frame of deck.boxes.filter((b) => b.kind === "pass"))
      for (const box of deck.boxes)
        if ((box.kind === "param" || box.kind === "value") && box.level === frame.level)
          expect(box.x).toBeGreaterThanOrEqual(frame.x + 20 + 176);
  });
});

describe("a parameter beside the geometry", () => {
  const wiresFrom = (data: Any) => {
    const deck = layDeck(modelOf(data), NO_FOLDS);
    const radius = deck.boxes.find((b) => b.key === "parameter:radius");
    const wires = deck.wires.filter((w) => w.pairs.some(([a]) => a === "parameter:radius"));
    return { deck, radius, wires };
  };

  it("sends one wire, to the geometry, also if it sets a task", () => {
    const { wires } = wiresFrom(nestedStudy);
    expect(wires.map((w) => w.pairs.every(([, b]) => b.endsWith("/geometry")))).toEqual([true]);
  });

  it("is named by the measurements it sets as well", () => {
    const model = modelOf(nestedStudy);
    const set = model.map.edges
      .filter((e) => e.kind === "sets" && e.parameter === "radius")
      .map((e) => e.target);
    let count = 0;
    for (const pass of model.passes)
      for (const measurement of [
        ...pass.measurements,
        ...pass.strips.flatMap((s) => s.measurements),
      ])
        if (measurement.ids.some((id) => set.includes(id))) {
          count += 1;
          expect(setBeside(model, pass, measurement).map((p) => p.name)).toContain("radius");
        }
    expect(count).toBeGreaterThan(0);
  });

  it("leaves to the right past the geometry if it sets nothing of it", () => {
    const data: Any = structuredClone(nestedStudy);
    data.map.edges = data.map.edges.filter(
      (e: Any) => !(e.parameter === "radius" && e.target.endsWith("/geometry")),
    );
    const { deck, radius, wires } = wiresFrom(data);
    const geometry = deck.boxes.find((b) => b.key === "geometry");
    if (!radius || !geometry) throw new Error("no cards");
    expect(wires.length).toBeGreaterThan(0);
    for (const wire of wires) {
      expect(wire.start[0]).toBe(radius.x + radius.w);
      expect(wire.end[0]).toBeGreaterThan(geometry.x + geometry.w);
    }
  });
});

describe("what a parameter sets", () => {
  /** What the map says that `name` sets, by an arrow, a dot or a name on a card. */
  const shown = (model: Model, name: string) => {
    const deck = layDeck(model, NO_FOLDS);
    const param = model.params.find((p) => p.name === name);
    if (!param) throw new Error("no parameter");
    const insideOf = (id: string) => model.map.nodes.get(id)?.inside ?? id;
    const found = new Map<string, string>();
    for (const pass of model.passes)
      for (const part of [
        ...pass.strips.flatMap((s) => [...s.stages, ...s.measurements]),
        ...pass.measurements,
      ]) {
        const isMarked = setBeside(model, pass, part).includes(param);
        const isPointed = arrowEnds(model, pass, param).includes(part.key);
        if (isPointed)
          expect(
            deck.wires.some(
              (w) => w.kind === "sets" && w.pairs.some(([, b]) => part.ids.includes(insideOf(b))),
            ),
          ).toBe(true);
        // where no arrows are drawn, it says so itself
        expect(setBeside(model, pass, part, false).includes(param)).toBe(isMarked || isPointed);
        if (isMarked || isPointed) found.set(part.key, isMarked ? "marked" : "arrow");
      }
    return Object.fromEntries(found);
  };
  const set = (data: Any, parameter: string, target: string, source = `parameter:${parameter}`) =>
    data.map.edges.push({ kind: "sets", source, target, what: "x", parameter });

  it("is said once of every task, in every study", () => {
    for (const data of [nestedStudy, quickstart, grid, synthetic]) {
      const model = modelOf(data);
      for (const param of model.params) {
        const tasks = model.map.edges
          .filter((e) => e.kind === "sets" && e.parameter === param.name)
          .map((e) => e.target)
          .filter((id) => !id.endsWith("/geometry"))
          .map((id) => model.map.nodes.get(id)?.inside ?? id);
        const parts = model.passes
          .flatMap((p) => [
            ...p.measurements,
            ...p.strips.flatMap((s) => [...s.stages, ...s.measurements]),
          ])
          .filter((part) => part.ids.some((id) => tasks.includes(id)));
        expect(Object.keys(shown(model, param.name)).sort()).toEqual(
          parts.map((p) => p.key).sort(),
        );
      }
    }
  });

  it("is said of a measurement also where the parameter is fixed", () => {
    const data: Any = structuredClone(grid);
    Object.assign(parameterOf(data, "ecal_cell_size"), { role: "fixed", values: null, value: 5 });
    data.map.levels[0].searches = ["ecal_mip_threshold"];
    data.map.nodes.find((n: Any) => n.name === "ecal_cell_size").level = null;
    const model = modelOf(data);
    expect(model.params.find((p) => p.name === "ecal_cell_size")?.level).toBeNull();
    expect(shown(model, "ecal_cell_size")).toEqual({ "0/readout": "marked" });
  });

  it("is said of a measurement beside the stage the arrow goes to", () => {
    const data: Any = structuredClone(grid);
    set(data, "ecal_mip_threshold", "0/readout");
    set(data, "ecal_mip_threshold", "0/pi0_50gev/pi0");
    expect(shown(modelOf(data), "ecal_mip_threshold")).toEqual({
      "0/pi0_50gev/reconstruction": "arrow",
      "0/pi0_50gev/pi0": "marked",
      "0/readout": "marked",
    });
  });

  it("is said of every stage of a sample: the arrow goes to one", () => {
    const data: Any = structuredClone(grid);
    set(data, "ecal_mip_threshold", "0/pi0_50gev/simulation");
    expect(shown(modelOf(data), "ecal_mip_threshold")).toEqual({
      "0/pi0_50gev/simulation": "arrow",
      "0/pi0_50gev/reconstruction": "marked",
    });
  });

  it("is said of a stage of an inner step that a parameter of the geometry sets", () => {
    const data: Any = structuredClone(nestedStudy);
    set(data, "radius", "2/gamma/simulation");
    expect(shown(modelOf(data), "radius")["2/gamma/simulation"]).toBe("marked");
  });

  it("is pointed at by arrows that all end on it, however many", () => {
    const data: Any = structuredClone(grid);
    const targets = ["0/pi0_50gev/reconstruction", "0/pi0_50gev/pi0", "0/readout"];
    for (const target of targets)
      for (let k = 0; k < 9; k++) {
        const name = `${target.split("/").at(-1)}_${k}`;
        data.parameters.push(declared(name, name));
        data.map.levels[0].searches.push(name);
        const node = data.map.nodes.find((n: Any) => n.name === "ecal_mip_threshold");
        data.map.nodes.push({
          ...node,
          id: `parameter:${name}`,
          name,
        });
        set(data, name, target);
      }
    const model = modelOf(data);
    const deck = layDeck(model, NO_FOLDS);
    const g = pipeOf(
      model,
      model.passes[0]?.strips[0] as Any,
      stageNamesOf(model),
      NO_FOLDS,
      runWidth(model),
    );
    const strip = deck.boxes.find((b) => b.kind === "pipeline");
    const loose = deck.boxes.find((b) => b.key === "0/readout");
    if (!strip || !loose) throw new Error("no cards");
    const spans: Record<string, [number, number]> = {
      "0/pi0_50gev/reconstruction": [strip.x + g.tileX("reconstruction"), 148],
      "0/pi0_50gev/pi0": [strip.x + g.measurementX, 200],
    };
    for (const target of targets) {
      const ends = deck.wires
        .filter(
          (w) => w.kind === "sets" && w.pairs.some(([a, b]) => b === target && /_\d$/.test(a)),
        )
        .map((w) => w.end);
      expect(ends).toHaveLength(9);
      const span = spans[target];
      for (const [x, y] of ends)
        if (span) {
          expect(x).toBeGreaterThan(span[0]);
          expect(x).toBeLessThan(span[0] + span[1]);
        } else {
          // round the samples above it, to its left side
          expect(x).toBe(loose.x);
          expect(y).toBeGreaterThan(loose.y);
          expect(y).toBeLessThan(loose.y + loose.h);
        }
      if (span) expect(new Set(ends.map(([x]) => x)).size).toBe(9);
    }
  });

  it("is pointed at past the measurements above it in a sample, not across them", () => {
    const targets = ["0/pi0_50gev/low", "0/pi0_50gev/middle", "0/pi0_50gev/pi0"];
    // a parameter for each, two for the lowest; also in a sample of one stage, whose card is narrow
    for (const stages of [2, 1]) {
      const data: Any = structuredClone(grid);
      const { nodes, edges } = data.map;
      const like = nodes.find((n: Any) => n.id === "0/pi0_50gev/pi0");
      for (const name of ["middle", "low"]) {
        const id = `0/pi0_50gev/${name}`;
        nodes.push({ ...like, id, name });
        for (const edge of edges.filter((e: Any) => e.target === like.id))
          edges.push({ ...edge, target: id });
      }
      const param = nodes.find((n: Any) => n.name === "ecal_mip_threshold");
      [...targets, "0/pi0_50gev/low"].forEach((target, k) => {
        const name = `cut_${k}`;
        data.parameters.push(declared(name, name));
        data.map.levels[0].searches.push(name);
        const id = `parameter:${name}`;
        nodes.push({ ...param, id, name });
        set(data, name, target);
      });
      if (stages === 1) {
        const gone = "0/pi0_50gev/reconstruction";
        const threshold = edges.find((e: Any) => e.parameter === "ecal_mip_threshold");
        threshold.target = "0/pi0_50gev/pi0";
        data.map.nodes = nodes.filter((n: Any) => n.id !== gone);
        data.map.edges = edges.filter((e: Any) => e.source !== gone && e.target !== gone);
      }
      const model = modelOf(data);
      const deck = layDeck(model, NO_FOLDS);
      const box = deck.boxes.find((b) => b.kind === "pipeline");
      if (box?.kind !== "pipeline") throw new Error("no sample");
      const g = pipeOf(model, box.strip, stageNamesOf(model), NO_FOLDS, runWidth(model));
      expect(box.strip.stages).toHaveLength(stages);
      expect(box.strip.measurements).toHaveLength(3);
      const wires = deck.wires.filter((w) => w.pairs.some(([a]) => a.startsWith("parameter:cut_")));
      expect(wires).toHaveLength(4);
      for (const wire of wires) {
        const numbers = (wire.d.match(/-?[\d.]+(e-?\d+)?/g) ?? []).map(Number);
        const isShort = /V[^A-Z]+$/.test(wire.d); // straight down: M x y V y
        const points: [number, number][] = isShort
          ? [
              [numbers[0] ?? 0, numbers[1] ?? 0],
              [numbers[0] ?? 0, numbers[2] ?? 0],
            ]
          : numbers.flatMap((x, i) => (i % 2 ? [] : [[x, numbers[i + 1] ?? 0]]));
        box.strip.measurements.forEach((measurement, i) => {
          const [left, top] = [box.x + g.measurementX, box.y + g.measurementY(i)];
          const [right, bottom] = [left + 200, top + g.measurementH];
          points.slice(1).forEach(([x1, y1], k) => {
            const [x0, y0] = points[k] ?? [0, 0];
            const isApart =
              Math.max(x0, x1) <= left ||
              Math.min(x0, x1) >= right ||
              Math.max(y0, y1) <= top ||
              Math.min(y0, y1) >= bottom;
            expect(isApart, `${wire.key} across ${measurement.key}`).toBe(true);
          });
          // its arrow ends on the edge of the one it sets
          const [x, y] = wire.end;
          if (wire.pairs.some(([, id]) => measurement.ids.includes(id)))
            expect(x === left || y === top).toBe(true);
        });
        // clear of the tiles beside them
        const last = stageNamesOf(model).at(-1) ?? "";
        for (const [x, y] of points)
          if (y > box.y + g.top) expect(x).toBeGreaterThan(box.x + g.tileX(last) + 148);
      }
      const ends = wires.map((w) => w.end.slice(0, 2).join());
      expect(new Set(ends).size).toBe(4);
    }
  });

  it("is pointed at once in a step also by a parameter that stands beside the geometry", () => {
    const data: Any = structuredClone(nestedStudy);
    data.map.edges = data.map.edges.filter(
      (e: Any) => !(e.parameter === "radius" && e.target.endsWith("/geometry")),
    );
    set(data, "radius", "0/test.candidate_check");
    const wires = layDeck(modelOf(data), NO_FOLDS).wires.filter((w) =>
      w.pairs.some(([a]) => a === "parameter:radius"),
    );
    expect(wires).toHaveLength(1);
    // which is lit for all it sets there
    expect(wires[0]?.pairs).toHaveLength(2);
    expect(Object.values(shown(modelOf(data), "radius")).sort()).toEqual(["arrow", "marked"]);
  });

  it("is said of the stage a particle gun runs in, in every sample", () => {
    const data: Any = structuredClone(grid);
    set(data, "ecal_mip_threshold", "0/pi0_50gev/generation");
    expect(shown(modelOf(data), "ecal_mip_threshold")["0/pi0_50gev/simulation"]).toBe("arrow");
  });

  it("gives a measurement the room to name it", () => {
    const data: Any = structuredClone(grid);
    const strip = (d: Any) =>
      layDeck(modelOf(d), NO_FOLDS).boxes.find((b) => b.kind === "pipeline");
    const before = strip(data)?.h ?? 0;
    for (const name of ["b", "c"]) {
      const node = data.map.nodes.find((n: Any) => n.id === "0/pi0_50gev/pi0");
      data.map.nodes.push({ ...node, id: `0/pi0_50gev/${name}`, name });
    }
    const three = strip(data)?.h ?? 0;
    expect(three).toBeGreaterThan(before);
    set(data, "ecal_cell_size", "0/pi0_50gev/b");
    expect(strip(data)?.h).toBeGreaterThan(three);
  });
});

describe("what the trials reached", () => {
  it("is drawn along the one parameter searched, not one fixed, and never along names", () => {
    const fixed: Any = structuredClone(quickstart);
    fixed.parameters.push(declared("aaa", "Fixed", null));
    fixed.map.nodes.push({
      id: "parameter:aaa",
      kind: "parameter",
      level: null,
      name: "aaa",
    });
    expect(alongOf(modelOf(fixed))?.name).toBe("ecal_cell_size");
    const named: Any = structuredClone(quickstart);
    for (const trial of named.candidates) trial.values.ecal_cell_size = `cell ${trial.number}`;
    expect(alongOf(modelOf(named))).toBeUndefined();
  });

  it("is drawn side by side where a trial that measured something does not say its value", () => {
    const partial: Any = structuredClone(quickstart);
    delete partial.candidates[0].values.ecal_cell_size;
    expect(alongOf(modelOf(partial))).toBeUndefined();
    // one that measured nothing is drawn nowhere, whatever it says
    Object.assign(partial.candidates[0], { objectives: [], limits: [], measured: [] });
    expect(alongOf(modelOf(partial))?.name).toBe("ecal_cell_size");
  });
});

describe("a generation read from a file", () => {
  it("is a stage of its own, and no task is counted twice", () => {
    const data: Any = structuredClone(nestedStudy);
    for (const node of data.map.nodes)
      if (node.name === "generation") {
        delete node.inside;
        node.given = "file";
      }
    for (const pass of modelOf(data).passes)
      for (const strip of pass.strips) {
        expect(strip.stages.map((s) => [s.title, s.planned])).toContainEqual([
          "generation",
          "from a file",
        ]);
        const ids = idsOfStrip(strip);
        expect(new Set(ids).size).toBe(ids.length);
      }
  });
});

describe("a parameter chosen two levels below", () => {
  it("lights the values every pass above takes of it", () => {
    const model = modelOf(nestedStudy);
    const size = thingsOf(model).get("parameter:size");
    if (!size) throw new Error("no size");
    const lit = traceOf(model, size, "down");
    for (const id of ["2/choice:size", "1/choice:threshold", "1/value/size", "0/value/size"])
      expect(lit).toContain(id);
  });
});

describe("the constraints a choice keeps within", () => {
  it("are found by their label", () => {
    const choice = modelOf(nestedStudy).passes[0]?.ends.find((e) => e.kind === "choice");
    expect(choice?.within).toEqual(["Cells hit ≤ 60"]);
  });
});

describe("what a sample depends on and influences", () => {
  it("is outside it: never its own tasks", () => {
    const model = modelOf(nestedStudy);
    const things = thingsOf(model);
    const sample = things.get("2/strip/gamma");
    if (!sample) throw new Error("no sample");
    for (const way of ["up", "down"] as const) {
      const links = linksOf(model, things, sample, way);
      for (const { other } of links)
        expect(other.ids.some((id) => sample.ids.includes(id))).toBe(false);
    }
    expect(
      linksOf(model, things, sample, "up")
        .map((l) => l.other.kind)
        .sort(),
    ).toEqual(["geometry", "parameter"]); // the cluster size sets its measurement
  });

  it("says every thing one parameter sets of a part", () => {
    const data: Any = structuredClone(nestedStudy);
    data.map.edges.push({
      kind: "sets",
      source: "parameter:radius",
      target: "0/geometry",
      what: "OuterRadius",
      parameter: "radius",
    });
    const model = modelOf(data);
    const things = thingsOf(model);
    const radius = things.get("parameter:radius");
    if (!radius) throw new Error("no radius");
    const geometry = linksOf(model, things, radius, "down").find(
      (l) => l.other.kind === "geometry",
    );
    expect(geometry?.how).toBe("sets InnerTracker_Barrel_radius_1; sets OuterRadius");
  });

  it("names a stage by its sample where its pass runs several", () => {
    const model = modelOf(
      twin((node) => {
        if (node.kind === "measurement") node.required = false;
      }),
    );
    const things = thingsOf(model);
    const names = ["0/gamma/simulation", "0/gamma2/simulation"].map((key) => {
      const thing = things.get(key);
      return thing && nameOf(model, thing);
    });
    expect(new Set(names).size).toBe(2);
  });
});

describe("a study of no sample", () => {
  it("has no column of what runs, and a talk through it shows what it measures", () => {
    const model = modelOf(synthetic);
    const deck = layDeck(model, NO_FOLDS);
    expect(deck.heads.map((h) => h.text)).not.toContain("Run");
    expect(new Set(deck.heads.map((h) => h.x)).size).toBe(deck.heads.length);
  });
});

describe("a study whose parameters set only stages", () => {
  it("starts at its geometry, with no empty column of what varies", () => {
    const data: Any = structuredClone(grid);
    data.map.edges = data.map.edges.filter(
      (e: Any) => !(e.kind === "sets" && e.parameter === "ecal_cell_size"),
    );
    data.map.edges.push({
      kind: "sets",
      source: "parameter:ecal_cell_size",
      target: "0/pi0_50gev/reconstruction",
      what: "CellSize",
      parameter: "ecal_cell_size",
    });
    const deck = layDeck(modelOf(data), NO_FOLDS);
    expect(deck.heads.map((h) => h.text)).not.toContain("Vary");
    expect(deck.boxes.find((b) => b.kind === "geometry")?.x).toBe(0);
    expect(Math.min(...deck.boxes.map((b) => b.x))).toBe(0);
  });
});

describe("a parameter of a level below", () => {
  it("influences what the choices above it choose: the trials it tunes are what they compare", () => {
    // each hit threshold is measured with the cluster size chosen for it: which threshold is kept,
    // and what it sets, depends on the cluster size too
    const model = modelOf(nestedStudy);
    const size = thingsOf(model).get("parameter:size");
    if (!size) throw new Error("no size");
    const lit = traceOf(model, size, "down");
    expect(lit).toContain("1/choice:threshold");
    expect(lit).toContain("0/test.candidate_check");
  });
});

describe("the best a card says the trials reached", () => {
  it("is that of the trials that meet every constraint", () => {
    const model = modelOf(synthetic);
    const ends = model.passes[0]?.ends ?? [];
    const b = ends.find((e) => e.label === "test.trade_off/b");
    if (!b) throw new Error("no b");
    // trial 1 is lower, and infeasible
    expect(bestOf(model, b)).toMatchObject({ number: 4, value: 0.002857142857142857 });
    const none: Any = structuredClone(synthetic);
    for (const trial of none.candidates)
      if (trial.outcome === "complete") trial.outcome = "infeasible";
    const nothing = modelOf(none).passes[0]?.ends.find((e) => e.label === b.label);
    expect(nothing && bestOf(modelOf(none), nothing)).toBeNull();
  });
});

describe("a geometry set by a parameter fixed for the study", () => {
  it("does not vary, and says what is fixed of it", () => {
    const data: Any = structuredClone(grid);
    Object.assign(parameterOf(data, "ecal_cell_size"), { role: "fixed", values: null, value: 5 });
    data.map.nodes.find((n: Any) => n.id === "parameter:ecal_cell_size").level = null;
    const { geometry } = modelOf(data);
    const names = (params: { name: string }[]) => params.map(({ name }) => name);
    expect([names(geometry.varies), names(geometry.fixed)]).toEqual([[], ["ecal_cell_size"]]);
    expect(names(modelOf(grid).geometry.varies)).toEqual(["ecal_cell_size"]);
  });
});

describe("what a problem writes into its geometry", () => {
  const SET = {
    "layers.layer[10].thickness": "planeLength*0.1",
    "layers.layer[2].thickness": "planeLength*0.2",
    "readout.sensitive": true,
  };
  const withSettings = (set: object) => {
    const data: Any = structuredClone(grid);
    const definition = data.map;
    const { geometry } = definition;
    definition.geometry = { file: typeof geometry === "string" ? geometry : geometry.file, set };
    return modelOf(data);
  };
  const detailsOf = (model: Any) => {
    const things = thingsOf(model);
    const thing = things.get("geometry") as Any;
    const said = { model, thing, things, way: "both", onSelect: () => {}, onWay: () => {} };
    return renderToStaticMarkup(createElement(Details, said as Any));
  };

  const heightOf = (model: Any) =>
    layDeck(model, NO_FOLDS).boxes.find((b) => b.key === "geometry")?.h ?? 0;

  it("is told in the words and the order of its author", () => {
    const data: Any = structuredClone(grid);
    const definition = data.map;
    const { file } = withSettings({}).geometry;
    const changes = [
      { title: "Readout layers", description: "Each keeps its share.", set: SET },
      { title: "Plates", set: { NumPlanes: 1536 } },
    ];
    definition.geometry = { file, description: "The depth stays.", changes };
    const model = modelOf(data);
    expect(model.geometry.changes.map(({ title }) => title)).toEqual(["Readout layers", "Plates"]);
    expect(model.geometry.changes[0]?.settings[0]?.[0]).toBe("layers.layer[2].thickness");
    const page = detailsOf(model);
    const order = ["The depth stays.", "Readout layers", "Each keeps", "planeLength*0.2", "Plates"];
    expect(order.map((words) => page.indexOf(words))).toEqual(
      order.map((words) => page.indexOf(words)).toSorted((a, b) => a - b),
    );
    for (const words of order) expect(page).toContain(words);
    expect(page).not.toContain("These settings are applied");
    expect(heightOf(model)).toBe(heightOf(withSettings({})) + 22);

    for (const broken of [{ set: {} }, { title: "No set" }, { title: "A list", set: ["a"] }, "a"]) {
      definition.geometry = { file, changes: [broken] };
      expect(() => modelOf(data)).toThrow();
    }
    definition.geometry = { file, changes, set: SET };
    expect(() => modelOf(data)).toThrow("both set and changes");
  });

  it("is listed in the order of its numbers", () => {
    expect(withSettings(SET).geometry.settings).toEqual([
      ["layers.layer[2].thickness", "planeLength*0.2"],
      ["layers.layer[10].thickness", "planeLength*0.1"],
      ["readout.sensitive", "true"],
    ]);
  });

  it("is explained before what DD4hep reads, and never said to follow from a parameter", () => {
    const page = detailsOf(withSettings(SET));
    expect(page.indexOf("applied to every candidate")).toBeGreaterThan(0);
    expect(page.indexOf("applied to every candidate")).toBeLessThan(page.indexOf("<summary>"));
    expect(page).toContain("planeLength*0.2");
    expect(page).not.toMatch(/\brules?\b|follow/);
  });

  it("is not mentioned where nothing is written", () => {
    expect(detailsOf(withSettings({}))).not.toContain("Detector geometry");
  });

  it("has a line on the card, as high as that line", () => {
    expect(heightOf(withSettings(SET))).toBe(heightOf(withSettings({})) + 22);
  });
});

describe("alike samples that differ in one setting of the gun", () => {
  it.each([
    [
      "momentum",
      [
        { value: 10, unit: "GeV" },
        { value: 45.6, unit: "GeV" },
      ],
      ["10", "45.6"],
      "GeV",
    ],
    [
      "vertex",
      [
        { value: [0, 0, 0], unit: "mm" },
        { value: [0, 0, 9], unit: "mm" },
      ],
      ["(0, 0, 0)", "(0, 0, 9)"],
      "mm",
    ],
    [
      "theta",
      [
        [10, 25],
        [90, 90],
      ],
      ["10–25", "90"],
      "°",
    ],
  ])("read by its values: %s", (key, values, labels, unit) => {
    const data = twin();
    const { gamma, gamma2 } = data.map.samples;
    [gamma, gamma2].forEach(({ generation }: Any, i) => {
      if (key === "momentum") delete generation.energy;
      if (key === "theta") generation.direction.theta = values[i];
      else generation[key] = values[i];
    });
    const [strip] = modelOf(data).passes.at(-1)?.strips ?? [];
    expect([strip?.labels, strip?.unit]).toEqual([labels, unit]);
  });

  it("read by what differs in their titles, where two settings do", () => {
    const data = twin();
    const { gamma, gamma2 } = data.map.samples;
    Object.assign(gamma, { title: "Photons (10 GeV, 10–25 deg)" });
    Object.assign(gamma2, { title: "Photons (50 GeV, 90 deg, [0, 0, 9] mm)" });
    gamma2.generation.energy = { value: 50, unit: "GeV" };
    gamma2.generation.direction.theta = [90, 90];
    const [strip] = modelOf(data).passes.at(-1)?.strips ?? [];
    expect(strip?.labels).toEqual(["10 GeV, 10–25 deg", "50 GeV, 90 deg, [0, 0, 9] mm"]);
  });
});

describe("alike samples defined otherwise but for their energy", () => {
  it("are not called by their energies alone, and their settings are told apart", () => {
    const data = twin();
    const gamma2 = data.map.samples.gamma2;
    gamma2.title = "50 GeV γ, forward";
    gamma2.generation.energy.value = 50;
    gamma2.generation.direction.theta = [10, 20];
    const [strip] = modelOf(data).passes.at(-1)?.strips ?? [];
    expect(strip?.labels).toEqual(["10 GeV γ", "50 GeV γ, forward"]);

    const energyOnly = twin();
    energyOnly.map.samples.gamma2.generation.energy.value = 50;
    const [scan] = modelOf(energyOnly).passes.at(-1)?.strips ?? [];
    expect([scan?.labels, scan?.unit]).toEqual([["10", "50"], "GeV"]);

    const show = (value: unknown) => (typeof value === "string" ? value : JSON.stringify(value));
    expect(
      settingsOf(
        [
          { label: "10 GeV", settings: { executor: "ddsim", physics: "FTFP_BERT" } },
          { label: "50 GeV", settings: { executor: "ddsim", physics: "QGSP_BERT" } },
        ],
        show,
      ),
    ).toEqual([
      ["executor", "ddsim"],
      ["physics", "FTFP_BERT (10 GeV); QGSP_BERT (50 GeV)"],
    ]);
  });
});

describe("a measurement that combines others", () => {
  it("counts every input it reads, also one another path implies", () => {
    const data: Any = structuredClone(nestedStudy);
    data.map.nodes.push({
      id: "0/combined",
      kind: "measurement",
      level: 0,
      name: "combined",
      fresh: 0,
    });
    data.map.edges.push(
      {
        kind: "reads",
        source: "0/gamma/simulation",
        target: "0/combined",
        role: "raw",
        implied: true,
      },
      { kind: "reads", source: "0/gamma/test.cell_count", target: "0/combined", role: "summary" },
    );
    const combined = modelOf(data)
      .passes.at(-1)
      ?.measurements.find((e) => e.key === "0/combined");
    expect([combined?.gathers, combined?.roles]).toEqual([2, ["raw", "summary"]]);
    // of a sample itself and of a result: "2 results"; of samples alone, "samples"
    expect(combined?.samples).toBe(false);
  });
});

describe("measurements that combine others in turn", () => {
  const data: Any = structuredClone(nestedStudy);
  const combined = (name: string, reads: string[]) => {
    data.map.nodes.push({
      id: `0/${name}`,
      kind: "measurement",
      level: 0,
      name,
      fresh: 0,
    });
    for (const source of reads)
      data.map.edges.push({
        kind: "reads",
        source: `0/${source}`,
        target: `0/${name}`,
        role: "in",
      });
  };
  // written in another order than they are read in
  combined("score", ["merit", "gamma/test.cell_count"]);
  combined("merit", ["first", "second"]);
  combined("first", ["gamma/test.cell_count"]);
  combined("second", ["gamma/test.cell_count"]);
  const deck = layDeck(modelOf(data), NO_FOLDS);
  const box = (name: string) => {
    const found = deck.boxes.find((b) => b.key === `0/${name}`);
    if (!found) throw new Error(`no ${name}`);
    return found;
  };

  it("stand from left to right, each right of all it reads", () => {
    expect(box("first").x).toBe(box("second").x);
    expect(box("merit").x).toBeGreaterThan(box("first").x + box("first").w);
    expect(box("score").x).toBeGreaterThan(box("merit").x + box("merit").w);
    for (const end of deck.boxes.filter((b) => b.kind === "end" || b.kind === "ends"))
      expect(end.x).toBeGreaterThan(box("score").x + box("score").w);
  });

  it("have wires that go to the right, and past the cards between", () => {
    const wires = deck.wires.filter((w) => w.kind === "reads" || w.kind === "measures");
    for (const { start, end } of wires) expect(start[0]).toBeLessThan(end[0]);
    const past = wires.find((w) =>
      w.pairs.some(([from, to]) => from === "0/gamma/test.cell_count" && to === "0/score"),
    );
    const level = Number(past?.d.match(/ (\S+)H/)?.[1]);
    for (const name of ["first", "second", "merit"]) {
      const { y, h } = box(name);
      expect(level < y || level > y + h, name).toBe(true);
    }
  });
});

describe("a range of values close together", () => {
  it("places the values tried along it by its exact ends, however it reads", () => {
    const data: Any = structuredClone(quickstart);
    Object.assign(parameterOf(data, "ecal_cell_size"), {
      values: null,
      range: [5.000001, 5.000002],
    });
    const [param] = modelOf(data).outer;
    expect(param?.range).toEqual(["5", "5"]);
    expect(param?.bounds).toEqual([5.000001, 5.000002]);
  });
});

describe("the model of a detector", () => {
  it("is found by its compact file, and none is made up", async () => {
    const cld = "FCCee/CLD/compact/CLD_o2_v09/CLD_o2_v09.xml";
    expect(detectorOf(`/cvmfs/somewhere/k4geo/${cld}`)).toBe(detectorOf(cld));
    for (const [concept, ...versions] of [
      ["ALLEGRO", "o1_v03", "o1_v04", "o2_v01"],
      ["CLD", "o2_v09", "o3_v01"],
      ["IDEA", "o1_v04", "o2_v01"],
      ["ILD_FCCee", "v01", "v02"],
    ])
      for (const version of versions) {
        const name = `${concept}_${version}`;
        const load = detectorOf(`FCCee/${concept}/compact/${name}/${name}.xml`);
        // a data URL of a binary glTF, whose first bytes are "glTF"
        expect(await load?.(), name).toMatch(/^data:[^,]*;base64,Z2xURg/);
      }
    expect(detectorOf("FCCee/CLD/compact/CLD_o2_v08/CLD_o2_v08.xml")).toBeUndefined();
    expect(detectorOf("CLD_o2_v09.xml")).toBeUndefined();
  });
});

describe("the values a parameter is chosen from", () => {
  const withValues = (values: unknown[]) => {
    const data: Any = structuredClone(grid);
    const [first] = data.parameters;
    const { name } = first;
    Object.assign(first, { values, unit: null });
    const model = modelOf(data);
    const box = layDeck(model, NO_FOLDS).boxes.find((b) => b.key === `parameter:${name}`);
    return { h: box?.h ?? 0, values: model.params.find((p) => p.name === name)?.values };
  };

  it("are written as the results write them", () => {
    expect(withValues([true, false, 1234567, 10.0000001]).values).toEqual([
      "True",
      "False",
      "1234567",
      "10.0000001",
    ]);
  });

  it("have a card as high as the lines they take", () => {
    const one = withValues(["Pb", "W"]).h;
    expect(withValues(["Tungsten", "Steel", "Lead", "Copper alloy"]).h).toBe(one + 24);
    expect(withValues(["Pb", "x".repeat(90)]).h).toBe(one + 24); // cut off, on a line of its own
  });
});
