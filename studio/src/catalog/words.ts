// What a list of studies says of each, in a few words.

import { count, number } from "../results/format";
import type { Entry, Limit } from "./entry";

/** The first of `items` and how many more there are: `a · b · 9 more`. No list ends with "1 more". */
export function few(items: string[], most: number): string {
  if (items.length <= most + 1) return items.join(" · ");
  return [...items.slice(0, most), `${items.length - most}\u00a0more`].join(" · ");
}

/** `a, b and c`, or `a, b, c and 4 more`. */
export function listed(items: string[], most = 3): string {
  const shown =
    items.length > most + 1
      ? [...items.slice(0, most), `${items.length - most}\u00a0more`]
      : [...items];
  const last = shown.pop() ?? "";
  return shown.length > 0 ? `${shown.join(", ")} and ${last}` : last;
}

const distinct = (items: string[]) => [...new Set(items)];

export const varied = (entry: Entry) =>
  entry.parameters.filter((p) => p.level === 0).map((p) => p.title);
/** What is tuned anew for each trial. */
export const tuned = (entry: Entry) =>
  entry.parameters.filter((p) => p.level > 0).map((p) => p.title);

export const samplesOf = (entry: Entry) => distinct(entry.samples.map((s) => s.title));

/** What is optimized, whatever the sample it is measured on, which k4opt adds to a title where two
 * would be called alike (results/names.ts). */
export const objectivesOf = (entry: Entry) => distinct(withoutSample(entry).map((o) => o.title));
/** What the study itself optimizes, not a level within it, and which way: `Energy resolution ↓`. */
export const optimized = (entry: Entry) =>
  distinct(
    withoutSample(entry)
      .filter(({ level }) => level === 0)
      .map(({ title, direction }) => title + arrow(direction)),
  );

function withoutSample({ samples, objectives }: Entry): Entry["objectives"] {
  const endings = samples.flatMap(({ title, name }) => [` · ${title}`, ` · ${name}`]);
  return objectives.map((objective) => {
    const { title } = objective;
    const sample = endings.find((each) => title.endsWith(each));
    return sample === undefined
      ? objective
      : { ...objective, title: title.slice(0, -sample.length) };
  });
}

/** Which way is better, to put behind a title, whose last word it stays with. */
export const arrow = (direction: string | null) =>
  direction === "maximize" ? "\u00a0↑" : direction === "minimize" ? "\u00a0↓" : "";

/** `Photons resolved ≥ 0.7`. */
export function limitOf({ title, min, max, unit }: Limit): string {
  const ends = [
    min === null ? "" : `≥ ${number(min, unit)}`,
    max === null ? "" : `≤ ${number(max, unit)}`,
  ];
  return `${title} ${ends.filter(Boolean).join(" and ")}`;
}

/** Its first author, and how many more there are. */
export function byOf({ authors: [first = "", ...others] }: Entry): string {
  return others.length > 0 ? `${first} and ${others.length} more` : first;
}

/** The Key4hep build by its day, as Key4hep names both kinds: `Release 2026-04-08`. */
export function buildOf({ key4hep: { kind, date, label } }: Entry): string {
  if (date === null) return label;
  return kind === "release" ? `Release ${date}` : kind === "nightly" ? `Nightly ${date}` : label;
}

const STRATEGIES: Record<string, string> = {
  optuna: "Optuna",
  grid: "Grid",
  scan: "Scan",
  evaluation: "One evaluation",
};

/** How the trials of a level are proposed; a strategy of one's own by its class. */
export const strategiesOf = (entry: Entry) =>
  distinct(
    entry.levels.map((level) => level.class ?? STRATEGIES[level.strategy] ?? level.strategy),
  );

/** What stands where a study has no plot, such as one of a single trial. */
export const unplotted = ({ trials }: Entry) => (trials === 0 ? "No results yet" : "No plot");

/** What the plot of a study says, for who does not see it. */
export function spoken(entry: Entry): string {
  const { preview, trials } = entry;
  if (preview === null) return `${unplotted(entry)}: ${count(trials, "trial")}`;
  const { kind, axes, front } = preview;
  const [first, last] = [axes[0], axes.at(-1)];
  const isOfSeveral = kind === "front" || axes.length > 2 || (kind === "strips" && axes.length > 1);
  const what =
    kind === "strips" && isOfSeveral
      ? "Several objectives"
      : kind === "front" || kind === "parameter"
        ? `${first?.title} and ${last?.title}`
        : last?.title;
  const end = last?.ends?.[last.direction === "maximize" ? 1 : 0];
  if (last?.direction === null) return `${what}: ${count(trials, "trial")}`; // a scan has no best
  const best =
    front === 0
      ? "none feasible"
      : isOfSeveral
        ? `${front} on the Pareto front`
        : `the best at ${number(end ?? "", last?.unit)}`;
  return `${what}: ${count(trials, "trial")}, ${best}`;
}

/** Which of eight tones the label of a detector has, by the name of its concept alone: the same in every
 * list, also for one nobody has thought of yet. Without a concept it is gray. */
export function toneOf(concept: string | null): number | undefined {
  if (concept === null) return undefined;
  let hash = 813; // from here the detectors of k4geo get tones that differ
  for (const letter of concept)
    hash = Math.imul(hash ^ (letter.codePointAt(0) ?? 0), 16777619) >>> 0;
  return (hash >>> 13) % 8;
}
