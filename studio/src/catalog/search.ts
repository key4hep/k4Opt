// Finding studies in the catalog: by words, by what they have in common, and in an order.

import { shortName } from "../results/read";
import type { Entry } from "./entry";
import { isCharged, namesOf, particlesIn, particlesOf, symbolOf } from "./particles";
import { buildOf, limitOf, objectivesOf, samplesOf, strategiesOf } from "./words";

const distinct = (items: string[]) => [...new Set(items)];

/** What the studies are filtered by: what each is called, what its choices are called together, and
 * which of them a study has. */
export const FACETS = {
  detector: {
    called: "Detector",
    all: "detectors",
    of: ({ detector: { concept, model } }: Entry) =>
      concept === null ? [model] : distinct([concept, model]),
  },
  // a particle gun by its particle, whatever its energy; any other sample by its title
  sample: {
    called: "Sample",
    all: "samples",
    of: (entry: Entry) => distinct(entry.samples.map((s) => s.particle ?? s.title)),
  },
  parameter: {
    called: "Parameter",
    all: "parameters",
    of: (entry: Entry) => distinct(entry.parameters.map((p) => p.title)),
  },
  objective: { called: "Objective", all: "objectives", of: objectivesOf },
  problem: {
    called: "Problem",
    all: "problems",
    of: ({ problem }: Entry) => (problem === null ? [] : [problem]),
  },
  evaluator: {
    called: "Evaluator",
    all: "evaluators",
    of: (entry: Entry) => distinct(entry.evaluators.map((e) => e.name)),
  },
  strategy: { called: "Strategy", all: "strategies", of: strategiesOf },
  file: { called: "Shared file", all: "shared files", of: (entry: Entry) => entry.files },
  key4hep: { called: "Key4hep", all: "builds", of: (entry: Entry) => [buildOf(entry)] },
  topic: { called: "Topic", all: "topics", of: (entry: Entry) => entry.topics },
  author: { called: "Author", all: "authors", of: (entry: Entry) => entry.authors },
  nested: {
    called: "Nested",
    all: "kinds",
    of: (entry: Entry) => [entry.levels.length > 1 ? "Nested" : "Not nested"],
  },
} as const;
export type Facet = keyof typeof FACETS;
export const FACET_NAMES = Object.keys(FACETS) as Facet[];
/** The choices made: of one facet any of them, of several facets each. */
export type Chosen = Partial<Record<Facet, string[]>>;

/** How a choice reads: a particle by its symbol. */
export const shownAs = (facet: Facet, value: string) =>
  facet === "sample" ? symbolOf(value) : value;

export const SORTS = { newest: "Newest", name: "Name", trials: "Most trials" } as const;
export type Sort = keyof typeof SORTS | "best";

/** A study with all it is found by. */
export interface Indexed {
  entry: Entry;
  /** Its title and detector, which count most; and all its card says. */
  first: string;
  shown: string;
  /** What it is built of, which its card does not say. */
  blocks: { kind: string; called: string; text: string }[];
  /** The particles it is found by, and those of them its card names. */
  particles: Set<string>;
  shownParticles: Set<string>;
  values: Record<Facet, string[]>;
}

/** `text` in small letters, without accents and punctuation, each word after a space. */
export function plain(text: string): string {
  const words = text
    .normalize("NFKD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .replace(/[^\p{L}\p{N}%.]+/gu, " ")
    .trim();
  return words === "" ? "" : ` ${words} `;
}

/** A technical name, also by its words: `ecal.channels`, `EcalChannels`. */
export const withWords = (name: string) =>
  plain(`${name} ${name.replace(/([a-z0-9])([A-Z])/g, "$1 $2").replace(/[._/-]+/g, " ")}`);

export function indexed(entry: Entry): Indexed {
  const { detector, samples, parameters, objectives, constraints } = entry;
  const blocks: [kind: string, called: string, also?: string][] = [
    ...(entry.problem === null ? [] : [["Problem", entry.problem] as [string, string]]),
    ...entry.evaluators.map((e): [string, string, string] => [
      "Evaluator",
      e.name,
      `${e.class} ${e.binding}`,
    ]),
    // k4opt's use of Optuna is its TPE sampler, a Bayesian method
    ...strategiesOf(entry).map((name): [string, string, string] => [
      "Strategy",
      name,
      name === "Optuna" ? "TPE Bayesian" : "",
    ]),
    ...entry.files.map((name): [string, string] => ["Shared file", name]),
    ["Study", shortName(entry)],
    ...parameters.map((p): [string, string] => ["Parameter", p.name]),
    ...samples.map((s): [string, string] => ["Sample", s.name]),
    ...constraints.map((c): [string, string, string] => ["Constraint", limitOf(c), c.label]),
    ...objectives.map((o): [string, string, string] => ["Objective", o.title, o.label]),
    ["Key4hep", buildOf(entry), entry.key4hep.label],
    ...entry.topics.map((topic): [string, string] => ["Topic", topic]),
  ];
  const texts = [entry.title, entry.description, ...entry.authors];
  const titles = [...parameters.map((p) => p.title), ...objectives.map((o) => o.title)];
  const first = plain([entry.title, detector.concept ?? "", detector.model].join(" "));
  const shownParticles = [
    ...samples.flatMap((s) => (s.particle === null ? [] : [s.particle])),
    ...[...texts, ...titles, ...samplesOf(entry)].flatMap(particlesIn),
  ];
  return {
    entry,
    first,
    shown: first + plain([...texts, ...samplesOf(entry), ...titles].join(" ")),
    blocks: blocks.map(([kind, called, also = ""]) => ({
      kind,
      called,
      text: withWords(`${called} ${also}`),
    })),
    particles: new Set([...shownParticles, ...entry.topics.flatMap(particlesIn)]),
    shownParticles: new Set(shownParticles),
    values: Object.fromEntries(
      FACET_NAMES.map((facet) => [facet, [...FACETS[facet].of(entry)]]),
    ) as Record<Facet, string[]>,
  };
}

/** The words of a query, each with the particles it may stand for. */
interface Word {
  word: string;
  particles: string[];
  isCharged: boolean;
}
function wordsOf(query: string): Word[] {
  return query
    .split(/\s+/)
    .map((each) => {
      const particles = particlesOf(each);
      const isSigned = particles.length > 0 && isCharged(each);
      return { word: plain(each).trimEnd(), particles, isCharged: isSigned };
    })
    .filter(({ word, particles }) => word !== "" || particles.length > 0);
}

/** Whether `word` begins a word of `text`, or, if it is long enough to mean something, is within one. */
const begins = (text: string, word: string) => text.includes(word);
const within = (text: string, word: string) => word.length > 3 && text.includes(word.slice(1));

/** How well a study matches: 0 if it lacks one of the words. */
function score(study: Indexed, words: Word[]): number {
  let total = 1;
  for (const { word, particles, isCharged } of words) {
    if (word !== "" && !isCharged && begins(study.first, word)) total += 4;
    else if (particles.some((p) => study.particles.has(p))) total += 2;
    else if (isCharged || word === "") return 0;
    else if (begins(study.shown, word) || study.blocks.some((b) => begins(b.text, word)))
      total += 1;
    else if (within(study.shown, word) || study.blocks.some((b) => within(b.text, word)))
      total += 0.5;
    else return 0;
  }
  return total;
}

/** Whether a search found a study by its description, and not by its title or detector, nor by a
 * particle of its samples. */
export function isDescribed({ entry, first }: Indexed, query: string): boolean {
  const text = plain(entry.description);
  const named = particlesIn(entry.description);
  const others = [
    ...entry.samples.map((s) => s.particle),
    ...[entry.title, ...samplesOf(entry)].flatMap(particlesIn),
  ];
  return wordsOf(query).some(({ word, particles, isCharged }) => {
    if (particles.some((p) => others.includes(p))) return false;
    if (particles.some((p) => named.includes(p))) return true;
    if (word === "" || isCharged || begins(first, word)) return false;
    return begins(text, word) || within(text, word);
  });
}

/** Whether a reader who looks for `query` among the choices of a facet means `value`: a particle as
 * a search for studies means it, so that `e+` is no `e-`. */
export function isMeant(facet: Facet, value: string, query: string): boolean {
  const names = facet === "sample" ? namesOf(value) : [];
  const text = plain([shownAs(facet, value), value, ...names].join(" "));
  const named = particlesIn(value);
  return wordsOf(query).every(
    ({ word, particles, isCharged }) =>
      particles.some((p) => named.includes(p)) || (!isCharged && text.includes(word.trim())),
  );
}

/** What a study is built of that a search found it by, where its card does not say it. */
export function reasons(study: Indexed, query: string): { kind: string; called: string }[] {
  const found = new Map<string, { kind: string; called: string }>();
  for (const { word, particles, isCharged } of wordsOf(query)) {
    if (particles.some((p) => study.shownParticles.has(p))) continue;
    const isRead = word !== "" && !isCharged; // `e+` is no word that begins with e
    if (isRead && (begins(study.shown, word) || within(study.shown, word))) continue;
    const by =
      study.blocks.find((b) => particlesIn(b.called).some((p) => particles.includes(p))) ??
      (isRead
        ? (study.blocks.find((b) => begins(b.text, word)) ??
          study.blocks.find((b) => within(b.text, word)))
        : undefined);
    if (by) found.set(`${by.kind} ${by.called}`, { kind: by.kind, called: by.called });
  }
  return [...found.values()].slice(0, 2);
}

const { compare } = new Intl.Collator("en", { numeric: true, sensitivity: "base" });
const newest = (a: Entry, b: Entry) =>
  b.published.localeCompare(a.published) || compare(a.title, b.title) || compare(a.id, b.id);

/** The studies that match, in order; and of each choice of a facet how many have it and match
 * all else that is asked, whatever is chosen of that facet now. */
export function find(studies: Indexed[], query: string, chosen: Chosen, sort: Sort) {
  const words = wordsOf(query);
  const matching = studies
    .map((study) => ({ study, score: score(study, words) }))
    .filter((each) => each.score > 0);
  const asked = FACET_NAMES.filter((facet) => chosen[facet]?.length);
  const passes = ({ values }: Indexed, but?: Facet) =>
    asked.every(
      (facet) => facet === but || chosen[facet]?.some((value) => values[facet].includes(value)),
    );
  const found = matching
    .filter(({ study }) => passes(study))
    .sort(
      (a, b) =>
        (sort === "best"
          ? b.score - a.score
          : sort === "name"
            ? compare(a.study.entry.title, b.study.entry.title)
            : sort === "trials"
              ? b.study.entry.trials - a.study.entry.trials
              : 0) || newest(a.study.entry, b.study.entry),
    )
    .map(({ study }) => study);
  const counts = (facet: Facet): Map<string, number> => {
    const n = new Map<string, number>();
    // one that no study has, such as from an old link, is there to be let go of
    for (const value of chosen[facet] ?? []) n.set(value, 0);
    for (const study of studies) for (const value of study.values[facet]) n.set(value, 0);
    for (const { study } of matching)
      if (passes(study, facet))
        for (const value of study.values[facet]) n.set(value, (n.get(value) ?? 0) + 1);
    return n;
  };
  return { found, counts };
}
export type Counts = ReturnType<typeof find>["counts"];

/** How the studies are shown: as the first of these, unless the reader chooses another. */
export const VIEWS = { table: "Table", cards: "Cards", list: "List" } as const;
export type View = keyof typeof VIEWS;

/** What the reader asks of the list. */
export interface Asked {
  query: string;
  chosen: Chosen;
  /** The order the reader chose; `null` for the best matches first while searching, or the newest. */
  sort: Sort | null;
  as: View;
}
export const orderOf = ({ query, sort }: Pick<Asked, "query" | "sort">): Sort =>
  sort ?? (query.trim() === "" ? "newest" : "best");

/** What the query of an address asks of the list. What Studio does not know in it, it leaves out. */
export function readAsked(search: string): Asked {
  const held = new URLSearchParams(search);
  const [sort, as] = [held.get("sort"), held.get("as")];
  return {
    query: held.get("q") ?? "",
    chosen: Object.fromEntries(
      FACET_NAMES.filter((facet) => held.has(facet)).map((facet) => [
        facet,
        distinct(held.getAll(facet)),
      ]),
    ),
    sort: sort !== null && Object.hasOwn(SORTS, sort) ? (sort as Sort) : null,
    as: as !== null && Object.hasOwn(VIEWS, as) ? (as as View) : "table",
  };
}

/** The query of the address that asks this, empty for all studies. */
export function writeAsked({ query, chosen, sort, as }: Asked): string {
  const held = new URLSearchParams();
  if (query !== "") held.set("q", query);
  for (const facet of FACET_NAMES)
    for (const value of chosen[facet] ?? []) held.append(facet, value);
  if (sort !== null && sort !== "best") held.set("sort", sort);
  if (as !== "table") held.set("as", as);
  return held.size > 0 ? `?${held}` : "";
}
