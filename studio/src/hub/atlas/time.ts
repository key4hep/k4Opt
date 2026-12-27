// The Hub as it was on a day: the entries that had been added, and the connections between them.

import { entriesOf, type Hub, type Kind } from "../read";
import { type Network, networkOf } from "./network";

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
  return {
    ...hub,
    studies: hub.studies.filter(isThere).map((study) => ({
      ...study,
      configurations: study.configurations.filter(({ problem }) => !isLater(problem ?? "")),
    })),
    problems: hub.problems.filter(isThere).map((problem) => ({
      ...problem,
      sampleFiles: problem.sampleFiles.filter((key) => !isLater(key)),
      bindings: problem.bindings.filter(({ evaluator }) => !isLater(evaluator ?? "")),
    })),
    samples: hub.samples.filter(isThere).map((file) => ({
      ...file,
      includes: file.includes.filter((key) => !isLater(key)),
    })),
    evaluators: hub.evaluators.filter(isThere),
  };
}

/** The entries of `hub`, the Hub on a day, as marks. Their detector is that of `today`, which decides
 * where they are. */
export function networkAt(hub: Hub, today: Network): Network {
  const network = networkOf(hub);
  const marks = network.marks.map((mark) => ({
    ...mark,
    detector: today.byKey.get(mark.key)?.detector ?? null,
  }));
  return { ...network, marks, byKey: new Map(marks.map((mark) => [mark.key, mark])) };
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

/** Where the months of the period begin, in days, and what stands there: at most 12 names. */
export function ticksOf({ first, days }: Period) {
  const start = new Date(first * DAY);
  const months = Array.from({ length: Math.ceil(days / 28) + 1 }, (_, i) => {
    const date = new Date(Date.UTC(start.getUTCFullYear(), start.getUTCMonth() + i + 1));
    return { day: date.getTime() / DAY - first, date };
  }).filter(({ day }) => day < days);
  const step = [1, 3, 6, 12].find((each) => months.length / each <= 12) ?? 12;
  // of a long period only the months with a name are marked
  return months
    .filter(({ date }) => months.length <= 60 || date.getUTCMonth() % step === 0)
    .map(({ day, date }) => {
      const month = date.getUTCMonth();
      const form = month === 0 ? ({ year: "numeric" } as const) : ({ month: "short" } as const);
      const name = date.toLocaleDateString("en-GB", { ...form, timeZone: "UTC" });
      return { day, name: month % step === 0 ? name : null, isYear: month === 0 };
    });
}
