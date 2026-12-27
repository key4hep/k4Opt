// The Hub as it was on a day: the entries that had been added, and the connections between them.

import { entriesOf, type Hub, type Kind } from "../read";

const DAY = 86_400_000;
const numberOf = (date: string) => Date.parse(`${date}T00:00:00Z`) / DAY;

export interface Period {
  /** The day the first entry was added, and how many days later the last one was. */
  first: number;
  days: number;
  /** After how many days each entry was added; one without a date was there from the start. */
  added: Map<string, number>;
}

/** When the entries were added; `null` if all came on one day, which leaves nothing to follow. */
export function periodOf(hub: Hub): Period | null {
  const dates = entriesOf(hub).map(
    ({ key, added }) => [key, added === null ? null : numberOf(added)] as const,
  );
  const known = dates.flatMap(([, date]) => date ?? []);
  const first = Math.min(...known);
  const days = Math.max(...known) - first;
  if (known.length === 0 || days === 0) return null;
  return {
    first,
    days,
    added: new Map(dates.map(([key, date]) => [key, (date ?? first) - first])),
  };
}

/** The Hub `day` days after its first entry. What an entry names that came later is left out: they are
 * connected once both are there. */
export function hubAt(hub: Hub, { added }: Period, day: number): Hub {
  const isLater = (key: string) => (added.get(key) ?? 0) > day;
  const isThere = ({ key }: { key: string }) => !isLater(key);
  const samples = hub.samples.filter(isThere).map((file) => ({
    ...file,
    includes: file.includes.filter((key) => !isLater(key)),
  }));
  const included = new Map(samples.map(({ key, includes }) => [key, includes]));
  /** The sample files a problem had: those it includes, and those that these include. */
  const reached = (sampleFiles: string[]) => {
    const found = new Set(sampleFiles.filter((key) => !isLater(key)));
    for (const key of found) for (const each of included.get(key) ?? []) found.add(each);
    return found;
  };
  return {
    ...hub,
    studies: hub.studies.filter(isThere).map((study) => ({
      ...study,
      configurations: study.configurations.filter(({ problem }) => !isLater(problem ?? "")),
    })),
    problems: hub.problems.filter(isThere).map((problem) => {
      const files = reached(problem.sampleFiles);
      return {
        ...problem,
        samples: problem.samples.filter(({ file }) => file === null || files.has(file)),
        sampleFiles: problem.sampleFiles.filter((key) => !isLater(key)),
        bindings: problem.bindings.filter(({ evaluator }) => !isLater(evaluator ?? "")),
      };
    }),
    samples,
    evaluators: hub.evaluators.filter(isThere),
  };
}

/** How many entries of each kind were added in each of `n` equal parts of the period. */
export function barsOf(hub: Hub, { added, days }: Period, n: number): Record<Kind, number>[] {
  const bars = Array.from({ length: n }, () => ({
    study: 0,
    problem: 0,
    samples: 0,
    evaluator: 0,
  }));
  for (const { key, kind } of entriesOf(hub)) {
    const bar = bars[Math.min(n - 1, Math.floor(((added.get(key) ?? 0) / days) * n))];
    if (bar) bar[kind] += 1;
  }
  return bars;
}

export const dateText = ({ first }: Period, day: number) =>
  new Date((first + day) * DAY).toLocaleDateString("en-GB", {
    ...{ day: "numeric", month: "short", year: "numeric", timeZone: "UTC" },
  });
