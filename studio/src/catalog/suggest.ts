// What a search may go on with: the values the studies are filtered by, and studies by their titles.

import { isCharged, namesOf, particlesOf } from "./particles";
import {
  type Chosen,
  FACET_NAMES,
  FACETS,
  type Facet,
  find,
  type Indexed,
  plain,
  shownAs,
  withWords,
} from "./search";

/** A value of a facet that some study has, with the words it is found by. */
export interface Value {
  facet: Facet;
  value: string;
  text: string;
  /** The concept of a detector, which is also the value itself or stands above it. */
  concept: string | null;
}

/** A value to filter by, how many of the studies that match all else have it, and what remains of the
 * search. */
export interface Offered extends Value {
  n: number;
  rest: string;
}

/** What is offered before a word is typed, in this order. */
const FIRST: Facet[] = ["detector", "sample", "measurement", "parameter"];
const MOST = 8;
const MOST_OF_SEVERAL = 3;
const MOST_STUDIES = 3;

/** Every value of every facet, once. */
export function valuesOf(studies: Indexed[]): Value[] {
  const all = new Map<string, Value>();
  for (const { entry, values } of studies)
    for (const facet of FACET_NAMES)
      for (const value of values[facet]) {
        const key = `${facet} ${value}`;
        if (all.has(key)) continue;
        const names = facet === "sample" ? namesOf(value).join(" ") : "";
        all.set(key, {
          facet,
          value,
          text: withWords(value) + plain(`${shownAs(facet, value)} ${names}`),
          concept: facet === "detector" ? entry.detector.concept : null,
        });
      }
  return [...all.values()];
}

/** How closely `words` name a value, 0 the closest; `null` if they do not. The name of its facet
 * counts as well: `measurement` finds every measurement. */
function rankOf({ facet, value, text }: Value, words: string[]): number | null {
  const [only = ""] = words;
  const isIt = (word: string) => facet === "sample" && particlesOf(word).includes(value);
  if (words.length === 1 && isIt(only)) return 0;
  const called = plain(`${FACETS[facet].called} ${FACETS[facet].all}`);
  let rank = plain(shownAs(facet, value)) === plain(words.join(" ")) ? 0 : 1;
  for (const each of words) {
    if (isIt(each)) continue;
    const word = plain(each).trimEnd();
    if (word === "" || (isCharged(each) && particlesOf(each).length > 0)) return null;
    if (text.includes(word)) continue;
    if (word.length <= 3 || !called.includes(word)) return null; // the space before it counts
    rank = 2;
  }
  return rank;
}

/** The values that the end of `query` may mean, as many of its words as name one, and the studies whose
 * title has all of it. */
export function suggest(
  studies: Indexed[],
  values: Value[],
  query: string,
  chosen: Chosen,
): { offered: Offered[]; titled: Indexed[] } {
  const words = query.split(/\s+/).filter(Boolean);
  if (words.length === 0) {
    const first = values.filter(
      ({ facet, value, concept }) =>
        FIRST.includes(facet) && (concept === null || concept === value),
    );
    const ranked = first.map((value) => ({ value, rank: 0 }));
    return { offered: offer(studies, ranked, "", chosen, FIRST), titled: [] };
  }
  const asked = words.map((word) => plain(word).trimEnd());
  const titled = find(studies, query, chosen, "best")
    .found.filter(({ entry }) => {
      const title = plain(entry.title);
      return asked.every((word) => word !== "" && title.includes(word));
    })
    .slice(0, MOST_STUDIES);
  const offered: Offered[] = [];
  // the whole query, or its last words where the whole names little
  for (let from = 0; from < words.length && offered.length < MOST_OF_SEVERAL; from++) {
    const ranked = values
      .filter((value) => !offered.some((o) => o.facet === value.facet && o.value === value.value))
      .flatMap((value) => {
        const rank = rankOf(value, words.slice(from));
        return rank === null ? [] : [{ value, rank }];
      });
    if (ranked.length > 0)
      offered.push(...offer(studies, ranked, words.slice(0, from).join(" "), chosen));
  }
  const facets = [...new Set(offered.map(({ facet }) => facet))];
  const together = facets.flatMap((facet) => offered.filter((each) => each.facet === facet));
  return { offered: together.slice(0, MOST), titled };
}

/** The best of the values that leave a study, those of a facet together: the facets in this order, or
 * that of the closest value first. */
function offer(
  studies: Indexed[],
  ranked: { value: Value; rank: number }[],
  rest: string,
  chosen: Chosen,
  order?: Facet[],
): Offered[] {
  const { counts } = find(studies, rest, chosen, "newest");
  const left = new Map(FACET_NAMES.map((facet) => [facet, counts(facet)]));
  const useful = ranked
    .map(({ value, rank }) => ({
      rank,
      offered: { ...value, n: left.get(value.facet)?.get(value.value) ?? 0, rest },
    }))
    .filter(({ offered: { facet, value, n } }) => n > 0 && !chosen[facet]?.includes(value))
    .sort((a, b) => a.rank - b.rank || b.offered.n - a.offered.n);
  const facets = order ?? [...new Set(useful.map(({ offered }) => offered.facet))];
  const most = facets.length > 1 ? MOST_OF_SEVERAL : MOST;
  return facets.flatMap((facet) =>
    useful
      .filter(({ offered }) => offered.facet === facet)
      .slice(0, most)
      .map(({ offered }) => offered),
  );
}
