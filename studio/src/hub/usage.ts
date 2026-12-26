// How a problem names an evaluator: YAML made of what the evaluator declares, with a blank, `<...>`,
// for each thing that only the problem can say.

import type { Evaluator } from "./read";

const VALUES: Record<string, string> = {
  int: "<whole number>",
  float: "<number>",
  number: "<number>",
  str: "<text>",
  bool: "<true or false>",
  list: "<list>",
  dict: "<mapping>",
};

const mapping = (name: string, lines: string[]) =>
  lines.length === 0 ? [] : [`${name}:`, ...lines.map((line) => `  ${line}`)];

function binding(evaluator: Evaluator): string[] {
  const { key, file, stage, collections, roles, settings } = evaluator;
  return mapping(key, [
    `implementation: ${file}:${evaluator.class}`,
    ...(stage === null ? [] : [`stage: ${stage}`, "samples: [<your samples>]"]),
    ...mapping(
      "collections",
      collections
        .filter((collection) => collection.default === null)
        .map(({ name, type }) => `${name}: <your ${type} collection>`),
    ),
    ...mapping(
      "roles",
      roles.flatMap(({ name, many, artifacts }) => {
        return mapping(name, [
          many ? "samples: [<your samples>]" : `sample: <your ${name} sample>`,
          `evaluator: <one that writes ${artifacts.length > 0 ? artifacts.join(", ") : "what it reads"}>`,
        ]);
      }),
    ),
    ...mapping(
      "settings",
      settings
        .filter(({ required }) => required)
        .map(({ name, type, unit }) => {
          const value = VALUES[type] ?? "<value>";
          return unit === null ? `${name}: ${value}` : `${name}: {value: ${value}, unit: ${unit}}`;
        }),
    ),
  ]);
}

/** `evaluator` among the `evaluators` of a problem. */
export const usageOf = (evaluator: Evaluator): string =>
  `${mapping("evaluators", binding(evaluator)).join("\n")}\n`;
