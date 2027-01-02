// Whether the recipe of a published run, all the files it was made with, is still the one in k4OptHub:
// by path and checksum, never by a name alone. Where anything is left open, it says so.

import type { Fields } from "../results/read";
import type { Hub } from "./read";

/** What became of a file of the run, or that k4OptHub uses one the run did not. */
export type Change = "modified" | "moved" | "added" | "removed" | "unknown" | "same";

export interface Compared {
  change: Change;
  /** Its path in k4OptHub, or what else is known of it. */
  name: string;
  /** Whether k4OptHub has a file of that path now. */
  isThere: boolean;
}

export interface Comparison {
  /** `unknown` unless every file is certain, or one certainly differs. */
  verdict: "same" | "different" | "unknown";
  files: Compared[];
  repository: string;
  revision: string;
}

/** What `results.json` says a run was made with: its study file, the files it read, by their path in
 * its workspace, and the code of each measurement (`map.measurements`); `null` if the run recorded
 * none, as when it has no map. */
export interface Recipe {
  file: string;
  sources: { name: string; sha256: string | null }[];
  measurements: Fields | null;
}

const part = (value: unknown): Fields =>
  typeof value === "object" && value !== null && !Array.isArray(value) ? (value as Fields) : {};
const said = (value: unknown) => (typeof value === "string" ? value : null);

/** Compares what the run `recipe` was made with to what k4OptHub would run in its place. */
export function compare(hub: Hub, recipe: Recipe): Comparison {
  const { repository, revision, checksums } = hub;
  const configuration = hub.studies
    .flatMap(({ configurations }) => configurations)
    .find((each) => each.file === recipe.file);
  if (!configuration) {
    const files: Compared[] = [{ change: "unknown", name: recipe.file, isThere: false }];
    return { verdict: "unknown", files, repository, revision };
  }
  const problem = hub.problems.find(({ key }) => key === configuration.problem);
  const now = new Set([...configuration.files, ...(problem?.files ?? [])]);
  // code of the study's own (a strategy, a class beside it): runs do not record it by its path,
  // so it cannot be told apart from code that was added or removed
  const claimed = new Set(hub.measurements.flatMap((each) => [each.file, ...each.helpers]));
  const ownCode = new Set([...now].filter((path) => path.endsWith(".py") && !claimed.has(path)));
  const files = new Map<string, Compared>();
  const add = (change: Change, name: string) => {
    if (!files.has(name)) files.set(name, { change, name, isThere: now.has(name) });
  };
  const sameAs = (path: string, sha256: string | null) =>
    sha256 === null ? "unknown" : checksums.get(path) === sha256 ? "same" : "modified";

  for (const { name, sha256 } of recipe.sources) {
    if (now.has(name)) add(sameAs(name, sha256), name);
    else {
      const [moved, ...others] = [...now].filter(
        (path) => sha256 !== null && checksums.get(path) === sha256 && !files.has(path),
      );
      if (moved !== undefined && others.length === 0) add("moved", moved);
      else add("removed", name);
    }
  }
  for (const [name, held] of Object.entries(recipe.measurements ?? {})) {
    const { class: cls, sha256, helpers } = part(held);
    const binding = problem?.bindings.find((each) => each.binding === name);
    const key =
      binding?.measurement ??
      hub.measurements.find((each) => each.class === cls && now.has(each.file))?.key;
    const measurement = hub.measurements.find((each) => each.key === key);
    if (!measurement) {
      add(binding || ownCode.size > 0 ? "unknown" : "removed", `Code of ${name}`);
      continue;
    }
    add(sameAs(measurement.file, said(sha256)), measurement.file);
    // the run names what a class imports by its content alone
    const recorded = (Array.isArray(helpers) ? helpers : []).flatMap((each) => said(each) ?? []);
    const left = [...recorded];
    for (const path of measurement.helpers) {
      const at = left.indexOf(checksums.get(path) ?? "");
      if (at !== -1) left.splice(at, 1);
      add(at === -1 ? "modified" : "same", path);
    }
    if (left.length > 0)
      add(
        "removed",
        `${left.length === 1 ? "A file" : `${left.length} files`} that ${name} imported`,
      );
  }
  // without the code of its measurements, the run says nothing of any code
  const isCode = (path: string) =>
    ownCode.has(path) ||
    (recipe.measurements === null && (path.endsWith(".py") || claimed.has(path)));
  for (const path of now) add(isCode(path) ? "unknown" : "added", path);

  const found = [...files.values()];
  const isDifferent = found.some(({ change }) => change !== "same" && change !== "unknown");
  const isOpen = found.some(({ change }) => change === "unknown");
  const verdict = isDifferent ? "different" : isOpen ? "unknown" : "same";
  return { verdict, files: found, repository, revision };
}
