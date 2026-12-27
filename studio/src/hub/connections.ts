// How the entries of the Hub are connected, both ways, from what they say themselves: a study names
// its problems, a problem its samples and evaluators, and a sample file may include others. The lists
// of files (`files`) only say what a recipe is made of: no connection comes from them.

import type { Binding, Entry, Evaluator, Hub, Problem, SampleFile, Study } from "./read";

type Held = Pick<Hub, "studies" | "problems" | "samples" | "evaluators">;

/** What an entry names: its key, and the entry, `null` if the Hub does not hold it. */
export interface Named<T extends Entry> {
  key: string;
  entry: T | null;
}

/** A study of a problem, with the names of the runs that use it. */
export interface StudyUse {
  study: Study;
  runs: string[];
}

export interface SamplesPart extends Named<SampleFile> {
  /** The sample files of the problem that include it; none if the problem includes it itself. */
  through: Named<SampleFile>[];
}

export interface EvaluatorPart extends Named<Evaluator> {
  /** What the problem calls it: several names if it is used several times. */
  bindings: string[];
  /** The evaluators whose results it reads, in this problem: by title, and also by what the problem
   * calls it for one that is used several times. */
  reads: string[];
}

/** What a problem is made of. */
export interface Parts {
  samples: SamplesPart[];
  /** Those of the Hub, and the code of any other. */
  evaluators: EvaluatorPart[];
  others: string[];
}

export interface ProblemUse {
  problem: Problem;
  /** For samples: the sample files it uses them through; none if it includes them itself. */
  through: Named<SampleFile>[];
  studies: StudyUse[];
}

export interface Uses {
  /** First those that use the entry themselves. */
  problems: ProblemUse[];
  /** The sample files that include it. */
  samples: SampleFile[];
  /** The studies of the problems, each once. */
  studies: Study[];
}

const distinct = <T>(items: T[]) => [...new Set(items)];

const byKey = <T extends Entry>(entries: T[]) => new Map(entries.map((each) => [each.key, each]));

/** `from` and all it leads to, each once, also around a circle. */
function reached(from: string, next: (key: string) => string[]): string[] {
  const found = new Set([from]); // grows while it is gone through
  for (const key of found) for (const each of next(key)) found.add(each);
  return [...found];
}

/** What a binding runs: an evaluator of the Hub, or the code of any other. */
const codeOf = ({ evaluator, implementation }: Binding) => evaluator ?? implementation;

function connect(hub: Held) {
  const problems = byKey(hub.problems);
  const samples = byKey(hub.samples);
  const evaluators = byKey(hub.evaluators);
  const missing = new Set<string>();
  const find = <T extends Entry>(entries: Map<string, T>, key: string): Named<T> => {
    const entry = entries.get(key) ?? null;
    if (entry === null) missing.add(key);
    return { key, entry };
  };

  const studies = new Map<string, StudyUse[]>();
  const studied = new Map<string, Named<Problem>[]>();
  for (const study of hub.studies) {
    const keys = distinct(study.configurations.flatMap(({ problem }) => problem ?? []));
    studied.set(
      study.key,
      keys.map((key) => find(problems, key)),
    );
    for (const key of keys) {
      const runs = study.configurations.filter(({ problem }) => problem === key);
      const use = { study, runs: runs.map(({ name }) => name) };
      studies.set(key, [...(studies.get(key) ?? []), use]);
    }
  }

  const includes = (key: string) => samples.get(key)?.includes ?? [];
  const parts = new Map<string, Parts>();
  const uses = new Map<string, ProblemUse[]>();
  for (const problem of hub.problems) {
    const direct = distinct(problem.sampleFiles);
    const through = new Map<string, Named<SampleFile>[]>(direct.map((key) => [key, []]));
    for (const by of direct)
      for (const key of reached(by, includes))
        if (!direct.includes(key))
          through.set(key, [...(through.get(key) ?? []), find(samples, by)]);
    const keys = distinct(problem.bindings.flatMap(({ evaluator }) => evaluator ?? []));
    const made: Parts = {
      samples: [...through].map(([key, by]) => ({ ...find(samples, key), through: by })),
      evaluators: keys.map((key) => {
        const bound = problem.bindings.filter(({ evaluator }) => evaluator === key);
        const read = new Set(bound.flatMap(({ upstream }) => upstream));
        const reads = problem.bindings
          .filter(({ binding }) => read.has(binding))
          .map((each) => {
            const code = codeOf(each);
            const title = evaluators.get(code)?.title ?? code;
            const alike = problem.bindings.filter((other) => codeOf(other) === code);
            return alike.length > 1 ? `${title} (${each.binding})` : title;
          });
        const bindings = bound.map(({ binding }) => binding);
        return { ...find(evaluators, key), bindings, reads: distinct(reads) };
      }),
      others: distinct(
        problem.bindings.flatMap(({ evaluator, implementation }) =>
          evaluator === null ? implementation : [],
        ),
      ),
    };
    parts.set(problem.key, made);
    const of = { problem, studies: studies.get(problem.key) ?? [] };
    for (const { key, through } of made.samples)
      uses.set(key, [...(uses.get(key) ?? []), { ...of, through }]);
    for (const { key } of made.evaluators)
      uses.set(key, [...(uses.get(key) ?? []), { ...of, through: [] }]);
  }

  const includedBy = new Map<string, SampleFile[]>();
  for (const file of hub.samples)
    for (const { key } of file.includes.map((key) => find(samples, key)))
      includedBy.set(key, [...(includedBy.get(key) ?? []), file]);

  if (missing.size > 0) console.warn("named in k4OptHub, but not there:", ...missing);
  return { studies, studied, parts, uses, includedBy, samples };
}

const held = new WeakMap<Held, ReturnType<typeof connect>>();

function connectionsOf(hub: Held) {
  const known = held.get(hub) ?? connect(hub);
  held.set(hub, known);
  return known;
}

/** The studies of the problem `key`. */
export const studiesOf = (hub: Held, key: string): StudyUse[] =>
  connectionsOf(hub).studies.get(key) ?? [];

/** The problems a study is about, each once. */
export const problemsNamed = (hub: Held, study: Study): Named<Problem>[] =>
  connectionsOf(hub).studied.get(study.key) ?? [];

/** What a problem is made of, by its key. */
export const partsOf = (hub: Held, key: string): Parts =>
  connectionsOf(hub).parts.get(key) ?? { samples: [], evaluators: [], others: [] };

/** The sample files that `file` includes itself. */
export const includedIn = (hub: Held, file: SampleFile): Named<SampleFile>[] =>
  file.includes.map((key) => ({ key, entry: connectionsOf(hub).samples.get(key) ?? null }));

/** What uses the samples or the evaluator `key`. */
export function usesOf(hub: Held, key: string): Uses {
  const { uses, includedBy } = connectionsOf(hub);
  const all = uses.get(key) ?? [];
  const problems = [
    ...all.filter(({ through }) => through.length === 0),
    ...all.filter(({ through }) => through.length > 0),
  ];
  return {
    problems,
    samples: includedBy.get(key) ?? [],
    studies: distinct(problems.flatMap(({ studies }) => studies.map(({ study }) => study))),
  };
}
