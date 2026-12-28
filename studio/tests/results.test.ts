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
  const measurement = (metric: string) => ({ metric, value: 2, unit: "mm", uncertainty: 0.5 });

  it("is listed with its words, but not what the study judges by", () => {
    const data = copy();
    const { measurements } = data.trials[0].tasks["test.trade_off"];
    measurements.push(measurement("width"), measurement("width_at_10gev"), measurement("lost"));
    data.study.implementations["test.trade_off"].description = {
      title: null,
      summary: null,
      metrics: { width: "The width" },
      diagnostics: { "wid*": "Any width", "width_*": "The width at this energy" }, // the longest
    };
    const [trial, next] = readResults(data).trials;
    expect(trial?.others.map(({ called, about }) => [called, about])).toEqual([
      ["width", "The width"],
      ["width_at_10gev", "The width at this energy"],
      ["lost", null],
    ]);
    expect(trial?.others[0]).toMatchObject({ value: 2, unit: "mm", uncertainty: 0.5 });
    expect(next?.others).toEqual([]); // each trial has its own
    expect(trial?.limits[0]).toMatchObject({ value: 300, uncertainty: 12.5 });
  });

  it("keeps what a trial measured that was not judged, and how the evaluation ended", () => {
    const data = copy();
    const [trial] = data.trials;
    Object.assign(trial, { status: "invalid", outcome: "invalid" });
    trial.assessment.objectives = null;
    for (const limit of trial.assessment.limits)
      Object.assign(limit, { value: null, satisfied: null, margin: null, normalized: null });
    trial.tasks["test.trade_off"].status = "invalid";
    const [read, next] = readResults(data).trials;
    expect(read?.objectives.size).toBe(0);
    expect(read?.others.map(({ label, status }) => [label, status])).toEqual([
      ["test.trade_off/a", "invalid"],
      ["test.trade_off/b", "invalid"],
    ]);
    expect(read?.limits[0]?.label).toBe("test.trade_off/a");
    expect(next?.others).toEqual([]); // judged
  });

  it("says the sample where two samples measure the same", () => {
    const data: Any = structuredClone(quickstart);
    const { tasks } = data.trials[0];
    tasks["gamma_10gev/calo.photon"].measurements.push(measurement("width"));
    tasks["gamma_50gev/calo.photon"] = structuredClone(tasks["gamma_10gev/calo.photon"]);
    const names = readResults(data).trials[0]?.others.map(({ called }) => called);
    expect(names?.filter((name) => name.startsWith("width"))).toEqual([
      expect.stringMatching(/^width · /),
      "width · gamma_50gev",
    ]);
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
    ["is other JSON", () => parseResults('{"a": 1}'), /not the JSON export of a k4opt study/],
    [
      "has another version",
      refused((d) => {
        d.format = "k4opt.study-results/2";
      }),
      /has the format k4opt.study-results\/2; this version of Studio reads k4opt.study-results\/1$/,
    ],
    [
      "lacks its trials",
      refused((d) => {
        delete d.trials;
      }),
      /trials is missing or is not a list/,
    ],
    [
      "has two trials of one number",
      refused((d) => {
        d.trials[1].number = 0;
      }),
      /two trials of one number/,
    ],
    [
      "has text for a value",
      refused((d) => {
        d.trials[0].assessment.objectives[0].value = "300";
      }),
      /trial 0's test.trade_off\/a is missing or is not a number/,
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

  it("reads a trial that still runs, without a record", () => {
    const data = copy();
    Object.assign(data.trials[3], {
      status: "running",
      outcome: "running",
      assessment: null,
      elapsed_seconds: null,
      message: null,
      tasks: {},
      record: null,
    });
    const running = readResults(data).trials[3];
    expect(running).toMatchObject({ outcome: "running", seconds: null, record: null, limits: [] });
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
      const [a] = data.trials[[0, 1, 4, 5][trial] as number].assessment.objectives;
      a.unit = unit;
    }
    data.trials = [0, 1, 4, 5].map((n) => data.trials[n]);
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
    data.study.problem.definition.parameters.radius.unit = "1";
    data.trials[0].candidate.radius = "is null";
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
  const { definition } = data.study.problem;
  definition.parameters.threshold = { type: "continuous" };
  definition.parameters.field = { type: "continuous", unit: "T" };
  data.study.scope.fixed = { field: 2 };
  data.study.optimization.inner = {
    parameters: { threshold: { values: [0.1, 0.5] } },
    objective: data.study.optimization.objectives[0],
    strategy: { name: "grid" },
  };
  for (const trial of data.trials) {
    Object.assign(trial.candidate, { threshold: 0.1, field: 2 }); // the same by chance
    trial.inner = { ...copy(), trials: copy().trials.slice(0, 2) };
    trial.selected = { study: "inner", trial: 0, values: { threshold: 0.1 } };
  }
  return data;
};

describe("a nested study", () => {
  const roles = (data: Any) =>
    readResults(data).parameters.map((p) => [p.name, p.role, p.domain, p.held]);

  it("tells what it searches, what is tuned below it, and what is fixed, by its record", () => {
    expect(roles(nested())).toEqual([
      ["radius", "searched", "8 values", null],
      ["threshold", "tuned", "0.1, 0.5", null],
      ["field", "fixed", null, 2],
    ]);
  });

  it("knows the level of an inner study: what was searched above it is fixed in it", () => {
    const data = nested();
    const scope = { level: 1, searched: ["threshold"], fixed: { field: 2, radius: 300 } };
    Object.assign(data.study.scope, scope);
    expect(roles(data)).toEqual([
      ["radius", "fixed", null, 300],
      ["threshold", "searched", "0.1, 0.5", null],
      ["field", "fixed", null, 2],
    ]);
  });

  const told = (change: object) => {
    const data = nested();
    Object.assign(data.trials[0], change);
    const results = readResults(data);
    return tuning(results, results.trials[0] as Trial);
  };
  const unrecorded = { assessment: null, record: null, tasks: {}, elapsed_seconds: null };
  it.each([
    [
      "still tuned",
      { ...unrecorded, outcome: "running", selected: null },
      "2 settings tried so far. The best is not chosen yet.",
    ],
    [
      "without a feasible inner trial",
      { ...unrecorded, outcome: "unscored", selected: null },
      "2 settings tried, none of them feasible.",
    ],
    [
      "selected, not yet evaluated",
      { ...unrecorded, outcome: "running" },
      "2 settings tried. The best (trial 0 of them) is used here. It is still to be evaluated on independent events.",
    ],
    [
      "selected and evaluated again",
      {},
      "2 settings tried. The best (trial 0 of them) is used here. It was then evaluated on independent events, so the result above can differ from the one it was chosen by.",
    ],
    [
      "stopped by an error before a selection",
      { ...unrecorded, outcome: "error", selected: null },
      "2 settings tried. None was chosen.",
    ],
    [
      "without an inner study, which an interruption may leave",
      { ...unrecorded, outcome: "running", inner: null, selected: null },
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

  it("says in which inner study something is missing", () => {
    const data = structuredClone(nestedStudy) as Any;
    delete data.trials[1].inner.trials[0].inner.outcomes;
    expect(() => readResults(data)).toThrow(
      "trial 1's inner study: trial 0's inner study: outcomes is missing",
    );
  });
});

it("reads a study whose problem also sets values in the geometry", () => {
  const data = copy();
  const file = data.study.problem.definition.geometry;
  data.study.problem.definition.geometry = { file, set: { "constants.Size": "2*mm" } };
  expect(readResults(data).detector).toBe("det_v1");
  expect(readResults(copy()).detector).toBe("det_v1");
});

it("reads a parameter named as something every object of JavaScript has", () => {
  const source = JSON.stringify(copy()).replaceAll('"radius"', '"constructor"');
  const [parameter] = parseResults(source).parameters;
  expect(parameter).toMatchObject({ name: "constructor", role: "searched", domain: "8 values" });
  const without = JSON.parse(source);
  without.study.optimization.parameters = {};
  expect(readResults(without).parameters[0]).toMatchObject({ domain: null, held: null });
});

describe("whole numbers JavaScript cannot hold", () => {
  const seeded = (seed: string) =>
    JSON.stringify(copy()).replace(/"statistics":\{"seed":null/, `"statistics":{"seed":${seed}`);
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
  data.study.optimization.parameters.radius = { values: [10001, 10002] };
  expect(readResults(data).parameters[0]?.domain).toBe("10001, 10002");
});

it("reads a study whose export writes null for what it has none of", () => {
  const data = copy();
  data.study.optimization.inner = null;
  data.study.strategy.sampler = null;
  expect(readResults(data).strategy).toBe("grid");
});

describe("the events of a trial", () => {
  const events = (counts: Record<string, number>) => {
    const data = copy();
    data.study.statistics.events = counts;
    return readResults(data).events;
  };
  it("are listed, or told at once where many samples have as many", () => {
    expect(events({ a: 1, b: 1, c: 1 })).toBe("1 event of each of 3 samples");
    expect(readResults(quickstart).events).toBe("50 × 10 GeV γ");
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
