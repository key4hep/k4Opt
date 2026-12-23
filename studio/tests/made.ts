// A study with made-up numbers and all there is to see of the effects of its parameters: a range, whole
// numbers, listed values and names, trials that were invalid, and averages well supported, weakly, not
// at all, and invalid.

import grid from "./fixtures/grid.json" with { type: "json" };

// biome-ignore lint/suspicious/noExplicitAny: a test changes any part of an export
type Any = any;

const LISTED = [1.4, 1.9, 2.6];
const NAMES = ["W", "Pb", "Cu"];
const DOMAINS = {
  size: { range: [0, 20] },
  layers: { range: [10, 40] },
  thickness: { values: LISTED },
  material: { values: NAMES },
};
const GRIDS: Record<string, (string | number)[]> = {
  size: [2.5, 7.5, 12.5, 17.5],
  layers: [10, 20, 30, 40],
  thickness: LISTED,
  material: NAMES,
};
export const LABEL = "pi0_50gev/pi0/reconstruction/pi0.resolved";

/** The states of `n` averages, each of them there if there are enough. */
const states = (n: number) =>
  Array.from({ length: n }, (_, i) => "sswswsnx"[i % 8] as string).join("");
const shown = (support: string, value: (i: number) => number) =>
  [...support].map((state, i) => ("nx".includes(state) ? null : value(i)));

export function averages(id: string, status = "predicted") {
  const names = Object.keys(GRIDS);
  const of = (name: string) => [...(GRIDS[name] ?? [])];
  const objective = {
    label: LABEL,
    direction: "maximize",
    left_out: { invalid: 4 },
    status,
    reason: null,
    configurations: 36,
    used: 36,
    held: {},
    skill: 0.81,
    supported: 0.5,
    one: names.map((parameter) => {
      const support = states(of(parameter).length);
      // flat for all but the first parameter
      const mean = shown(support, (i) => 0.4 + (parameter === "size" ? 0.12 * i : 0.001 * i));
      // a band where the trials support it well
      const ends = (way: number) =>
        mean.map((v, i) =>
          v === null || support[i] !== "s" || status !== "predicted" ? null : v + way * 0.05,
        );
      return { parameter, grid: of(parameter), mean, low: ends(-1), high: ends(2), support };
    }),
    two: names.flatMap((up, at) =>
      names.slice(0, at).map((across) => {
        const support = states(of(across).length * of(up).length);
        const mean = shown(support, (i) => 0.2 + 0.03 * i);
        return { parameters: [across, up], grids: [of(across), of(up)], mean, support };
      }),
    ),
  };
  return {
    made_with: { k4opt: "0.1.0", code: { sha256: "ab".repeat(32) }, "scikit-learn": "1.9.0" },
    settings: { model: "Gaussian process, squared exponential", starts: 2, nearby: 0.125 },
    studies: [{ id, level: 0, objectives: [objective] }],
  };
}

/** The export of the study, with `effects` or without. */
export function made(effects: Any = averages(grid.study.id)): Any {
  const data: Any = structuredClone(grid);
  const { definition } = data.study.problem;
  const kinds: Record<string, string> = { layers: "integer", material: "categorical" };
  definition.parameters = Object.fromEntries(
    Object.keys(DOMAINS).map((name) => [
      name,
      {
        title: `The ${name}`,
        type: kinds[name] ?? "continuous",
        unit: name === "size" ? "mm" : undefined,
      },
    ]),
  );
  data.study.scope.searched = Object.keys(DOMAINS);
  data.study.optimization.parameters = DOMAINS;
  data.study.optimization.objectives = data.study.optimization.objectives.slice(0, 1);
  const [first] = data.trials;
  data.trials = Array.from({ length: 40 }, (_, number) => {
    const trial = structuredClone(first);
    const part = (step: number) => ((number * step) % 40) / 40; // each value once, in an order of its own
    trial.number = number;
    trial.candidate = {
      size: 20 * part(7),
      layers: 10 + Math.round(30 * part(11)),
      thickness: LISTED[number % 3],
      material: NAMES[Math.floor(number / 3) % 3],
    };
    if (number % 10 === 9) {
      Object.assign(trial, { status: "invalid", outcome: "invalid", assessment: null });
      return trial;
    }
    trial.assessment.objectives = trial.assessment.objectives.slice(0, 1);
    trial.assessment.objectives[0].value = 0.2 + 0.6 * part(7);
    return trial;
  });
  data.outcomes = { feasible: 36, invalid: 4 };
  data.map = undefined;
  if (effects !== null) data.effects = effects;
  return data;
}
