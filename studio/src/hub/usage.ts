// How a problem names an evaluator: YAML made of what the evaluator declares, with a blank, `<...>`,
// for each thing that only the problem can say.

import type { Evaluator, Hub } from "./read";

const TYPES: Record<string, string> = {
  int: "whole number",
  float: "number",
  str: "text",
  bool: "true or false",
};

/** What to write for a setting of the type `type`, as Python writes it. */
const wordsOf = (type: string): string => {
  if (type.endsWith(" | None")) return wordsOf(type.slice(0, -" | None".length));
  if (type.startsWith("Literal[")) return `one of ${type.slice("Literal[".length, -1)}`;
  if (type.startsWith("tuple")) return "list";
  if (type.startsWith("Mapping")) return "mapping";
  return TYPES[type] ?? "value";
};

export interface Blank {
  /** What it is of, and its name there: two may have the same name. */
  key: string;
  name: string;
  about: string;
  /** What it must be. */
  type: string;
  /** For a collection: the type of what it holds. */
  holds: string | null;
}

export interface Usage {
  /** The entry of the evaluator, indented as below `evaluators:`. */
  text: string;
  blanks: Blank[];
  /** The evaluators it reads from, one for each role: a problem needs these too. */
  reads: Evaluator[];
}

const mapping = (name: string, lines: string[]) =>
  lines.length === 0 ? [] : [`${name}:`, ...lines.map((line) => `  ${line}`)];

/** A name k4opt allows, as YAML reads it as text: in quotes where it may be a number, a date or one
 * of the words YAML has for true, false and nothing. */
export const nameInYaml = (name: string) =>
  /^[a-z]/i.test(name) && !/^(y|yes|n|no|on|off|true|false|null)$/i.test(name) ? name : `"${name}"`;

/** `evaluator` among the `evaluators` of a problem. */
export function usageOf(hub: Hub, evaluator: Evaluator): Usage {
  const { key, file, stage, collections, roles, settings } = evaluator;
  const blanks: Blank[] = [];
  const reads: Evaluator[] = [];
  const blank = (
    of: string,
    name: string,
    words: string,
    about: string,
    type: string,
    holds: string | null = null,
  ) => {
    const key = `${of}: ${name}`;
    if (!blanks.some((each) => each.key === key))
      blanks.push({
        key,
        name,
        about,
        type: `${type.charAt(0).toUpperCase()}${type.slice(1)}`,
        holds,
      });
    return `<${words}>`;
  };
  type Role = Evaluator["roles"][number];
  const writerOf = (role: Role) => hub.evaluators.find(({ key }) => key === role.evaluator);
  /** Whether what a role reads measures the candidate, and so no sample. */
  const isWhole = (role: Role) => writerOf(role)?.stage === null;
  // the samples of each role have a blank of their own where several roles take some
  const isOne = roles.filter((role) => role.many && !isWhole(role)).length < 2;
  const samples = (about: string | null = null, role = "") => {
    const [name, words] =
      isOne || role === ""
        ? ["samples", "your samples"]
        : [`${role}: samples`, `your ${role} samples`];
    return `samples: [${blank("samples", name, words, about ?? "The samples to measure", "names of samples")}]`;
  };
  /** The evaluator whose results a role reads. */
  const from = (role: Role) => {
    const { name, artifacts, metrics } = role;
    const writer = writerOf(role);
    if (writer && !reads.includes(writer)) reads.push(writer);
    const needs = [
      ...(artifacts.length > 0
        ? [`writes ${artifacts.map((each) => `“${each}”`).join(" and ")}`]
        : []),
      ...(metrics.length > 0
        ? [
            `measures ${metrics.map(({ name, unit }) => `“${name}”${unit === "1" ? "" : ` in ${unit}`}`).join(" and ")}`,
          ]
        : []),
    ].join(" and ");
    const about = needs === "" ? "The evaluator to combine" : `An evaluator that ${needs}`;
    return `evaluator: ${writer ? nameInYaml(writer.key) : blank("roles", `${name}: evaluator`, "an evaluator", about, "name of an evaluator")}`;
  };
  const lines = [
    `implementation: ${file}:${evaluator.class}`,
    ...(evaluator.required ? ["required: true"] : []),
    ...(stage === null ? [] : [`stage: ${stage}`, samples()]),
    ...mapping(
      "collections",
      collections
        .filter((collection) => collection.default === null)
        .map(({ name, type, about }) => {
          const words = about ?? "A collection of your detector";
          return `${nameInYaml(name)}: ${blank("collections", name, "your collection", words, "collection of", /^\w+$/.test(type) ? `edm4hep::${type}` : type)}`;
        }),
    ),
    ...mapping(
      "inputs",
      roles.flatMap((role) => {
        const { name, many } = role;
        const said =
          role.about ?? (many ? "The samples to measure" : `The sample to take as ${name}`);
        const about =
          role.stage === null && !writerOf(role)
            ? `${said.replace(/\.$/, "")}. Leave it out for an evaluator that measures no sample`
            : said;
        const which = () =>
          many
            ? samples(about, name)
            : `sample: ${blank("roles", `${name}: sample`, `your ${name} sample`, about, "name of a sample")}`;
        return mapping(nameInYaml(name), [
          ...(isWhole(role) ? [] : [which()]),
          role.stage === null ? from(role) : `stage: ${role.stage}`,
        ]);
      }),
    ),
    ...mapping(
      "settings",
      settings
        .filter(({ required }) => required)
        .map(({ name, type, unit, about }) => {
          const words = wordsOf(type);
          const value = blank(
            "settings",
            name,
            words,
            about ?? "",
            unit === null ? words : `${words}, in ${unit}`,
          );
          return `${nameInYaml(name)}: ${unit === null ? value : `{value: ${value}, unit: ${unit}}`}`;
        }),
    ),
  ];
  return {
    text: `${mapping(nameInYaml(key), lines)
      .map((line) => `  ${line}`)
      .join("\n")}\n`,
    blanks,
    reads,
  };
}
