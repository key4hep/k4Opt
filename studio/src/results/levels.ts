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
      if (!results.scope.isNested && (inner ?? trial.selected) !== null)
        throw new ReadError(`${where} has an inner study, of a study that has none`);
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
  return above === null ? "the study" : `the tuning of trial ${results.scope.path.join(" › ")}`;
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
  const name = `Settings tried for trial ${level.results.scope.path.join(" › ")} of ${shortName(top.results)}`;
  return given.length > 0 ? `${name}: ${given.join(", ")}` : name;
}

const listed = new Intl.ListFormat("en-GB"); // a, b and c

/** What was tried anew for each trial of a top study, in words anyone may read who knows nothing of its
 * levels; none of a study that has none. */
export function introOf({ results, above }: Level): string | null {
  if (above !== null || !results.scope.isNested) return null;
  const tuned = results.parameters.filter((p) => p.role === "tuned").map((p) => p.called);
  if (tuned.length === 0) return null;
  const named = tuned.length > 3 ? `${tuned.length} parameters` : listed.format(tuned);
  return `For each trial, several settings of ${named} were tried, and the best is used.`;
}

/** What the settings of `inner` were compared by, if `outer`, the study that uses the best of them, has
 * another objective: then nothing of the two is to be compared. */
function ownCriterion(outer: Results, inner: Results): string | null {
  const own = inner.objectives.filter((o) => !outer.objectives.some((p) => p.label === o.label));
  return own.length > 0 ? listed.format(own.map((o) => o.called)) : null;
}

/** What was tried for `trial`, one of `results`, and what came of it; none where nothing is tuned for
 * each trial. A trial for which no best is chosen may just not be there yet. */
export function tuning(results: Results, trial: Trial): string | null {
  if (!results.scope.isNested) return null;
  if (trial.inner === null) return "No settings are recorded as tried for this trial.";
  const tried = `${count(trial.inner.trials.length, "setting")} tried`;
  if (trial.outcome === "unscored") return `${tried}, none of them feasible.`;
  if (trial.selected === null)
    return trial.outcome === "running"
      ? `${tried} so far. The best is not chosen yet.`
      : `${tried}. None was chosen.`;
  const chosen = `${tried}. The best (trial ${trial.selected[1]} of them) is used here.`;
  if (trial.record === null)
    return trial.outcome === "running"
      ? `${chosen} It is still to be evaluated on independent events.`
      : `${chosen} It was not evaluated on independent events.`;
  if (trial.objectives.size === 0)
    return `${chosen} Evaluating it on independent events ended as ${trial.outcome}.`;
  const criterion = ownCriterion(results, trial.inner);
  return criterion === null
    ? `${chosen} It was then evaluated on independent events, so the result above can differ from the one it was chosen by.`
    : `${chosen} It was chosen by ${criterion}, which is not an objective of this trial. The objectives above were measured afterwards.`;
}

/** What became of `trial`, one of the settings tried for the trial above; none at the top, whose trials
 * stand for themselves. */
export function roleOf({ results, above }: Level, trial: Trial): string | null {
  if (above === null) return null;
  const tuned = above.trial;
  const name = `trial ${[...above.level.results.scope.path, tuned.number].join(" › ")}`;
  if (tuned.selected === null)
    return tuned.outcome === "unscored"
      ? `Tried for ${name}. None of its settings is feasible, so none is used.`
      : tuned.outcome === "running"
        ? `Tried for ${name}. The best of its settings is not chosen yet.`
        : `Tried for ${name}. None of its settings was chosen.`;
  if (tuned.selected[1] !== trial.number)
    return `Tried for ${name}, but not used: trial ${tuned.selected[1]} here was chosen as the best.`;
  const chosen = `Chosen as the best settings for ${name}, and used there.`;
  if (tuned.record === null)
    return tuned.outcome === "running"
      ? `${chosen} They are still to be evaluated on independent events.`
      : `${chosen} They were not evaluated on independent events.`;
  if (tuned.objectives.size === 0)
    return `${chosen} Evaluating them on independent events ended as ${tuned.outcome}.`;
  const criterion = ownCriterion(above.level.results, results);
  return criterion === null
    ? `${chosen} They were evaluated on independent events there, so the two results can differ.`
    : `${chosen} They were chosen by ${criterion}, which is not an objective of ${name}: its own objectives were measured afterwards.`;
}
