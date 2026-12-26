// Finding entries of the Hub by words. An entry is also found by what it is used with, and then says so.

import { isCharged, namesOf, particlesOf as particlesNamed, symbolOf } from "../catalog/particles";
import { type Entry, entriesOf, type Hub, LABELS, type Sample } from "./read";
import { detectorOf, metricName, problemOf, samplesOf } from "./words";

/** What an entry is found by: some words that stand for `what`, which the list shows or not. */
interface Term {
  what: string;
  text: string;
  isShown: boolean;
  weight: number;
}

export interface Indexed {
  entry: Entry;
  detectors: { concept: string | null; model: string }[];
  /** The particles it fires, or of the samples it is used with. */
  samples: Sample[];
  terms: Term[];
}

export interface Found extends Indexed {
  /** Why it was found, where its row does not show it. */
  why: string | null;
}

/** How many of its metrics the row of an evaluator names. */
export const SHOWN_METRICS = 3;

const plain = (text: string) =>
  text
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[_./-]+/g, " ");

const distinctBy = <T>(items: T[], of: (item: T) => string) => [
  ...new Map(items.map((item) => [of(item), item])).values(),
];

export function indexHub(hub: Hub): Indexed[] {
  return entriesOf(hub).map((entry) => {
    const problems =
      entry.kind === "problem"
        ? [entry]
        : entry.kind === "study"
          ? [problemOf(hub, entry)].flatMap((problem) => problem ?? [])
          : hub.problems.filter(({ key }) =>
              entry.usedBy.some((use) => (typeof use === "string" ? use : use.problem) === key),
            );
    const detectors = distinctBy(
      problems.flatMap(({ geometry }) => detectorOf(geometry) ?? []),
      ({ model }) => model,
    );
    const samples =
      entry.kind === "samples"
        ? entry.members
        : entry.kind === "evaluator"
          ? distinctBy(
              problems.flatMap((problem) =>
                problem.bindings
                  .filter(({ evaluator }) => evaluator === entry.key)
                  .flatMap((binding) => samplesOf(problem, binding)),
              ),
              (sample) => `${sample.particle} ${sample.energy?.value} ${sample.name}`,
            )
          : problems.flatMap((problem) => problem.samples);
    const terms: Term[] = [
      { what: "Name", text: entry.title, isShown: true, weight: 8 },
      { what: "Name", text: entry.key, isShown: false, weight: 6 },
      ...detectors.map(({ model }) => ({
        what: "Detector",
        text: model,
        isShown: true,
        weight: 4,
      })),
    ];
    const add = (what: string, texts: (string | null)[], weight = 2, isShown = false) => {
      for (const text of texts) if (text) terms.push({ what, text, isShown, weight });
    };
    add(
      entry.kind === "samples" || entry.kind === "problem" ? "Particle" : "Used with samples of",
      distinctBy(samples, ({ particle }) => particle ?? "").map(({ particle }) => particle),
      3,
      true,
    );
    if (entry.kind === "evaluator") {
      add("Measures", [entry.summary], 3);
      entry.metrics.forEach(({ name }, i) => {
        add("Metric", [metricName(name)], 5, i < SHOWN_METRICS);
      });
      add("Detector", entry.labels.detector, 5, true);
      add(
        "Label",
        LABELS.flatMap((group) => (group === "detector" ? [] : entry.labels[group])),
        4,
      );
      add("Needs", entry.labels.needs, 1);
    } else if (entry.kind === "problem") {
      add(
        "Varies",
        entry.parameters.map(({ title, name }) => title ?? name),
        5,
        true,
      );
      add(
        "Evaluator",
        entry.bindings.map(({ evaluator }) => evaluator),
      );
      add("Name", [entry.name], 5);
      add("Note", [entry.note], 1);
    } else if (entry.kind === "study") {
      const { configurations } = entry;
      add("Question", [entry.question], 3, true);
      add("Topic", [...entry.topics, ...configurations.flatMap(({ topics }) => topics)], 4);
      add(
        "Configuration",
        configurations.map(({ name }) => name),
      );
      add("Author", entry.authors);
      add(
        "Description",
        configurations.map(({ description }) => description),
        1,
      );
    } else add("Note", [entry.note], 1);
    return { entry, detectors, samples, terms };
  });
}

/** How well `word` is in `term`: at the start of a word of it, a whole one best. */
function matches(term: Term, word: string): number {
  if (term.what === "Particle" || term.what === "Used with samples of") {
    if (particlesNamed(word).includes(term.text)) return term.weight;
    return !isCharged(word) && word.length > 2 && namesOf(term.text).some((n) => n.startsWith(word))
      ? term.weight / 2
      : 0;
  }
  if (isCharged(word) && particlesNamed(word).length > 0) return 0; // `e-` is no start of a word
  const words = ` ${plain(term.text)} `;
  const wanted = plain(word).trim();
  if (wanted === "") return 0;
  if (words.includes(` ${wanted} `)) return term.weight;
  return words.includes(` ${wanted}`) ? term.weight * 0.7 : 0;
}

/** The entries that match every word of `query`, the best first; all, in their order, without one. */
export function search(entries: Indexed[], query: string): Found[] {
  const words = query.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) return entries.map((each) => ({ ...each, why: null }));
  const found: { score: number; found: Found }[] = [];
  for (const each of entries) {
    let score = each.entry.key.toLowerCase() === query.trim().toLowerCase() ? 1000 : 0;
    let why: string | null = null;
    let isFound = true;
    for (const word of words) {
      const scored = each.terms
        .map((term) => ({ term, score: matches(term, word) }))
        .filter(({ score }) => score > 0)
        .sort((a, b) => b.score - a.score);
      const [best] = scored;
      if (!best) {
        isFound = false;
        break;
      }
      score += best.score;
      if (!scored.some(({ term }) => term.isShown) && best.term.what !== "Name")
        why ??= `${best.term.what}: ${shownTerm(best.term)}`;
    }
    if (isFound) found.push({ score, found: { ...each, why } });
  }
  return found.sort((a, b) => b.score - a.score).map((each) => each.found);
}

function shownTerm({ text, what }: Term): string {
  if (what === "Particle") return symbolOf(text);
  return text.length > 70 ? `${text.slice(0, 68).replace(/\s+\S*$/, "")} …` : text;
}
