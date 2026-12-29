// What k4OptHub holds (`hub.json`, which k4OptHub publishes): studies, problems, samples and
// evaluators to reuse, and how they are connected. Written by `k4opt hub export`.
//
// What Studio needs is checked here, and what it does not know is ignored. `null` means that the
// source does not say.

import type { Plan } from "../map/model";
import type { Scalar } from "../results/format";
import {
  type Fields,
  fields,
  finite,
  list,
  optional,
  ReadError,
  scalar,
  text,
} from "../results/read";

const HUB_FORMAT = "k4opt.hub/1";
/** What limits a setting, as k4opt says it (`k4opt evaluator show`). */
const LIMITS = new Map([
  ["min", "at least"],
  ["max", "at most"],
  ["above", "above"],
]);

export type Kind = "study" | "problem" | "samples" | "evaluator";

export interface Hub {
  repository: string;
  revision: string;
  /** The groups of labels k4OptHub has; the first says which part of a detector. */
  groups: string[];
  /** The text of the files, by their path. */
  texts: Map<string, string>;
  /** The SHA-256 of the files, by their path. */
  checksums: Map<string, string>;
  studies: Study[];
  problems: Problem[];
  samples: Samples[];
  evaluators: Evaluator[];
}

interface Item {
  /** What it is found by: the file and class of an evaluator, the path of anything else. */
  key: string;
  title: string;
  /** The day it was added, `YYYY-MM-DD`; `null` if the history does not say. */
  added: string | null;
}

export interface Study extends Item {
  kind: "study";
  question: string | null;
  status: string | null;
  authors: string[];
  topics: string[];
  configurations: Configuration[];
}

export type Reach = { parameter: string } & ({ values: Scalar[] } | { range: [number, number] });

export interface Level {
  searches: Reach[];
  strategy: string | null;
  /** The file each setting of a strategy of its own names; `null` for one not in k4OptHub. */
  strategyFiles: Map<string, string | null>;
  trials: number | null;
}

export interface Configuration {
  name: string;
  title: string | null;
  description: string | null;
  topics: string[];
  file: string;
  problem: string | null;
  note: string | null;
  optimizes: boolean | null;
  events: Map<string, number>;
  fixed: Map<string, Scalar>;
  /** The study itself, and each level tuned within its trials. */
  levels: Level[];
  objectives: { binding: string; metric: string; title: string | null; direction: string }[];
  commands: string[];
  map: Plan | null;
  /** The files it is made of besides those of its problem. */
  files: string[];
}

export interface Problem extends Item {
  kind: "problem";
  name: string | null;
  note: string | null;
  geometry: string | null;
  parameters: Parameter[];
  samples: SamplesUse[];
  includes: string[];
  bindings: Binding[];
  map: Plan | null;
  /** Every file it is made of, those of its evaluators, too. */
  files: string[];
}

export interface Parameter {
  name: string;
  title: string | null;
  unit: string | null;
  /** `geometry` for the value the detector has. */
  default: Scalar | { from: "geometry" } | null;
}

export interface Metric {
  name: string;
  unit: string;
  about: string | null;
}

export interface Binding {
  binding: string;
  /** The key of its evaluator; `null` for one that is not in k4OptHub. */
  evaluator: string | null;
  implementation: string;
  samples: string[];
  /** With those its settings add. */
  metrics: Metric[];
  upstream: string[];
}

/** Samples as a problem uses them. */
export interface SamplesUse {
  /** The key of the entry that says what they are. */
  key: string;
  /** What the problem calls them, and each of them if they are several. */
  name: string;
  samples: string[];
  /** The Geant4 physics list they are simulated with. */
  physics: string | null;
}

export interface Samples extends Item {
  kind: "samples";
  /** What varies in them, and what does not, in a few words. */
  about: string;
  /** The names ddsim has for the particles they fire. */
  particles: string[];
  settings: GunSetting[];
  /** How to write them in a problem. */
  yaml: string;
}

/** A setting of the particle gun, with more than one value if the samples differ in it. */
export interface GunSetting {
  name: string;
  unit: string | null;
  values: (Scalar | number[])[];
}

export interface Evaluator extends Item {
  kind: "evaluator";
  /** What a problem may call it. */
  name: string;
  file: string;
  class: string;
  helpers: string[];
  summary: string | null;
  /** The Markdown file that describes it. */
  page: string | null;
  /** Which detectors its author says it applies to. */
  applies: string | null;
  /** In the smallest problem that can use it. */
  map: Plan | null;
  /** Its labels, by group, in the order of the groups. */
  labels: { group: string; labels: string[] }[];
  /** Whether a problem should mark it `required: true`. */
  required: boolean;
  stage: string | null;
  /** `about`, here and below: what to put there, in the words of its page. */
  collections: { name: string; type: string; default: string | null; about: string | null }[];
  roles: {
    name: string;
    many: boolean;
    stage: string | null;
    /** The metrics and files it needs of an evaluator. */
    metrics: { name: string; unit: string }[];
    artifacts: string[];
    /** The evaluator of k4OptHub that has them, as k4opt found it. */
    evaluator: string | null;
    about: string | null;
  }[];
  settings: Setting[];
  metrics: Metric[];
  artifacts: Described[];
  /** What it may measure beside its metrics; a name may end with `*`. */
  diagnostics: Described[];
  /** The metrics that its settings name, such as `resolution_at_*`. */
  metricPatterns: Described[];
  /** Whether its settings add further metrics: those of a problem are in its bindings. */
  namesMetrics: boolean;
}

/** Something an evaluator names, in words. */
export interface Described {
  name: string;
  about: string | null;
}

export interface Setting {
  name: string;
  type: string;
  unit: string | null;
  required: boolean;
  about: string | null;
  /** The values it takes, in words: `at least 20`; empty for any of its type. */
  limits: string;
  /** As YAML would hold it. */
  default: string | null;
}

export type Entry = Study | Problem | Samples | Evaluator;

/** The list `name` of `held`, each item read by `read`. */
function each<T>(
  held: Fields,
  name: string,
  where: string,
  read: (v: unknown, w: string) => T,
): T[] {
  return list(held[name], `${where}'s ${name}`).map((v, i) => read(v, `${where}'s ${name}[${i}]`));
}

function described(value: unknown, where: string): Described {
  const held = fields(value, where);
  return { name: text(held.name, where), about: optional(held.about, where, text) };
}

function item(held: Fields, where: string) {
  return {
    key: text(held.key, `${where}'s key`),
    title: text(held.title, `${where}'s title`),
    added: optional(held.added, `${where}'s added`, date),
  };
}

function date(value: unknown, where: string): string {
  const found = text(value, where);
  const time = /^\d{4}-\d\d-\d\d$/.test(found) ? Date.parse(found) : Number.NaN;
  // the 31st of February would be read as a day of March
  if (Number.isNaN(time) || new Date(time).toISOString().slice(0, 10) !== found)
    throw new ReadError(`${where} is no date`);
  return found;
}

/** The files an entry names, each once and never itself. */
const others = (held: Fields, name: string, where: string) =>
  [...new Set(each(held, name, where, text))].filter((file) => file !== held.key);

function plan(value: unknown, where: string): Plan {
  const held = fields(value, where);
  return { map: held.map, study: fields(held.study, where) };
}

const flag = (value: unknown) => value === true;

function map<T>(value: unknown, where: string, read: (v: unknown, w: string) => T): Map<string, T> {
  return new Map(
    Object.entries(fields(value, where)).map(([name, v]) => [name, read(v, `${where}: ${name}`)]),
  );
}

function reach(value: unknown, where: string): Reach {
  const held = fields(value, where);
  const parameter = text(held.parameter, where);
  if (held.values !== undefined) return { parameter, values: each(held, "values", where, scalar) };
  const [low, high] = each(held, "range", where, finite);
  if (low === undefined || high === undefined) throw new ReadError(`${where} has no two ends`);
  return { parameter, range: [low, high] };
}

function configuration(value: unknown, where: string): Configuration {
  const held = fields(value, where);
  const maybe = (name: string) => optional(held[name], `${where}'s ${name}`, text);
  return {
    name: text(held.name, `${where}'s name`),
    title: maybe("title"),
    description: maybe("description"),
    topics: each(held, "topics", where, text),
    file: text(held.file, `${where}'s file`),
    problem: maybe("problem"),
    note: maybe("note"),
    optimizes: typeof held.optimizes === "boolean" ? held.optimizes : null,
    events: map(held.events, `${where}'s events`, finite),
    fixed: map(held.fixed, `${where}'s fixed`, scalar),
    map: optional(held.map, `${where}'s map`, plan),
    levels: each(held, "levels", where, (level, at) => {
      const found = fields(level, at);
      return {
        searches: each(found, "searches", at, reach),
        strategy: optional(found.strategy, at, text),
        strategyFiles: map(found.strategyFiles ?? {}, at, (file, of) => optional(file, of, text)),
        trials: optional(found.trials, at, finite),
      };
    }),
    objectives: each(held, "objectives", where, (objective, at) => {
      const found = fields(objective, at);
      return {
        binding: text(found.binding, at),
        metric: text(found.metric, at),
        title: optional(found.title, at, text),
        direction: text(found.direction, at),
      };
    }),
    commands: each(held, "commands", where, text),
    files: each(held, "files", where, text),
  };
}

function study(value: unknown, where: string): Study {
  const held = fields(value, where);
  return {
    kind: "study",
    ...item(held, where),
    question: optional(held.question, `${where}'s question`, text),
    status: optional(held.status, `${where}'s status`, text),
    authors: each(held, "authors", where, text),
    topics: each(held, "topics", where, text),
    configurations: each(held, "configurations", where, configuration),
  };
}

function samplesUse(value: unknown, where: string): SamplesUse {
  const held = fields(value, where);
  return {
    key: text(held.key, `${where}'s key`),
    name: text(held.name, `${where}'s name`),
    samples: each(held, "samples", where, text),
    physics: optional(held.physics, `${where}'s physics list`, text),
  };
}

function parameter(value: unknown, where: string): Parameter {
  const held = fields(value, where);
  const given = held.default;
  return {
    name: text(held.name, `${where}'s name`),
    title: optional(held.title, `${where}'s title`, text),
    unit: optional(held.unit, `${where}'s unit`, text),
    default:
      (given as Fields | null | undefined)?.from === "geometry"
        ? { from: "geometry" }
        : optional(given, `${where}'s default`, scalar),
  };
}

function binding(value: unknown, where: string): Binding {
  const held = fields(value, where);
  return {
    binding: text(held.binding, `${where}'s name`),
    evaluator: optional(held.evaluator, `${where}'s evaluator`, text),
    implementation: text(held.implementation, `${where}'s implementation`),
    samples: each(held, "samples", where, text),
    metrics: each(held, "metrics", where, metric),
    upstream: each(held, "upstream", where, text),
  };
}

function problem(value: unknown, where: string): Problem {
  const held = fields(value, where);
  return {
    kind: "problem",
    ...item(held, where),
    name: optional(held.name, `${where}'s name`, text),
    note: optional(held.note, `${where}'s note`, text),
    geometry: optional(held.geometry, `${where}'s geometry`, text),
    parameters: each(held, "parameters", where, parameter),
    samples: each(held, "samples", where, samplesUse),
    includes: others(held, "includes", where),
    bindings: each(held, "bindings", where, binding),
    files: each(held, "files", where, text),
    map: optional(held.map, `${where}'s map`, plan),
  };
}

function samples(value: unknown, where: string): Samples {
  const held = fields(value, where);
  return {
    kind: "samples",
    ...item(held, where),
    about: text(held.about, `${where}'s summary`),
    particles: each(held, "particles", where, text),
    settings: each(held, "settings", where, gunSetting),
    yaml: text(held.yaml, `${where}'s YAML`),
  };
}

function gunSetting(value: unknown, where: string): GunSetting {
  const held = fields(value, where);
  return {
    name: text(held.name, `${where}'s name`),
    unit: optional(held.unit, `${where}'s unit`, text),
    values: each(held, "values", where, (value, where) =>
      Array.isArray(value) ? value.map((each) => finite(each, where)) : scalar(value, where),
    ),
  };
}

function metric(value: unknown, where: string): Metric {
  const held = fields(value, where);
  return {
    name: text(held.name, where),
    unit: text(held.unit, where),
    about: optional(held.about, `${where}'s description`, text),
  };
}

function evaluator(value: unknown, where: string): Evaluator {
  const held = fields(value, where);
  const maybe = (name: string) => optional(held[name], `${where}'s ${name}`, text);
  return {
    kind: "evaluator",
    ...item(held, where),
    name: text(held.name, `${where}'s name`),
    file: text(held.file, `${where}'s file`),
    class: text(held.class, `${where}'s class`),
    helpers: each(held, "helpers", where, text),
    summary: maybe("summary"),
    page: maybe("page"),
    applies: maybe("applies"),
    map: optional(held.map, `${where}'s map`, plan),
    labels: each(held, "labels", where, (given, at) => {
      const found = fields(given, at);
      return { group: text(found.group, at), labels: each(found, "labels", at, text) };
    }),
    required: flag(held.required),
    stage: maybe("stage"),
    collections: each(held, "collections", where, (collection, at) => {
      const found = fields(collection, at);
      return {
        name: text(found.name, at),
        type: text(found.type, at),
        default: optional(found.default, at, text),
        about: optional(found.about, at, text),
      };
    }),
    roles: each(held, "roles", where, (role, at) => {
      const found = fields(role, at);
      return {
        name: text(found.name, at),
        many: flag(found.many),
        stage: optional(found.stage, at, text),
        metrics: each(found, "metrics", at, (needed, where) => {
          const { name, unit } = fields(needed, where);
          return { name: text(name, where), unit: text(unit, where) };
        }),
        artifacts: each(found, "artifacts", at, text),
        evaluator: optional(found.evaluator, at, text),
        about: optional(found.about, at, text),
      };
    }),
    settings: each(held, "settings", where, (setting, at) => {
      const found = fields(setting, at);
      const given = found.default;
      const limits = Object.entries(fields(found.limits, `${at}'s limits`));
      return {
        name: text(found.name, at),
        limits: limits
          .map(([kind, limit]) => `${LIMITS.get(kind) ?? kind} ${finite(limit, at)}`)
          .join(", "),
        type: text(found.type, at),
        unit: optional(found.unit, at, text),
        required: flag(found.required),
        about: optional(found.about, at, text),
        default:
          given === undefined ? null : typeof given === "string" ? given : JSON.stringify(given),
      };
    }),
    metrics: each(held, "metrics", where, metric),
    artifacts: each(held, "artifacts", where, described),
    diagnostics: each(held, "diagnostics", where, described),
    metricPatterns: each(held, "metricPatterns", where, described),
    namesMetrics: flag(held.namesMetrics),
  };
}

/** What the catalog `data` of k4OptHub holds. */
export function readHub(data: unknown): Hub {
  const held = fields(data, "the catalog of k4OptHub");
  if (held.format !== HUB_FORMAT)
    throw new ReadError("the catalog of k4OptHub has a format Studio does not read");
  const hub = fields(held.hub, "hub");
  const texts = Object.entries(fields(held.files, "files")).flatMap(([path, file]) => {
    const written = fields(file, path).text;
    return typeof written === "string" ? [[path, written] as const] : [];
  });
  const checksums = Object.entries(fields(held.files, "files")).flatMap(([path, file]) => {
    const sha256 = fields(file, path).sha256;
    return typeof sha256 === "string" ? [[path, sha256] as const] : [];
  });
  const found: Hub = {
    repository: text(hub.repository, "hub's repository"),
    revision: text(hub.revision, "hub's revision"),
    groups: each(held, "labels", "hub.json", text),
    texts: new Map(texts),
    checksums: new Map(checksums),
    studies: each(held, "studies", "k4OptHub", study),
    problems: each(held, "problems", "k4OptHub", problem),
    samples: each(held, "samples", "k4OptHub", samples),
    evaluators: each(held, "evaluators", "k4OptHub", evaluator),
  };
  if (!/^https:\/\/github\.com\/[\w.-]+\/[\w.-]+$/.test(found.repository))
    throw new ReadError("the catalog of k4OptHub names a repository Studio does not know");
  if (!/^[0-9a-f]{7,64}$/.test(found.revision))
    throw new ReadError("the catalog of k4OptHub names no revision");
  return found;
}

export const entriesOf = (hub: Hub): Entry[] => [
  ...hub.studies,
  ...hub.problems,
  ...hub.samples,
  ...hub.evaluators,
];

/** The page of `file` on GitHub, as the catalog describes it. */
export const sourceOf = (hub: Pick<Hub, "repository" | "revision">, file: string) =>
  `${hub.repository}/blob/${hub.revision}/${file.split("/").map(encodeURIComponent).join("/")}`;
