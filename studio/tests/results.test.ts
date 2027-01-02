import { readFileSync } from "node:fs";
import { describe, expect, it, vi } from "vitest";
import { columnsOf, sorted } from "../src/results/columns";
import { duration, number, parameterText, type Scalar, when } from "../src/results/format";
import { tuning } from "../src/results/levels";
import { measured, titled } from "../src/results/names";
import {
  parseResults,
  type Results,
  readResults,
  shortName,
  stagesOf,
  type Trial,
  trialOf,
  trialRef,
} from "../src/results/read";
import expected from "./expected.json";
import nestedStudy from "./fixtures/nested.json";
import quickstart from "./fixtures/quickstart.json";
import synthetic from "./fixtures/synthetic.json";

// biome-ignore lint/suspicious/noExplicitAny: a test changes any part of an export
type Any = any;
const copy = (): Any => structuredClone(synthetic);

describe("values read as k4opt words them", () => {
  it.each(expected.numbers as [Scalar, string | null, number | null, string][])(
    "%s in %s ± %s",
    (value, unit, uncertainty, text) => expect(number(value, unit, uncertainty)).toBe(text),
  );
  it.each(expected.choices as [Scalar, string][])("the choice %s", (value, text) =>
    expect(parameterText({ isCategorical: true, unit: null }, value)).toBe(text),
  );
  it.each(expected.durations as [number, string][])("%s seconds", (seconds, text) =>
    expect(duration(seconds)).toBe(text),
  );
  it.each(expected.times as [string, string][])("%s", (iso, text) => expect(when(iso)).toBe(text));
});

/** A nested study and those within it, each beside what k4opt makes of it. */
function everyLevel(results: Results, study: Any): [string, Results, Any][] {
  const name = ["nested", ...results.scope.path].join(" › ");
  return [
    [name, results, study],
    ...results.trials.flatMap(({ inner }, at) =>
      inner === null ? [] : everyLevel(inner, study.trials[at].inner),
    ),
  ];
}

describe.each([
  ["quickstart", quickstart, expected.studies.quickstart],
  ["synthetic", synthetic, expected.studies.synthetic],
  ...everyLevel(readResults(nestedStudy), expected.studies.nested),
] as [string, unknown, Any][])("the export of %s", (_, data, study) => {
  const results = data instanceof Object && "scope" in data ? (data as Results) : readResults(data);

  it("is the study k4opt reads", () => {
    expect([results.id, results.name, when(results.created)]).toEqual([
      study.id,
      study.name,
      study.created,
    ]);
    expect(results.trials.map((t) => t.number)).toEqual(study.trials.map((t: Any) => t.number));
    const { parent, path } = results.scope;
    expect([parent && { study: parent[0], trial: parent[1] }, path]).toEqual([
      study.parent,
      study.path,
    ]);
  });

  it("links each trial to the study that tuned it, and to the trial it selected", () => {
    for (const [index, { inner, selected }] of results.trials.entries()) {
      const held = study.trials[index];
      expect(inner?.id).toBe(held.inner?.id);
      expect(selected && { study: selected[0], trial: selected[1] }).toEqual(held.selected);
    }
  });

  it("holds every value, unit, uncertainty and judgment of every trial", () => {
    for (const [index, trial] of results.trials.entries()) {
      const held = study.trials[index];
      expect([trial.outcome, trial.pareto, trial.message]).toEqual([
        held.outcome,
        held.pareto,
        held.message,
      ]);
      const parameters = results.parameters.flatMap((p) => {
        const value = trial.candidate.get(p.name);
        return value === undefined ? [] : [[p.called, parameterText(p, value)]];
      });
      expect(Object.fromEntries(parameters)).toEqual(held.parameters);
      const objectives = results.objectives.flatMap((o) => {
        const m = trial.objectives.get(o.label);
        if (!m) return [];
        const { value, uncertainty, unit } = m;
        return [[o.called, { text: number(value, unit, uncertainty), value, uncertainty, unit }]];
      });
      expect(Object.fromEntries(objectives)).toEqual(held.objectives);
      expect(
        trial.limits.map((l) => ({
          constraint: l.called,
          bound: l.bound,
          limit: number(l.limit, l.unit),
          value: l.value === null ? null : number(l.value, l.unit),
          satisfied: l.satisfied,
        })),
      ).toEqual(held.limits);
      expect(trial.seconds === null ? null : duration(trial.seconds)).toBe(held.time);
      const stages = stagesOf(trial).map(({ label, seconds }) => [label, duration(seconds)]);
      expect(Object.fromEntries(stages)).toEqual(held.stages);
    }
  });
});

describe("what was measured beside the objectives", () => {
  const measurement = (name: string) => ({
    name,
    measurement: "test.trade_off",
    metric: name.split("/").at(-1),
    at: {},
    unit: "mm",
    status: "valid",
    value: 2,
    uncertainty: 0.5,
  });

  it("is listed, but not what the study judges by", () => {
    const data = copy();
    const names = ["width", "width_at_10gev", "lost"].map((m) => `test.trade_off/${m}`);
    data.candidates[0].measured.push(...names.map(measurement));
    const [trial, next] = readResults(data).trials;
    expect(trial?.others.map(({ called }) => called)).toEqual(["width", "width_at_10gev", "lost"]);
    expect(trial?.others[0]).toMatchObject({ value: 2, unit: "mm", uncertainty: 0.5 });
    expect(next?.others).toEqual([]); // each trial has its own
    expect(trial?.limits[0]).toMatchObject({ value: 300, uncertainty: 12.5 });
  });

  it("shows the end of a limit with both ends that is missed, or the nearer one", () => {
    const data = copy();
    const [trial] = data.candidates;
    Object.assign(trial.limits[0], { value: 0.8, min: 0.9, max: 1.1 });
    expect(readResults(data).trials[0]?.limits[0]).toMatchObject({ bound: "min", limit: 0.9 });
    Object.assign(trial.limits[0], { value: 1.05 });
    expect(readResults(data).trials[0]?.limits[0]).toMatchObject({ bound: "max", limit: 1.1 });
  });

  it("keeps what a trial measured that was not judged, and how the measurement ended", () => {
    const data = copy();
    const [trial] = data.candidates;
    Object.assign(trial, { outcome: "invalid", objectives: [] });
    for (const limit of trial.limits) limit.value = null;
    for (const each of trial.measured) each.status = "invalid";
    const [read, next] = readResults(data).trials;
    expect(read?.objectives.size).toBe(0);
    expect(read?.others.map(({ label, status }) => [label, status])).toEqual([
      ["test.trade_off/a", "invalid"],
      ["test.trade_off/b", "invalid"],
    ]);
    expect(read?.limits[0]?.label).toBe("test.trade_off/a");
    expect(next?.others).toEqual([]); // judged
  });

  it("names it in full where two samples measure the same", () => {
    const data: Any = structuredClone(quickstart);
    data.candidates[0].measured.push(
      measurement("gamma_10gev/calo.photon/width"),
      measurement("gamma_50gev/calo.photon/width"),
    );
    const names = readResults(data).trials[0]?.others.map(({ called }) => called);
    expect(names?.filter((name) => name.endsWith("width"))).toEqual([
      "gamma_10gev/calo.photon/width",
      "gamma_50gev/calo.photon/width",
    ]);
  });
});

describe("the title of an objective", () => {
  it("calls the objective by it, and its values wherever they are shown", () => {
    const data = copy();
    data.objectives[0].title = "Width of the shower";
    const results = readResults(data);
    expect(results.objectives.map(({ called }) => called)).toEqual(["Width of the shower", "b"]);
    expect(results.trials[0]?.limits[0]).toMatchObject({
      label: "test.trade_off/a",
      called: "Width of the shower",
    });
  });
});

describe("a file that is no export Studio reads", () => {
  const refused = (change: (data: Any) => void) => {
    const data = copy();
    change(data);
    return () => parseResults(JSON.stringify(data));
  };

  it.each([
    ["is cut short", () => parseResults('{"format": "k4opt'), /not JSON, or is cut short/],
    ["is another file", () => parseResults("[1]"), /not an object/],
    ["is other JSON", () => parseResults('{"a": 1}'), /not results.json of a k4opt study/],
    [
      "has another version",
      refused((d) => {
        d.format = "k4opt.results/2";
      }),
      /has the format k4opt.results\/2; this version of Studio reads k4opt.results\/1$/,
    ],
    [
      "lacks its candidates",
      refused((d) => {
        delete d.candidates;
      }),
      /candidates is missing or is not a list/,
    ],
    [
      "has two trials of one number",
      refused((d) => {
        d.candidates[1].number = 0;
      }),
      /two candidates of one number/,
    ],
    [
      "has text for a value",
      refused((d) => {
        d.candidates[0].objectives[0].value = "300";
      }),
      /candidate 0's test.trade_off\/a is missing or is not a number/,
    ],
  ])("is refused when it %s", (_, read, message) => expect(read).toThrow(message));
});

describe("what a trial may lack", () => {
  const results = readResults(synthetic);
  const a = results.objectives[0]?.label ?? "";
  const of = (trial: number) => trialOf(results, [results.id, trial])?.objectives.get(a);

  it("tells an uncertainty of zero from none, and either from no measurement", () => {
    expect(of(0)?.uncertainty).toBe(12.5);
    expect(of(1)?.uncertainty).toBe(0);
    expect(of(4)).toMatchObject({ value: 350, uncertainty: null });
    expect(of(3)).toBeUndefined();
  });
});

describe("the identity of a trial", () => {
  const results = readResults(synthetic);
  it("is the study and the number, never a place in a list", () => {
    const shuffled: Results = { ...results, trials: [...results.trials].reverse() };
    expect(trialOf(shuffled, [results.id, 2])?.number).toBe(2);
    expect(trialOf(results, ["another study", 2])).toBeNull();
    expect(trialOf(results, [results.id, 99])).toBeNull();
  });
  it.each([null, 3, ["x"], ["x", true], ["x", "3"], ["x", 1.5], [3, "x"], ["x", 1, 2]])(
    "is not read from %j",
    (value) => expect(trialRef(value)).toBeNull(),
  );
});

describe("the table", () => {
  const results = readResults(synthetic);
  const columns = columnsOf(results);
  const order = (key: string, descending = false) => {
    const column = columns.find((c) => c.heading === key);
    if (!column) throw new Error(key);
    return sorted(results.trials, column, descending).map((t) => t.number);
  };
  it("sorts by value, the trials without one last in both directions", () => {
    expect(order("a")).toEqual([6, 0, 4, 7, 5, 1, 2, 3]);
    expect(order("a", true)).toEqual([1, 5, 7, 4, 0, 6, 2, 3]);
    expect(order("Trial", true)).toEqual([7, 6, 5, 4, 3, 2, 1, 0]);
  });
  it("says the unit in the heading, and a missing value with a dash", () => {
    const a = columns.find((c) => c.heading === "a");
    expect(a?.unit).toBe("mm");
    expect(results.trials.slice(0, 5).map((t) => a?.text(t))).toEqual([
      "300 ± 12",
      "500 ± 0",
      "—",
      "—",
      "350",
    ]);
  });
});

describe("values of one objective in several units", () => {
  const withUnits = (...units: (string | null)[]) => {
    const data = copy();
    for (const [trial, unit] of units.entries()) {
      const [a] = data.candidates[[0, 1, 4, 5][trial] as number].objectives;
      a.unit = unit;
    }
    data.candidates = [0, 1, 4, 5].map((n) => data.candidates[n]);
    const results = readResults(data);
    const column = columnsOf(results).find((c) => c.heading === "a");
    if (!column) throw new Error("no column");
    return { column, results, texts: results.trials.map(column.text) };
  };
  it("keep every digit, and each its own unit", () => {
    const { column, texts } = withUnits("mm", null, "mm", "cm");
    expect(column.unit).toBeNull();
    expect(texts).toEqual(["300 ± 12 mm", "500 ± 0", "350 mm", "450 cm"]);
    // one unit, and values without any: nothing is cut from those
    const { column: mixed, texts: each } = withUnits("mrad", null, "mrad", null);
    expect(mixed.unit).toBeNull();
    expect(each).toEqual(["300 ± 12 mrad", "500 ± 0", "350 mrad", "450"]);
  });
  it("are sorted unit by unit, never across units", () => {
    const { column, results } = withUnits("mm", null, "mm", "cm");
    const order = (descending: boolean) =>
      sorted(results.trials, column, descending).map((t) => column.text(t));
    expect(order(false)).toEqual(["500 ± 0", "450 cm", "300 ± 12 mm", "350 mm"]);
    expect(order(true)).toEqual(["500 ± 0", "450 cm", "350 mm", "300 ± 12 mm"]);
  });
  it("keep a value whose words end as a missing unit would", () => {
    const data = copy();
    data.parameters[0].unit = "1";
    data.candidates[0].values.radius = "is null";
    const results = readResults(data);
    const column = columnsOf(results).find((each) => each.heading === "radius");
    expect(column?.text(results.trials[0] as Trial)).toBe("is null");
  });
  it("say no unit once, whether it is recorded as 1 or not at all", () => {
    const { column, texts } = withUnits("1", null, "1", null);
    expect([column.unit, column.group]).toEqual([null, undefined]);
    expect(texts).toEqual(["300 ± 12", "500 ± 0", "350", "450"]);
  });
});

/** The synthetic study as the outer level of a nested one: `threshold` is tuned for each `radius`,
 * and `field` is fixed. */
const nested = (): Any => {
  const data = copy();
  const blank = { title: null, unit: null, kind: "number", values: null, range: null, value: null };
  data.parameters.push(
    { ...blank, name: "threshold", role: "tuned", level: 1, values: [0.1, 0.5] },
    { ...blank, name: "field", role: "fixed", level: null, unit: "T", value: 2 },
  );
  for (const trial of data.candidates) {
    Object.assign(trial.values, { threshold: 0.1, field: 2 }); // the same by chance
    trial.inner = { ...copy(), candidates: copy().candidates.slice(0, 2) };
    trial.selected = 0;
  }
  return data;
};

describe("a nested study", () => {
  const roles = (results: Results) =>
    results.parameters.map((p) => [p.name, p.role, p.domain, p.held]);

  it("tells what it searches, what is tuned below it, and what is fixed", () => {
    expect(roles(readResults(nested()))).toEqual([
      ["radius", "searched", "8 values", null],
      ["threshold", "tuned", "0.1, 0.5", null],
      ["field", "fixed", null, 2],
    ]);
  });

  it("knows the level of an inner search: what was searched above it is fixed in it", () => {
    const inner = readResults(nested()).trials[0]?.inner as Results;
    expect(roles(inner)).toEqual([
      ["radius", "fixed", null, 300],
      ["threshold", "searched", "0.1, 0.5", null],
      ["field", "fixed", null, 2],
    ]);
  });

  const told = (change: object) => {
    const data = nested();
    Object.assign(data.candidates[0], change);
    const results = readResults(data);
    return tuning(results, results.trials[0] as Trial);
  };
  it.each([
    [
      "without an inner trial that can be used",
      { selected: null },
      "2 settings tried. None of them could be used.",
    ],
    [
      "selected and evaluated again",
      {},
      "2 settings tried. The best (trial 0 of them) is used here. It was then evaluated on independent events, so the result above can differ from the one it was chosen by.",
    ],
    [
      "without an inner search",
      { inner: null, selected: null },
      "No settings are recorded as tried for this trial.",
    ],
  ])("says how far a trial got: %s", (_, change, words) => expect(told(change)).toBe(words));

  it("says that evaluating the selected values on independent events failed", () => {
    const results = readResults(nested()); // trial 3 is the failed one
    expect(tuning(results, results.trials[3] as Trial)).toMatch(
      /on independent events ended as failed\.$/,
    );
  });

  it("says nothing of it where there is no level below", () => {
    const results = readResults(copy());
    expect(tuning(results, results.trials[0] as Trial)).toBeNull();
  });

  it("says in which inner search something is missing", () => {
    const data = structuredClone(nestedStudy) as Any;
    delete data.candidates[1].inner.candidates[0].inner.outcomes;
    expect(() => readResults(data)).toThrow(
      "candidate 1's inner search: candidate 0's inner search: outcomes is missing",
    );
  });
});

it("reads a parameter named as something every object of JavaScript has", () => {
  const source = JSON.stringify(copy()).replaceAll('"radius"', '"constructor"');
  const [parameter] = parseResults(source).parameters;
  expect(parameter).toMatchObject({ name: "constructor", role: "searched", domain: "8 values" });
  const without = JSON.parse(source);
  without.parameters[0].values = null;
  expect(readResults(without).parameters[0]).toMatchObject({ domain: null, held: null });
});

it("says whether a fixed class is measuring the results again", () => {
  const data = copy();
  expect(readResults(data).isMeasuredAgain).toBe(false);
  data.study.measuring_again = true;
  expect(readResults(data).isMeasuredAgain).toBe(true);
});

describe("whole numbers JavaScript cannot hold", () => {
  const seeded = (seed: string) => JSON.stringify(copy()).replace(/"seed":null/, `"seed":${seed}`);
  const seedOf = (results: Results) =>
    results.provenance.find((fact) => fact.name === "Seed")?.value;

  it("leave a seed as it was recorded, digit by digit", () => {
    for (const seed of ["7", "9007199254740993", "340282366920938463463374607431768211455"])
      expect(seedOf(parseResults(seeded(seed)))).toBe(seed);
  });
  it("are refused as a measured value, which would be shown altered", () => {
    const source = JSON.stringify(copy()).replace('"value":300', '"value":9007199254740993');
    expect(() => parseResults(source)).toThrow(/a is a whole number too large for this browser/);
  });
  it("are not shown altered by a browser that does not say how a number is written", () => {
    const parse = JSON.parse;
    vi.spyOn(JSON, "parse").mockImplementation((source, reviver) =>
      parse(source, reviver && ((key, value) => reviver.call({}, key, value))),
    );
    const source = JSON.stringify(copy()).replace('"value":300', '"value":9007199254740993');
    expect(() => parseResults(source)).toThrow(/a is a whole number too large for this browser/);
    expect(seedOf(parseResults(seeded("9007199254740993")))).toMatch(/^too large for this browser/);
    vi.restoreAllMocks();
  });
  it("are told from a large measurement, which is no whole number but a rounded one", () => {
    const source = JSON.stringify(copy()).replace('"value":300', '"value":1e+17');
    expect(() => parseResults(source)).not.toThrow();
  });
});

it("says the values a study searches with every digit", () => {
  const data = copy();
  data.parameters[0].values = [10001, 10002];
  expect(readResults(data).parameters[0]?.domain).toBe("10001, 10002");
});

it("reads a study whose results write null for what it has none of", () => {
  const data = copy();
  Object.assign(data.study, { confirm: null, title: null, detector: null });
  expect(readResults(data)).toMatchObject({
    strategy: "grid",
    title: null,
    detector: "no detector",
  });
});

describe("the events of a trial", () => {
  const events = (counts: Record<string, number>) => {
    const data = copy();
    data.study.events = counts;
    return readResults(data).events;
  };
  it("are listed, or told at once where many samples have as many", () => {
    expect(events({ a: 1, b: 1, c: 1 })).toBe("1 event of each of 3 samples");
    expect(readResults(quickstart).events).toBe("50 × gamma_10gev");
    expect(events({ a: 5, b: 7 })).toBe("5 × a, 7 × b");
    expect(events({ a: 5, b: 5, c: 5 })).toBe("5 events of each of 3 samples");
    expect(events({ a: 5, b: 5, c: 6 })).toBe("5 × a, 5 × b, 6 × c");
    expect(events({})).toBe("");
  });
});

describe("names", () => {
  it("calls a study by its recorded name, without the start of its id", () => {
    const results = readResults(quickstart);
    expect([results.name, shortName(results)]).toEqual(["quickstart-c0d5f75f", "quickstart"]);
    expect(shortName({ ...results, name: "scan-2026" })).toBe("scan-2026"); // a name of one's own
  });

  it("never calls two things alike", () => {
    const samples = titled([
      { name: "g10", title: "10 GeV γ" },
      { name: "g50", title: "50 GeV γ" },
    ]);
    const residual = { metric: "r", title: "Residual" };
    const called = measured(
      [
        { label: "g10/e/s/r", sample: "g10", ...residual },
        { label: "g50/e/s/r", sample: "g50", ...residual },
        { label: "e/s/n", sample: null, metric: "n", title: null },
      ],
      samples,
    );
    expect([...called.values()]).toEqual(["Residual · 10 GeV γ", "Residual · 50 GeV γ", "n"]);
    const size = titled([
      { name: "a", title: "Size" },
      { name: "b", title: "Size" },
    ]);
    expect([...size.values()]).toEqual(["Size (a)", "Size (b)"]);
  });
});

it("keeps the network, the address and the browser's storage out of the code that reads a file", () => {
  for (const file of ["read", "levels", "format", "names", "columns"]) {
    const code = readFileSync(new URL(`../src/results/${file}.ts`, import.meta.url), "utf8");
    expect(code).not.toMatch(/fetch|XMLHttpRequest|sendBeacon|localStorage|location|document/);
  }
});
