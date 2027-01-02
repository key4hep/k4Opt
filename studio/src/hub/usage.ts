// How a study names a class of measurements: YAML made of what the class declares, with a blank,
// `<...>`, for each thing that only the study can say.

import type { Measurement } from "./read";

const TYPES: Record<string, string> = {
  int: "whole number",
  float: "number",
  str: "text",
  bool: "true or false",
  interval: "range, {min: ..., max: ...}",
  bins: "edges of bins",
};

/** What to write for a setting of the type `type`, as `k4opt describe` says it. */
const wordsOf = (type: string): string =>
  type.startsWith("list of ") ? "list" : (TYPES[type] ?? "value");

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
  /** The entry of the measurement, indented as below `measurements:`. */
  text: string;
  blanks: Blank[];
}

/** A name k4opt allows, as YAML reads it as text: in quotes where it may be a number, a date or one
 * of the words YAML has for true, false and nothing. */
const nameInYaml = (name: string) =>
  /^[a-z]/i.test(name) && !/^(y|yes|n|no|on|off|true|false|null)$/i.test(name) ? name : `"${name}"`;

const capital = (text: string) => `${text.charAt(0).toUpperCase()}${text.slice(1)}`;

/** `measurement` among the `measurements` of a study. */
export function usageOf(measurement: Measurement): Usage {
  const { key, name, inputs, collections, settings } = measurement;
  const blanks: Blank[] = [];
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
      blanks.push({ key, name, about, type: capital(type), holds });
    return `<${words}>`;
  };
  const given = [
    ...inputs.map(({ name, reads, along }) => {
      if (reads === "results") {
        const about = `What another measurement found${along ? `, along ${along}` : ""}`;
        return `${nameInYaml(name)}: ${blank("inputs", name, "measurement.metric", about, "metric of a measurement")}`;
      }
      const about = `The sample whose events it reads after the ${reads}${along ? `, with several values of ${along}` : ""}`;
      return `${nameInYaml(name)}: ${blank("inputs", name, "your sample", about, "name of a sample")}`;
    }),
    ...collections
      .filter((collection) => collection.default === null)
      .map(({ name, type }) => {
        const holds = /^\w+$/.test(type) ? `edm4hep::${type}` : type;
        const about = "A collection of your detector";
        return `${nameInYaml(name)}: ${blank("collections", name, "your collection", about, "collection of", holds)}`;
      }),
    ...settings
      .filter(({ required }) => required)
      .map(({ name, type, unit, about }) => {
        const words = wordsOf(type);
        const value = blank(
          "settings",
          name,
          unit === null ? words : `${words} ${unit}`,
          about ?? "",
          unit === null ? words : `${words}, in ${unit}`,
        );
        return `${nameInYaml(name)}: ${value}`;
      }),
  ];
  const lines = [
    `${nameInYaml(name)}:`,
    `  use: ${key}`,
    ...(given.length === 0 ? [] : ["  with:", ...given.map((line) => `    ${line}`)]),
  ];
  return { text: `${lines.map((line) => `  ${line}`).join("\n")}\n`, blanks };
}
