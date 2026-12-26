// The way from a published study to what k4OptHub holds of it: found by the name of its problem alone.

import { fetchHub } from "../publication";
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
export function recipeOf(hub: Pick<Hub, "problems">, problem: string): string | null {
  const [found, ...namesakes] = hub.problems.filter(({ name }) => name === problem);
  if (found === undefined || namesakes.length > 0) return null;
  const [study, ...others] = found.usedBy;
  return study !== undefined && others.length === 0 ? study : found.key;
}

/** `recipeOf` in what k4OptHub publishes; `null` also while that is out of reach. */
export const findRecipe = (problem: string): Promise<string | null> =>
  heldHub().then(
    (hub) => recipeOf(hub, problem),
    () => null,
  );
