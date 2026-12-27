// What a problem's definition says of its geometry: the file it starts from, and what is written into
// it for every candidate, explained by its author or not.

import { fields, list, optional, ReadError, text } from "../results/read";

/** Attributes of the geometry, and what is written there: values, and expressions that DD4hep
 * evaluates. Layer 2 comes before layer 10. */
export type Settings = [target: string, value: string][];

/** One thing the author changes in the geometry, in their words, and what is written for it. */
export interface GeometryChange {
  title: string;
  description: string | null;
  settings: Settings;
}

export interface GeometryDefinition {
  file: string;
  description: string | null;
  /** What is written with an explanation, in the author's order. */
  changes: GeometryChange[];
  /** What is written without one. A problem has either. */
  settings: Settings;
}

const settingsOf = (value: unknown, where: string): Settings =>
  Object.entries(fields(value, where))
    .map(([target, written]): [string, string] => [target, String(written)])
    .sort(([a], [b]) => a.localeCompare(b, "en", { numeric: true }));

/** The `geometry` of a problem's definition. */
export function geometryOf(value: unknown): GeometryDefinition {
  if (typeof value === "string")
    return { file: value, description: null, changes: [], settings: [] };
  const held = fields(value, "the geometry");
  if (held.set !== undefined && held.changes !== undefined)
    throw new ReadError("the geometry has both set and changes");
  return {
    file: text(held.file, "the geometry's file"),
    description: optional(held.description, "the geometry's description", text),
    changes: list(held.changes ?? [], "the geometry's changes").map((entry, i) => {
      const where = `the geometry's change ${i + 1}`;
      const change = fields(entry, where);
      return {
        title: text(change.title, `${where}'s title`),
        description: optional(change.description, `${where}'s description`, text),
        settings: settingsOf(change.set, `${where}'s settings`),
      };
    }),
    settings: settingsOf(held.set ?? {}, "the geometry's settings"),
  };
}
