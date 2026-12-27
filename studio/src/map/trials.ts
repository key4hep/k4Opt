// Which trial the details of the map show, at each level of the study, and what became of a task over
// all of them. The trial is the one selected in the results: the two views never disagree on it.

import { count, duration } from "../results/format";
import { firstOf, type Level, type Levels, wayTo } from "../results/levels";
import type { Results, Task, Trial, TrialRef } from "../results/read";

/** Where to go in the results: to a trial of a study, and there to an objective or its constraints. */
export interface Aim {
  study: string;
  trial: number | null;
  objective: string | null;
}

/** What the reader selected, and how the map changes it. */
export interface Reader {
  levels: Levels;
  /** The study the results show. */
  level: Level;
  /** The trial selected last in each study, by its id; `null` for none. */
  trials: ReadonlyMap<string, number | null>;
  /** The studies whose trial was asked for, by the reader or a link: the others show the first. */
  chosen: ReadonlySet<string>;
  onPick: (ref: TrialRef) => void;
  onResults: (aim: Aim) => void;
}

/** The trial shown at one level, and the one of the level above it was tried for. */
export interface Place {
  study: Results;
  /** `null` if the study has none, or the reader selected none. */
  trial: Trial | null;
  /** Whether nobody asked for it. */
  isFirst: boolean;
  above: Place | null;
}

/** The trial shown at `depth`: `null` where the trial above it has no study of its own there, or none
 * is selected above. */
export function placeAt(reader: Reader, depth: number): Place | null {
  const way = wayTo(reader.level);
  let level = way[0];
  let place: Place | null = null;
  for (let at = 0; level !== undefined; at++) {
    const { results } = level;
    // on the way to the study the results show, it is the trial they were entered through
    const next = way[at]?.results.id === results.id ? way[at + 1] : undefined;
    // `null` where the reader selected none; without an entry they were never there
    const selected = reader.trials.get(results.id);
    const number =
      next?.above?.trial.number ?? (selected === undefined ? firstOf(level) : selected);
    const trial = results.trials.find((each) => each.number === number) ?? null;
    const isAsked = next !== undefined || (selected !== undefined && reader.chosen.has(results.id));
    place = { study: results, trial, isFirst: !isAsked, above: place };
    if (at === depth) return place;
    level = trial?.inner ? reader.levels.get(trial.inner.id) : undefined;
  }
  return null;
}

/** Why the trial of `place` is the one shown, if nobody asked for it. */
export function whyFirst({ trial, isFirst, above }: Place): string | null {
  if (trial === null || !isFirst) return null;
  if (above?.trial?.selected?.[1] === trial.number) return "The setting that was chosen.";
  if (trial.pareto) return "The first on the Pareto front.";
  return above ? "The first setting." : "The first trial.";
}

/** The trial of `place` by its number, below those it was tried for: `0 › 1`. */
export const pathOf = ({ study, trial }: Place) =>
  [...study.scope.path, ...(trial ? [trial.number] : [])].join(" › ");

/** The label of a task in the records, by its id on the map: `0/pi0/simulation` is `pi0/simulation`. */
export const taskOf = (id: string) => id.slice(id.indexOf("/") + 1);

const SUCCEEDED: ReadonlySet<string> = new Set(["done", "valid"]);

/** What became of `task` in a trial, in a few words. */
export function outcomeOf(trial: Trial, task: Task | undefined, name: string): string {
  if (task === undefined) return trial.outcome === "running" ? "Not recorded yet" : "Not run";
  if (task.status === "blocked") return "Not run";
  if (!SUCCEEDED.has(task.status))
    return `${task.status.charAt(0).toUpperCase()}${task.status.slice(1)}`;
  if (task.reused) return `Reused an earlier ${name}`;
  return task.seconds === null ? "Ran" : `Ran in ${duration(task.seconds)}`;
}

/** Bytes as they read: `3.2 GB`. */
export function size(bytes: number): string {
  const [unit, name] = bytes >= 1e9 ? [1e9, "GB"] : [1e6, "MB"];
  return `${Number((bytes / unit).toPrecision(2))} ${name}`;
}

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
