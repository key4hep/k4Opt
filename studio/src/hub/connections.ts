// How the entries of the Hub are connected, both ways, from what they say themselves: a study names
// its problems, a problem its samples and measurements. The lists
// of files (`files`) only say what a recipe is made of: no connection comes from them.

import type { Binding, Entry, Hub, Measurement, Problem, Samples, Study } from "./read";

type Held = Pick<Hub, "studies" | "problems" | "samples" | "measurements">;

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

export interface SamplesPart extends Named<Samples> {
  /** The physics lists the problem simulates them with. */
  physics: string[];
}

export interface MeasurementPart extends Named<Measurement> {
  /** What the problem calls it: several names if it is used several times. */
  bindings: string[];
  /** The measurements whose results it reads, in this problem: by title, and also by what the problem
   * calls it for one that is used several times. */
  reads: string[];
}

/** What a problem is made of. */
export interface Parts {
  samples: SamplesPart[];
  /** Those of the Hub, and the code of any other. */
  measurements: MeasurementPart[];
  others: string[];
}

export interface ProblemUse {
  problem: Problem;
  /** For samples: the physics lists it simulates them with. */
  physics: string[];
  studies: StudyUse[];
}

export interface Uses {
  problems: ProblemUse[];
  /** The studies of the problems, each once. */
  studies: Study[];
}

const distinct = <T>(items: T[]) => [...new Set(items)];

const byKey = <T extends Entry>(entries: T[]) => new Map(entries.map((each) => [each.key, each]));

/** What a binding runs: a measurement of the Hub, or the code of any other. */
const codeOf = ({ measurement, implementation }: Binding) => measurement ?? implementation;

function connect(hub: Held) {
  const problems = byKey(hub.problems);
  const samples = byKey(hub.samples);
  const measurements = byKey(hub.measurements);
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

  const parts = new Map<string, Parts>();
  const uses = new Map<string, ProblemUse[]>();
  for (const problem of hub.problems) {
    const keys = distinct(problem.bindings.flatMap(({ measurement }) => measurement ?? []));
    const made: Parts = {
      samples: distinct(problem.samples.map(({ key }) => key)).map((key) => ({
        ...find(samples, key),
        physics: distinct(problem.samples.flatMap((use) => (use.key === key && use.physics) || [])),
      })),
      measurements: keys.map((key) => {
        const bound = problem.bindings.filter(({ measurement }) => measurement === key);
        const read = new Set(bound.flatMap(({ upstream }) => upstream));
        const reads = problem.bindings
          .filter(({ binding }) => read.has(binding))
          .map((each) => {
            const code = codeOf(each);
            const title = measurements.get(code)?.title ?? code;
            const alike = problem.bindings.filter((other) => codeOf(other) === code);
            return alike.length > 1 ? `${title} (${each.binding})` : title;
          });
        const bindings = bound.map(({ binding }) => binding);
        return { ...find(measurements, key), bindings, reads: distinct(reads) };
      }),
      others: distinct(
        problem.bindings.flatMap(({ measurement, implementation }) =>
          measurement === null ? implementation : [],
        ),
      ),
    };
    parts.set(problem.key, made);
    const of = { problem, studies: studies.get(problem.key) ?? [] };
    for (const { key, physics } of made.samples)
      uses.set(key, [...(uses.get(key) ?? []), { ...of, physics }]);
    for (const { key } of made.measurements)
      uses.set(key, [...(uses.get(key) ?? []), { ...of, physics: [] }]);
  }

  if (missing.size > 0) console.warn("named in k4OptHub, but not there:", ...missing);
  return { studies, studied, parts, uses };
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
  connectionsOf(hub).parts.get(key) ?? { samples: [], measurements: [], others: [] };

/** What uses the samples or the measurement `key`. */
export function usesOf(hub: Held, key: string): Uses {
  const problems = connectionsOf(hub).uses.get(key) ?? [];
  return {
    problems,
    studies: distinct(problems.flatMap(({ studies }) => studies.map(({ study }) => study))),
  };
}
