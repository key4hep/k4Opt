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
  /** What it must be. */
  type: string;
  /** For a collection: the type of what it holds. */
  holds: string | null;
}

export interface Usage {
  text: string;
  blanks: Blank[];
  /** The evaluators it reads from, one for each role: a problem needs these too. */
  reads: Evaluator[];
}

const mapping = (name: string, lines: string[]) =>
  lines.length === 0 ? [] : [`${name}:`, ...lines.map((line) => `  ${line}`)];

/** `evaluator` among the `evaluators` of a problem. */
export function usageOf(hub: Hub, evaluator: Evaluator): Usage {
  const { key, file, stage, collections, roles, settings } = evaluator;
  const blanks: Blank[] = [];
  const reads: Evaluator[] = [];
  const blank = (
    name: string,
    words: string,
    about: string,
    type: string,
    holds: string | null = null,
  ) => {
    if (!blanks.some((each) => each.name === name))
      blanks.push({ name, about, type: `${type.charAt(0).toUpperCase()}${type.slice(1)}`, holds });
    return `<${words}>`;
  };
  const samples = (about: string | null = null) =>
    `samples: [${blank("samples", "your samples", about ?? "The samples to measure", "names of samples")}]`;
  /** The evaluator whose results a role reads: one of the Hub that writes the files it needs. */
  const from = ({ artifacts }: Evaluator["roles"][number]) => {
    const [writer] = writersOf(hub, artifacts);
    if (writer && !reads.includes(writer)) reads.push(writer);
    const files = artifacts.map((artifact) => `“${artifact}”`).join(" and ");
    const about = files === "" ? "The evaluator to combine" : `An evaluator that writes ${files}`;
    return `evaluator: ${writer?.key ?? blank("evaluator", "an evaluator", about, "name of an evaluator")}`;
  };
  const lines = [
    `implementation: ${file}:${evaluator.class}`,
    ...(stage === null ? [] : [`stage: ${stage}`, samples()]),
    ...mapping(
      "collections",
      collections
        .filter((collection) => collection.default === null)
        .map(({ name, type, about }) => {
          const words = about ?? "A collection of your detector";
          return `${name}: ${blank(name, "your collection", words, "collection of", /^\w+$/.test(type) ? `edm4hep::${type}` : type)}`;
        }),
    ),
    ...mapping(
      "roles",
      roles.flatMap((role) => {
        const { name, many, about } = role;
        const which = many
          ? samples(about)
          : `sample: ${blank(`${name}: sample`, `your ${name} sample`, about ?? `The sample to take as ${name}`, "name of a sample")}`;
        return mapping(name, [which, role.stage === null ? from(role) : `stage: ${role.stage}`]);
      }),
    ),
    ...mapping(
      "settings",
      settings
        .filter(({ required }) => required)
        .map(({ name, type, unit, about }) => {
          const words = TYPES[type] ?? "value";
          const value = blank(
            name,
            words,
            about ?? "",
            unit === null ? words : `${words}, in ${unit}`,
          );
          return unit === null ? `${name}: ${value}` : `${name}: {value: ${value}, unit: ${unit}}`;
        }),
    ),
  ];
  return {
    text: `${mapping("evaluators", mapping(key, lines)).join("\n")}\n`,
    blanks,
    reads,
  };
}
