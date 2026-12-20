// The studies a file holds: the one it is the export of, and, of a nested one, the study of the level
// below that tuned each of its trials, and so on down. They are read once, and found by their ids: a
// number alone names no trial, as every one of these studies has a trial 0.

import { count, parameterText } from "./format";
import { type Parameter, ReadError, type Results, shortName, type Trial } from "./read";

/** A study of a file, and the trial of the study above that it tunes; none of the top one. */
export interface Level {
  results: Results;
  above: { level: Level; trial: Trial } | null;
}

/** The studies of a file by their ids, the top one first. */
export type Levels = ReadonlyMap<string, Level>;

/** Every study `top` holds. Refused are links that do not hold, by which one study would be shown as
 * another's: whether the values hold up is k4opt's to say (`check_inner`). */
export function levelsOf(top: Results): Levels {
  const levels = new Map<string, Level>();
  const add = (level: Level) => {
    const { results } = level;
    if (levels.has(results.id)) throw new ReadError(`two of its studies have the id ${results.id}`);
    levels.set(results.id, level);
    for (const trial of results.trials) {
      const { inner } = trial;
      const where = `trial ${[...results.scope.path, trial.number].join(" › ")}`;
      if (inner !== null) {
        checkLink(results, trial, inner, where);
        add({ results: inner, above: { level, trial } });
      } else if (trial.selected !== null)
        throw new ReadError(`${where} selected a trial of an inner study, but has none`);
    }
  };
  add({ results: top, above: null });
  return levels;
}

/** Refuse an `inner` study that is not the one of `trial`, or of which it selected no trial there is. */
function checkLink({ id, scope }: Results, trial: Trial, inner: Results, where: string) {
  const { level, parent, path } = inner.scope;
  if (
    level !== scope.level + 1 ||
    parent?.[0] !== id ||
    parent[1] !== trial.number ||
    path.join() !== [...scope.path, trial.number].join()
  )
    throw new ReadError(`${where} holds an inner study that was recorded for another trial`);
  if (trial.selected === null) return;
  const [study, number] = trial.selected;
  if (study !== inner.id)
    throw new ReadError(`${where} selected a trial of a study that is not its inner study`);
  if (!inner.trials.some((each) => each.number === number))
    throw new ReadError(`${where} selected trial ${number}, which its inner study does not have`);
}

/** The levels from the top down to `level`. */
export function wayTo(level: Level): Level[] {
  return level.above === null ? [level] : [...wayTo(level.above.level), level];
}

/** What a message calls `level`: by the trials that lead to it, from the top. */
export function nameOf({ results, above }: Level): string {
  return above === null
    ? "the study"
    : `the inner study of trial ${results.scope.path.join(" › ")}`;
}

/** The trial to show first: the one the optimization selected, if it has. Otherwise only a place to
 * start: the first on the Pareto front, or the first of all. */
export function firstOf({ results: { trials }, above }: Level): number | null {
  const selected = above?.trial.selected ?? null;
  if (selected !== null) return selected[1];
  return (trials.find((trial) => trial.pareto) ?? trials[0])?.number ?? null;
}

/** The parameters the levels above `level` searched: each has one value in it, and another in the
 * studies beside it. */
export function givenTo(level: Level): Parameter[] {
  const [top] = wayTo(level);
  if (level.above === null || top === undefined) return [];
  const always = new Set(top.results.parameters.flatMap((p) => (p.held === null ? [] : [p.name])));
  return level.results.parameters.filter((p) => p.held !== null && !always.has(p.name));
}

/** Which study `level` is, for an image, which stands alone; none of a top one. */
export function placeOf(level: Level): string | null {
  const [top] = wayTo(level);
  if (level.above === null || top === undefined) return null;
  const given = givenTo(level).map((p) => `${p.called} ${parameterText(p, p.held ?? "")}`);
  const name = `Inner study of trial ${level.results.scope.path.join(" › ")} of ${shortName(top.results)}`;
  return given.length > 0 ? `${name}: ${given.join(", ")}` : name;
}

/** How far the tuning of `trial`, one of `results`, by its study of the level below got, in words; none
 * where there is no such level. A trial without a selected one may just not be there yet. */
export function tuning(results: Results, trial: Trial): string | null {
  if (!results.scope.isNested) return null;
  if (trial.inner === null) return "No inner study is recorded for this trial.";
  const study = `an inner study of ${count(trial.inner.trials.length, "trial")}`;
  if (trial.outcome === "unscored") return `Tuned by ${study}, which found no feasible one.`;
  if (trial.selected === null)
    return trial.outcome === "running"
      ? `Being tuned by ${study} so far.`
      : `Tuned by ${study}, of which none was selected.`;
  const chosen = `Tuned by ${study}, which selected its trial ${trial.selected[1]}.`;
  if (trial.record === null)
    return trial.outcome === "running"
      ? `${chosen} Its values are still to be measured again for this trial.`
      : `${chosen} This trial has no measurement of its own.`;
  return trial.objectives.size > 0
    ? `${chosen} The values above were measured again for this trial, so they can differ from those of the search.`
    : `${chosen} Measuring them again ended as ${trial.outcome}.`;
}

/** What the optimization made of `trial`, one of `level`, for the trial above that the level tunes;
 * none at the top, whose trials stand for themselves. */
export function roleOf({ above }: Level, trial: Trial): string | null {
  if (above === null) return null;
  const tuned = above.trial;
  const name = `trial ${tuned.number}`;
  if (tuned.selected === null)
    return tuned.outcome === "unscored"
      ? `The optimization selected no trial here for ${name}: none is feasible.`
      : tuned.outcome === "running"
        ? `The optimization has not selected a trial here for ${name} yet.`
        : `The optimization selected no trial here for ${name}.`;
  if (tuned.selected[1] !== trial.number)
    return `The optimization selected trial ${tuned.selected[1]} for ${name}, not this one.`;
  const chosen = `The optimization selected this trial for ${name} of the study above.`;
  if (tuned.record === null)
    return tuned.outcome === "running"
      ? `${chosen} It is still to be measured again there.`
      : `${chosen} It was not measured again there.`;
  return tuned.objectives.size > 0
    ? `${chosen} It was then measured again there, so the two measurements can differ.`
    : `${chosen} Measuring it again there ended as ${tuned.outcome}.`;
}
