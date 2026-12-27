// Whether the recipe of a published run, all the files it was made with, is still the one in k4OptHub:
// by path and checksum, never by a name or a version alone. Where anything is left open, it says so.

import type { Fields } from "../results/read";
import type { Binding, Hub } from "./read";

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

/** A file as the run recorded it. */
interface Recorded {
  /** Where k4OptHub would hold it; `null` if the run did not say. */
  path: string | null;
  name: string;
  sha256: string | null;
  /** Whether it may come from outside k4OptHub, which then does not list it. */
  mayBeOutside?: boolean;
  /** If the run recorded a Python module by its name: how its path can end, as `/a/b.py`. */
  ends?: string[];
  /** If the problem names it: with which option, whatever the sample or the evaluator. */
  option?: string;
  /** If the run recorded a directory: which one, and where in it the file was, as `/a/b.py`. */
  within?: { directory: string; at: string };
}

const part = (value: unknown): Fields =>
  typeof value === "object" && value !== null && !Array.isArray(value) ? (value as Fields) : {};
const said = (value: unknown) => (typeof value === "string" ? value : null);

/** The file of `path/to/file.py:Class`; `null` for a class of an installed package. */
const fileOf = (reference: string | null | undefined) =>
  /^(.+\.py):[^:]+$/.exec(reference ?? "")?.[1] ?? null;
/** Whether it is a class of an installed package, `package.module:Class`, which k4OptHub does not hold. */
const isInstalled = (reference: string | null | undefined) =>
  fileOf(reference) === null && (reference ?? "").includes(":");

/** `helper` seen from the directory of `file`: `a/b.py` and `../c.py` give `c.py`. */
function beside(file: string, helper: string): string {
  const path = file.split("/").slice(0, -1);
  for (const step of helper.split("/")) {
    if (step === ".." && path.length > 0) path.pop();
    else if (step !== ".") path.push(step);
  }
  return path.join("/");
}

/** The code a run recorded as `source`, which k4OptHub names as `reference` now, with what it imports. */
function codeOf(source: Fields, reference: string | null | undefined, name: string): Recorded[] {
  const file = fileOf(reference);
  const mayBeOutside = isInstalled(reference);
  const helpers = Object.entries(part(source.helpers));
  return [
    { path: file, name, sha256: said(source.sha256), mayBeOutside },
    ...helpers.map(([helper, sha256]) => ({
      path: file === null ? null : beside(file, helper),
      name: `${helper}, imported by ${name}`,
      sha256: said(sha256),
      mayBeOutside,
    })),
    // modules from other directories: by name, not by path
    ...Object.entries(part(source.elsewhere)).map(([module, sha256]) => ({
      ...{ path: null, name: module, sha256: said(sha256), mayBeOutside: true },
      ends: [".py", "/__init__.py"].map((end) => `/${module.replaceAll(".", "/")}${end}`),
    })),
  ];
}

function withinOf(label: string) {
  const [directory = "", ...at] = label.split("/");
  return at.length === 0 ? undefined : { directory, at: `/${at.join("/")}` };
}

/** Files by a label, which goes on as in `samples.photons.reconstruction.directory/a/b.py` for one of a
 * directory. */
const filesOf = (held: unknown): Recorded[] =>
  Object.entries(part(held)).map(([name, file]) => ({
    ...{ path: null, name, sha256: said(part(file).sha256), mayBeOutside: true },
    within: withinOf(name),
    option: name.replace(/^samples\.[^.]+\.|^evaluators\..+\.data\./, ""),
  }));

/** The files of the study and its problem, by their path in the workspace they were in. */
const sourcesOf = (study: Fields) =>
  (Array.isArray(study.sources) ? study.sources : []).map(part).map((source) => ({
    role: said(source.role),
    path: said(source.name),
    sha256: said(source.sha256),
  }));

/** Every file the run recorded; `bindings` and `strategies` say where k4OptHub has its code now. */
function recordedBy(study: Fields, bindings: Binding[], strategies: (string | null)[]): Recorded[] {
  const code = Object.entries(part(study.implementations)).flatMap(([name, held]) => {
    const { source } = part(held);
    const binding = bindings.find((each) => each.binding === name);
    return codeOf(part(source), binding?.implementation, `Code of ${name}`);
  });
  const own: Recorded[] = [];
  let level = part(study.optimization);
  for (let i = 0; Object.keys(level).length > 0; i++) {
    const strategy = part(level.strategy);
    if (said(strategy.class) !== null)
      own.push(
        ...codeOf(part(strategy.source), strategies[i], `Strategy ${strategy.class}`),
        ...filesOf(strategy.files),
      );
    level = part(level.inner);
  }
  return [
    ...sourcesOf(study).map(({ path, sha256 }) => ({ path, name: path ?? "A file", sha256 })),
    ...code,
    ...own,
    ...filesOf(study.inputs),
  ];
}

/** `files` with the paths of those of a directory, if just one in k4OptHub has them all by name, and at
 * least one with its content; and of modules, if just one file has the name and the content. */
function placed(files: Recorded[], now: Set<string>, checksums: Hub["checksums"]): Recorded[] {
  const homes = new Map<string, string | null>();
  const isIn = (home: string, { within, sha256 }: Recorded) =>
    sha256 !== null && checksums.get(home + within?.at) === sha256;
  for (const directory of new Set(files.flatMap(({ within }) => within?.directory ?? []))) {
    const held = files.filter(({ within }) => within?.directory === directory);
    const first = held[0]?.within?.at ?? "";
    const fit = [...now]
      .filter((path) => path.endsWith(first))
      .map((path) => path.slice(0, -first.length))
      .filter((home) => held.every(({ within }) => now.has(home + within?.at)))
      .filter((home) => held.some((file) => isIn(home, file)));
    const whole = fit.filter((home) => held.every((file) => isIn(home, file)));
    const [home, ...others] = whole.length > 0 ? whole : fit;
    homes.set(directory, home !== undefined && others.length === 0 ? home : null);
  }
  return files.map((file) => {
    const { ends } = file;
    if (ends && file.sha256 !== null) {
      const [path = null, ...others] = [...now].filter(
        (each) =>
          ends.some((end) => `/${each}`.endsWith(end)) && checksums.get(each) === file.sha256,
      );
      return others.length === 0 ? { ...file, path } : file;
    }
    const home = file.within && homes.get(file.within.directory);
    return home && file.within ? { ...file, path: home + file.within.at } : file;
  });
}

/** Whether the run says which code all its evaluators and strategies import. Where it does not, a file
 * that seems new may have been there. */
function isWhole(study: Fields, files: Recorded[]): boolean {
  const sources = Object.values(part(study.implementations)).map((held) => part(held).source);
  return (
    files.every(({ sha256 }) => sha256 !== null) &&
    sources.every((source) => typeof part(source).helpers === "object")
  );
}

/** What became of the file that is `now` there, if the run recorded it as `all`. Samples can each have
 * a directory that seems to be the same one: where their files differ, one of them was another. */
function changeOf(all: Recorded[], now: string | undefined): "same" | "modified" | "unknown" {
  if (now === undefined) return "unknown";
  const others = all.filter(({ sha256 }) => sha256 !== null && sha256 !== now);
  if (others.length === 0) return all.every(({ sha256 }) => sha256 !== null) ? "same" : "unknown";
  return others.length === all.length || others.some(({ within }) => !within)
    ? "modified"
    : "unknown";
}

/** Compares what `study`, the record of a run, was made with to what k4OptHub would run in its place. */
export function compare(hub: Hub, study: Fields): Comparison {
  const { repository, revision, checksums } = hub;
  const file = sourcesOf(study).find(({ role }) => role === "study")?.path ?? null;
  const configuration = hub.studies
    .flatMap(({ configurations }) => configurations)
    .find((each) => each.file === file);
  const problem = hub.problems.find(({ key }) => key === configuration?.problem);
  if (!configuration || !problem) {
    const name = file === null ? "The study file of the run" : file;
    const files: Compared[] = [{ change: "unknown", name, isThere: false }];
    return { verdict: "unknown", files, repository, revision };
  }

  const strategies = configuration.levels.map(({ strategy }) => strategy);
  const now = new Set([...configuration.files, ...problem.files]);
  const recorded = placed(recordedBy(study, problem.bindings, strategies), now, checksums);
  const files = new Map<string, Compared>();
  const add = (change: Change, name: string) => {
    if (!files.has(name)) files.set(name, { change, name, isThere: now.has(name) });
  };
  const left: Recorded[] = [];
  const at = new Map<string, Recorded[]>();
  for (const each of recorded) {
    const { path } = each;
    if (path === null || !now.has(path)) left.push(each);
    else at.set(path, [...(at.get(path) ?? []), each]);
  }
  for (const [path, all] of at) add(changeOf(all, checksums.get(path)), path);
  // the others by their content, which only says something if one file alone has it, on either side
  const known = ({ path, name }: Recorded) => path ?? name;
  let isAnyOpen =
    !isWhole(study, recorded) || [...files.values()].some(({ change }) => change === "unknown");
  const taken = new Set(files.keys());
  // samples often share a file: as long as nothing that names files has changed, the same option with
  // the same content is one file
  const isNamedAlike = sourcesOf(study).every(
    ({ path }) => files.get(path ?? "")?.change === "same",
  );
  const fileOfIt = (each: Recorded) => (isNamedAlike && each.option) || known(each);
  for (const each of left) {
    const { path, sha256, mayBeOutside, within } = each;
    const alike =
      sha256 === null ? [] : [...now].filter((other) => checksums.get(other) === sha256);
    const free = alike.filter((other) => !taken.has(other));
    const likes = left.filter((other) => other.sha256 === sha256);
    const rivals = new Set(likes.map(fileOfIt));
    const [only] = alike.length === 1 && rivals.size === 1 && !within ? free : [];
    const [moved] = free.length === 1 && rivals.size === 1 ? free : [];
    if (sha256 === null) add("unknown", known(each));
    else if (path !== null) add(moved ? "moved" : "removed", moved ?? path);
    else if (only !== undefined) {
      add("same", only);
      // of two that were alike, one may have changed since
      if (new Set(likes.map(known)).size > 1) isAnyOpen = true;
    } else if (free.length === 0 && !mayBeOutside) add("removed", known(each));
    else {
      add("unknown", known(each));
      // it may be any file that has no counterpart, as it was or changed since
      isAnyOpen = true;
    }
  }
  for (const path of now) add(isAnyOpen ? "unknown" : "added", path);

  const found = [...files.values()];
  const isDifferent = found.some(({ change }) => change !== "same" && change !== "unknown");
  const isOpen = found.some(({ change }) => change === "unknown");
  const verdict = isDifferent ? "different" : isOpen ? "unknown" : "same";
  return { verdict, files: found, repository, revision };
}
