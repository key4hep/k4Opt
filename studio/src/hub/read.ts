// What k4OptHub holds (`hub.json`, which k4Opt's documentation publishes): studies, problems, samples
// and evaluators to reuse, and how they are connected. Made by k4Opt's scripts/hub_inventory.py.
//
// What Studio needs is checked here, and what it does not know is ignored. `null` means that the
// source does not say.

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

export const HUB_FORMAT = "k4opt.hub/1";

export type Kind = "study" | "problem" | "samples" | "evaluator";

export interface Hub {
  repository: string;
  revision: string;
  /** The commit of k4opt that k4OptHub runs with. */
  pin: string | null;
  /** The groups of labels k4OptHub has; the first says which part of a detector. */
  groups: string[];
  /** The text of the files, by their path. */
  texts: Map<string, string>;
  studies: Study[];
  problems: Problem[];
  samples: SampleFile[];
  evaluators: Evaluator[];
}

interface Item {
  /** What it is found by: the name an evaluator declares, the path of anything else. */
  key: string;
  title: string;
  /** Why the k4opt that made the catalog could not read it. */
  error: string | null;
}

export interface Study extends Item {
  kind: "study";
  question: string | null;
  status: string | null;
  authors: string[];
  topics: string[];
  docs: string;
  configurations: Configuration[];
}

export type Reach = { parameter: string } & ({ values: Scalar[] } | { range: [number, number] });

export interface Configuration {
  name: string;
  title: string | null;
  description: string | null;
  topics: string[];
  file: string;
  problem: string | null;
  note: string | null;
  optimizes: boolean | null;
  seed: number | null;
  events: Map<string, number>;
  fixed: Map<string, Scalar>;
  /** The study itself, and each level tuned within its trials. */
  levels: { searches: Reach[]; strategy: string | null; trials: number | null }[];
  objectives: { binding: string; metric: string; title: string | null; direction: string }[];
  commands: string[];
  error: string | null;
}

export interface Problem extends Item {
  kind: "problem";
  name: string | null;
  note: string | null;
  geometry: string | null;
  rules: { target: string; value: string }[];
  parameters: Parameter[];
  samples: Sample[];
  includes: string[];
  bindings: Binding[];
  usedBy: string[];
}

export interface Parameter {
  name: string;
  title: string | null;
  unit: string | null;
  /** `geometry` for the value the detector has. */
  default: Scalar | { from: "geometry" } | null;
}

export interface Binding {
  binding: string;
  /** The key of its evaluator; `null` for one that is not in k4OptHub. */
  evaluator: string | null;
  implementation: string;
  samples: string[];
  /** What its problem gives the evaluator, as text. */
  collections: Map<string, string>;
  settings: Map<string, string>;
  upstream: string[];
}

export interface Sample {
  name: string;
  title: string | null;
  /** The file of k4OptHub's `samples` it is in, if it is in one. */
  file: string | null;
  particle: string | null;
  energy: { value: number; unit: string } | null;
  theta: { low: number; high: number; unit: string } | null;
  stages: string[];
}

export interface SampleFile extends Item {
  kind: "samples";
  note: string | null;
  members: Sample[];
  usedBy: string[];
}

export interface Evaluator extends Item {
  kind: "evaluator";
  version: string | null;
  file: string;
  class: string;
  helpers: string[];
  summary: string | null;
  /** Which detectors its author says it applies to. */
  applies: string | null;
  /** Its labels, by group, in the order of the groups. */
  labels: { group: string; labels: string[] }[];
  stage: string | null;
  /** `about`, here and below: what to put there, in the words of the evaluator. */
  collections: { name: string; type: string; default: string | null; about: string | null }[];
  roles: {
    name: string;
    many: boolean;
    stage: string | null;
    artifacts: string[];
    about: string | null;
  }[];
  settings: Setting[];
  metrics: { stage: string | null; name: string; unit: string }[];
  artifacts: { name: string; about: string }[];
  /** What it declares in a way that only running it could tell in full. */
  incomplete: string[];
  usedBy: { problem: string; binding: string }[];
}

export interface Setting {
  name: string;
  type: string;
  unit: string | null;
  required: boolean;
  about: string | null;
  /** As YAML would hold it. */
  default: string | null;
}

export type Entry = Study | Problem | SampleFile | Evaluator;

/** The list `name` of `held`, each item read by `read`. */
function each<T>(
  held: Fields,
  name: string,
  where: string,
  read: (v: unknown, w: string) => T,
): T[] {
  return list(held[name], `${where}'s ${name}`).map((v, i) => read(v, `${where}'s ${name}[${i}]`));
}

function item(held: Fields, where: string) {
  return {
    key: text(held.key, `${where}'s key`),
    title: text(held.title, `${where}'s title`),
    error: optional(held.error, `${where}'s error`, text),
  };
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
    seed: optional(held.seed, `${where}'s seed`, finite),
    events: map(held.events, `${where}'s events`, finite),
    fixed: map(held.fixed, `${where}'s fixed`, scalar),
    levels: each(held, "levels", where, (level, at) => {
      const found = fields(level, at);
      return {
        searches: each(found, "searches", at, reach),
        strategy: optional(found.strategy, at, text),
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
    error: maybe("error"),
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
    docs: text(held.docs, `${where}'s docs`),
    configurations: each(held, "configurations", where, configuration),
  };
}

function sample(value: unknown, where: string): Sample {
  const held = fields(value, where);
  const energy = held.energy as Fields | null | undefined;
  const direction = held.direction as Fields | null | undefined;
  const [low, high] = Array.isArray(direction?.theta) ? direction.theta : [];
  return {
    name: text(held.name, `${where}'s name`),
    title: optional(held.title, `${where}'s title`, text),
    file: optional(held.file, `${where}'s file`, text),
    particle: typeof held.particle === "string" ? held.particle : null,
    energy:
      typeof energy?.value === "number" && typeof energy.unit === "string"
        ? { value: energy.value, unit: energy.unit }
        : null, // a spectrum, say: its file tells
    theta:
      typeof low === "number" && typeof high === "number"
        ? { low, high, unit: direction?.unit === "deg" ? "°" : ` ${direction?.unit ?? ""}` }
        : null,
    stages: each(held, "stages", where, text),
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
      typeof given === "object" && given !== null
        ? { from: "geometry" }
        : optional(given, `${where}'s default`, scalar),
  };
}

/** What a problem writes for a setting: `70 keV`, or a mapping as in YAML. */
function given(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(given).join(", ")}]`;
  if (typeof value !== "object" || value === null) return String(value);
  const items = Object.entries(value);
  if ("value" in value && "unit" in value && items.length === 2)
    return `${value.value} ${value.unit}`;
  return `{${items.map(([name, each]) => `${name}: ${given(each)}`).join(", ")}}`;
}

function binding(value: unknown, where: string): Binding {
  const held = fields(value, where);
  return {
    binding: text(held.binding, `${where}'s name`),
    evaluator: optional(held.evaluator, `${where}'s evaluator`, text),
    implementation: text(held.implementation, `${where}'s implementation`),
    samples: each(held, "samples", where, text),
    collections: map(held.collections, `${where}'s collections`, text),
    settings: map(held.settings, `${where}'s settings`, given),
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
    rules: each(held, "rules", where, (rule, at) => {
      const { target, value: set } = fields(rule, at);
      return { target: text(target, at), value: text(set, at) };
    }),
    parameters: each(held, "parameters", where, parameter),
    samples: each(held, "samples", where, sample),
    includes: each(held, "includes", where, text),
    bindings: each(held, "bindings", where, binding),
    usedBy: each(held, "usedBy", where, text),
  };
}

function sampleFile(value: unknown, where: string): SampleFile {
  const held = fields(value, where);
  return {
    kind: "samples",
    ...item(held, where),
    note: optional(held.note, `${where}'s note`, text),
    members: each(held, "members", where, sample),
    usedBy: each(held, "usedBy", where, text),
  };
}

function evaluator(value: unknown, where: string): Evaluator {
  const held = fields(value, where);
  const maybe = (name: string) => optional(held[name], `${where}'s ${name}`, text);
  return {
    kind: "evaluator",
    ...item(held, where),
    version: maybe("version"),
    file: text(held.file, `${where}'s file`),
    class: text(held.class, `${where}'s class`),
    helpers: each(held, "helpers", where, text),
    summary: maybe("summary"),
    applies: maybe("applies"),
    labels: each(held, "labels", where, (given, at) => {
      const found = fields(given, at);
      return { group: text(found.group, at), labels: each(found, "labels", at, text) };
    }),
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
        artifacts: each(found, "artifacts", at, text),
        about: optional(found.about, at, text),
      };
    }),
    settings: each(held, "settings", where, (setting, at) => {
      const found = fields(setting, at);
      const given = found.default;
      return {
        name: text(found.name, at),
        type: text(found.type, at),
        unit: optional(found.unit, at, text),
        required: flag(found.required),
        about: optional(found.about, at, text),
        default:
          given === undefined ? null : typeof given === "string" ? given : JSON.stringify(given),
      };
    }),
    metrics: each(held, "metrics", where, (metric, at) => {
      const found = fields(metric, at);
      return {
        stage: optional(found.stage, at, text),
        name: text(found.name, at),
        unit: text(found.unit, at),
      };
    }),
    artifacts: each(held, "artifacts", where, (artifact, at) => {
      const found = fields(artifact, at);
      return { name: text(found.name, at), about: text(found.about, at) };
    }),
    incomplete: each(held, "incomplete", where, text),
    usedBy: each(held, "usedBy", where, (use, at) => {
      const found = fields(use, at);
      return { problem: text(found.problem, at), binding: text(found.binding, at) };
    }),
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
  const found: Hub = {
    repository: text(hub.repository, "hub's repository"),
    revision: text(hub.revision, "hub's revision"),
    pin: optional(fields(held.k4opt, "k4opt").pin, "k4opt's pin", text),
    groups: each(held, "labels", "hub.json", text),
    texts: new Map(texts),
    studies: each(held, "studies", "k4OptHub", study),
    problems: each(held, "problems", "k4OptHub", problem),
    samples: each(held, "samples", "k4OptHub", sampleFile),
    evaluators: each(held, "evaluators", "k4OptHub", evaluator),
  };
  if (!/^https:\/\/github\.com\/[\w.-]+\/[\w.-]+$/.test(found.repository))
    throw new ReadError("the catalog of k4OptHub names a repository Studio does not know");
  return found;
}

export const entriesOf = (hub: Hub): Entry[] => [
  ...hub.studies,
  ...hub.problems,
  ...hub.samples,
  ...hub.evaluators,
];

/** The page of `file` on GitHub, as the catalog describes it. */
export const sourceOf = (hub: Hub, file: string) =>
  `${hub.repository}/blob/${hub.revision}/${file.split("/").map(encodeURIComponent).join("/")}`;
