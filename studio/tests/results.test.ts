import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import quickstart from "../src/examples/quickstart.json";
import { columnsOf, sorted } from "../src/results/columns";
import { duration, number, type Scalar, when } from "../src/results/format";
import { measured, titled } from "../src/results/names";
import {
  parseResults,
  type Results,
  readResults,
  stagesOf,
  trialOf,
  trialRef,
} from "../src/results/read";
import expected from "./expected.json";
import synthetic from "./fixtures/synthetic.json";

// biome-ignore lint/suspicious/noExplicitAny: a test changes any part of an export
type Any = any;
const copy = (): Any => structuredClone(synthetic);

describe("values read as k4opt words them", () => {
  it.each(expected.numbers as [Scalar, string | null, number | null, string][])(
    "%s in %s ± %s",
    (value, unit, uncertainty, text) => expect(number(value, unit, uncertainty)).toBe(text),
  );
  it.each(expected.durations as [number, string][])("%s seconds", (seconds, text) =>
    expect(duration(seconds)).toBe(text),
  );
  it.each(expected.times as [string, string][])("%s", (iso, text) => expect(when(iso)).toBe(text));
});

describe.each([
  ["quickstart", quickstart, expected.studies.quickstart],
  ["synthetic", synthetic, expected.studies.synthetic],
] as [string, unknown, Any][])("the export of %s", (_, data, study) => {
  const results = readResults(data);

  it("is the study k4opt reads", () => {
    expect([results.id, results.name, when(results.created)]).toEqual([
      study.id,
      study.name,
      study.created,
    ]);
    expect(results.trials.map((t) => t.number)).toEqual(study.trials.map((t: Any) => t.number));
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
        return value === undefined ? [] : [[p.called, number(value, p.unit)]];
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
      /has the format k4opt.study-results\/2; this version of Studio reads/,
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
      /trial 0's test.trade_off\/analysis\/a is missing or is not a number/,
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

describe("names", () => {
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
  for (const file of ["read", "format", "names", "columns"]) {
    const code = readFileSync(new URL(`../src/results/${file}.ts`, import.meta.url), "utf8");
    expect(code).not.toMatch(/fetch|XMLHttpRequest|sendBeacon|localStorage|location|document/);
  }
});
