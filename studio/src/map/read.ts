// The map of a study, as k4opt writes it into the export (`map`, beside `study`): what runs at each
// level, what each task reads, what each parameter sets and what is measured to decide. Studio draws
// it and decides nothing of it: which tasks exist, how often they run anew and which samples are
// alike all come from here.
//
// A map is checked before it is drawn: that it holds together (every edge between two of its nodes,
// no cycle, pointers into the definition beside it) and is no larger than a page can draw. A map that
// does not is refused on its own, and the results of the file still open.

import { fields, finite, list, ReadError, text } from "../results/read";

/** The most nodes and edges a map may have: far more than any study has, far less than would stall
 * the page. */
export const LARGEST_MAP = { nodes: 2000, edges: 10000 };

export type NodeKind =
  "parameter" | "geometry" | "stage" | "evaluator" | "objective" | "constraint" | "choice";
export type EdgeKind = "reads" | "sets" | "measures";

/** One level of a study: the top one is 0, the study tuning each of its trials 1, and so on. */
export interface MapLevel {
  level: number;
  /** The parameters its trials vary. */
  searches: string[];
  /** How many trials it runs, for each trial of the level above; `null` where that is not known. */
  trials: number | null;
}

export interface MapNode {
  /** One task at one level, as the records name it (`1/pi0/simulation`), or a parameter. */
  id: string;
  kind: NodeKind;
  /** What it is in the definition, whatever its level. */
  element: string;
  level: number | null;
  /** Where the definition says what it is: `["problem", "samples", "pi0", "simulation"]`. */
  defined: (string | number)[];
  sample: string | null;
  name: string | null;
  /** Whether a candidate needs it to succeed; one that does not decides nothing. */
  required: boolean;
  /** How a stage gets its output when it does not run: a file, or one supplied. */
  given: string | null;
  /** Whether it is a task, which runs: geometry, stage or evaluator. */
  isTask: boolean;
  /** The level whose trials make it run anew; `null` for once for the whole study. */
  fresh: number | null;
  /** The stage that runs it within its own run, as ddsim fires its particle gun. */
  inside: string | null;
  events: number | null;
  seed: string | null;
  /** Of a choice: the objective it keeps the best of, which way, and among what. */
  by: string | null;
  direction: string | null;
  within: string[];
  chooses: string[];
}

export interface MapEdge {
  kind: EdgeKind;
  source: string;
  target: string;
  /** Of `sets`: what it sets (a constant of the geometry, an option), and by which parameter. */
  what: string | null;
  parameter: string | null;
  /** Of `reads`: what the reading evaluator calls this input. */
  role: string | null;
  /** Of `reads`: whether another path leads there already. */
  implied: boolean;
}

export interface MapData {
  levels: MapLevel[];
  nodes: Map<string, MapNode>;
  edges: MapEdge[];
  /** Samples whose tasks are alike, and may be shown as one. */
  alike: string[][];
}

const NODE_KINDS: readonly NodeKind[] = [
  "parameter",
  "geometry",
  "stage",
  "evaluator",
  "objective",
  "constraint",
  "choice",
];
const TASKS: readonly NodeKind[] = ["geometry", "stage", "evaluator"];
const EDGE_KINDS: readonly EdgeKind[] = ["reads", "sets", "measures"];

type Fields = Record<string, unknown>;

/** The text of `value`, or `null` where the map holds none. */
function maybe(value: unknown, where: string): string | null {
  return value === undefined || value === null ? null : text(value, where);
}

function whole(value: unknown, where: string): number {
  const n = finite(value, where);
  if (!Number.isInteger(n) || n < 0) throw new ReadError(`${where} is not a whole number`);
  return n;
}

/** The map `value` of a study whose definition and optimization `study` holds. */
export function readMap(value: unknown, study: Fields): MapData {
  const held = fields(value, "the map");
  const rawNodes = list(held.nodes, "its nodes");
  const rawEdges = list(held.edges, "its edges");
  if (rawNodes.length > LARGEST_MAP.nodes || rawEdges.length > LARGEST_MAP.edges)
    throw new ReadError(
      `it has ${rawNodes.length} nodes and ${rawEdges.length} edges; Studio draws up to ${LARGEST_MAP.nodes} and ${LARGEST_MAP.edges}`,
    );
  const definition = fields(fields(study.problem, "the problem").definition, "the definition");
  const roots: Fields = { problem: definition, optimization: study.optimization };
  const parameters = fields(definition.parameters, "the parameters");
  const samples = fields(definition.samples ?? {}, "the samples");

  const levels = list(held.levels, "its levels").map((entry, index): MapLevel => {
    const level = fields(entry, `level ${index}`);
    if (level.level !== index) throw new ReadError(`its levels are not in order`);
    const searches = list(level.searches, `level ${index}'s parameters`).map((name) => {
      const called = text(name, `a parameter of level ${index}`);
      if (!Object.hasOwn(parameters, called))
        throw new ReadError(`level ${index} varies ${called}, which the problem does not declare`);
      return called;
    });
    const trials = level.trials === null ? null : whole(level.trials, `level ${index}'s trials`);
    return { level: index, searches, trials };
  });
  if (levels.length === 0) throw new ReadError("it has no level");

  const nodes = new Map<string, MapNode>();
  for (const entry of rawNodes) {
    const node = readNode(entry, levels.length, roots, samples);
    if (nodes.has(node.id)) throw new ReadError(`two of its nodes are ${node.id}`);
    nodes.set(node.id, node);
  }
  for (const node of nodes.values()) {
    if (node.inside !== null && !nodes.has(node.inside))
      throw new ReadError(`${node.id} runs inside ${node.inside}, which is none of its nodes`);
    if (node.kind === "choice")
      for (const name of node.chooses)
        if (!Object.hasOwn(parameters, name))
          throw new ReadError(`${node.id} chooses ${name}, which the problem does not declare`);
  }

  // a map holds every parameter of the problem, and the geometry built at every level
  for (const name of Object.keys(parameters))
    if (nodes.get(`parameter:${name}`)?.kind !== "parameter")
      throw new ReadError(`it holds no node of the parameter ${name}`);
  for (const { level } of levels)
    if (![...nodes.values()].some((n) => n.kind === "geometry" && n.level === level))
      throw new ReadError(`it holds no geometry at level ${level}`);

  const edges = rawEdges.map((entry) => readEdge(entry, nodes, parameters));
  if (hasCycle(nodes, edges)) throw new ReadError("its edges go round in a circle");
  const alike = list(held.alike, "its alike samples").map((group) =>
    list(group, "a group of alike samples").map((sample) => text(sample, "an alike sample")),
  );
  return { levels, nodes, edges, alike: alikeOf(alike, nodes, edges, samples) };
}

function readNode(value: unknown, depth: number, roots: Fields, samples: Fields): MapNode {
  const held = fields(value, "a node");
  const id = text(held.id, "a node's id");
  const at = `node ${id}`;
  const kind = text(held.kind, `${at}'s kind`) as NodeKind;
  if (!NODE_KINDS.includes(kind)) throw new ReadError(`${at} is of no kind Studio knows`);
  const level = held.level === null ? null : whole(held.level, `${at}'s level`);
  if (level === null ? kind !== "parameter" : level >= depth)
    throw new ReadError(`${at} is at no level of the study`);
  const defined = list(held.defined, `${at}'s place in the definition`).map((part) =>
    typeof part === "number" ? whole(part, `${at}'s place`) : text(part, `${at}'s place`),
  );
  if (resolve(roots, defined) === undefined)
    throw new ReadError(`${at} points to ${defined.join(".")}, which the definition does not hold`);
  const sample = maybe(held.sample, `${at}'s sample`);
  if (sample !== null && !Object.hasOwn(samples, sample))
    throw new ReadError(`${at} is of the sample ${sample}, which the problem does not declare`);
  const isTask = TASKS.includes(kind);
  if (isTask !== Object.hasOwn(held, "fresh"))
    throw new ReadError(`${at} says how often it runs anew only if it is a task`);
  const fresh = held.fresh === null || held.fresh === undefined ? null : whole(held.fresh, at);
  if (fresh !== null && level !== null && fresh > level)
    throw new ReadError(`${at} runs anew for a level below its own`);
  const seed = held.seed;
  const names = (value: unknown, where: string) =>
    list(value ?? [], where).map((each) => text(each, where));
  return {
    id,
    kind,
    element: text(held.element, `${at}'s element`),
    level,
    defined,
    sample,
    name: maybe(held.name, `${at}'s name`),
    required: held.required === undefined ? true : held.required === true,
    given: maybe(held.given, `${at}'s given output`),
    isTask,
    fresh,
    inside: maybe(held.inside, `${at}'s stage`),
    events:
      held.events === undefined || held.events === null
        ? null
        : whole(held.events, `${at}'s events`),
    seed:
      seed === undefined || seed === null
        ? null
        : typeof seed === "bigint"
          ? String(seed)
          : String(whole(seed, `${at}'s seed`)),
    by: maybe(held.by, `${at}'s objective`),
    direction: maybe(held.direction, `${at}'s direction`),
    within: names(held.within, `${at}'s constraints`),
    chooses: names(held.chooses, `${at}'s parameters`),
  };
}

function readEdge(value: unknown, nodes: Map<string, MapNode>, parameters: Fields): MapEdge {
  const held = fields(value, "an edge");
  const kind = text(held.kind, "an edge's kind") as EdgeKind;
  if (!EDGE_KINDS.includes(kind)) throw new ReadError("an edge is of no kind Studio knows");
  const source = text(held.source, "an edge's source");
  const target = text(held.target, "an edge's target");
  for (const end of [source, target])
    if (!nodes.has(end)) throw new ReadError(`an edge ends at ${end}, which is none of its nodes`);
  if (source === target) throw new ReadError(`an edge leads from ${source} to itself`);
  const at = `the edge from ${source} to ${target}`;
  const parameter = maybe(held.parameter, `${at}'s parameter`);
  if (kind === "sets" && (parameter === null || !Object.hasOwn(parameters, parameter)))
    throw new ReadError(`${at} sets something by no parameter the problem declares`);
  return {
    kind,
    source,
    target,
    what: kind === "sets" ? text(held.what, `what ${at} sets`) : null,
    parameter,
    role: maybe(held.role, `${at}'s role`),
    implied: held.implied === true,
  };
}

/** What `path` names in `roots`, or `undefined`. */
export function resolve(roots: unknown, path: readonly (string | number)[]): unknown {
  let at: unknown = roots;
  for (const part of path) {
    if (typeof at !== "object" || at === null) return undefined;
    if (Array.isArray(at)) at = typeof part === "number" ? at[part] : undefined;
    else at = Object.hasOwn(at, part) ? (at as Fields)[part] : undefined;
  }
  return at;
}

/** Whether following the edges can lead back to where they start. */
function hasCycle(nodes: Map<string, MapNode>, edges: MapEdge[]): boolean {
  const waiting = new Map([...nodes.keys()].map((id) => [id, 0]));
  const next = new Map<string, string[]>();
  for (const { source, target } of edges) {
    waiting.set(target, (waiting.get(target) ?? 0) + 1);
    const targets = next.get(source);
    if (targets) targets.push(target);
    else next.set(source, [target]);
  }
  const free = [...waiting].filter(([, n]) => n === 0).map(([id]) => id);
  let reached = 0;
  for (let id = free.pop(); id !== undefined; id = free.pop()) {
    reached += 1;
    for (const target of next.get(id) ?? []) {
      const left = (waiting.get(target) ?? 0) - 1;
      waiting.set(target, left);
      if (left === 0) free.push(target);
    }
  }
  return reached < nodes.size;
}

/** The groups of `alike` whose samples are alike as far as the map says: the same tasks at every
 * level, each needed or not, run as often, reading and set alike, measuring alike. A group whose
 * samples differ in any of it is drawn one sample by one, never as one, which would hide the
 * difference. A group that names no sample of the problem, or one twice, is refused. */
function alikeOf(
  alike: string[][],
  nodes: Map<string, MapNode>,
  edges: MapEdge[],
  samples: Fields,
): string[][] {
  const seen = new Set<string>();
  for (const group of alike) {
    if (group.length < 2) throw new ReadError("a group of alike samples has fewer than two");
    for (const sample of group) {
      if (!Object.hasOwn(samples, sample))
        throw new ReadError(`${sample}, said to be alike, is no sample of the problem`);
      if (seen.has(sample)) throw new ReadError(`${sample} is in two groups of alike samples`);
      seen.add(sample);
    }
  }
  return alike.filter((group) => {
    const [first, ...others] = group.map((sample) => shapeOf(sample, nodes, edges));
    return others.every((other) => other === first);
  });
}

/** What the map says of the tasks of `sample`, with its name left out. */
function shapeOf(sample: string, nodes: Map<string, MapNode>, edges: MapEdge[]): string {
  const blind = (id: string | null) =>
    (id ?? "")
      .split("/")
      .map((part) =>
        part === sample
          ? "*"
          : part.replace(/^(objective|constraint):(.*)$/, (all, kind, rest) =>
              rest === sample ? `${kind}:*` : all,
            ),
      )
      .join("/");
  const own = [...nodes.values()].filter((node) => node.sample === sample);
  const ids = new Set(own.map((node) => node.id));
  return [
    ...own.map((n) =>
      [n.level, n.kind, n.name, n.fresh, n.required, n.given, blind(n.inside)].join(" "),
    ),
    ...edges
      .filter((e) => ids.has(e.source) || ids.has(e.target))
      .map((e) =>
        [e.kind, blind(e.source), blind(e.target), e.what, e.parameter, e.role, e.implied].join(
          " ",
        ),
      ),
  ]
    .sort()
    .join("\n");
}
