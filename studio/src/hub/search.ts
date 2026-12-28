// Finding entries of the Hub by words. An entry is also found by what it is used with, and then says so.

import { isCharged, namesOf, particlesOf as particlesNamed, symbolOf } from "../catalog/particles";
import { mapOfPlan } from "../map/model";
import { usesOf } from "./connections";
import { type Binding, type Entry, entriesOf, type Hub, type Problem, type Samples } from "./read";
import { detectorOf, metricName, problemsOf, samplesOf } from "./words";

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
  samples: Samples[];
  terms: Term[];
}

export interface Found extends Indexed {
  /** Why it was found, where its row does not show it. */
  why: string | null;
}

/** How many of its metrics the row of an evaluator names. */
export const SHOWN_METRICS = 3;

const IN_GEV: Record<string, number> = { "": 1e-9, k: 1e-6, m: 1e-3, g: 1, t: 1e3 };

const plain = (text: string) =>
  text
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(
      /(\d+(?:\.\d+)?)\s*([kmgt]?)ev(?![a-z])/g, // 50gev as 50 GeV, 500 MeV as 0.5 GeV
      (_, value, unit) => `${+(value * (IN_GEV[unit] ?? 1)).toPrecision(9)} gev`,
    )
    .replace(/[^\p{L}\p{N}.]+|\.(?!\d)|(?<!\d)\./gu, " "); // 45.6 is one number

/** Words that say nothing of what is looked for. */
const SMALL = new Set(
  "a an and at for from how in is my of on or the to what which with".split(" "),
);

/** The words of a query, without the punctuation around them; a charge is part of its word, a unit of
 * its number. */
function wordsOf(query: string): string[] {
  const words = query
    .replace(/(^|[^\p{L}\p{N}])\.(?=\d)/gu, "$10.") // .5 is 0.5
    .replace(/(\d[\d.]*)\s*[-–]\s*(\d[\d.]*)\s*([kmgt]?ev)(?![\p{L}\p{N}])/giu, "$1$3 $2$3") // 1-10 GeV
    .replace(/(\d)\s+([kmgt]?ev)(?![\p{L}\p{N}])/giu, "$1$2")
    .split(/[\s,;]+/)
    .flatMap((word) => {
      const parts = word.split("/");
      const isParticle = (part: string) => /^e$/i.test(part) || particlesNamed(part).length > 0;
      return parts.every(isParticle) ? parts : [word];
    })
    .map((word) => word.replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}+\-⁺⁻−]+$/gu, ""))
    .filter(Boolean);
  const telling = words.filter((word) => !SMALL.has(word.toLowerCase()));
  return telling.length > 0 ? telling : words;
}

const distinctBy = <T>(items: T[], of: (item: T) => string) => [
  ...new Map(items.map((item) => [of(item), item])).values(),
];

/** The problems an entry is part of. */
function problemsWith(hub: Hub, entry: Entry): Problem[] {
  if (entry.kind === "problem") return [entry];
  if (entry.kind === "study") return problemsOf(hub, entry);
  return usesOf(hub, entry.key).problems.map(({ problem }) => problem);
}

export function indexHub(hub: Hub): Indexed[] {
  return entriesOf(hub).map((entry) => {
    const problems = problemsWith(hub, entry);
    const detectors = distinctBy(
      problems.flatMap(({ geometry }) => detectorOf(geometry) ?? []),
      ({ model }) => model,
    );
    const samples =
      entry.kind === "samples"
        ? [entry]
        : entry.kind === "evaluator"
          ? distinctBy(
              problems.flatMap((problem) =>
                problem.bindings
                  .filter(({ evaluator }) => evaluator === entry.key)
                  .flatMap((binding) => samplesOf(hub, problem, binding)),
              ),
              ({ key }) => key,
            )
          : problems.flatMap((problem) => samplesOf(hub, problem));
    const terms: Term[] = [
      { what: "Name", text: entry.title, isShown: true, weight: 8 },
      { what: "Name", text: entry.key, isShown: false, weight: 6 },
      ...detectors.map(({ model }) => ({
        what: "Detector",
        text: model,
        isShown: entry.kind === "study" || entry.kind === "problem",
        weight: 4,
      })),
    ];
    const add = (what: string, texts: (string | null)[], weight = 2, isShown = false) => {
      for (const text of texts) if (text) terms.push({ what, text, isShown, weight });
    };
    const hasParticles = entry.kind === "samples" || entry.kind === "problem";
    add(
      hasParticles ? "Particle" : "Used with samples of",
      [...new Set(samples.flatMap(({ particles }) => particles))],
      3,
      hasParticles,
    );
    for (const { key, about, settings } of samples) {
      const what = hasParticles ? "Sample" : "Used with sample";
      for (const { name, unit, values } of settings)
        if (name === "energy" || name === "momentum")
          add(
            what,
            values.map((value) => `${value} ${unit}`),
            3,
            entry.kind === "samples",
          );
      add(what, [about], 3, entry.kind === "samples");
      const uses = problems.flatMap((problem) => problem.samples.filter((use) => use.key === key));
      add(what, [...new Set(uses.flatMap(({ name, samples }) => [name, ...samples]))]);
    }
    // those that the settings of a problem add, too; by the name to write and as it is shown
    const measured = (bindings: Binding[]) => [
      ...new Set(bindings.flatMap(({ metrics }) => metrics.map(({ name }) => name))),
    ];
    if (entry.kind === "evaluator") {
      add("Name", [entry.name], 6); // may be `file.Class`, which its key does not hold
      add("Measures", [entry.summary], 3);
      entry.metrics.forEach(({ name }, i) => {
        add("Metric", [metricName(name)], 5, i < SHOWN_METRICS);
        add("Metric", [name], 5, i < SHOWN_METRICS);
      });
      for (const { name, about } of entry.metrics)
        if (about !== null) add("Metric", [`${metricName(name)}: ${about}`]);
      for (const name of measured(
        problems.flatMap(({ bindings }) => bindings.filter((b) => b.evaluator === entry.key)),
      ))
        if (!entry.metrics.some((metric) => metric.name === name))
          add("Metric", [`${name} (${metricName(name)})`], 4);
      for (const { group, labels } of entry.labels) add(group, labels, 4, group === hub.groups[0]);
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
      add(
        "Metric",
        measured(entry.bindings).map((name) => `${name} (${metricName(name)})`),
      );
      add("Name", [entry.name], 5);
      add("Note", [entry.note], 1);
      const geometry = entry.map && mapOfPlan(entry.map)?.geometry;
      if (geometry) {
        add("Geometry", [geometry.description, ...geometry.changes.map((c) => c.description)], 1);
        add(
          "Geometry",
          geometry.changes.map(({ title }) => title),
          3,
        );
      }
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
    }
    return { entry, detectors, samples, terms };
  });
}

const isParticle = ({ what }: Pick<Term, "what">) =>
  what === "Particle" || what === "Used with samples of";

/** How well `word` is in `term`: at the start of a word of it, a whole one best. */
function matches(term: Term, word: string): number {
  if (isParticle(term)) {
    if (particlesNamed(word).includes(term.text)) return term.weight;
    return !isCharged(word) &&
      word.length > 2 &&
      namesOf(term.text).some((n) => n.startsWith(word.toLowerCase()))
      ? term.weight / 2
      : 0;
  }
  if (isCharged(word) && particlesNamed(word).length > 0) return 0; // `e-` is no start of a word
  const words = ` ${plain(term.text)} `;
  const wanted = plain(word).trim();
  if (wanted === "") return 0;
  if (words.includes(` ${wanted} `)) return term.weight;
  // the start of a number is another number: 5 is not 50
  if (/(^| )[\d.]+$/.test(wanted)) return 0;
  return words.includes(` ${wanted}`) ? term.weight * 0.7 : 0;
}

/** The entries that match every word of `query`, the best first; all, in their order, without one. */
export function search(entries: Indexed[], query: string): Found[] {
  const words = wordsOf(query);
  if (query.trim() === "") return entries.map((each) => ({ ...each, why: null }));
  if (words.length === 0) return [];
  const wanted = query.trim().toLowerCase();
  const found: { score: number; found: Found }[] = [];
  for (const each of entries) {
    const { entry } = each;
    const names = entry.kind === "evaluator" ? [entry.key, entry.name, entry.class] : [entry.key];
    let score = names.some((name) => name.toLowerCase() === wanted) ? 1000 : 0;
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

/** `text` in parts, with those that begin a word as a word of `query` does. */
export function marked(text: string, query: string) {
  // the longest first, by what is read, not by how it is searched for
  const words = wordsOf(query)
    .toSorted((a, b) => b.length - a.length)
    .map((word) => {
      const said = word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      return /\d$/.test(word) ? `${said}(?![.\\d])` : said; // 1 is not 10
    });
  if (words.length === 0) return [{ text, isFound: false, from: 0 }];
  let from = 0;
  return text.split(new RegExp(`(?<![\\p{L}\\p{N}])(${words.join("|")})`, "giu")).map((part, i) => {
    from += part.length;
    return { text: part, isFound: i % 2 === 1, from };
  });
}

function shownTerm({ text, what }: Term): string {
  if (isParticle({ what })) return symbolOf(text);
  return text.length > 70 ? `${text.slice(0, 68).replace(/\s+\S*$/, "")} …` : text;
}
