// What the Study view shows, made of a study's map and the definition beside it in the file, with
// what its trials recorded. No scientific rule is decided here: which tasks exist, what they read,
// how often they run anew and which samples are alike come from the map (map/read.ts).

import { exact, type Scalar } from "../results/format";
import { type Measured, measured, titled } from "../results/names";
import { fields, labelOf, list, optional, ReadError, type Results, text } from "../results/read";
import { type GeometryDefinition, geometryOf } from "./geometry";
import { type MapData, type MapEdge, type MapNode, readMap, resolve } from "./read";

type Fields = Record<string, unknown>;

export interface Param {
  key: string;
  ids: string[];
  name: string;
  title: string;
  unit: string;
  /** The level that searches it; `null` for one fixed for the whole study. */
  level: number | null;
  /** The values it is searched in, as they read; `null` for a range. */
  values: string[] | null;
  /** The same values as the definition holds them: numbers, names or true and false. */
  domain: unknown[] | null;
  range: [string, string] | null;
  /** The ends of that range as they are, to place values along it: `range` is rounded to read. */
  bounds: [number, number] | null;
  /** Its value, where it is fixed. */
  fixed: string | null;
  /** Where its value is from, if it is not searched: in words. */
  held: string;
  /** What it sets: constants of the geometry, options of stages and evaluators. */
  sets: string[];
}

/** A parameter of another level, as a pass takes it: tried by the pass above, or chosen below. It
 * is no node of the map: its id is its key, and what it sets are the edges `sets` from `from` of its
 * parameter into its pass (`setsOf`). */
export interface Value {
  key: string;
  ids: string[];
  param: Param;
  isChosen: boolean;
  /** The node it comes from: the parameter, or the choice of the level below. */
  from: string;
}

export interface Stage {
  key: string;
  ids: string[];
  title: string;
  /** What runs it: an executor (ddsim, k4run), or a file. */
  by: string;
  /** How often it runs anew, in words: `every candidate`, `once, shared by 5`. */
  planned: string;
  fresh: number | null;
  /** The node of the first of the samples it stands for. */
  node: MapNode;
}

export interface Evaluator {
  key: string;
  ids: string[];
  title: string;
  role: "judged" | "required" | "diagnostic";
  /** The inputs it reads by role, as `em + had`, where it names them. */
  roles: string[];
  /** How many inputs it reads, if it combines several: results of other evaluators, or samples. */
  gathers: number;
  /** Whether those are samples themselves, not what other evaluators measured on them. */
  samples: boolean;
  /** The stage of its own sample whose output it reads. */
  reads: string | null;
  /** Whether a later evaluator reads what it measures. */
  feeds: boolean;
  node: MapNode;
}

/** The file an evaluator is from, as far as it is recorded. */
export interface SourceFile {
  sha256: string | null;
  /** The SHA-256 of the files beside it that it imports. */
  helpers: string[];
  commit: string | null;
  isChanged: boolean;
}

/** A metric an evaluator declares. */
export interface Declared {
  metric: string;
  unit: string;
  /** What it is, in the words of the evaluator; `null` where it does not say. */
  about: string | null;
}

/** The tasks of one sample, or of a group of alike samples shown as one. */
export interface Strip {
  key: string;
  ids: string[];
  title: string;
  /** The samples it stands for: one, or a group of alike ones. */
  members: string[];
  /** How each member is called within the group: `10`, `20` of `10 · 20 GeV γ`. */
  labels: string[];
  /** The unit those labels share, if any. */
  unit: string;
  /** A short sign of what is fired: γ, π⁰. */
  glyph: string;
  /** The events of each member, in the order of `members`; `null` where none are simulated. */
  events: (number | null)[];
  stages: Stage[];
  evaluators: Evaluator[];
}

export interface End {
  key: string;
  ids: string[];
  kind: "objective" | "constraint" | "choice";
  title: string;
  /** The label of the metric, as the trials record it: `[sample/]evaluator/metric`. */
  label: string;
  /** The evaluator, and the metric of it that it asks for, as the study names them. */
  evaluator: string;
  metric: string;
  /** The sample it is measured on, if of one. */
  sample: string | null;
  /** All its definition says but the sample: the same for two that ask the same of two samples. */
  asks: string;
  isUp: boolean;
  unit: string;
  /** Of a constraint: `≤ 60`. */
  bound: string;
  /** Of a choice: the constraints its winner must meet, and the parameters it chooses. */
  within: string[];
  chooses: Param[];
  /** Of a choice: the values it chose for each parameter, once for every trial of the level above
   * (of any trial above that), as recorded. */
  chosen: Map<string, unknown[]>;
  direction: string;
}

/** Objectives, or constraints, that ask the same of samples shown as one: they share a card while
 * those samples do. Each decides on its own all the same. */
export interface EndGroup {
  key: string;
  ids: string[];
  kind: "objective" | "constraint";
  /** What they are called without their sample. */
  title: string;
  /** The key of the pipeline of their samples. */
  strip: string;
  ends: End[];
  /** What the sample of each is called, in the order of `ends`. */
  names: string[];
}

export interface Pass {
  level: number;
  /** Its number on the page: the deepest pass, which runs first, is 1. */
  index: number;
  title: string;
  why: string;
  params: Param[];
  values: Value[];
  strips: Strip[];
  /** Evaluators of no sample: of the geometry alone, or combining others. */
  evaluators: Evaluator[];
  ends: End[];
  /** Those of `ends` that ask the same of alike samples, two or more each. */
  groups: EndGroup[];
  /** Every node at its level. */
  ids: string[];
}

/** What is repeated for each candidate of a level that has levels below it: the steps of those
 * levels, and the one that measures the candidate with the best of them. */
export interface Loop {
  level: number;
  title: string;
  /** How many candidates it goes through; `null` where that is not known. */
  why: string | null;
  /** What comes after each round. */
  next: string;
}

export interface Geometry extends GeometryDefinition {
  key: string;
  ids: string[];
  title: string;
  /** The searched parameters that set something of it: they vary from candidate to candidate. */
  varies: Param[];
  /** The parameters fixed for the whole study that set something of it. */
  fixed: Param[];
}

/** A trial of the top study, as far as the cards show it. */
export interface Tried {
  number: number;
  outcome: string;
  candidate: ReadonlyMap<string, unknown>;
  objectives: ReadonlyMap<string, { value: number; uncertainty: number | null }>;
}

export interface Model {
  map: MapData;
  definition: Fields;
  params: Param[];
  /** The parameters of the top level, and those fixed: they stand left of everything. */
  outer: Param[];
  geometry: Geometry;
  /** Whether anything is searched or decided: not in a problem alone, or a study of one design. */
  isSearched: boolean;
  /** Whether the problem is only a frame around one evaluator, to be filled in by the reader. */
  isSketch: boolean;
  /** The passes from the deepest, which runs first, to the top. */
  passes: Pass[];
  /** The loops around the passes, from the outermost; none in a study of one level. */
  loops: Loop[];
  /** What each evaluator measures, by its name. */
  metrics: Map<string, Declared[]>;
  /** What each evaluator says of how it measures, of those that say it. */
  abouts: Map<string, string>;
  /** The class that implements each evaluator. */
  classes: Map<string, string>;
  /** The file each evaluator is from: its SHA-256, and the commit of it, where they are recorded. */
  sources: Map<string, SourceFile>;
  /** The trials the top study recorded, and how many it had. */
  tried: Tried[];
}

/** The map of `results`, or why it cannot be shown. A map that is refused never stops its results
 * from opening. */
export function mapOf(results: Results): { model: Model } | { problem: string } {
  let made = MADE.get(results);
  if (made === undefined) {
    made = make(results);
    MADE.set(results, made);
  }
  return made;
}

/** The map of what did not run: of a plan alone, without a trial. `null` if it cannot be shown. */
export function mapOfPlan({ map, study }: Plan): Model | null {
  try {
    return modelOf(readMap(map, study), study, { trials: [], scope: { level: 0 } });
  } catch {
    return null;
  }
}

/** What k4opt says of a study before it runs: its map, and the record it is a map of. */
export interface Plan {
  map: unknown;
  study: Fields;
}

/** The kinds of node that decide something of a study. */
const DECIDES: ReadonlySet<string> = new Set(["objective", "constraint", "choice"]);

/** What a map takes from the results of a study. */
type Recorded = Pick<Results, "trials"> & { scope: { level: number } };

/** The map of each study read, made once. */
const MADE = new WeakMap<Results, { model: Model } | { problem: string }>();

function make(results: Results): { model: Model } | { problem: string } {
  const source = results.source;
  if (source === null) return { problem: "the file holds none" };
  try {
    return { model: modelOf(readMap(source.map, source.study), source.study, results) };
  } catch (error) {
    if (error instanceof ReadError) return { problem: error.message };
    return { problem: "it does not hold together" };
  }
}

const number = (value: unknown) =>
  typeof value === "number" ? String(+value.toPrecision(6)) : String(value);

/** A value to choose from, or a fixed one, as the results write it: rounded, it could be another's. */
const exactly = (value: unknown) => exact(value as Scalar);

/** A unit as it is written beside a value; none for a pure number. */
export function unitOf(unit: unknown): string {
  return typeof unit !== "string" || unit === "1" ? "" : unit.replace("sqrt(GeV)", "√GeV");
}

/** How a parameter that is not searched has its value: by the study, or from its problem. */
function heldAs(value: unknown, standard: unknown, isSearched: boolean): string {
  if (value === undefined && standard === "geometry") return "from the geometry";
  if (value === undefined) return "yours to set";
  return !isSearched && value === standard ? "default" : "fixed";
}

/** The sign a title ends in, as `10 GeV γ` does; else a dot. */
const signOf = (title: string) => title.match(/(?:^|\s)(\S{1,3})$/)?.[1] ?? "•";

/** A title within a sentence: without its capital, unless it holds a name or an abbreviation. */
export function lower(title: string): string {
  return /^[A-Z][a-z]/.test(title) && !/[A-Z]/.test(title.slice(1))
    ? title.charAt(0).toLowerCase() + title.slice(1)
    : title;
}

/** `title` with what follows its `·`, such as `10 GeV γ`, kept on one line. */
export const whole = (title: string) =>
  title.replace(/ · (.*)$/, (_, sample) => `\u00a0· ${sample.replaceAll(" ", "\u00a0")}`);

/** `a`, `a and b`, `a, b and c`. */
export function listed(words: string[]): string {
  return words.length < 2
    ? (words[0] ?? "")
    : `${words.slice(0, -1).join(", ")} and ${words.at(-1)}`;
}

export function some(n: number, word: string): string {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

/** `titles` where they tell the samples apart, else their `names`, which always do. Of titles alike
 * but for the parentheses at their end ("Photons (1 GeV, 90 deg)"), what those hold. */
function labelsOf(titles: string[], names: string[]): string[] {
  if (new Set(titles).size < titles.length) return names;
  const parts = titles.map((title) => /^(.+) \(([^()]+)\)$/.exec(title));
  const isAlike = titles.length > 1 && parts.every((part) => part && part[1] === parts[0]?.[1]);
  return isAlike ? parts.map((part) => part?.[2] ?? "") : titles;
}

export const GLYPHS: Record<string, string> = {
  gamma: "γ",
  pi0: "π⁰",
  "pi-": "π⁻",
  "pi+": "π⁺",
  "mu-": "μ⁻",
  "mu+": "μ⁺",
  "e-": "e⁻",
  "e+": "e⁺",
  kaon0L: "K⁰",
  neutron: "n",
  proton: "p",
};

function modelOf(map: MapData, study: Fields, results: Recorded): Model {
  const definition = fields(fields(study.problem, "the problem").definition, "the definition");
  const roots = { problem: definition, optimization: study.optimization };
  const optimization: Fields[] = [];
  for (let level: unknown = study.optimization; level; level = (level as Fields).inner)
    optimization.push(fields(level, "the optimization"));
  const samples = fields(definition.samples ?? {}, "the samples");
  const sampleOf = (name: string) => fields(samples[name], `the sample ${name}`);
  const nodes = map.nodes;
  const edges = map.edges;
  const depth = map.levels.length - 1;
  /** How many trials the study runs, or has recorded where it does not say. */
  const topTrials = map.levels[0]?.trials ?? results.trials.length;
  /** How many each study of `level` runs; `null` where that is not known. */
  const trialsOf = (level: number) =>
    level === 0 ? topTrials : (map.levels[level]?.trials ?? null);
  const fixed = fields(optimization[0]?.fixed ?? {}, "the fixed values");

  const metrics = new Map<string, Declared[]>();
  const abouts = new Map<string, string>();
  const classes = new Map<string, string>();
  const sources: Model["sources"] = new Map();
  for (const [name, value] of Object.entries(fields(study.implementations ?? {}, "evaluators"))) {
    const held = fields(value, `the evaluator ${name}`);
    if (typeof held.class === "string") classes.set(name, held.class);
    const words = fields(held.description ?? {}, `the description of ${name}`);
    const summary = optional(words.summary, `the summary of ${name}`, text);
    if (summary !== null) abouts.set(name, summary);
    const said = fields(words.metrics ?? {}, `the described metrics of ${name}`);
    const source = fields(held.source ?? {}, `the source of ${name}`);
    const revision = fields(source.revision ?? {}, `the revision of ${name}`);
    const known = (value: unknown) => (typeof value === "string" ? value : null);
    sources.set(name, {
      sha256: known(source.sha256),
      helpers: Object.values(fields(source.helpers ?? {}, `the helpers of ${name}`)).map(String),
      commit: known(revision.commit),
      isChanged: revision.dirty === true,
    });
    metrics.set(
      name,
      list(held.metrics ?? [], `the metrics of ${name}`).map((entry) => {
        const metric = fields(entry, `a metric of ${name}`);
        const called = text(metric.metric, `a metric of ${name}`);
        return {
          metric: called,
          unit: unitOf(metric.unit),
          about: optional(said[called], `the description of ${called}`, text),
        };
      }),
    );
  }
  const unitOfMetric = (held: Fields) =>
    unitOf(held.unit) ||
    (metrics.get(String(held.evaluator)) ?? []).find((m) => m.metric === held.metric)?.unit ||
    "";

  const isSketch = definition.name === "yours"; // as k4opt calls it (map_alone in k4opt/hub/maps.py)
  const isSearched = [...nodes.values()].some(
    (n) => DECIDES.has(n.kind) || (n.kind === "parameter" && n.level !== null),
  );
  const params: Param[] = Object.entries(fields(definition.parameters, "the parameters")).map(
    ([name, value]) => {
      const held = fields(value, `the parameter ${name}`);
      const key = `parameter:${name}`;
      const level = nodes.get(key)?.level ?? null;
      const domain =
        level === null
          ? null
          : fields(fields(optimization[level]?.parameters ?? {}, "the domains")[name] ?? {}, name);
      const range = domain?.range === undefined ? null : list(domain.range, `${name}'s range`);
      return {
        key,
        ids: [key],
        name,
        title: typeof held.title === "string" ? held.title : name,
        unit: unitOf(held.unit),
        level,
        values: domain?.values === undefined ? null : list(domain.values, name).map(exactly),
        domain: domain?.values === undefined ? null : list(domain.values, name),
        range: range === null ? null : [number(range[0]), number(range[1])],
        bounds: range === null ? null : [Number(range[0]), Number(range[1])],
        fixed: Object.hasOwn(fixed, name) ? exactly(fixed[name]) : null,
        held: heldAs(fixed[name], held.default, isSearched),
        sets: [
          ...new Set(
            edges.flatMap((e) => (e.kind === "sets" && e.parameter === name ? [e.what ?? ""] : [])),
          ),
        ],
      };
    },
  );
  const byName = new Map(params.map((p) => [p.name, p]));
  const titlesOf = (level: number) =>
    (map.levels[level]?.searches ?? []).map((name) => lower(byName.get(name)?.title ?? name));
  const perDesign = (level: number) =>
    titlesOf(level).length > 2 ? "design" : listed(titlesOf(level));

  /** How many candidates of `level` are tried, each time it is searched; `null` where that is not
   * known. */
  const tries = (level: number) => {
    const n = trialsOf(level);
    return n === null ? null : some(n, titlesOf(level).length > 1 ? "combination" : "value");
  };
  /** The parameters of every level below `level`, or how many they are. */
  const bestBelow = (level: number) => {
    const titles = map.levels.slice(level + 1).flatMap((_, i) => titlesOf(level + 1 + i));
    return titles.length > 3 ? `values of ${titles.length} parameters` : listed(titles);
  };

  /** How often a task runs anew, in words; nothing where one design is all there is. */
  const planned = (node: MapNode): string => {
    if (isSketch) return "";
    if (node.given === "file") return "from a file";
    if (node.given !== null) return "supplied";
    const host = nodes.get(node.inside ?? "");
    if (host) return `within ${host.name ?? "its stage"}`;
    if (!isSearched) return "";
    const level = node.level ?? 0;
    if (node.fresh === level)
      return depth === 0 || level === 0 ? "every candidate" : "every setting";
    if (node.fresh === null) return "once, for all";
    let shared: number | null = 1;
    for (let l = node.fresh + 1; l <= level; l++) {
      const n = trialsOf(l);
      shared = shared === null || n === null ? null : shared * n;
    }
    return shared === null ? "once, shared" : `once, shared by ${shared}`;
  };

  const judged = new Set(edges.filter((e) => e.kind === "measures").map((e) => e.source));
  const evaluator = (ids: string[]): Evaluator => {
    const [id = ""] = ids;
    const node = nodes.get(id) as MapNode;
    // every input it reads, also one another path implies: that is drawn the shorter way, and
    // read all the same
    const reads = edges.filter(
      (e) => e.kind === "reads" && e.target === id && nodes.get(e.source)?.kind !== "geometry",
    );
    const drawn = reads.filter((e) => !e.implied);
    return {
      key: id,
      ids,
      title: node.name ?? id,
      role: judged.has(id) ? "judged" : node.required ? "required" : "diagnostic",
      roles: [...new Set(reads.flatMap((e) => (e.role ? [e.role] : [])))],
      gathers: node.sample ? 0 : reads.length,
      samples: reads.every((e) => nodes.get(e.source)?.kind === "stage"),
      reads: node.sample ? (nodes.get(drawn[0]?.source ?? "")?.name ?? null) : null,
      feeds: edges.some((e) => e.kind === "reads" && !e.implied && e.source === id),
      node,
    };
  };

  /** What the choice of `level` chose for `name`, for every trial of every study of the level above:
   * a trial records the values its inner study chose, beside its own. */
  const chosenAt = (level: number, name: string): unknown[] => {
    const found: unknown[] = [];
    const visit = (study: Recorded) => {
      for (const trial of study.trials) {
        if (study.scope.level === level - 1) {
          if (trial.selected !== null && trial.candidate.has(name))
            found.push(trial.candidate.get(name));
        } else if (trial.inner !== null) visit(trial.inner);
      }
    };
    visit(results);
    return found;
  };

  // objectives and constraints are called as the results call them: by title, then with the sample
  const asMeasured = (value: unknown): Measured => {
    const held = fields(value, "an objective or constraint");
    return {
      label: labelOf(held, "an objective or constraint"),
      metric: String(held.metric),
      title: typeof held.title === "string" ? held.title : null,
      sample: typeof held.sample === "string" ? held.sample : null,
    };
  };
  const calledSamples = titled(
    Object.keys(samples).map((name) => {
      const title = sampleOf(name).title;
      return { name, title: typeof title === "string" ? title : null };
    }),
  );
  const calledObjectives = measured(
    [
      ...list(optimization[0]?.objectives ?? [], "the objectives"),
      ...optimization.slice(1).map((level) => level.objective),
    ].map(asMeasured),
    calledSamples,
  );
  const calledConstraints = measured(
    list(optimization[0]?.constraints ?? [], "the constraints").map(asMeasured),
    calledSamples,
  );

  const end = (node: MapNode): End => {
    const held = fields(resolve(roots, node.defined), `what ${node.id} stands for`);
    const called = node.kind === "constraint" ? calledConstraints : calledObjectives;
    const title =
      called.get(labelOf(held, `what ${node.id} stands for`)) ??
      (typeof held.title === "string" ? held.title : String(held.metric));
    const unit = unitOfMetric(held);
    const { sample, ...rest } = held;
    const about = {
      label: labelOf(held, `what ${node.id} stands for`),
      evaluator: String(held.evaluator),
      metric: String(held.metric),
      sample: typeof sample === "string" ? sample : null,
      asks: canonical([node.kind, rest]),
    };
    if (node.kind === "choice") {
      const constraints = list(optimization[0]?.constraints ?? [], "the constraints").map((c) =>
        fields(c, "a constraint"),
      );
      return {
        key: node.id,
        ids: [node.id],
        kind: "choice",
        title,
        ...about,
        isUp: node.direction === "maximize",
        unit,
        bound: "",
        direction: node.direction ?? "",
        within: constraints
          .filter((c) => node.within.includes(labelOf(c, "a constraint")))
          .map(
            (c) => `${calledConstraints.get(labelOf(c, "a constraint")) ?? c.metric} ${boundOf(c)}`,
          ),
        chooses: node.chooses.flatMap((name) => byName.get(name) ?? []),
        chosen: new Map(node.chooses.map((name) => [name, chosenAt(node.level ?? 0, name)])),
      };
    }
    return {
      key: node.id,
      ids: [node.id],
      kind: node.kind === "constraint" ? "constraint" : "objective",
      title,
      ...about,
      isUp: held.direction === "maximize",
      unit,
      bound: node.kind === "constraint" ? boundOf(held) : "",
      direction: typeof held.direction === "string" ? held.direction : "",
      within: [],
      chooses: [],
      chosen: new Map(),
    };
  };
  const boundOf = (held: Fields) => {
    const unit = unitOfMetric(held);
    const bounds = [
      held.min === undefined || held.min === null ? "" : `≥ ${number(held.min)}`,
      held.max === undefined || held.max === null ? "" : `≤ ${number(held.max)}`,
    ].filter(Boolean);
    return `${bounds.join(", ")}${unit ? ` ${unit}` : ""}`;
  };

  const strip = (level: number, members: string[]): Strip => {
    const [first = ""] = members;
    const own = [...nodes.values()].filter((n) => n.level === level && n.sample === first);
    const of = (name: string) => members.map((member) => `${level}/${member}/${name}`);
    const titleOf = (sample: string) => {
      const { title, generation } = sampleOf(sample);
      const gun = (generation ?? {}) as Fields;
      const fired = (gun.energy ?? gun.momentum) as Fields | undefined;
      if (typeof title === "string") return title;
      return typeof fired?.value === "number" && typeof gun.particle === "string"
        ? `${number(fired.value)} ${fired.unit} ${gun.particle}`
        : sample;
    };
    // a group reads by the values of one setting of the gun where that is all that differs
    const scan = members.length > 1 ? scanOf(members.map(sampleOf)) : null;
    const particles = members.map((m) => (sampleOf(m).generation as Fields | undefined)?.particle);
    const [particle] = particles;
    const isOneParticle = particles.every((p) => p !== undefined && p === particle);
    const firstTitle = sampleOf(first).title;
    const glyph =
      members.length > 1 && !isOneParticle
        ? String(members.length)
        : typeof firstTitle === "string" && members.length === 1
          ? (GLYPHS[String(particle)] ?? signOf(firstTitle))
          : (GLYPHS[String(particle)] ?? String(particle ?? first).slice(0, 2));
    const stageOf = (node: MapNode): Stage => {
      const held = sampleOf(first)[node.name ?? ""] as Fields | undefined;
      const executor = typeof held?.executor === "string" ? held.executor : null;
      return {
        key: node.id,
        ids: of(node.name ?? ""),
        title: node.name ?? node.id,
        by: executor ?? (node.given === "supplied" ? "supplied" : isSketch ? "yours" : "file"),
        planned: planned(node),
        fresh: node.given === null && node.inside === null ? node.fresh : null,
        node,
      };
    };
    return {
      key: `${level}/strip/${first}`,
      // the stages that run within another, as ddsim fires its particle gun: no tile of their own
      ids: own
        .filter((n) => n.kind === "stage" && n.inside !== null)
        .flatMap((n) => of(n.name ?? ""))
        .filter((id) => nodes.has(id)),
      title: members.length > 1 ? `${members.length} samples` : titleOf(first),
      members,
      labels: scan?.labels ?? labelsOf(members.map(titleOf), members),
      unit: scan?.unit ?? "",
      glyph,
      events: members.map(
        (member) =>
          [...nodes.values()].find(
            (n) => n.level === level && n.sample === member && n.events !== null,
          )?.events ?? null,
      ),
      stages: own.filter((n) => n.kind === "stage" && n.inside === null).map(stageOf),
      evaluators: own.filter((n) => n.kind === "evaluator").map((n) => evaluator(of(n.name ?? ""))),
    };
  };

  /** Those of `ends` that ask the same of samples `strips` shows as one. */
  const groupsOf = (strips: Strip[], ends: End[]): EndGroup[] =>
    strips.flatMap((strip) => {
      const alike = new Map<string, End[]>();
      for (const member of strip.members)
        for (const end of ends)
          if (end.sample === member) alike.set(end.asks, [...(alike.get(end.asks) ?? []), end]);
      return [...alike.values()].flatMap((own): EndGroup[] => {
        const [first] = own;
        if (first === undefined || own.length < 2 || first.kind === "choice") return [];
        const names = own.map((end) => calledSamples.get(end.sample ?? "") ?? end.sample ?? "");
        // called as each is, up to its sample; by the whole label where the results have to
        const suffix = ` · ${names[0]}`;
        const isTitled = own.every((end, i) => end.title.endsWith(` · ${names[i]}`));
        return [
          {
            key: `${first.key}/alike`,
            ids: own.flatMap((end) => end.ids),
            kind: first.kind,
            title: isTitled
              ? first.title.slice(0, -suffix.length)
              : first.label.slice(`${first.sample}/`.length),
            strip: strip.key,
            ends: own,
            names,
          },
        ];
      });
    });

  const pass = (level: number): Pass => {
    const here = [...nodes.values()].filter((n) => n.level === level && n.kind !== "parameter");
    const withTasks = Object.keys(samples).filter((s) => here.some((n) => n.sample === s));
    const strips: Strip[] = [];
    const done = new Set<string>();
    for (const sample of withTasks) {
      if (done.has(sample)) continue;
      const group = map.alike.find((g) => g.includes(sample));
      const members = group ? group.filter((s) => withTasks.includes(s)) : [sample];
      for (const member of members) done.add(member);
      strips.push(strip(level, members));
    }
    const values: Value[] = [];
    for (const edge of edges) {
      if (edge.kind !== "sets" || !edge.target.startsWith(`${level}/`)) continue;
      if (edge.target.endsWith("/geometry")) continue;
      const param = byName.get(edge.parameter ?? "");
      if (param === undefined) continue;
      const isChosen = nodes.get(edge.source)?.kind === "choice";
      if (!isChosen && (param.level === level || (param.level ?? 0) === 0)) continue;
      if (values.some((v) => v.param === param)) continue;
      values.push({
        key: `${level}/value/${param.name}`,
        ids: [`${level}/value/${param.name}`],
        param,
        isChosen,
        from: edge.source,
      });
    }
    const ends = here
      .filter((n) => n.kind === "objective" || n.kind === "constraint" || n.kind === "choice")
      .map(end);
    const own = titlesOf(level);
    // the deepest level is optimized within one step; of each above it, a step measures its
    // candidates with the best of the levels below: by what, the cards that decide say
    const isMeasured = level < depth;
    const title =
      depth === 0
        ? `Evaluate each ${perDesign(0)}`
        : isMeasured
          ? "Measure"
          : `Optimize the ${listed(own)}`;
    const why =
      depth === 0
        ? own.length > 2
          ? `${own.length} parameters vary together`
          : some(topTrials, "candidate")
        : isMeasured
          ? `with the best ${bestBelow(level)}`
          : [tries(level), `for each ${perDesign(level - 1)}`].filter(Boolean).join(" ");
    return {
      level,
      index: depth - level + 1,
      title,
      why,
      params: params.filter((p) => p.level === level && level > 0),
      values,
      strips,
      evaluators: here
        .filter((n) => n.kind === "evaluator" && !n.sample)
        .map((n) => evaluator([n.id])),
      ends,
      groups: groupsOf(strips, ends),
      ids: here.map((n) => n.id),
    };
  };

  const shaping = params.filter((p) =>
    edges.some(
      (e) =>
        e.kind === "sets" && e.parameter === p.name && nodes.get(e.target)?.kind === "geometry",
    ),
  );

  const passes: Pass[] = [];
  for (let level = depth; level >= 0; level--) passes.push(pass(level));
  const loops = map.levels.slice(0, -1).map((_, level) => ({
    level,
    title: `For each ${perDesign(level)}`,
    why: tries(level),
    // on a wire, which has no room for long names
    next: perDesign(level).length > 48 ? "next" : `next ${perDesign(level)}`,
  }));
  const geometry = geometryOf(definition.geometry);
  return {
    map,
    definition,
    params,
    outer: params.filter((p) => (p.level ?? 0) === 0),
    isSearched,
    isSketch,
    passes,
    loops,
    metrics,
    abouts,
    classes,
    sources,
    geometry: {
      ...geometry,
      key: "geometry",
      ids: map.levels.map((l) => `${l.level}/geometry`).filter((id) => nodes.has(id)),
      title: geometry.file.replace(/^.*\//, "").replace(/\.xml$/, ""),
      varies: shaping.filter((p) => p.level !== null),
      fixed: shaping.filter((p) => p.level === null),
    },
    tried: results.trials.map((trial) => ({
      number: trial.number,
      outcome: trial.outcome,
      candidate: trial.candidate,
      objectives: trial.objectives,
    })),
  };
}

/** Everything `ids` depend on and influence, over every dependency, drawn or not. */
export function trace(
  model: Model,
  ids: readonly string[],
  way: "both" | "up" | "down" = "both",
): Set<string> {
  const found = new Set(ids);
  const walk = (from: "source" | "target", to: "source" | "target") => {
    const seen = new Set(ids);
    const waiting = [...ids];
    const reach = (id: string) => {
      if (seen.has(id)) return;
      seen.add(id);
      found.add(id);
      waiting.push(id);
    };
    for (let at = waiting.pop(); at !== undefined; at = waiting.pop()) {
      for (const edge of model.map.edges) if (edge[from] === at) reach(edge[to]);
      // a choice depends on the values it chooses among, as much as on what measures them
      if (from === "target")
        for (const name of model.map.nodes.get(at)?.chooses ?? []) reach(`parameter:${name}`);
    }
  };
  if (way !== "up") walk("source", "target");
  if (way !== "down") walk("target", "source");
  return found;
}

export type ThingKind =
  | "parameter"
  | "value"
  | "geometry"
  | "sample"
  | "stage"
  | "evaluator"
  | "objective"
  | "constraint"
  | "choice";

/** What can be selected on the map: a card, a stage or evaluator within one, or a sample of a group. */
export interface Thing {
  key: string;
  ids: string[];
  kind: ThingKind;
  title: string;
  pass: Pass | null;
  /** The node it shows first, where it shows one. */
  node: MapNode | null;
  param?: Param;
  value?: Value;
  geometry?: Geometry;
  strip?: Strip;
  evaluator?: Evaluator;
  end?: End;
  group?: EndGroup;
}

/** Every task of `strip`, of all its samples. */
export function idsOfStrip(strip: Strip): string[] {
  return [
    ...strip.ids,
    ...strip.stages.flatMap((s) => s.ids),
    ...strip.evaluators.flatMap((e) => e.ids),
  ];
}

/** The tasks of one member of `strip`. */
export function idsOfMember(strip: Strip, member: string): string[] {
  return idsOfStrip(strip).filter((id) => id.split("/")[1] === member);
}

/** What can be selected, by its key. */
export function thingsOf(model: Model): Map<string, Thing> {
  const things = new Map<string, Thing>();
  const node = (ids: string[]) => model.map.nodes.get(ids[0] ?? "") ?? null;
  const put = (thing: Omit<Thing, "node">) =>
    things.set(thing.key, { ...thing, node: node(thing.ids) });
  for (const param of model.outer)
    put({
      key: param.key,
      ids: param.ids,
      kind: "parameter",
      title: param.title,
      pass: null,
      param,
    });
  put({
    key: "geometry",
    ids: model.geometry.ids,
    kind: "geometry",
    title: model.geometry.title,
    pass: null,
    geometry: model.geometry,
  });
  for (const pass of model.passes) {
    for (const param of pass.params)
      put({ key: param.key, ids: param.ids, kind: "parameter", title: param.title, pass, param });
    for (const value of pass.values)
      put({ key: value.key, ids: value.ids, kind: "value", title: value.param.title, pass, value });
    for (const strip of pass.strips) {
      put({
        key: strip.key,
        ids: idsOfStrip(strip),
        kind: "sample",
        title: strip.title,
        pass,
        strip,
      });
      if (strip.members.length > 1)
        for (const [i, member] of strip.members.entries())
          put({
            key: `${strip.key}/${member}`,
            ids: idsOfMember(strip, member),
            kind: "sample",
            title: `${strip.labels[i]}${strip.unit ? ` ${strip.unit}` : ""}`,
            pass,
            strip,
          });
      for (const stage of strip.stages)
        put({ key: stage.key, ids: stage.ids, kind: "stage", title: stage.title, pass });
      // a stage another runs within, as ddsim fires its particle gun: no card of its own
      for (const id of strip.ids) {
        const inside = model.map.nodes.get(id);
        const host = model.map.nodes.get(inside?.inside ?? "");
        if (inside?.name && host?.name && id === strip.ids[0])
          put({
            key: id,
            ids: strip.ids,
            kind: "stage",
            title: `${inside.name}, within ${host.name}`,
            pass,
          });
      }
      for (const evaluator of strip.evaluators)
        put({
          key: evaluator.key,
          ids: evaluator.ids,
          kind: "evaluator",
          title: evaluator.title,
          pass,
          evaluator,
        });
    }
    for (const evaluator of pass.evaluators)
      put({
        key: evaluator.key,
        ids: evaluator.ids,
        kind: "evaluator",
        title: evaluator.title,
        pass,
        evaluator,
      });
    for (const end of pass.ends)
      put({ key: end.key, ids: end.ids, kind: end.kind, title: end.title, pass, end });
    for (const group of pass.groups)
      put({ key: group.key, ids: group.ids, kind: group.kind, title: group.title, pass, group });
  }
  return things;
}

/** The edges that lead into or out of `ids`. */
export function edgesOf(model: Model, ids: readonly string[], way: "in" | "out"): MapEdge[] {
  const end = way === "in" ? "target" : "source";
  return model.map.edges.filter((edge) => ids.includes(edge[end]));
}

/** The events of samples shown together: `200 events`, `200 events each`, or, where they differ,
 * `1,000 to 2,000 events`; `null` where none are simulated. */
export function eventsOf(events: readonly (number | null)[]): string | null {
  const known = events.filter((n): n is number => n !== null);
  if (known.length === 0) return null;
  const [low, high] = [Math.min(...known), Math.max(...known)];
  const text = (n: number) => n.toLocaleString("en");
  if (low !== high) return `${text(low)} to ${text(high)} events`;
  return `${text(low)} events${events.length > 1 ? " each" : ""}`;
}

/** The part that stands for the node `id` most closely: a stage or evaluator before the sample that
 * holds it, a sample of a group before the group. */
export function thingOf(things: ReadonlyMap<string, Thing>, id: string): Thing | null {
  const rank = (thing: Thing) => [thing.kind === "sample" ? 1 : 0, thing.ids.length];
  let best: Thing | null = null;
  for (const thing of things.values()) {
    if (thing.kind === "value" || !thing.ids.includes(id)) continue;
    const [a = 0, b = 0] = rank(thing);
    const [c = 0, d = 0] = best === null ? [] : rank(best);
    if (best === null || a < c || (a === c && b < d)) best = thing;
  }
  return best;
}

/** Whether two values of a parameter are the same: as the definition holds them, not as they read. */
export function isSame(a: unknown, b: unknown): boolean {
  return Object.is(a, b) || (typeof a === "number" && a === b);
}

/** The edges that carry the value of `param` from `from` into the pass of `level`: of a parameter of
 * another level, as that pass takes it. */
export function setsOf(model: Model, value: Value, level: number): MapEdge[] {
  return model.map.edges.filter(
    (e) =>
      e.kind === "sets" &&
      e.source === value.from &&
      e.parameter === value.param.name &&
      e.target.startsWith(`${level}/`),
  );
}

/** Everything `thing` depends on and influences. A parameter is followed by its own value alone:
 * into what it sets at its own level, and through every choice that hands it on, never into what
 * the same choice sets of another parameter. */
export function traceOf(
  model: Model,
  thing: Thing,
  way: "both" | "up" | "down" = "both",
): Set<string> {
  const { edges, nodes } = model.map;
  const param = thing.param ?? thing.value?.param;
  let found: Set<string>;
  if (param === undefined) found = trace(model, thing.ids, way);
  else {
    found = new Set(thing.ids);
    const carried =
      thing.value && thing.pass
        ? setsOf(model, thing.value, thing.pass.level)
        : edges.filter((e) => e.kind === "sets" && e.parameter === param.name);
    if (way !== "up") {
      for (const edge of carried)
        for (const id of trace(model, [edge.target], "down")) found.add(id);
      // a parameter, through the choices that hand it on; a value, from its card on alone
      if (!thing.value) {
        for (const node of nodes.values())
          if (node.chooses.includes(param.name)) found.add(node.id);
        // and the choices of the levels between, that hand on what was chosen below them
        for (const edge of carried)
          if (nodes.get(edge.source)?.kind === "choice") found.add(edge.source);
      }
    }
    if (way !== "down" && thing.value) {
      for (const id of trace(model, [thing.value.from], "up")) found.add(id);
      found.add(param.key);
    }
  }
  // the cards of values a pass takes, lit where what they carry is
  for (const pass of model.passes)
    for (const value of pass.values)
      if (
        found.has(value.from) &&
        setsOf(model, value, pass.level).some((e) => found.has(e.target))
      )
        found.add(value.key);
  return found;
}

/** The one parameter the trials of the top study differ in, as a number, to draw what they reached
 * along: none where several vary, where it is a name or true or false, or where a trial that
 * measured something does not say it, which would then be left out. */
export function alongOf(model: Model): Param | undefined {
  const searched = model.outer.filter((p) => p.level === 0);
  const [only] = searched;
  if (only === undefined || searched.length > 1) return undefined;
  const measured = model.tried.filter((t) => t.objectives.size > 0);
  return measured.every((t) => typeof t.candidate.get(only.name) === "number") ? only : undefined;
}

/** A part the details lead to, and how. */
export interface Link {
  other: Thing;
  how: string;
  isImplied: boolean;
}

/** The parts `thing` depends on (`up`) or leads to (`down`), and how: not those within it, such as
 * the tasks of a sample. A parameter leads to what its own value sets, also through the choices
 * that hand it on; a value a pass takes comes from the parameter or choice that gives it. */
export function linksOf(
  model: Model,
  things: ReadonlyMap<string, Thing>,
  thing: Thing,
  way: "up" | "down",
): Link[] {
  const { edges } = model.map;
  const { value, param, node } = thing;
  const inside = (id: string) => thing.ids.includes(id);
  const steps: { id: string; how: string; isImplied: boolean }[] = [];
  const how = (edge: MapEdge) =>
    edge.kind === "sets"
      ? `sets ${edge.what}${model.map.nodes.get(edge.source)?.kind === "choice" && param ? ", as chosen" : ""}`
      : edge.kind === "measures"
        ? "measures"
        : edge.role
          ? `as ${edge.role}`
          : "reads";
  if (way === "down") {
    const out =
      value && thing.pass
        ? setsOf(model, value, thing.pass.level)
        : param
          ? edges.filter((e) => e.kind === "sets" && e.parameter === param.name)
          : edges.filter((e) => inside(e.source) && !inside(e.target));
    for (const edge of out)
      steps.push({ id: edge.target, how: how(edge), isImplied: edge.implied });
  } else if (value) {
    steps.push({
      id: value.from,
      how: value.isChosen ? "chooses it" : "tries it",
      isImplied: false,
    });
  } else {
    for (const edge of edges.filter((e) => inside(e.target) && !inside(e.source)))
      steps.push({ id: edge.source, how: how(edge), isImplied: edge.implied });
    for (const name of node?.chooses ?? [])
      steps.push({ id: `parameter:${name}`, how: "the values it chooses among", isImplied: false });
  }
  const found = new Map<string, Link>();
  for (const step of steps) {
    const other = thingOf(things, step.id);
    if (!other || other.key === thing.key) continue;
    const known = found.get(other.key);
    if (known === undefined || (known.isImplied && !step.isImplied))
      found.set(other.key, { other, ...step });
    else if (known.isImplied === step.isImplied && !known.how.split("; ").includes(step.how))
      known.how = `${known.how}; ${step.how}`; // one parameter may set several things of a task
  }
  return [...found.values()];
}

/** What a part is called in a list: a stage or evaluator with its sample, where its pass runs
 * several, and with its pass, in a study of several. */
export function nameOf(model: Model, thing: Thing): string {
  if ((thing.kind !== "stage" && thing.kind !== "evaluator") || !thing.pass) return thing.title;
  const strip = thing.pass.strips.find((s) => idsOfStrip(s).includes(thing.ids[0] ?? ""));
  // by its title, unless another sample of the pass has it too: then by its name
  const alike = thing.pass.strips.filter((s) => s.title === strip?.title).length > 1;
  const called = strip && (alike ? strip.members.join(", ") : strip.title);
  const sample = strip && thing.pass.strips.length > 1 ? ` · ${called}` : "";
  const pass = model.passes.length > 1 ? ` · step ${thing.pass.index}` : "";
  return `${thing.title}${sample}${pass}`;
}

/** The best value of the objective `end` among the trials that meet every constraint: those that
 * do not are no candidates, however good their value. `null` where none does. */
export function bestOf(
  model: Model,
  end: End,
): { number: number; value: number; uncertainty: number | null } | null {
  let best: { number: number; value: number; uncertainty: number | null } | null = null;
  for (const trial of model.tried) {
    const got = trial.objectives.get(end.label);
    if (got === undefined || trial.outcome !== "complete") continue;
    if (best === null || (end.isUp ? got.value > best.value : got.value < best.value))
      best = { number: trial.number, value: got.value, uncertainty: got.uncertainty };
  }
  return best;
}

/** `value` as text whose objects have their keys in order: two alike values read alike. */
export function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  if (value !== null && typeof value === "object")
    return `{${Object.keys(value)
      .sort()
      .map((key) => `${JSON.stringify(key)}:${canonical((value as Fields)[key])}`)
      .join(",")}}`;
  return JSON.stringify(value) ?? "null";
}

/** What tells the samples `held` apart where they are alike but for their titles and one number of
 * the particle gun, or one range of angles: its value in each, in one unit. */
function scanOf(held: Fields[]): { labels: string[]; unit: string } | null {
  const read = (key: string, sample: Fields): [label: string, unit: unknown] | null => {
    const gun = (sample.generation ?? {}) as Fields;
    if (key === "theta" || key === "phi") {
      const { [key]: range, unit } = (gun.direction ?? {}) as Fields;
      if (!Array.isArray(range)) return null;
      return [[...new Set(range.map(number))].join("–"), unit === "deg" ? "°" : unit];
    }
    const { value, unit } = (gun[key] ?? {}) as Fields;
    if (value === undefined) return null;
    return [Array.isArray(value) ? `(${value.map(number).join(", ")})` : number(value), unit];
  };
  const without = (key: string, { title: _, ...sample }: Fields) => {
    const { [key]: __, ...gun } = (sample.generation ?? {}) as Fields;
    const { [key]: ___, ...direction } = (gun.direction ?? {}) as Fields;
    return canonical({ ...sample, generation: { ...gun, direction } });
  };
  for (const key of ["energy", "momentum", "theta", "phi", "vertex"]) {
    if (new Set(held.map((sample) => without(key, sample))).size > 1) continue;
    const values = held.map((sample) => read(key, sample));
    const [first] = values;
    if (first && values.every((value) => value?.[1] === first[1])) {
      const labels = values.map((value) => value?.[0] ?? "");
      if (new Set(labels).size === held.length) return { labels, unit: String(first[1] ?? "") };
    }
  }
  return null;
}

/** The settings `held` of several samples, one row each: once where all agree, else each
 * sample's beside its label (`FTFP_BERT (10 GeV); QGSP_BERT (50 GeV)`). */
export function settingsOf(
  held: { label: string; settings: Fields }[],
  show: (value: unknown) => string,
  skip: readonly string[] = [],
): [string, string][] {
  const keys = [...new Set(held.flatMap(({ settings }) => Object.keys(settings)))].filter(
    (key) => !skip.includes(key),
  );
  return keys.map((key) => {
    const values = held.map(({ label, settings }) => ({ label, value: settings[key] }));
    const [first] = values;
    if (values.every((v) => canonical(v.value) === canonical(first?.value)))
      return [key, show(first?.value)];
    return [key, values.map((v) => `${show(v.value) || "none"} (${v.label})`).join("; ")];
  });
}
