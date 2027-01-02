// How the map's details lead to the results, and what became of a task over all trials. What a single
// trial did is in the results alone.

import { count } from "../results/format";
import { firstOf, type Level, type Levels, wayTo } from "../results/levels";
import type { Results, Trial } from "../results/read";

/** Where to go in the results: to a trial of a study, and there to an objective or its constraints. */
export interface Aim {
  study: string;
  trial: number | null;
  objective: string | null;
}

/** Where the reader is in the results, and how the map leads there. */
export interface Reader {
  levels: Levels;
  /** The study the results show. */
  level: Level;
  /** The trial selected last in each study, by its id; `null` for none. */
  trials: ReadonlyMap<string, number | null>;
  onResults: (aim: Aim) => void;
  /** What k4OptHub holds of the measurements, for a published study. */
  shelf?: Shelf | undefined;
}

export interface Shelf {
  /** The keys of its measurements, by their code (`codeOf`). */
  measurements: ReadonlyMap<string, string>;
  /** Go to an address of Studio. */
  onGo: (search: string) => void;
}

/** The study the results show at `depth`, and its trial selected there: `null` where the trial above
 * it has no study of its own, or none is selected above. */
export function placeAt(
  reader: Reader,
  depth: number,
): { study: Results; trial: Trial | null } | null {
  const way = wayTo(reader.level);
  let level = way[0];
  for (let at = 0; level !== undefined; at++) {
    const { results } = level;
    // on the way to the study the results show, it is the trial they were entered through
    const next = way[at]?.results.id === results.id ? way[at + 1] : undefined;
    // `null` where the reader selected none; without an entry they were never there
    const selected = reader.trials.get(results.id);
    const number =
      next?.above?.trial.number ?? (selected === undefined ? firstOf(level) : selected);
    const trial = results.trials.find((each) => each.number === number) ?? null;
    if (at === depth) return { study: results, trial };
    level = trial?.inner ? reader.levels.get(trial.inner.id) : undefined;
  }
  return null;
}

/** The label of a task in the records, by its id on the map: `0/pi0/simulation` is `pi0/simulation`. */
export const taskOf = (id: string) => id.slice(id.indexOf("/") + 1);

const SUCCEEDED: ReadonlySet<string> = new Set(["done", "valid"]);

export interface Tally {
  runs: number;
  /** Those of `runs` that did not succeed. */
  failed: number;
  reuses: number;
  /** Trials that never came to it. */
  missing: number;
}

/** Whether any trial was recorded at `depth`, in any study there. */
export const hasTrials = (levels: Levels, depth: number) =>
  [...levels.values()].some(
    ({ results }) => results.scope.level === depth && results.trials.length > 0,
  );

/** What became of the tasks `labels` in every trial at `depth`, of every study there. */
export function tallyOf(levels: Levels, depth: number, labels: readonly string[]): Tally {
  const tally: Tally = { runs: 0, failed: 0, reuses: 0, missing: 0 };
  for (const { results } of levels.values()) {
    if (results.scope.level !== depth) continue;
    for (const trial of results.trials)
      for (const label of labels) {
        const task = trial.tasks.find((each) => each.label === label);
        if (task === undefined || task.status === "blocked") tally.missing += 1;
        else if (task.reused) tally.reuses += 1;
        else {
          tally.runs += 1;
          if (!SUCCEEDED.has(task.status)) tally.failed += 1;
        }
      }
  }
  return tally;
}

/** `5 runs (1 failed), 8 reuses, 2 not run`; `bad` is what those that did not succeed are called. */
export function tallyText({ runs, failed, reuses, missing }: Tally, bad = "failed"): string {
  return [
    `${count(runs, "run")}${failed > 0 ? ` (${failed} ${bad})` : ""}`,
    ...(reuses > 0 ? [count(reuses, "reuse")] : []),
    ...(missing > 0 ? [`${missing} not run`] : []),
  ].join(", ");
}
