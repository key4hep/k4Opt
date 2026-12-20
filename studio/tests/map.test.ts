import { describe, expect, it } from "vitest";
import { type Box, firstFolds, layDeck, NO_FOLDS } from "../src/map/layout";
import { type Model, mapOf, thingsOf, trace } from "../src/map/model";
import { readResults } from "../src/results/read";
import nestedStudy from "./fixtures/nested.json";
import quickstart from "./fixtures/quickstart.json";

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
      [2, 1, "Choose the cluster size"],
      [1, 2, "Choose the hit threshold"],
      [0, 3, "Measure again, on other events"],
    ]);
    const [deepest, middle, top] = model.passes;
    expect(deepest?.ends.map((e) => [e.kind, e.title, e.isUp])).toEqual([
      ["choice", "Cells hit", false],
    ]);
    expect(middle?.values.map((v) => [v.param.name, v.isChosen])).toEqual([["size", true]]);
    expect(top?.ends.map((e) => e.kind).sort()).toEqual(["constraint", "objective", "objective"]);
    expect(middle?.why).toBe("2 settings for each barrel radius, each with its best cluster size");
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
    for (const id of ["0/geometry", "1/geometry", "2/geometry", "1/choice", "2/choice"])
      expect(radius).toContain(id);
    const objective = model.passes.at(-1)?.ends.find((e) => e.kind === "objective");
    const back = trace(model, objective?.ids ?? [], "up");
    expect(back).toContain("parameter:radius");
    expect(back).toContain("1/choice");
  });

  it("can select every card and part it draws", () => {
    const things = thingsOf(model);
    for (const box of layDeck(model, NO_FOLDS).boxes)
      if (box.kind !== "pass" && box.kind !== "folded") expect(things.has(box.key)).toBe(true);
  });
});

describe("a map laid out", () => {
  const overlaps = (boxes: Box[]) => {
    const cards = boxes.filter((b) => b.kind !== "pass");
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

  it("starts folded only where the study would be too small to read", () => {
    const model = modelOf(quickstart);
    expect(firstFolds(model, 1920, 1080)).toEqual(NO_FOLDS);
    expect(firstFolds(model, 500, 300).pipes.size).toBeGreaterThan(0);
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
      "says that samples that differ are alike",
      (d) => {
        d.study.problem.definition.samples.other = d.study.problem.definition.samples.gamma;
        d.map.alike = [["gamma", "other"]];
      },
      /said to be alike, but differ/,
    ],
    [
      "is larger than Studio draws",
      (d) => {
        for (let i = 0; i < 2001; i++) d.map.nodes.push({ ...d.map.nodes[3], id: `0/extra${i}` });
      },
      /Studio draws up to 2000/,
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
