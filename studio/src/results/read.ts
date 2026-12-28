// The JSON export of a study (`k4opt study export --format json`), read into what Studio shows.
//
// Only the structure is checked here: that every field Studio shows is there and of its kind.
// Whether the values hold up (the identity of the study, the judgment of every trial, the Pareto
// front) is k4opt's to say: StudyResults.from_dict checks it.

import { count, exact, type Scalar, shownUnit } from "./format";
import { type Measured, measured, titled } from "./names";

export const FORMAT = "k4opt.study-results/1";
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
  /** Of the study a file is the export of: its map, and the record it is a map of (map/model.ts); and
   * the averages of its parameters (effects.ts) and the commands to run its trials again
   * (commands.ts), if the file holds them. */
  source: { map: unknown; study: Fields } | null;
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

/** What `held` says of `name`, a name of the study's: not what every object of JavaScript has by one,
 * such as `constructor`. */
function own(held: Fields, name: string): unknown {
  return Object.hasOwn(held, name) ? held[name] : undefined;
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
        : "is not the JSON export of a k4opt study",
    );
  const study = fields(form.study, "study");
  const problem = fields(fields(study.problem, "problem").definition, "problem.definition");
  const scope = fields(study.scope, "scope");
  const about = optional(study.about, "study.about", fields);
  const geometry = fields(study.geometry, "geometry"); // by its file, whatever the problem sets in it
  const optimization = fields(study.optimization, "optimization");
  const searched = list(scope.searched, "scope.searched");
  const fixed = fields(scope.fixed, "scope.fixed");

  const samples = Object.entries(fields(problem.samples ?? {}, "problem.samples")).map(
    ([name, entry]) => ({
      name,
      title: optional(fields(entry, `sample ${name}`).title, `sample ${name}'s title`, text),
    }),
  );
  const calledSamples = titled(samples);
  const declared = Object.entries(fields(problem.parameters, "problem.parameters")).map(
    ([name, entry]) => {
      const at = `parameter ${name}`;
      const held = fields(entry, at);
      return {
        name,
        title: optional(held.title, `${at}'s title`, text),
        unit: optional(held.unit, `${at}'s unit`, text),
        isCategorical: held.type === "categorical",
        isInteger: held.type === "integer",
      };
    },
  );
  const calledParameters = titled(declared);

  // the levels of the study, the top first; this one's objectives and domains are its own level's
  const domains: Fields[] = [fields(optimization.parameters ?? {}, "optimization.parameters")];
  const levels: Criterion[][] = [
    list(optimization.objectives, "optimization.objectives").map((o) => criterion(o, "objective")),
  ];
  for (let level = optimization.inner; level !== undefined && level !== null; ) {
    const held = fields(level, "optimization.inner");
    levels.push([criterion(held.objective, "optimization.inner.objective")]);
    domains.push(fields(held.parameters ?? {}, "optimization.inner.parameters"));
    level = held.inner;
  }
  const calledObjectives = measured(levels.flat(), calledSamples);
  const level = finite(scope.level, "scope.level");
  const ownLevel = levels[level] ?? refuse("scope.level", "is no level of the study");
  const constraints = list(optimization.constraints, "optimization.constraints");
  const calledConstraints = measured(
    constraints.map((c) => criterion(c, "constraint")),
    calledSamples,
  );

  const evaluators = new Set(Object.keys(fields(problem.evaluators ?? {}, "problem.evaluators")));
  const words = wordsOf(fields(study.implementations ?? {}, "implementations"));
  const trials = list(form.trials, "trials").map((t, i) =>
    trial(t, i, { calledConstraints, calledSamples, evaluators, words }),
  );
  if (new Set(trials.map((t) => t.number)).size !== trials.length)
    refuse("trials", "holds two trials of one number");
  const statistics = fields(study.statistics, "statistics");
  return {
    id: text(study.id, "study.id"),
    name: text(study.name, "study.name"),
    title: optional(about?.title, "study.about.title", text),
    authors: list(about?.authors ?? [], "study.about.authors").map((a) => text(a, "an author")),
    problem: text(problem.name, "problem.name"),
    detector: text(geometry.compact, "geometry.compact")
      .replace(/^.*\//, "")
      .replace(/\.xml$/, ""),
    created: text(study.created, "study.created"),
    scope: {
      level,
      parent: optional(scope.parent, "scope.parent", (value, where) => {
        const { study: above, trial: number } = fields(value, where);
        return [text(above, `${where}'s study`), finite(number, `${where}'s trial`)] as const;
      }),
      path: list(scope.path ?? [], "scope.path").map((n) => finite(n, "scope.path")),
      isNested: level < levels.length - 1,
    },
    parameters: declared.map(({ name, unit, isCategorical, isInteger }) => {
      const held = optional(own(fixed, name), `the fixed value of ${name}`, scalar);
      const domain = domains
        .slice(level)
        .map((each) => own(each, name))
        .find((each) => each !== undefined);
      return {
        name,
        called: calledParameters.get(name) ?? name,
        unit,
        isCategorical,
        isInteger,
        // as the record says, never from the values of the trials, which may agree by chance
        role: searched.includes(name) ? "searched" : held === null ? "tuned" : "fixed",
        domain: held === null ? domainOf(domain, unit, `the domain of ${name}`) : null,
        reach: held === null ? reachOf(domain, `the domain of ${name}`) : null,
        held,
      };
    }),
    objectives: ownLevel.map(({ label, direction }) => ({
      label,
      called: calledObjectives.get(label) ?? label,
      direction,
    })),
    constraints: constraints.length,
    trials,
    outcomes: Object.entries(fields(form.outcomes, "outcomes"))
      .map(([outcome, n]): [string, number] => [outcome, finite(n, `outcomes.${outcome}`)])
      .filter(([, n]) => n > 0),
    events: eventsOf(fields(statistics.events ?? {}, "statistics.events"), calledSamples),
    strategy: strategy(study.strategy),
    provenance: provenance(study, statistics, form.exhausted),
    source: form.map === undefined ? null : { map: form.map, study },
    effects: form.effects ?? null,
    commands: form.commands ?? null,
  };
}

function reachOf(value: unknown, where: string): Domain | null {
  const held = optional(value, where, fields);
  if (held === null) return null;
  if (held.values !== undefined)
    return { values: list(held.values, where).map((v) => scalar(v, where)) };
  const [low, high] = list(held.range, where).map((v) => finite(v, where));
  if (low === undefined || high === undefined) return refuse(where, "has no two ends");
  return { low, high };
}

/** The values a parameter is searched in: `5.1, 20 mm`, `16 values`, `2.5 to 10 mm`. */
function domainOf(value: unknown, unit: string | null, where: string): string | null {
  const held = optional(value, where, fields);
  if (held === null) return null;
  const shown = shownUnit(unit);
  const inUnit = (words: string) => (shown === null ? words : `${words} ${shown}`);
  if (held.values !== undefined) {
    const values = list(held.values, where).map((v) => exact(scalar(v, where)));
    return values.length > 4 ? `${values.length} values` : inUnit(values.join(", "));
  }
  const ends = list(held.range, where).map((v) => exact(finite(v, where)));
  return inUnit(ends.join(" to "));
}

/** What a trial is evaluated on: `50 × 10 GeV γ`, or `2000 events of each of 8 samples`. */
function eventsOf(events: Fields, called: Map<string, string>): string {
  const counts = Object.entries(events).map(([sample, n]): [string, number] => [
    called.get(sample) ?? sample,
    finite(n, `the events of ${sample}`),
  ]);
  const [first] = counts;
  if (first && counts.length > 2 && counts.every(([, n]) => n === first[1]))
    return `${count(first[1], "event")} of each of ${counts.length} samples`;
  return counts.map(([sample, n]) => `${n} × ${sample}`).join(", ");
}

type Criterion = Measured & { direction: string };

function criterion(value: unknown, where: string): Criterion {
  const held = fields(value, where);
  return {
    label: labelOf(held, where),
    metric: text(held.metric, `${where}'s metric`),
    title: optional(held.title, `${where}'s title`, text),
    sample: optional(held.sample, `${where}'s sample`, text),
    direction: optional(held.direction, `${where}'s direction`, text) ?? "",
  };
}

/** `[sample/]evaluator/metric`, as k4opt names a metric. */
export function labelOf(held: Fields, where: string): string {
  const parts = [held.evaluator, held.metric].map((part) => text(part, where));
  const sample = optional(held.sample, `${where}'s sample`, text);
  return (sample === null ? parts : [sample, ...parts]).join("/");
}

function strategy(value: unknown): string {
  const held = fields(value, "strategy");
  const name = text(held.name, "strategy.name");
  const sampler = optional(held.sampler, "strategy.sampler", fields);
  return sampler === null ? name : `${name}, ${text(sampler.name, "strategy.sampler.name")}`;
}

/** What each evaluator says of its metrics and diagnostics; a name may end with `*`. */
type Words = Map<string, [name: string, about: string][]>;

function wordsOf(implementations: Fields): Words {
  return new Map(
    Object.entries(implementations).map(([binding, value]) => {
      const at = `the description of ${binding}`;
      const said = fields(fields(value, binding).description ?? {}, at);
      const lines = [said.metrics, said.diagnostics].flatMap((held) =>
        Object.entries(fields(held ?? {}, at)).map(([name, about]): [string, string] => [
          name,
          text(about, at),
        ]),
      );
      return [binding, lines];
    }),
  );
}

/** The line of a metric, else that of the longest pattern it fits. */
const aboutOf = (words: Words, binding: string, metric: string) => {
  const lines = words.get(binding) ?? [];
  const fits = (name: string) => name.endsWith("*") && metric.startsWith(name.slice(0, -1));
  const longest = lines.filter(([name]) => fits(name)).sort(([a], [b]) => b.length - a.length)[0];
  return (lines.find(([name]) => name === metric) ?? longest)?.[1];
};

/** What the evaluations of a trial, its `tasks`, measured, but for what is in `judged`. */
function othersOf(tasks: Fields, judged: Set<string>, study: StudyNames, at: string) {
  const found = Object.entries(tasks).flatMap(([task, entry]) => {
    const split = task.lastIndexOf("/");
    const sample = split < 0 ? null : task.slice(0, split);
    const held = fields(entry, `${at}'s task ${task}`);
    const status = text(held.status, `${at}'s task ${task}'s status`);
    return list(held.measurements ?? [], `${at}'s ${task}'s measurements`).map((each) => {
      const found = fields(each, `${at}'s ${task}'s measurement`);
      const metric = text(found.metric, `${at}'s ${task}'s metric`);
      const label = `${task}/${metric}`;
      return {
        label,
        metric,
        sample,
        title: null,
        value: finite(found.value, `${at}'s ${label}`),
        unit: optional(found.unit, `${at}'s ${label}'s unit`, text),
        uncertainty: optional(found.uncertainty, `${at}'s ${label}'s uncertainty`, finite),
        status,
        about: aboutOf(study.words, task.slice(split + 1), metric) ?? null,
      };
    });
  });
  const called = measured(found, study.calledSamples);
  return found
    .filter(({ label }) => !judged.has(label))
    .map(({ label, value, unit, uncertainty, about, status }) => ({
      label,
      called: called.get(label) ?? label,
      value,
      unit,
      uncertainty,
      about,
      status,
    }));
}

/** What the trials of a study are read with. */
interface StudyNames {
  calledConstraints: Map<string, string>;
  calledSamples: Map<string, string>;
  evaluators: Set<string>;
  words: Words;
}

function trial(value: unknown, index: number, study: StudyNames): Trial {
  const { calledConstraints, evaluators } = study;
  const held = fields(value, `trials[${index}]`);
  const n = finite(held.number, `trials[${index}]'s number`);
  if (!Number.isInteger(n) || n < 0) refuse(`trials[${index}]`, "has no trial number");
  const at = `trial ${n}`;
  const assessment = optional(held.assessment, `${at}'s assessment`, fields);
  const objectives = optional(assessment?.objectives, `${at}'s objectives`, list) ?? [];
  const limits = optional(assessment?.limits, `${at}'s limits`, list) ?? [];
  const record = optional(held.record, `${at}'s record`, fields);
  const tasks = fields(held.tasks, `${at}'s tasks`);
  const judged = [...objectives, ...limits]
    .map((each) => fields(each, at))
    .filter(({ value }) => typeof value === "number")
    .map((each) => labelOf(each, at));
  return {
    number: n,
    outcome: text(held.outcome, `${at}'s outcome`),
    pareto: flag(held.pareto, `${at}'s pareto`),
    recovered: flag(held.recovered, `${at}'s recovered`),
    candidate: new Map(
      Object.entries(fields(held.candidate, `${at}'s candidate`)).map(([name, v]) => [
        name,
        scalar(v, `${at}'s ${name}`),
      ]),
    ),
    objectives: new Map(
      objectives.map((entry) => {
        const o = fields(entry, `${at}'s objective`);
        const name = labelOf(o, `${at}'s objective`);
        const value = finite(o.value, `${at}'s ${name}`);
        const unit = optional(o.unit, `${at}'s ${name}'s unit`, text);
        const uncertainty = optional(o.uncertainty, `${at}'s ${name}'s uncertainty`, finite);
        return [name, { label: name, value, unit, uncertainty }];
      }),
    ),
    limits: limits.map((entry) => {
      const l = fields(entry, `${at}'s limit`);
      const name = labelOf(l, `${at}'s limit`);
      return {
        label: name,
        called: calledConstraints.get(name) ?? name,
        bound: text(l.bound, `${at}'s ${name}'s bound`),
        limit: finite(l.limit, `${at}'s ${name}'s limit`),
        unit: optional(l.unit, `${at}'s ${name}'s unit`, text),
        value: optional(l.value, `${at}'s ${name}`, finite),
        uncertainty: optional(l.uncertainty, `${at}'s ${name}'s uncertainty`, finite),
        margin: optional(l.margin, `${at}'s ${name}'s margin`, finite),
        satisfied: optional(l.satisfied, `${at}'s ${name}'s satisfied`, flag),
      };
    }),
    others: othersOf(tasks, new Set(judged), study, at),
    seconds: optional(held.elapsed_seconds, `${at}'s elapsed_seconds`, finite),
    message: optional(held.message, `${at}'s message`, text),
    tasks: Object.entries(tasks).map(([name, entry]) => {
      const t = fields(entry, `${at}'s task ${name}`);
      return {
        label: name,
        status: text(t.status, `${at}'s ${name}'s status`),
        required: flag(t.required, `${at}'s ${name}'s required`),
        message: optional(t.message, `${at}'s ${name}'s message`, text),
        seconds: optional(t.elapsed_seconds, `${at}'s ${name}'s elapsed_seconds`, finite),
        reused: flag(t.reused, `${at}'s ${name}'s reused`),
        isEvaluation: evaluators.has(name.slice(name.lastIndexOf("/") + 1)),
      };
    }),
    record: record && {
      id: text(record.id, `${at}'s record's id`),
      sha256: text(record.sha256, `${at}'s record's sha256`),
    },
    inner: optional(held.inner, `${at}'s inner study`, (value, where) =>
      within(where, () => readResults(value)),
    ),
    selected: optional(held.selected, `${at}'s selected trial`, (value, where) => {
      const { study, trial: number } = fields(value, where);
      return [text(study, `${where}'s study`), finite(number, `${where}'s number`)] as const;
    }),
  };
}

/** What the study was made with, as far as its record says. */
function provenance(study: Fields, statistics: Fields, exhausted: unknown): Fact[] {
  const rows: Fact[] = [];
  const add = (name: string, value: unknown, digest?: unknown) => {
    const fact: Fact = { name };
    if (["string", "number", "bigint"].includes(typeof value) && value !== "")
      fact.value = String(value);
    if (typeof digest === "string") fact.digest = digest;
    if (fact.value !== undefined || fact.digest !== undefined) rows.push(fact);
  };
  const k4opt = fields(study.k4opt ?? {}, "k4opt");
  const git = fields(k4opt.git ?? {}, "k4opt.git");
  const build = fields(fields(study.software ?? {}, "software").build ?? {}, "software.build");
  add(
    "k4opt",
    [k4opt.version, git.dirty === true && "with changes"].filter(Boolean).join(" "),
    git.commit,
  );
  add("Key4hep", [build.release, build.platform].filter(Boolean).join(" · "));
  add("Key4hep built", build.built);
  add("Seed", statistics.seed);
  if (typeof exhausted === "boolean")
    add("Search", exhausted ? "complete: nothing more to propose" : "could propose more trials");
  const sources = list(study.sources ?? [], "sources").map((s) => fields(s, "source"));
  for (const { role, name, sha256 } of sources) add(`Source, ${role}`, name, sha256);
  add("Study id", undefined, study.id);
  add("Identity", undefined, study.identity);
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
