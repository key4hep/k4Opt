import { describe, expect, it } from "vitest";
import { quantitiesOf } from "../src/figure/draw";
import {
  type Cut,
  cutText,
  EVERYTHING,
  type Filter,
  filterText,
  matchingOf,
  parsed,
  precisely,
  unitsOf,
  withCut,
} from "../src/filter";
import { readResults } from "../src/results/read";
import synthetic from "./fixtures/synthetic.json";

const results = readResults(synthetic);
const quantities = quantitiesOf(results);
const keyOf = (called: string) => quantities.find((q) => q.called === called)?.key ?? "";
const [a, b, radius] = ["a", "b", "radius"].map(keyOf) as [string, string, string];
const kept = (filter: Filter) => {
  const matching = matchingOf(results.trials, quantities, filter);
  return matching && [...matching];
};
const cut = (...cuts: [string, Cut][]) =>
  cuts.reduce((filter, [key, each]) => withCut(filter, key, each), EVERYTHING);

describe("the trials a filter keeps", () => {
  it("are all without one", () => {
    expect(kept(EVERYTHING)).toBeNull();
    expect(kept(withCut(cut([a, { low: 1, high: null }]), a, null))).toBeNull();
  });

  it("have a value within the range, its ends among them", () => {
    expect(kept(cut([a, { low: 300, high: 400 }]))).toEqual([0, 4, 7]); // of 300, 350 and 400
    expect(kept(cut([a, { low: 400, high: null }]))).toEqual([1, 5, 7]);
  });

  it("have a value at all", () => {
    const all = kept(cut([a, { low: null, high: 1e9 }])) ?? [];
    expect(all).toHaveLength(6); // not the invalid and the failed one
  });

  it("pass every cut, and ended as asked", () => {
    const cuts = cut([a, { low: 300, high: 500 }], [radius, { choices: new Set([300, 500]) }]);
    expect(kept(cuts)).toEqual([0, 1]);
    expect(kept({ ...cuts, without: new Set(["infeasible"]) })).toEqual([0]);
    expect(kept({ ...EVERYTHING, without: new Set(["none"]) })).toHaveLength(6);
  });

  it("can be none", () => {
    expect(kept(cut([radius, { choices: new Set() }]))).toEqual([]);
  });

  it("are compared by what was recorded, not by how it reads", () => {
    const close = structuredClone(synthetic);
    const first = close.trials[0]?.assessment?.objectives?.[0];
    if (!first) throw new Error("no objective");
    first.value = 299.99999;
    const { trials } = readResults(close);
    const matching = matchingOf(trials, quantities, cut([a, { low: 300, high: 300 }]));
    expect(matching?.has(0)).toBe(false);
  });
});

describe("a number written", () => {
  it.each([
    ["150000000", null, 150000000],
    ["1.5e8", null, 150000000],
    ["150M", null, 150000000],
    [" 150 M ", null, 150000000],
    ["16.83 M", null, 16830000],
    ["-.5", "mm", -0.5],
    ["2e1", "mm", 20],
    ["0.0e-500", null, 0],
  ])("%s is read", (text, unit, value) => expect(parsed(text, unit)).toBe(value));

  it.each([
    ["150 m", null],
    ["5 k", "mm"],
    ["5 mm", "mm"],
    ["0,5", null],
    ["1e3 M", null],
    ["1e999", null],
    ["1e-500", null], // not 0
    ["", null],
    ["e5", null],
  ])("%s (unit %s) is refused", (text, unit) => expect(parsed(text, unit)).toBeNull());
});

describe("a cut in words", () => {
  it("says every digit it applies", () => {
    expect(precisely(150000000, null)).toBe("150 M");
    expect(precisely(0.49837, null)).toBe("0.49837");
    expect(precisely(123456789, null)).toBe("123456789");
    expect(precisely(5.1, "mm")).toBe("5.1 mm");
  });

  it("names its quantity and its unit", () => {
    const of = (key: string, each: Cut) => {
      const quantity = quantities.find((q) => q.key === key);
      if (!quantity) throw new Error(key);
      return cutText(quantity, each, unitsOf(quantity, results.trials)[0] ?? null);
    };
    expect(of(a, { low: 300, high: null })).toBe("a ≥ 300 mm");
    expect(of(a, { low: null, high: 400 })).toBe("a ≤ 400 mm");
    expect(of(a, { low: 300, high: 400 })).toBe("a 300 to 400 mm");
    expect(of(a, { low: 300, high: 300 })).toBe("a = 300 mm");
    expect(of(a, { low: 10000, high: 20000 })).toBe("a 10000 to 20000 mm"); // no 10 k of mm
    expect(of(radius, { choices: new Set([300, 500]) })).toBe("radius: 300, 500");
  });

  it("tells an objective from a parameter of the same title, and only then", () => {
    const alike = structuredClone(synthetic);
    Object.assign(alike.study.optimization.objectives[0] ?? {}, { title: "Radius" });
    Object.assign(alike.study.problem.definition.parameters.radius, { title: "Radius" });
    const study = readResults(alike);
    const found = quantitiesOf(study);
    expect(found.map((q) => q.apart)).toEqual([
      "Radius (objective)",
      "b",
      "Radius (parameter)",
      "Trial",
    ]);
    expect(found.map((q) => q.called)).toEqual(["Radius", "b", "Radius", "Trial"]); // as k4opt does
    const texts = [a, radius].map((key) => {
      const filter = cut([key, { low: 250, high: 390 }]);
      return filterText(filter, found, study.trials, new Set());
    });
    expect(texts).toEqual([
      "0 of 8 trials match: Radius (objective) 250 to 390 mm",
      "0 of 8 trials match: Radius (parameter) 250 to 390",
    ]);
  });

  it("goes with an image, which stands alone", () => {
    const filter: Filter = {
      ...cut([a, { low: null, high: 400 }], [b, { low: 0.003, high: null }]),
      without: new Set(["none", "infeasible"]),
    };
    const matching = new Set([0, 7]);
    expect(filterText(filter, quantities, results.trials, matching)).toBe(
      "2 of 8 trials match: a ≤ 400 mm; b ≥ 0.003 1/mm; without infeasible, no result",
    );
  });
});
