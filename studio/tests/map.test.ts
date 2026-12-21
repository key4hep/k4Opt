import { describe, expect, it } from "vitest";
import { type Box, firstFolds, layDeck, NO_FOLDS } from "../src/map/layout";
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
  stepsOf,
  thingOf,
  thingsOf,
  trace,
  traceOf,
} from "../src/map/model";
import { readResults } from "../src/results/read";
import grid from "./fixtures/grid.json";
import nestedStudy from "./fixtures/nested.json";
import quickstart from "./fixtures/quickstart.json";
import synthetic from "./fixtures/synthetic.json";

// biome-ignore lint/suspicious/noExplicitAny: a test changes any part of an export
type Any = any;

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
  expect(results.trials).toHaveLength(nestedStudy.trials.length);
  const map = mapOf(results);
  return "problem" in map ? map.problem : "not refused";
}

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

  it("says what it is for, and what it repeats for each candidate", () => {
    expect(model.goal).toEqual({
      ask: "Find the barrel radius with the best trade-off between cells hit (low) and cost (low), keeping cells hit ≤ 60",
      how: "Try 3 values, and for each, search for the best hit threshold and cluster size.",
    });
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

describe("what a study is for", () => {
  const goalOf = (change: (data: Any) => void) => {
    const data: Any = structuredClone(quickstart);
    change(data);
    return modelOf(data).goal;
  };
  /** Another parameter of the study, which sets the geometry. */
  const add = (data: Any, name: string, title: string) => {
    data.study.problem.definition.parameters[name] = { title, type: "continuous" };
    data.study.optimization.parameters[name] = { values: [1, 2] };
    data.map.levels[0].searches.push(name);
    data.map.nodes.push({
      id: `parameter:${name}`,
      kind: "parameter",
      element: `parameter:${name}`,
      level: 0,
      defined: ["problem", "parameters", name],
      name,
    });
    data.map.edges.push({
      kind: "sets",
      source: `parameter:${name}`,
      target: "0/geometry",
      what: name,
      parameter: name,
    });
  };
  it("is said of one parameter, of two, and of a design of many", () => {
    const judged = "with the best trade-off between angular residual (low) and fired cells (low)";
    expect(goalOf(() => {})).toEqual({
      ask: `Find the ECAL cell size ${judged}`,
      how: "Try 2 values.",
    });
    expect(goalOf((data) => add(data, "gap", "Gap"))).toEqual({
      ask: `Find the ECAL cell size and gap ${judged}`,
      how: "Try 2 combinations.",
    });
    const many = goalOf((data) => {
      add(data, "gap", "Gap");
      add(data, "depth", "Depth");
    });
    expect(many).toEqual({
      ask: `Find the design ${judged}`,
      how: "Try 2 combinations of 3 parameters.",
    });
  });
  it("counts the constraints where they are many", () => {
    const many = goalOf((data) => {
      const objective = data.map.nodes.find((n: Any) => n.kind === "objective");
      const [held] = data.study.optimization.objectives;
      data.study.optimization.constraints = [1, 2, 3].map((max) => {
        const { direction: _, ...rest } = held;
        return { ...rest, title: `Limit ${max}`, max };
      });
      for (const k of [0, 1, 2])
        data.map.nodes.push({
          ...objective,
          id: `0/constraint:${k}`,
          kind: "constraint",
          direction: undefined,
          defined: ["optimization", "constraints", k],
        });
    });
    expect(many?.ask).toMatch(/, keeping 3 constraints$/);
  });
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
      const { samples: held } = data.study.problem.definition;
      const [first = ""] = Object.keys(held);
      const own = data.map.nodes.filter(
        (n: Any) => n.sample === first && ["stage", "evaluator"].includes(n.kind),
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
      "points to what the definition does not hold",
      (d) => {
        d.map.nodes[0].defined = ["problem", "parameters", "width"];
      },
      /points to problem.parameters.width/,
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
      "sets something by a parameter the problem does not declare",
      (d) => {
        d.map.edges.find((e: Any) => e.kind === "sets").parameter = "width";
      },
      /by no parameter the problem declares/,
    ],
  ])("when it %s", (_, change, message) => expect(refusal(change)).toMatch(message));
});

describe("the text of a map", () => {
  it("is never markup: a title is read as it is", () => {
    const data: Any = structuredClone(quickstart);
    const name = Object.keys(data.study.problem.definition.parameters)[0] as string;
    data.study.problem.definition.parameters[name].title = "<img src=x onerror=alert(1)>";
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
  const definition = data.study.problem.definition;
  definition.samples.gamma2 = structuredClone(definition.samples.gamma);
  const own = new Set(
    data.map.nodes.filter((n: Any) => n.sample === "gamma").map((n: Any) => n.id),
  );
  const copies = data.map.nodes
    .filter((n: Any) => own.has(n.id))
    .map((n: Any) => ({
      ...n,
      id: blind(n.id),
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
        if (node.kind === "evaluator") node.required = false;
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
      nestedStudy.trials.filter((t: Any) => t.selected !== null).length,
    );
  });

  it("counts names and true or false as they are, not as numbers", () => {
    const data: Any = structuredClone(nestedStudy);
    data.study.problem.definition.parameters.size.type = "categorical";
    data.study.optimization.inner.inner.parameters.size = { values: ["A", "B"] };
    const named = (study: Any) => {
      for (const trial of study.trials) {
        if ("size" in trial.candidate)
          trial.candidate.size = trial.candidate.size === 5 ? "A" : "B";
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
    expect(thingOf(things, "0/gamma/test.cell_count")?.kind).toBe("evaluator");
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
    const definition = pions.study.problem.definition;
    definition.samples.gamma2.generation.particle = "pi0";
    definition.samples.gamma2.title = "10 GeV π⁰";
    const [strip] = modelOf(pions).passes.at(-1)?.strips ?? [];
    expect([strip?.labels, strip?.unit, strip?.glyph]).toEqual([
      ["10 GeV γ", "10 GeV π⁰"],
      "",
      "2",
    ]);

    const plain = twin();
    for (const sample of Object.values<Any>(plain.study.problem.definition.samples))
      delete sample.generation.energy;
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
      data.study.problem.definition.parameters[name] = { title: `Extra ${k}`, type: "continuous" };
      data.study.optimization.parameters[name] = { values: [1, 2] };
      data.map.nodes.push({
        id: `parameter:${name}`,
        kind: "parameter",
        element: `parameter:${name}`,
        level: 0,
        defined: ["problem", "parameters", name],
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
    const optimization = data.study.optimization;
    data.study.problem.definition.samples.gamma2.title = "50 GeV γ";
    optimization.objectives.push({ ...optimization.objectives[0], sample: "gamma2" });
    const index = optimization.objectives.length - 1;
    for (const node of data.map.nodes)
      if (node.kind === "objective" && node.sample === "gamma2")
        node.defined = ["optimization", "objectives", index];
    const ends = modelOf(data).passes.at(-1)?.ends ?? [];
    expect(
      ends
        .filter((e) => e.kind === "objective")
        .map((e) => e.title)
        .sort(),
    ).toEqual(["Cells hit · 10 GeV γ", "Cells hit · 50 GeV γ", "Cost"]);
  });
});

describe("a map with many parameters beside its geometry", () => {
  it("holds every card within its height and width", () => {
    const data: Any = structuredClone(quickstart);
    for (let k = 0; k < 6; k++) {
      const name = `extra_${k}`;
      data.study.problem.definition.parameters[name] = { title: `Extra ${k}`, type: "continuous" };
      data.study.optimization.parameters[name] = { values: [1, 2] };
      data.map.nodes.push({
        id: `parameter:${name}`,
        kind: "parameter",
        element: `parameter:${name}`,
        level: 0,
        defined: ["problem", "parameters", name],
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

describe("a parameter beside the geometry that sets a task", () => {
  it("starts its wire at the side the wire leaves from", () => {
    const deck = layDeck(modelOf(nestedStudy), NO_FOLDS);
    const radius = deck.boxes.find((b) => b.key === "parameter:radius");
    const around = deck.wires.filter(
      (w) =>
        w.kind === "sets" &&
        w.pairs.some(([a, b]) => a === "parameter:radius" && !b.endsWith("geometry")),
    );
    expect(around.length).toBeGreaterThan(0);
    for (const wire of around) expect(wire.start[0]).toBe(radius?.x);
  });
});

describe("what the trials reached", () => {
  it("is drawn along the one parameter searched, not one fixed, and never along names", () => {
    const fixed: Any = structuredClone(quickstart);
    fixed.study.problem.definition.parameters.aaa = { title: "Fixed", type: "continuous" };
    fixed.study.optimization.fixed = { aaa: 1 };
    fixed.map.nodes.push({
      id: "parameter:aaa",
      kind: "parameter",
      element: "parameter:aaa",
      level: null,
      defined: ["problem", "parameters", "aaa"],
      name: "aaa",
    });
    expect(alongOf(modelOf(fixed))?.name).toBe("ecal_cell_size");
    const named: Any = structuredClone(quickstart);
    for (const trial of named.trials) trial.candidate.ecal_cell_size = `cell ${trial.number}`;
    expect(alongOf(modelOf(named))).toBeUndefined();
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
  it("are found by their label as the map escapes it", () => {
    const data: Any = structuredClone(nestedStudy);
    data.study.optimization.constraints[0].metric = "ecal/hits";
    for (const node of data.map.nodes)
      if (node.kind === "choice") node.within = ["gamma/test.cell_count/simulation/ecal%2Fhits"];
    const choice = modelOf(data).passes[0]?.ends.find((e) => e.kind === "choice");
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
    ).toEqual(["geometry", "parameter"]); // the cluster size sets its evaluator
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
        if (node.kind === "evaluator") node.required = false;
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
    const pass = stepsOf(model, "synthetic").find((step) => step.id === "pass 0");
    expect(pass?.keys.length).toBeGreaterThan(0);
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
    const b = ends.find((e) => e.label === "test.trade_off/analysis/b");
    if (!b) throw new Error("no b");
    // trial 1 is lower, and infeasible
    expect(bestOf(model, b)).toMatchObject({ number: 4, value: 0.002857142857142857 });
    const none: Any = structuredClone(synthetic);
    for (const trial of none.trials) if (trial.outcome === "feasible") trial.outcome = "infeasible";
    const nothing = modelOf(none).passes[0]?.ends.find((e) => e.label === b.label);
    expect(nothing && bestOf(modelOf(none), nothing)).toBeNull();
  });
});

describe("a geometry set by a parameter fixed for the study", () => {
  it("does not vary, and says what is fixed of it", () => {
    const data: Any = structuredClone(grid);
    delete data.study.optimization.parameters.ecal_cell_size;
    data.study.optimization.fixed = { ecal_cell_size: 5 };
    data.map.nodes.find((n: Any) => n.id === "parameter:ecal_cell_size").level = null;
    const { geometry } = modelOf(data);
    expect([geometry.varies, geometry.fixed]).toEqual([[], ["ECal_cell_size"]]);
    expect(modelOf(grid).geometry.varies).toEqual(["ECal_cell_size"]);
  });
});

describe("alike samples defined otherwise but for their energy", () => {
  it("are not called by their energies alone, and their settings are told apart", () => {
    const data = twin();
    const gamma2 = data.study.problem.definition.samples.gamma2;
    gamma2.title = "50 GeV γ, forward";
    gamma2.generation.energy.value = 50;
    gamma2.generation.direction.theta = [10, 20];
    const [strip] = modelOf(data).passes.at(-1)?.strips ?? [];
    expect(strip?.labels).toEqual(["10 GeV γ", "50 GeV γ, forward"]);

    const energyOnly = twin();
    energyOnly.study.problem.definition.samples.gamma2.generation.energy.value = 50;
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

describe("an evaluator that combines others", () => {
  it("counts every input it reads, also one another path implies", () => {
    const data: Any = structuredClone(nestedStudy);
    data.map.nodes.push({
      id: "0/combined",
      kind: "evaluator",
      element: "evaluator:combined",
      level: 0,
      defined: ["problem", "evaluators", "test.trade_off"],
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
      ?.evaluators.find((e) => e.key === "0/combined");
    expect([combined?.gathers, combined?.roles]).toEqual([2, ["raw", "summary"]]);
  });
});

describe("a range of values close together", () => {
  it("places the values tried along it by its exact ends, however it reads", () => {
    const data: Any = structuredClone(quickstart);
    data.study.optimization.parameters.ecal_cell_size = { range: [5.000001, 5.000002] };
    const [param] = modelOf(data).outer;
    expect(param?.range).toEqual(["5", "5"]);
    expect(param?.bounds).toEqual([5.000001, 5.000002]);
  });
});
