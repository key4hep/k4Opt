// results.json of a study, which k4opt writes beside its results, read into what Studio shows.
//
// Only the structure is checked here: that every field Studio shows is there and of its kind.
// Whether the values hold up (the identity of the study, the judgment of every trial, the Pareto
// front) is k4opt's to say: StudyResults.from_dict checks it.

import { count, exact, type Scalar, shownUnit } from "./format";
import { distinct } from "./names";

export const FORMAT = "k4opt.results/1";
export const LARGEST = 50 * 1024 * 1024;

/** Which trial of which study: a number alone says too little, every inner study has a trial 0. */
export type TrialRef = readonly [studyId: string, number: number];

/** What a parameter is searched in: the values listed for it, or every one between two. */
export type Domain = { values: Scalar[] } | { low: number; high: number };

export interface Parameter {
  name: string;
  called: string;
  unit: string | null;
  /** Whether its values are names to choose from, not numbers on a scale. */
  isCategorical: boolean;
  /** Whether its values are whole numbers. */
  isInteger: boolean;
  /** Whether this study searches it, a study of a level below tunes it for each trial, or it has
   * one value for every trial (`held`). */
  role: "searched" | "tuned" | "fixed";
  /** The values it is searched or tuned in, in words; none of a fixed one. */
  domain: string | null;
  /** The values themselves. */
  reach: Domain | null;
  held: Scalar | null;
}

export interface Objective {
  label: string;
  called: string;
  direction: string;
}

export interface ObjectiveValue {
  label: string;
  value: number;
  unit: string | null;
  uncertainty: number | null;
}

/** What an evaluator measured, whether or not the study judges by it. */
export interface Measurement extends ObjectiveValue {
  called: string;
  /** What it is in words, from the evaluator's Markdown file. */
  about: string | null;
  /** How the evaluation ended that measured it: one that is `invalid` may keep values too. */
  status: string;
}

export interface Limit {
  label: string;
  called: string;
  bound: string;
  limit: number;
  unit: string | null;
  value: number | null;
  uncertainty: number | null;
  /** By how much the limit is violated; zero or below where it is met. */
  margin: number | null;
  satisfied: boolean | null;
}

export interface Task {
  label: string;
  status: string;
  required: boolean;
  message: string | null;
  seconds: number | null;
  reused: boolean;
  isEvaluation: boolean;
}

export interface Trial {
  number: number;
  outcome: string;
  pareto: boolean;
  recovered: boolean;
  candidate: Map<string, Scalar>;
  objectives: Map<string, ObjectiveValue>;
  limits: Limit[];
  /** What was measured but judged by no objective or limit; all of it, for a trial that was not judged. */
  others: Measurement[];
  seconds: number | null;
  message: string | null;
  tasks: Task[];
  record: { id: string; sha256: string } | null;
  /** The study of the level below that tuned this trial, as far as it got. */
  inner: Results | null;
  /** The trial of that study whose values this one has. */
  selected: TrialRef | null;
  /** The same candidate measured again on new events, once the search ended. */
  confirmed: Confirmed | null;
}

/** A candidate measured again on new events: in which round, how it ended, and what it measured. */
export interface Confirmed {
  round: number;
  outcome: string;
  message: string | null;
  objectives: Map<string, ObjectiveValue>;
  limits: Limit[];
  others: Measurement[];
}

/** Where a study is among the levels of a nested one; an ordinary study is a top one with none below. */
export interface Scope {
  /** How many levels are above it. */
  level: number;
  /** The trial of the study above that it tunes. */
  parent: TrialRef | null;
  /** The numbers of the trials that lead to it, that of the top study first. */
  path: number[];
  /** Whether each of its trials is tuned by a study of the level below. */
  isNested: boolean;
}

export interface Results {
  id: string;
  name: string;
  /** What the study says of itself; a snapshot of the publication leaves it to the catalog. */
  title: string | null;
  authors: string[];
  problem: string;
  detector: string;
  created: string;
  scope: Scope;
  parameters: Parameter[];
  objectives: Objective[];
  /** How many constraints a trial has to meet. */
  constraints: number;
  trials: Trial[];
  outcomes: [outcome: string, trials: number][];
  events: string;
  strategy: string;
  /** What the study was made with, a row per fact; a digest or id apart from what it identifies. */
  provenance: Fact[];
  /** Whether a fixed class is measuring the results again: until it is done, some are of the
   * class before. */
  isMeasuredAgain: boolean;
  /** Of the study a file is the export of: its map, with its parameters (map/model.ts); and the
   * averages of its parameters (effects.ts) and the commands to run its trials again
   * (commands.ts), if the file holds them. */
  plan: { map: unknown; parameters: unknown } | null;
  /** The files the study was read from, by their path in its workspace, the study file first. */
  sources: { name: string; sha256: string | null }[];
  effects: unknown;
  commands: unknown;
}

export interface Fact {
  name: string;
  value?: string;
  digest?: string;
}

export class ReadError extends Error {}

export type Fields = Record<string, unknown>;

function refuse(where: string, problem: string): never {
  throw new ReadError(`${where} ${problem}`);
}

export function fields(value: unknown, where: string): Fields {
  if (typeof value !== "object" || value === null || Array.isArray(value))
    refuse(where, "is missing or is not an object");
  return value as Fields;
}

export function list(value: unknown, where: string): unknown[] {
  return Array.isArray(value) ? value : refuse(where, "is missing or is not a list");
}

export function text(value: unknown, where: string): string {
  return typeof value === "string" ? value : refuse(where, "is missing or is not text");
}

export function finite(value: unknown, where: string): number {
  if (typeof value === "bigint")
    refuse(where, "is a whole number too large for this browser to hold exactly");
  return typeof value === "number" && Number.isFinite(value)
    ? value
    : refuse(where, "is missing or is not a number");
}

function flag(value: unknown, where: string): boolean {
  return typeof value === "boolean" ? value : refuse(where, "is missing or is not true or false");
}

/** `value` read by `read`, or `null` where the export holds none. */
export function optional<T>(
  value: unknown,
  where: string,
  read: (value: unknown, where: string) => T,
): T | null {
  return value === undefined || value === null ? null : read(value, where);
}

export function scalar(value: unknown, where: string): Scalar {
  return typeof value === "string" || typeof value === "boolean" ? value : finite(value, where);
}

/** What `read` reads, whose refusal says that it is of `where`. */
function within<T>(where: string, read: () => T): T {
  try {
    return read();
  } catch (error) {
    throw error instanceof ReadError ? new ReadError(`${where}: ${error.message}`) : error;
  }
}

/** The results `source` holds, the text of a file. */
export function parseResults(source: string): Results {
  let data: unknown;
  try {
    data = JSON.parse(source, exactly);
  } catch {
    throw new ReadError("the file is not JSON, or is cut short");
  }
  return readResults(data);
}

/** What `JSON.parse` makes of a value: a whole number too large for JavaScript to hold is kept digit
 * by digit. Only a seed, which Studio shows as it is, may be one (`provenance`). */
function exactly(key: string, value: unknown, context?: { source?: string }): unknown {
  if (typeof value !== "number" || !Number.isInteger(value) || Number.isSafeInteger(value))
    return value;
  const written = context?.source;
  if (written === undefined)
    // a browser that does not say how a number is written: it may have been altered already
    return key === "seed" ? "too large for this browser to show exactly" : BigInt(value);
  return /^-?\d+$/.test(written) ? BigInt(written) : value;
}

export function readResults(data: unknown): Results {
  const form = fields(data, "the file");
  if (form.format !== FORMAT)
    refuse(
      "the file",
      typeof form.format === "string" && form.format.startsWith("k4opt.")
        ? `has the format ${form.format}; this version of Studio reads ${FORMAT}`
        : "is not results.json of a k4opt study",
    );
  const study = fields(form.study, "study");
  const id = text(study.id, "study.id");
  const parameters = list(form.parameters, "parameters").map((each, i) =>
    fields(each, `parameters[${i}]`),
  );
  return level(form, { study, parameters, id, level: 0, parent: null, path: [], held: null });
}

/** Where a level of a study is: the study, the trial above it and what that trial was given. */
interface Place {
  study: Fields;
  parameters: Fields[];
  id: string;
  level: number;
  parent: TrialRef | null;
  path: number[];
  held: Map<string, Scalar> | null;
}

/** The results of one level of a study: its objectives, limits and candidates. */
function level(held: Fields, place: Place): Results {
  const { study } = place;
  const titles = new Map<string, string>();
  const objectives = list(held.objectives, "objectives").map((each, i) => {
    const o = fields(each, `objectives[${i}]`);
    const label = text(o.name, `objectives[${i}]'s name`);
    const title = optional(o.title, `objectives[${i}]'s title`, text);
    if (title !== null) titles.set(label, title);
    return { label, called: label, direction: text(o.goal, `objectives[${i}]'s goal`) };
  });
  const constraints = list(held.constraints, "constraints");
  const candidates = list(held.candidates, "candidates");
  const named = calledOf(
    candidates,
    objectives.map(({ label }) => label),
  );
  // an objective is called by its title, wherever its value is shown
  const called = (label: string) => titles.get(label) ?? named(label);
  for (const each of objectives) each.called = called(each.label);
  const isNested = candidates.some((each) => fields(each, "a candidate").inner != null);
  const trials = candidates.map((each, i) => trial(each, i, place, isNested, called));
  if (new Set(trials.map((t) => t.number)).size !== trials.length)
    refuse("candidates", "holds two candidates of one number");
  const events = fields(study.events ?? {}, "study.events");
  return {
    id: place.id,
    name: text(study.name, "study.name"),
    title: optional(study.title, "study.title", text),
    authors: list(study.authors ?? [], "study.authors").map((a) => text(a, "an author")),
    problem: text(study.file, "study.file"),
    detector:
      optional(study.detector, "study.detector", text)
        ?.replace(/^.*\//, "")
        .replace(/\.xml$/, "") ?? "no detector",
    created: text(study.started, "study.started"),
    scope: { level: place.level, parent: place.parent, path: place.path, isNested },
    parameters: place.parameters.map((p, i) => {
      const at = `parameters[${i}]`;
      const name = text(p.name, `${at}'s name`);
      const unit = optional(p.unit, `${at}'s unit`, text);
      const role = text(p.role, `${at}'s role`);
      // varied at this level, tuned at one below, or held: by the levels above, or by the study
      const varied = optional(p.level, `${at}'s level`, finite);
      const own = varied === place.level || (role === "formula" && place.level === 0);
      const below = varied !== null && varied > place.level;
      const value = place.held?.get(name) ?? optional(p.value, `${at}'s value`, scalar);
      const reach = own || below ? reachOf(p, at) : null;
      return {
        name,
        called: optional(p.title, `${at}'s title`, text) ?? name,
        unit,
        isCategorical: p.kind === "categorical",
        isInteger: p.kind === "integer",
        role: own ? "searched" : below ? "tuned" : "fixed",
        domain: role === "formula" ? "a formula" : domainOf(reach, unit),
        reach,
        held: own || below ? null : value,
      };
    }),
    objectives,
    constraints: constraints.length,
    trials,
    outcomes: Object.entries(fields(held.outcomes, "outcomes")).map(
      ([outcome, n]): [string, number] => [outcome, finite(n, `outcomes.${outcome}`)],
    ),
    events: eventsOf(events),
    strategy: optional(study.strategy, "study.strategy", text) ?? "scan",
    provenance: provenance(study, place.id),
    isMeasuredAgain: study.measuring_again === true,
    // the map, the averages and the commands to run trials again are the study's: none of an
    // inner search
    plan:
      place.level > 0 || held.map === undefined || held.map === null
        ? null
        : { map: held.map, parameters: held.parameters },
    sources: list(study.sources ?? [], "study.sources").map((each, i) => {
      const source = fields(each, `study.sources[${i}]`);
      const at = `study.sources[${i}]`;
      return { name: text(source.name, at), sha256: optional(source.sha256, at, text) };
    }),
    effects: place.level > 0 ? null : (held.effects ?? null),
    commands: place.level > 0 ? null : (held.commands ?? null),
  };
}

/** What a trial is evaluated on: `50 × photons`, or `2000 events of each of 8 samples`. */
function eventsOf(events: Fields): string {
  const counts = Object.entries(events).map(([sample, n]): [string, number | null] => [
    sample,
    optional(n, `the events of ${sample}`, finite),
  ]);
  const [first] = counts;
  if (first && counts.length > 2 && counts.every(([, n]) => n === first[1]) && first[1] !== null)
    return `${count(first[1], "event")} of each of ${counts.length} samples`;
  return counts.map(([sample, n]) => `${n ?? "all"} × ${sample}`).join(", ");
}

function reachOf(p: Fields, at: string): Domain | null {
  if (Array.isArray(p.values)) return { values: list(p.values, at).map((v) => scalar(v, at)) };
  if (!Array.isArray(p.range)) return null;
  const [low, high] = list(p.range, at).map((v) => finite(v, at));
  if (low === undefined || high === undefined) return refuse(at, "has no two ends");
  return { low, high };
}

/** The values a parameter is searched in: `5.1, 20 mm`, `16 values`, `2.5 to 10 mm`. */
function domainOf(reach: Domain | null, unit: string | null): string | null {
  if (reach === null) return null;
  const shown = shownUnit(unit);
  const inUnit = (words: string) => (shown === null ? words : `${words} ${shown}`);
  if ("values" in reach) {
    const values = reach.values.map(exact);
    return values.length > 4 ? `${values.length} values` : inUnit(values.join(", "));
  }
  return inUnit([reach.low, reach.high].map(exact).join(" to "));
}

/** The values of a candidate's metrics, and how each ended. */
function measuredOf(value: unknown, at: string): (Measurement & { measurement: string })[] {
  return list(value ?? [], `${at}'s measured`).flatMap((each, i) => {
    const m = fields(each, `${at}'s measured[${i}]`);
    if (typeof m.value !== "number") return [];
    const label = text(m.name, `${at}'s measured[${i}]'s name`);
    return [
      {
        label,
        called: label,
        measurement: text(m.measurement, `${at}'s measured[${i}]'s measurement`),
        value: finite(m.value, `${at}'s ${label}`),
        unit: optional(m.unit, `${at}'s ${label}'s unit`, text),
        uncertainty: optional(m.uncertainty, `${at}'s ${label}'s uncertainty`, finite),
        about: null,
        status: text(m.status, `${at}'s ${label}'s status`),
      },
    ];
  });
}

/** What a candidate was judged by: its objectives, its limits and the rest of what it measured. */
function judged(held: Fields, at: string, called: (label: string) => string) {
  const objectives = new Map(
    list(held.objectives ?? [], `${at}'s objectives`).map((each) => {
      const o = fields(each, `${at}'s objective`);
      const label = text(o.name, `${at}'s objective's name`);
      const value = finite(o.value, `${at}'s ${label}`);
      const unit = optional(o.unit, `${at}'s ${label}'s unit`, text);
      const uncertainty = optional(o.uncertainty, `${at}'s ${label}'s uncertainty`, finite);
      return [label, { label, value, unit, uncertainty }];
    }),
  );
  const limits = list(held.limits ?? [], `${at}'s limits`).map((each): Limit => {
    const l = fields(each, `${at}'s limit`);
    const label = text(l.name, `${at}'s limit's name`);
    const value = optional(l.value, `${at}'s ${label}`, finite);
    const max = optional(l.max, `${at}'s ${label}'s max`, finite);
    const min = optional(l.min, `${at}'s ${label}'s min`, finite);
    const margins = [
      max === null || value === null ? null : value - max,
      min === null || value === null ? null : min - value,
    ].filter((m): m is number => m !== null);
    const margin = margins.length > 0 ? Math.max(...margins) : null;
    // with both ends, the one that is missed, or the nearer one
    const upper = max !== null && (min === null || value === null || value - max >= min - value);
    return {
      label,
      called: called(label),
      bound: upper ? "max" : "min",
      limit: (upper ? max : min) ?? refuse(`${at}'s ${label}`, "has no limit"),
      unit: optional(l.unit, `${at}'s ${label}'s unit`, text),
      value,
      uncertainty: optional(l.uncertainty, `${at}'s ${label}'s uncertainty`, finite),
      margin,
      satisfied: margin === null ? null : margin <= 0,
    };
  });
  const measured = measuredOf(held.measured, at).map((m) => ({ ...m, called: called(m.label) }));
  // what a limit has no value of was not judged by it
  const limited = limits.filter((l) => l.value !== null).map((l) => l.label);
  const taken = new Set([...objectives.keys(), ...limited]);
  return {
    objectives,
    limits,
    others: measured.filter(({ label }) => !taken.has(label)),
    measured,
  };
}

/** What each value is called: its name, or the end of a name of parts (`calo/photon/residual`)
 * where no other value is called by it. */
function calledOf(candidates: unknown[], more: string[]): (label: string) => string {
  const labels = new Set(more);
  for (const each of candidates) {
    const held = fields(each, "a candidate");
    for (const key of ["measured", "objectives", "limits"])
      for (const value of list(held[key] ?? [], key)) {
        const name = fields(value, key).name;
        if (typeof name === "string") labels.add(name);
      }
  }
  const names = distinct(
    new Map([...labels].map((label) => [label, [label.split("/").at(-1) ?? label, label]])),
  );
  return (label) => names.get(label) ?? label;
}

function trial(
  value: unknown,
  index: number,
  place: Place,
  isNested: boolean,
  called: (label: string) => string,
): Trial {
  const held = fields(value, `candidates[${index}]`);
  const n = finite(held.number, `candidates[${index}]'s number`);
  if (!Number.isInteger(n) || n < 0) refuse(`candidates[${index}]`, "has no candidate number");
  const at = `candidate ${n}`;
  const candidate = new Map(
    Object.entries(fields(held.values, `${at}'s values`)).map(([name, v]) => [
      name,
      scalar(v, `${at}'s ${name}`),
    ]),
  );
  const { objectives, limits, others, measured } = judged(held, at, called);
  const runs = [...new Map(measured.map((m) => [m.measurement, m.status])).entries()];
  const innerId = `${place.id}-${n}`;
  const confirmed = optional(held.confirmed, `${at}'s confirmation`, fields);
  return {
    number: n,
    outcome: text(held.outcome, `${at}'s outcome`),
    pareto: flag(held.best, `${at}'s best`),
    recovered: false,
    candidate,
    objectives,
    limits,
    others,
    seconds: optional(held.seconds, `${at}'s seconds`, finite),
    message: optional(held.why, `${at}'s why`, text),
    tasks:
      held.tasks === undefined
        ? runs.map(([label, status]) => ({
            label,
            status,
            required: false,
            message: null,
            seconds: null,
            reused: false,
            isEvaluation: true,
          }))
        : list(held.tasks, `${at}'s tasks`).map((each, i) => {
            const t = fields(each, `${at}'s tasks[${i}]`);
            const label = text(t.label, `${at}'s tasks[${i}]'s label`);
            return {
              label,
              status: text(t.status, `${at}'s ${label}'s status`),
              required: false,
              message: optional(t.message, `${at}'s ${label}'s message`, text),
              seconds: optional(t.seconds, `${at}'s ${label}'s seconds`, finite),
              reused: flag(t.reused, `${at}'s ${label}'s reused`),
              isEvaluation: t.kind === "evaluation",
            };
          }),
    record: optional(held.record, `${at}'s record`, (value, where) => {
      const r = fields(value, where);
      return { id: text(r.id, `${where}'s id`), sha256: text(r.sha256, `${where}'s sha256`) };
    }),
    inner: !isNested
      ? null
      : optional(held.inner, `${at}'s inner search`, (inside, where) =>
          within(where, () =>
            level(fields(inside, where), {
              ...place,
              id: innerId,
              level: place.level + 1,
              parent: [place.id, n],
              path: [...place.path, n],
              held: new Map([...(place.held ?? []), ...candidate]),
            }),
          ),
        ),
    selected: optional(
      held.selected,
      `${at}'s selected`,
      (v, where) => [innerId, finite(v, where)] as const,
    ),
    confirmed:
      confirmed === null
        ? null
        : {
            round: finite(confirmed.round, `${at}'s round`),
            outcome: text(confirmed.outcome, `${at}'s confirmation's outcome`),
            message: optional(confirmed.why, `${at}'s confirmation's why`, text),
            ...judged(confirmed, `${at}'s confirmation`, called),
          },
  };
}

/** What the study was made with, as far as its results say. */
function provenance(study: Fields, id: string): Fact[] {
  const rows: Fact[] = [];
  const add = (name: string, value: unknown, digest?: unknown) => {
    const fact: Fact = { name };
    if (["string", "number", "bigint"].includes(typeof value) && value !== "")
      fact.value = String(value);
    if (typeof digest === "string") fact.digest = digest;
    if (fact.value !== undefined || fact.digest !== undefined) rows.push(fact);
  };
  add("Study", study.file);
  add("Seed", study.seed);
  for (const each of list(study.sources ?? [], "sources")) add("File", fields(each, "source").name);
  add("Study id", undefined, id);
  return rows;
}

/** The name of a study without the start of its id, which k4opt adds to tell two runs apart. */
export function shortName({ id, name }: { id: string; name: string }): string {
  const ending = `-${id.slice(0, 8)}`;
  return name.endsWith(ending) ? name.slice(0, -ending.length) : name;
}

/** How the trials ended, in words: `8 trials: 4 feasible, 2 infeasible`. */
export function summary(results: Results): string {
  const ended = results.outcomes.map(([outcome, n]) => `${n} ${outcome}`).join(", ");
  return `${count(results.trials.length, "trial")}${ended ? `: ${ended}` : ""}`;
}

/** How long each stage of `trial` took, of those that ran for it: not one whose output it reused. */
export function stagesOf(trial: Trial): { label: string; seconds: number }[] {
  return trial.tasks.flatMap(({ label, seconds, isEvaluation, reused }) =>
    isEvaluation || reused || label === "geometry" || seconds === null ? [] : [{ label, seconds }],
  );
}

/** The trial `ref` names, if it is one of `results`. */
export function trialOf(results: Results, ref: TrialRef | null): Trial | null {
  if (ref === null || ref[0] !== results.id) return null;
  return results.trials.find((trial) => trial.number === ref[1]) ?? null;
}

/** What is selected after a click on the trial `ref`: none if it was selected already. */
export function toggled(selected: TrialRef | null, ref: TrialRef): TrialRef | null {
  return selected?.[0] === ref[0] && selected[1] === ref[1] ? null : ref;
}

/** `value` as the identity of a trial, as a point of a figure holds it in its `customdata`. */
export function trialRef(value: unknown): TrialRef | null {
  if (!Array.isArray(value) || value.length !== 2) return null;
  const [study, number] = value;
  return typeof study === "string" && Number.isInteger(number) ? [study, number] : null;
}
