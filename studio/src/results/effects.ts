// The averages of a study's parameters, which k4opt made (k4opt/optimization/effects.py): how an
// objective changes with one or two of them, whatever the others are. Studio reads and draws them; it
// makes none itself.
//
// They are checked against the study they are shown with, so that none is drawn of a parameter,
// objective or value that is not its own.

import type { Scalar } from "./format";
import type { Levels } from "./levels";
import {
  type Domain,
  type Fact,
  type Fields,
  fields,
  finite,
  list,
  optional,
  type Parameter,
  ReadError,
  type Results,
  scalar,
  text,
} from "./read";

const FORMAT = "k4opt.effects/1";

/** How far the trials support an average: well, weakly, not at all (none is near), or they were
 * invalid there. */
export type Support = "s" | "w" | "n" | "x";

/** The averages at each value of one parameter, or at each pair of values of two, row by row: the first
 * parameter counts the rows. */
export interface Average {
  parameters: string[];
  grids: Scalar[][];
  /** `null` where there is nothing to show: not supported, or known to be invalid. */
  mean: (number | null)[];
  support: Support[];
  /** Of one parameter: where the objective is at each value for the middle 68% of the settings of the
   * others, or more of them if few were measured. `null` where too few trials support it; missing in
   * averages made before k4opt had it. */
  band?: Band[];
}

export type Band = readonly [low: number, high: number] | null;

const STATUSES = ["exact", "predicted", "limited", "measured"] as const;
export type Status = (typeof STATUSES)[number];

/** What k4opt has to say of one objective. */
export interface Effect {
  label: string;
  status: Status;
  /** Why there are measurements only. */
  reason: string | null;
  /** The different settings that were measured, and how many of them the model was fitted to. */
  configurations: number;
  used: number;
  /** The trials that count for nothing here, by how they ended. */
  leftOut: [outcome: string, trials: number][];
  /** The parameters that had one value in every trial. */
  held: Map<string, Scalar>;
  skill: number | null;
  /** The share of the averages the trials support well. */
  supported: number | null;
  averages: Average[];
}

export interface Effects {
  /** By the id of the study, then by the label of the objective. */
  studies: ReadonlyMap<string, ReadonlyMap<string, Effect>>;
  /** What made them, and by which rules, a row per fact. */
  madeWith: Fact[];
  settings: Fact[];
}

/** What a page has of the averages of the study it shows. */
export type Averages =
  /** `newer` leads to those made of the study since, if there are any. */
  | { state: "there"; effects: Effects; newer: string | null }
  | { state: "loading" }
  /** None are shown, and why. */
  | { state: "none"; said: string };

/** Those a file of the reader's own holds. */
export function averagesIn({ effects }: Results, levels: Levels): Averages {
  if (effects === null)
    return {
      state: "none",
      said: "No averages in this file. Export the study again with scikit-learn installed and without --no-effects.",
    };
  try {
    return { state: "there", effects: readEffects(effects, levels), newer: null };
  } catch (error) {
    return refused(error);
  }
}

/** What is said of averages that cannot be shown for `error`. */
export function refused(error: unknown): Averages {
  if (!(error instanceof ReadError)) throw error;
  return { state: "none", said: `Averages not shown: ${error.message}.` };
}

const wrong = (where: string, problem: string) => new ReadError(`${where} ${problem}`);

/** The averages `data` holds for the studies of `levels`. */
export function readEffects(data: unknown, levels: Levels): Effects {
  const held = fields(data, "the averages");
  const studies = new Map<string, ReadonlyMap<string, Effect>>();
  for (const entry of list(held.studies, "the averages' studies")) {
    const study = fields(entry, "a study of the averages");
    const id = text(study.id, "a study's id");
    const results = levels.get(id)?.results;
    if (results === undefined || studies.has(id))
      throw wrong(`the averages of the study ${id}`, "are of no study here, or there twice");
    const searched = new Map(
      results.parameters.filter((p) => p.role === "searched").map((p) => [p.name, p]),
    );
    const effects = new Map<string, Effect>();
    for (const each of list(study.objectives, `the averages' objectives of ${id}`)) {
      const effect = effectOf(each, searched);
      if (!results.objectives.some((o) => o.label === effect.label) || effects.has(effect.label))
        throw wrong(`the averages of ${effect.label}`, "are of no objective here, or there twice");
      effects.set(effect.label, effect);
    }
    studies.set(id, effects);
  }
  return {
    studies,
    madeWith: factsOf(fields(held.made_with, "the averages' made_with")),
    settings: factsOf(fields(held.settings, "the averages' settings")),
  };
}

/** The averages of a published file, made of the snapshot with the checksum `snapshot`. */
export function readPublished(data: unknown, snapshot: string, levels: Levels): Effects {
  const held = fields(data, "the averages");
  if (held.format !== FORMAT) throw wrong("the averages", "have a format Studio does not read");
  if (!text(held.snapshot, "the averages' snapshot").startsWith(snapshot))
    throw wrong("the averages", "are of another version of the study");
  return readEffects(data, levels);
}

function effectOf(value: unknown, searched: ReadonlyMap<string, Parameter>): Effect {
  const held = fields(value, "an objective of the averages");
  const label = text(held.label, "an objective's label");
  const at = `the averages of ${label}`;
  const status = STATUSES.find((each) => each === held.status);
  if (status === undefined) throw wrong(at, "have a status Studio does not know");
  const averages = [
    ...list(held.one, `${at} by one parameter`).map((entry) => {
      const { parameter, grid, ...rest } = fields(entry, at);
      const average = averageOf([parameter], [grid], rest, searched, at);
      const band = bandOf(rest, average.support, status, at);
      return band === null ? average : { ...average, band };
    }),
    ...list(held.two, `${at} by two parameters`).map((entry) => {
      const { parameters, grids, ...rest } = fields(entry, at);
      if (list(parameters, at).length !== 2) throw wrong(at, "do not say by which parameters");
      if ("low" in rest || "high" in rest) throw wrong(at, "have a band for two parameters");
      return averageOf(list(parameters, at), list(grids, at), rest, searched, at);
    }),
  ];
  if (new Set(averages.map((a) => keyOf(a.parameters))).size !== averages.length)
    throw wrong(at, "are there twice for the same parameters");
  if ((status === "measured") !== (averages.length === 0))
    throw wrong(at, "are missing, or there without a reason");
  const never = Object.entries(fields(held.held, `${at}'s held`));
  if (
    never.some(([name]) => !searched.has(name) || averages.some((a) => a.parameters.includes(name)))
  )
    throw wrong(at, "contradict themselves on which parameters varied");
  return {
    label,
    status,
    reason: optional(held.reason, `${at}'s reason`, text),
    configurations: finite(held.configurations, `${at}'s configurations`),
    used: finite(held.used, `${at}'s used`),
    leftOut: Object.entries(fields(held.left_out, `${at}'s left_out`)).map(([outcome, n]) => [
      outcome,
      finite(n, `${at}'s ${outcome}`),
    ]),
    held: new Map(never.map(([name, v]) => [name, scalar(v, at)])),
    skill: optional(held.skill, `${at}'s skill`, finite),
    supported: optional(held.supported, `${at}'s supported`, finite),
    averages,
  };
}

/** What the average by `parameters` is found by, whichever of two is named first. */
export const keyOf = (parameters: string[]) => JSON.stringify([...parameters].sort());

function averageOf(
  names: unknown[],
  grids: unknown[],
  rest: Fields,
  searched: ReadonlyMap<string, Parameter>,
  at: string,
): Average {
  const parameters = names.map((name) => text(name, at));
  if (new Set(parameters).size !== names.length || grids.length !== names.length)
    throw wrong(at, "do not say by which parameters");
  const read = parameters.map((name, index) => {
    const reach = searched.get(name)?.reach ?? null;
    if (reach === null) throw wrong(at, `are by ${name}, which the study does not search`);
    return gridOf(grids[index], reach, `${at} by ${name}`);
  });
  const support = [...text(rest.support, `${at}'s support`)];
  const mean = list(rest.mean, `${at}'s mean`).map((v) => optional(v, `${at}'s mean`, finite));
  const size = read.reduce((all, grid) => all * grid.length, 1);
  if (mean.length !== size || support.length !== size)
    throw wrong(at, "do not have a value for each setting");
  if (support.some((s, i) => !"swnx".includes(s) || "nx".includes(s) !== (mean[i] === null)))
    throw wrong(at, "do not say which of them the trials support");
  return { parameters, grids: read, mean, support: support as Support[] };
}

/** The band of a curve, as k4opt makes it: with two ends where the trials support the average well, and
 * nowhere else; none at all from limited evidence. */
function bandOf(rest: Fields, support: Support[], status: Status, at: string): Band[] | null {
  if (!("low" in rest || "high" in rest)) return null;
  const [low = [], high = []] = [rest.low, rest.high].map((ends) =>
    list(ends, `${at}'s band`).map((v) => optional(v, `${at}'s band`, finite)),
  );
  if (low.length !== support.length || high.length !== support.length)
    throw wrong(at, "do not have a band for each setting");
  return support.map((state, i) => {
    const [from, to] = [low[i] ?? null, high[i] ?? null];
    if ((from !== null || to !== null) !== (state === "s" && status !== "limited"))
      throw wrong(at, "do not have a band where the trials support them, and only there");
    if (from === null && to === null) return null;
    if (from === null || to === null || from > to) throw wrong(at, "have a band without two ends");
    return [from, to];
  });
}

/** The values `value` lists, each one the study searches, and those of a range in their order. */
function gridOf(value: unknown, reach: Domain, where: string): Scalar[] {
  const grid = list(value, where).map((v) => scalar(v, where));
  // the last of many steps from one end may miss the other by a rounding
  const near = "low" in reach ? 1e-9 * (reach.high - reach.low) : 0;
  const listed = "values" in reach ? new Set(reach.values) : null;
  const isIn = (v: Scalar, at: number) =>
    "values" in reach
      ? listed?.has(v)
      : typeof v === "number" &&
        v >= reach.low - near &&
        v <= reach.high + near &&
        (at === 0 || v > Number(grid[at - 1]));
  if (grid.length === 0 || !grid.every(isIn) || new Set(grid).size !== grid.length)
    throw wrong(where, "are at values the study does not search");
  return grid;
}

/** `held` as rows to read: what a fact is called, and what it says. */
function factsOf(held: Fields): Fact[] {
  return Object.entries(held).flatMap(([key, value]): Fact[] => {
    const name = key.replaceAll("_", " ");
    if (value === null) return [{ name, value: "not installed" }];
    if (Array.isArray(value)) return [{ name, value: value.join(" to ") }];
    if (typeof value !== "object") return [{ name, value: String(value) }];
    const { sha256 } = value as Fields; // of k4opt's own code
    return typeof sha256 === "string" ? [{ name, digest: sha256 }] : [];
  });
}
