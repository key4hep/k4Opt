// How a problem names an evaluator: YAML made of what the evaluator declares, with a blank, `<...>`,
// for each thing that only the problem can say.

import type { Evaluator, Hub } from "./read";
import { metricName } from "./words";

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
  // the samples of each role have a blank of their own where several roles take some
  const isOne = roles.filter(({ many }) => many).length < 2;
  const samples = (about: string | null = null, role = "") => {
    const [name, words] =
      isOne || role === ""
        ? ["samples", "your samples"]
        : [`${role}: samples`, `your ${role} samples`];
    return `samples: [${blank(name, words, about ?? "The samples to measure", "names of samples")}]`;
  };
  /** The evaluator whose results a role reads. */
  const from = ({ artifacts, metrics, evaluator }: Evaluator["roles"][number]) => {
    const writer = hub.evaluators.find((each) => each.key === evaluator);
    if (writer && !reads.includes(writer)) reads.push(writer);
    const quoted = (names: string[]) => names.map((name) => `“${name}”`).join(" and ");
    const needs = [
      ...(artifacts.length > 0 ? [`writes ${quoted(artifacts)}`] : []),
      ...(metrics.length > 0 ? [`measures ${quoted(metrics.map(metricName))}`] : []),
    ].join(" and ");
    const about = needs === "" ? "The evaluator to combine" : `An evaluator that ${needs}`;
    return `evaluator: ${writer?.key ?? blank("evaluator", "an evaluator", about, "name of an evaluator")}`;
  };
  const lines = [
    `implementation: ${file}:${evaluator.class}`,
    ...(stage === null || stage === "geometry" ? [] : [`stage: ${stage}`, samples()]),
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
          ? samples(about, name)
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
