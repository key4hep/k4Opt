// How a problem names an evaluator: YAML made of what the evaluator declares, with a blank, `<...>`,
// for each thing that only the problem can say.

import type { Evaluator, Hub } from "./read";
import { writersOf } from "./words";

const TYPES: Record<string, string> = {
  int: "whole number",
  float: "number",
  number: "number",
  str: "text",
  bool: "true or false",
  list: "list",
  dict: "mapping",
};

export interface Blank {
  name: string;
  about: string;
  /** What a problem of the Hub has there. */
  given: string | null;
}

export interface Usage {
  text: string;
  blanks: Blank[];
  /** The evaluators it reads from, one for each role: a problem needs these too. */
  reads: Evaluator[];
  /** The key of the problem that `given` is from. */
  problem: string | null;
}

const mapping = (name: string, lines: string[]) =>
  lines.length === 0 ? [] : [`${name}:`, ...lines.map((line) => `  ${line}`)];

const few = (names: string[]) =>
  names.length === 0
    ? null
    : names.length > 3
      ? `${names.slice(0, 2).join(", ")}, …`
      : names.join(", ");

/** `evaluator` among the `evaluators` of a problem. */
export function usageOf(hub: Hub, evaluator: Evaluator): Usage {
  const { key, file, stage, collections, roles, settings } = evaluator;
  const problem = hub.problems.find(({ bindings }) =>
    bindings.some((binding) => binding.evaluator === key),
  );
  const used = problem?.bindings.find((binding) => binding.evaluator === key);
  const blanks: Blank[] = [];
  const reads: Evaluator[] = [];
  const blank = (name: string, words: string, about: string, given: string | null = null) => {
    if (!blanks.some((each) => each.name === name)) blanks.push({ name, about, given });
    return `<${words}>`;
  };
  const samples = () =>
    `samples: [${blank("samples", "your samples", "Names of samples in your problem", few(used?.samples ?? []))}]`;
  const lines = [
    `implementation: ${file}:${evaluator.class}`,
    ...(stage === null ? [] : [`stage: ${stage}`, samples()]),
    ...mapping(
      "collections",
      collections
        .filter((collection) => collection.default === null)
        .map(({ name, type }) => {
          const about = `The ${type} collection of your detector`;
          return `${name}: ${blank(name, "your collection", about, used?.collections.get(name))}`;
        }),
    ),
    ...mapping(
      "roles",
      roles.flatMap(({ name, many, artifacts }) => {
        const [writer] = writersOf(hub, artifacts);
        if (writer && !reads.includes(writer)) reads.push(writer);
        const files = artifacts.map((artifact) => `“${artifact}”`).join(" and ");
        const about =
          files === "" ? "The evaluator to combine" : `An evaluator that writes ${files}`;
        return mapping(name, [
          many
            ? samples()
            : `sample: ${blank(`${name}: sample`, `your ${name} sample`, `The sample of your problem to take as ${name}`)}`,
          `evaluator: ${writer?.key ?? blank("evaluator", "an evaluator", about, few(used?.upstream ?? []))}`,
        ]);
      }),
    ),
    ...mapping(
      "settings",
      settings
        .filter(({ required }) => required)
        .map(({ name, type, unit }) => {
          const words = TYPES[type] ?? "value";
          const about = `${words.charAt(0).toUpperCase()}${words.slice(1)}${unit === null ? "" : ` in ${unit}`}`;
          const value = blank(name, words, about, used?.settings.get(name));
          return unit === null ? `${name}: ${value}` : `${name}: {value: ${value}, unit: ${unit}}`;
        }),
    ),
  ];
  return {
    text: `${mapping("evaluators", mapping(key, lines)).join("\n")}\n`,
    blanks,
    reads,
    problem: problem?.key ?? null,
  };
}
