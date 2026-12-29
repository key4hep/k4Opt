// Whether the recipe of a published run, all the files it was made with, is still the one in k4OptHub:
// by path and checksum, never by a name or a version alone. Where anything is left open, it says so.

import type { Fields } from "../results/read";
import type { Binding, Evaluator, Hub, Level } from "./read";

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
  /** Where k4OptHub would hold it; `null` if the run did not say, or if it was not in k4OptHub. */
  path: string | null;
  name: string;
  sha256: string | null;
  /** Whether it was not in k4OptHub, or k4OptHub would not list it: it is no file that k4OptHub has. */
  isOutside?: boolean;
  /** Whether it is code of an evaluator or a strategy that k4OptHub no longer uses. */
  isGone?: boolean;
  /** If the run recorded a Python module by its name: how its path can end, as `/a/b.py`. */
  ends?: string[];
}

/** The checksum of an empty file, such as many an `__init__.py`: its content says nothing. */
const EMPTY = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";

const part = (value: unknown): Fields =>
  typeof value === "object" && value !== null && !Array.isArray(value) ? (value as Fields) : {};
const said = (value: unknown) => (typeof value === "string" ? value : null);

/** The file of `path/to/file.py:Class`; `null` for a class of an installed package. */
const fileOf = (reference: string | null | undefined) =>
  /^(.+\.py):[^:]+$/.exec(reference ?? "")?.[1] ?? null;
/** Whether it is a class of an installed package, `package.module:Class`, which k4OptHub does not hold. */
const isInstalled = (reference: string | null | undefined) =>
  fileOf(reference) === null && (reference ?? "").includes(":");

/** `path` seen from `directory`, which is in the workspace: `../c.py` from `a/b` gives `a/c.py`; `null`
 * for one outside the workspace. */
function resolve(directory: string, path: string): string | null {
  const steps: string[] = [];
  for (const step of [...directory.split("/"), ...path.split("/")]) {
    if (step === "..") {
      if (steps.pop() === undefined) return null;
    } else if (step !== "." && step !== "") steps.push(step);
  }
  return steps.join("/");
}

/** The SHA-256 of a module, which a run records as `sha256:…`; `null` for one it knows otherwise. */
const digestOf = (value: unknown) =>
  /^(?:sha256:)?([0-9a-f]+)$/.exec(said(value) ?? "")?.[1] ?? null;

/** The code a run recorded as `source`, which k4OptHub names as `reference` now, with what it imports.
 * The run does not say where it was. */
function codeOf(source: Fields, reference: string | null | undefined, name: string): Recorded[] {
  const file = fileOf(reference);
  const isOutside = isInstalled(reference);
  const isGone = file === null && !isOutside;
  return [
    { path: file, name, sha256: said(source.sha256), isOutside, isGone },
    ...Object.entries(part(source.helpers)).map(([helper, sha256]) => {
      const path = file === null ? null : resolve(`${file}/..`, helper);
      return {
        ...{ path, name: `${helper}, imported by ${name}`, sha256: said(sha256), isGone },
        isOutside: isOutside || (file !== null && path === null),
      };
    }),
    // modules from other directories: by name, not by path
    ...Object.entries(part(source.elsewhere)).map(([module, identity]) => ({
      ...{ path: null, name: module, sha256: digestOf(identity), isOutside: true },
      ends: [".py", "/__init__.py"].map((end) => `/${module.replaceAll(".", "/")}${end}`),
    })),
  ];
}

/** Where the files are that the options of a stage or the settings of an evaluator name, by their label
 * in the inputs of the run: `label.option`, `label.options[1]`, `label.settings.name`. */
function declaredBy(label: string, held: unknown): [string, string][] {
  if (typeof held === "string") return [[label, held]];
  if (Array.isArray(held)) return held.flatMap((each, i) => declaredBy(`${label}[${i}]`, each));
  return Object.entries(part(held)).flatMap(([key, value]) => declaredBy(`${label}.${key}`, value));
}

/** An absolute path, one of the home directory or of a variable, or the URL of a file of a server. */
const ELSEWHERE = /^(?:[/~]|root:\/\/)|\$/;

/** The paths and patterns written as the `files` of a stage, whose label is `events`. */
const eventsOf = (declared: Map<string, string>, events: string) =>
  [...declared].flatMap(([name, text]) =>
    name === events || name.startsWith(`${events}[`) ? [text] : [],
  );

/** Whether a file is one of events that the problem of the run names: a run records only those it
 * needed, so that one it did not record may have been there. */
function namesEvents(study: Fields): (path: string) => boolean {
  const samples = part(part(part(study.problem).definition).samples);
  const patterns = Object.values(samples)
    .flatMap((sample) => Object.values(part(sample)))
    .flatMap((stage) => declaredBy("", part(stage).files))
    .filter(([, text]) => !ELSEWHERE.test(text))
    .map(([, text]) => {
      const pieces = (resolve("", text) ?? "").split(/[*?]|\[[^\]]*\]/);
      const escaped = pieces.map((piece) => piece.replace(/[\\^$.|()+{}[\]]/g, "\\$&"));
      return new RegExp(`^${escaped.join("[^/]*")}$`);
    });
  return (path) => patterns.some((pattern) => pattern.test(path));
}

/** The files the problem names, at the paths it gives them; for a setting it does not give, the path
 * that its evaluator in k4OptHub does. */
function inputsOf(study: Fields, bindings: Binding[], evaluators: Evaluator[]): Recorded[] {
  const definition = part(part(study.problem).definition);
  const defaultsOf = (binding: string) => {
    const key = bindings.find((each) => each.binding === binding)?.evaluator;
    const settings = evaluators.find((each) => each.key === key)?.settings ?? [];
    return Object.fromEntries(settings.map((setting) => [setting.name, setting.default]));
  };
  const declared = new Map([
    ...declaredBy("samples", definition.samples),
    ...Object.entries(part(definition.evaluators)).flatMap(([binding, held]) =>
      declaredBy(`evaluators.${binding}.settings`, {
        ...defaultsOf(binding),
        ...part(part(held).settings),
      }),
    ),
  ]);
  // k4OptHub lists no compiled Python file
  const inputs = Object.entries(part(study.inputs)).filter(([name]) => !name.endsWith(".pyc"));
  return inputs.map(([name, file]) => {
    // a file of a directory goes on after the label of that
    const [label = "", ...inner] = name.split("/");
    // a file that a sample's events are read from: a pattern stands for several, so that which text
    // it comes from is known only if the problem writes no pattern
    const [, events, index] = /^(samples\.[^.]+\.[^.]+\.files)\[(\d+)\]$/.exec(label) ?? [];
    const texts = [...new Set(events ? eventsOf(declared, events) : [])];
    const isKnown =
      texts.every((text) => ELSEWHERE.test(text)) || !texts.some((text) => /[*?[]/.test(text));
    const text = events ? (texts[Number(index)] ?? texts[0]) : declared.get(label);
    const at = isKnown ? text : undefined;
    const isElsewhere = at !== undefined && ELSEWHERE.test(at);
    const path = at === undefined || isElsewhere ? null : resolve(at, inner.join("/"));
    const isOutside = at === undefined ? label.startsWith("supplied.") : path === null;
    return { path, name, sha256: said(part(file).sha256), isOutside };
  });
}

/** The files of the study and its problem, by their path in the workspace they were in. */
const sourcesOf = (study: Fields) =>
  (Array.isArray(study.sources) ? study.sources : []).map(part).map((source) => ({
    role: said(source.role),
    path: said(source.name),
    sha256: said(source.sha256),
  }));

/** The strategies of a run's own, each level's with its place; not one that a level took over from the
 * level above. */
function strategiesOf(study: Fields): { strategy: Fields; at: number }[] {
  const found: { strategy: Fields; at: number }[] = [];
  let level = part(study.optimization);
  for (let at = 0; Object.keys(level).length > 0; at++) {
    const strategy = part(level.strategy);
    if (said(strategy.class) !== null && strategy.inherited !== true) found.push({ strategy, at });
    level = part(level.inner);
  }
  return found;
}

/** Every file the run recorded; `bindings`, `evaluators` and `levels` say where k4OptHub has its code
 * now. */
function recordedBy(
  study: Fields,
  bindings: Binding[],
  evaluators: Evaluator[],
  levels: Level[],
): Recorded[] {
  const code = Object.entries(part(study.implementations)).flatMap(([name, held]) => {
    const binding = bindings.find((each) => each.binding === name);
    return codeOf(part(part(held).source), binding?.implementation, `Code of ${name}`);
  });
  const own = strategiesOf(study).flatMap(({ strategy, at }) => {
    const name = `Strategy ${strategy.class} of level ${at + 1}`;
    const code = codeOf(part(strategy.source), levels[at]?.strategy, name);
    return [
      ...code,
      ...Object.entries(part(strategy.files)).map(([key, file]) => {
        // the run does not say where it was
        const path = levels[at]?.strategyFiles.get(key);
        const sha256 = said(part(file).sha256);
        return {
          ...{ path: path ?? null, name: `${key} of ${name}`, sha256 },
          ...{ isOutside: path === null, isGone: code[0]?.isGone },
        };
      }),
    ];
  });
  return [
    ...sourcesOf(study).map(({ path, sha256 }) => ({ path, name: path ?? "A file", sha256 })),
    ...code,
    ...own,
    ...inputsOf(study, bindings, evaluators),
  ];
}

/** `file` with its path if it is a module that just one file has the name and the content of. */
function placed(file: Recorded, now: Set<string>, checksums: Hub["checksums"]): Recorded {
  const { ends, sha256 } = file;
  if (!ends || sha256 === null || sha256 === EMPTY) return file;
  const [path = null, ...others] = [...now].filter(
    (each) => ends.some((end) => `/${each}`.endsWith(end)) && checksums.get(each) === sha256,
  );
  return others.length === 0 ? { ...file, path } : file;
}

/** Whether the run says which code all its evaluators and strategies import. Where it does not, a file
 * that seems new may have been there. */
const isWhole = (study: Fields) =>
  [
    ...Object.values(part(study.implementations)).map((held) => part(held).source),
    ...strategiesOf(study).map(({ strategy }) => strategy.source),
  ].every((source) => {
    const { helpers } = part(source);
    return typeof helpers === "object" && helpers !== null;
  });

/** What became of the file that is `now` there, if the run recorded it as `all`. */
function changeOf(all: Recorded[], now: string | undefined): "same" | "modified" | "unknown" {
  if (now === undefined) return "unknown";
  if (all.some(({ sha256 }) => sha256 !== null && sha256 !== now)) return "modified";
  return all.every(({ sha256 }) => sha256 !== null) ? "same" : "unknown";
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

  const now = new Set([...configuration.files, ...problem.files]);
  const files = new Map<string, Compared>();
  const add = (change: Change, name: string) => {
    if (!files.has(name)) files.set(name, { change, name, isThere: now.has(name) });
  };
  const left: Recorded[] = [];
  const at = new Map<string, Recorded[]>();
  const { bindings } = problem;
  for (const recorded of recordedBy(study, bindings, hub.evaluators, configuration.levels)) {
    const each = placed(recorded, now, checksums);
    if (each.path === null || !now.has(each.path)) left.push(each);
    else at.set(each.path, [...(at.get(each.path) ?? []), each]);
  }
  for (const [path, all] of at) add(changeOf(all, checksums.get(path)), path);
  // of the others, content alone says where one is now, if one file alone has it on either side; it
  // never says that a file is the same
  const known = ({ path, name }: Recorded) => path ?? name;
  let isAnyOpen = !isWhole(study);
  const free = [...now].filter((path) => !at.has(path));
  for (const each of left) {
    const { path, sha256, isOutside, isGone } = each;
    const alike = free.filter(
      (other) => sha256 !== null && sha256 !== EMPTY && checksums.get(other) === sha256,
    );
    const isAlone = left.every((other) => other.sha256 !== sha256 || known(other) === path);
    const [moved, ...others] = isAlone ? alike : [];
    if (path !== null && moved !== undefined && others.length === 0) add("moved", moved);
    else if (path !== null || isGone) add("removed", known(each));
    else add("unknown", known(each));
    // another evaluator may run the code of one that is gone
    if (isGone) for (const other of alike) add("unknown", other);
    // it may be the module of that name, also where its content does not say so
    for (const other of free)
      if (each.ends?.some((end) => `/${other}`.endsWith(end))) add("unknown", other);
    // it may be any file that has no counterpart, as it was or changed since
    if (path === null ? !isOutside && !isGone : sha256 === null) isAnyOpen = true;
  }
  const isNamed = namesEvents(study);
  for (const path of free) add(isAnyOpen || isNamed(path) ? "unknown" : "added", path);

  const found = [...files.values()];
  const isDifferent = found.some(({ change }) => change !== "same" && change !== "unknown");
  const isOpen = found.some(({ change }) => change === "unknown");
  const verdict = isDifferent ? "different" : isOpen ? "unknown" : "same";
  return { verdict, files: found, repository, revision };
}
