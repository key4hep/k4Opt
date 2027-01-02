// The way from a published study to what k4OptHub holds of it: its study file, or else its problem,
// found by their paths; and its measurements, found by their code alone.

import { fetchHub } from "../publication";
import { type Comparison, compare, type Recipe } from "./compare";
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

/** The key of the entry that says how to run the study of the file `file`, whose problem is the file
 * `problem`: the study of that file; else the only study of the problem, or the problem. `null` if
 * k4OptHub has neither. */
export function recipeOf(
  hub: Pick<Hub, "studies" | "problems" | "samples" | "measurements">,
  file: string | null,
  problem: string | null,
): string | null {
  const study = hub.studies.find(({ configurations }) =>
    configurations.some((c) => c.file === file),
  );
  if (study) return study.key;
  const found = hub.problems.find(({ key }) => key === problem);
  if (found === undefined) return null;
  const [use, ...others] = studiesOf(hub, found.key);
  return use !== undefined && others.length === 0 ? use.study.key : found.key;
}

/** The keys of the measurements of k4OptHub by their code (`codeOf`). Never by their name: a study
 * may have run an older version. */
export const measurementsByCode = (
  hub: Pick<Hub, "measurements" | "checksums">,
): ReadonlyMap<string, string> =>
  new Map(
    hub.measurements.flatMap(({ key, file, class: name, helpers }) => {
      const [sha256, ...others] = [file, ...helpers].map((path) => hub.checksums.get(path));
      const known = others.filter((other) => other !== undefined);
      if (sha256 === undefined || known.length < others.length) return [];
      return [[codeOf(sha256, name, known), key] as const];
    }),
  );

/** `measurementsByCode` of what k4OptHub publishes; none while that is out of reach. */
export const findMeasurements = (): Promise<ReadonlyMap<string, string>> =>
  heldHub().then(measurementsByCode, () => new Map());

/** How the files of the run `recipe` compare with k4OptHub; `null` while that is out of reach. */
export const findComparison = (recipe: Recipe): Promise<Comparison | null> =>
  heldHub().then(
    (hub) => compare(hub, recipe),
    () => null,
  );

/** `recipeOf` in what k4OptHub publishes; `null` also while that is out of reach. */
export const findRecipe = (file: string | null, problem: string | null): Promise<string | null> =>
  heldHub().then(
    (hub) => recipeOf(hub, file, problem),
    () => null,
  );
