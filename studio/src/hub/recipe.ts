// The way from a published study to what k4OptHub holds of it: its problem, found by its name alone, and
// its evaluators, found by their code alone.

import { fetchHub } from "../publication";
import type { Fields } from "../results/read";
import { type Comparison, compare } from "./compare";
import { studiesOf } from "./connections";
import { codeOf } from "./link";
import { type Hub, readHub } from "./read";

let held: Promise<Hub> | null = null;

/** The catalog of k4OptHub, asked for once; again after it could not be read. */
function heldHub(): Promise<Hub> {
  held ??= fetchHub()
    .then(readHub)
    .catch((error) => {
      held = null;
      throw error;
    });
  return held;
}

/** The key of the entry that says how to run a study of the problem named `problem`: the only study of
 * it, or else the problem. `null` if k4OptHub has none of that name, or several. */
export function recipeOf(
  hub: Pick<Hub, "studies" | "problems" | "samples" | "evaluators">,
  problem: string,
): string | null {
  const [found, ...namesakes] = hub.problems.filter(({ name }) => name === problem);
  if (found === undefined || namesakes.length > 0) return null;
  const [use, ...others] = studiesOf(hub, found.key);
  return use !== undefined && others.length === 0 ? use.study.key : found.key;
}

/** The keys of the evaluators of k4OptHub by their code (`codeOf`). Never by their name: a study may
 * have run an older version. */
export const evaluatorsByCode = (
  hub: Pick<Hub, "evaluators" | "checksums">,
): ReadonlyMap<string, string> =>
  new Map(
    hub.evaluators.flatMap(({ key, file, class: name, helpers }) => {
      const [sha256, ...others] = [file, ...helpers].map((path) => hub.checksums.get(path));
      const known = others.filter((other) => other !== undefined);
      if (sha256 === undefined || known.length < others.length) return [];
      return [[codeOf(sha256, name, known), key] as const];
    }),
  );

/** `evaluatorsByCode` of what k4OptHub publishes; none while that is out of reach. */
export const findEvaluators = (): Promise<ReadonlyMap<string, string>> =>
  heldHub().then(evaluatorsByCode, () => new Map());

/** How the files of the run that recorded `study` compare with k4OptHub; `null` while that is out of
 * reach. */
export const findComparison = (study: Fields): Promise<Comparison | null> =>
  heldHub().then(
    (hub) => compare(hub, study),
    () => null,
  );

/** `recipeOf` in what k4OptHub publishes; `null` also while that is out of reach. */
export const findRecipe = (problem: string): Promise<string | null> =>
  heldHub().then(
    (hub) => recipeOf(hub, problem),
    () => null,
  );
