// The entries of the Hub as marks and lines, without places: what every arrangement of the map, its
// highlights and its names go by. The connections are those of ../connections, and no others.

import { few, listed } from "../../catalog/words";
import { includedIn, partsOf, problemsNamed, usesOf } from "../connections";
import { entriesOf, type Hub, type Kind } from "../read";
import {
  closingQuestion,
  detectorOf,
  directionOf,
  metricName,
  parameterName,
  samplesText,
} from "../words";

export interface Mark {
  key: string;
  kind: Kind;
  title: string;
  /** What it is, in a few words. */
  line: string;
  /** The detector it belongs to alone; `null` for what several share, or none has. */
  detector: string | null;
  /** The entries it names itself, and those that name it. */
  uses: string[];
  usedBy: string[];
  /** How many problems and studies use it, also through others. */
  problems: number;
  studies: number;
  /** Samples or an evaluator that no problem uses. */
  isUnused: boolean;
}

export interface Line {
  id: string;
  from: string;
  to: string;
}

export interface Network {
  marks: Mark[];
  byKey: Map<string, Mark>;
  lines: Line[];
  detectors: string[];
  /** Decides how much there is room to say: up to 12 entries, up to 60, or more. */
  size: "few" | "some" | "many";
}

const byName = (a: { key: string }, b: { key: string }) => (a.key < b.key ? -1 : 1);
export const lineId = (from: string, to: string) => `${from}>${to}`;

/** A number from 0 to 1 that only depends on `text`: it stands in for chance, so that the same Hub
 * always gives the same map. */
export function hash(text: string): number {
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619);
  h = Math.imul(h ^ (h >>> 15), 2246822507);
  h = Math.imul(h ^ (h >>> 13), 3266489909);
  return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
}

export function networkOf(hub: Hub): Network {
  const detectors = new Map(
    hub.problems.map(({ key, geometry }) => [key, detectorOf(geometry)?.concept ?? null]),
  );
  /** The one detector of `problems`. */
  const shared = (problems: string[]) => {
    const [one = null, ...others] = new Set(problems.map((key) => detectors.get(key) ?? null));
    return others.length === 0 ? one : null;
  };
  const there = <T extends { key: string; entry: unknown }>(named: T[]) =>
    named.filter(({ entry }) => entry !== null).map(({ key }) => key);

  const marks = entriesOf(hub).map((entry): Mark => {
    const { key, kind, title } = entry;
    const mark = { key, kind, title, usedBy: [], problems: 0, studies: 0, isUnused: false };
    if (entry.kind === "study") {
      const uses = there(problemsNamed(hub, entry));
      const line = entry.question === null ? "" : plain(closingQuestion(entry.question));
      return { ...mark, line, uses, detector: shared(uses) };
    }
    if (entry.kind === "problem") {
      const { samples, evaluators } = partsOf(hub, key);
      return {
        ...mark,
        line:
          entry.parameters.length === 0
            ? ""
            : `Varies ${listed(entry.parameters.map(parameterName), 2)}`,
        uses: there([...samples.filter(({ through }) => through.length === 0), ...evaluators]),
        detector: detectors.get(key) ?? null,
      };
    }
    const { problems, studies } = usesOf(hub, key);
    const used = {
      ...mark,
      problems: problems.length,
      studies: studies.length,
      isUnused: problems.length === 0,
      detector: shared(problems.map(({ problem }) => problem.key)),
    };
    return entry.kind === "samples"
      ? {
          ...used,
          line: directionOf(entry.members) ?? samplesText(entry.members),
          uses: there(includedIn(hub, entry)),
        }
      : {
          ...used,
          line: few(
            entry.metrics.map(({ name }) => metricName(name)),
            2,
          ),
          uses: [],
        };
  });
  marks.sort(byName);
  const byKey = new Map(marks.map((mark) => [mark.key, mark]));
  const lines = marks.flatMap(({ key, uses }) =>
    uses.map((to) => ({ id: lineId(key, to), from: key, to })),
  );
  for (const { from, to } of lines) byKey.get(to)?.usedBy.push(from);
  for (const mark of marks) if (mark.kind === "problem") mark.studies = mark.usedBy.length;
  const names = marks.flatMap(({ kind, detector }) =>
    kind === "problem" && detector !== null ? detector : [],
  );
  return {
    marks,
    byKey,
    lines,
    detectors: [...new Set(names)].sort(),
    size: marks.length <= 12 ? "few" : marks.length <= 60 ? "some" : "many",
  };
}

const plain = (text: string) => text.replace(/[`*]/g, "").replace(/\s+/g, " ").trim();

export const degreeOf = ({ uses, usedBy }: Mark) => uses.length + usedBy.length;

/** The radius of a mark: the more it is connected, the larger. */
export const radiusOf = ({ size }: Network, mark: Mark) =>
  (size === "few" ? 15 : 7) + Math.min(34, Math.sqrt(degreeOf(mark)) * (size === "few" ? 4 : 3.6));

/** Used so often that its lines would cover the map: they show once it is chosen. */
export const isCommon = ({ usedBy }: Mark) => usedBy.length > 40;

/** What is connected to `key`: all it is made of and all that uses it, with how many steps away, and
 * the lines that lead there. */
export function connectedTo({ byKey }: Network, key: string) {
  const steps = new Map<string, number>();
  const lines = new Map<string, number>();
  const walk = (next: (mark: Mark) => string[], id: (from: string, to: string) => string) => {
    const seen = new Map([[key, 0]]); // grows while it is gone through, nearest first
    for (const [from, step] of seen) {
      const mark = byKey.get(from);
      for (const to of mark ? next(mark) : []) {
        lines.set(id(from, to), Math.min(step + 1, lines.get(id(from, to)) ?? step + 1));
        if (!seen.has(to)) seen.set(to, step + 1);
      }
    }
    seen.delete(key);
    for (const [each, step] of seen) steps.set(each, Math.min(step, steps.get(each) ?? step));
  };
  walk(({ uses }) => uses, lineId);
  walk(
    ({ usedBy }) => usedBy,
    (from, to) => lineId(to, from),
  );
  return { key, steps, lines };
}

export type Connected = ReturnType<typeof connectedTo>;
