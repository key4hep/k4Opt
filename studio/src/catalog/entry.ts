// What the catalog says of a study (`k4opt/run/publish.py`): all that a list of studies shows,
// searches and sorts by.

import { fields, finite, list, optional, ReadError, text } from "../results/read";
import { type Direction, type Preview, readPreview } from "./preview";

/** The id of a study, as k4opt makes one (32 digits, or those of a UUID), and of a search inside
 * one of its candidates: the id with the numbers of the candidates that lead to it, `ID-3-0`. */
export const ID = /^[0-9a-f]{8}(-?[0-9a-f]{4}){3}-?[0-9a-f]{12}(-\d+)*$/;
const DIGEST = /^[0-9a-f]{64}$/;

/** A published study, as the catalog lists it. */
export interface Entry {
  id: string;
  name: string;
  title: string;
  description: string;
  authors: string[];
  topics: string[];
  published: string;
  trials: number;
  infeasible: number;
  /** The geometry it starts from; `concept` is known of a detector of k4geo alone. */
  detector: { concept: string | null; model: string };
  key4hep: { kind: string; date: string | null; label: string };
  /** `particle` is what a particle gun fires, `null` for any other sample. */
  samples: { name: string; title: string; particle: string | null }[];
  /** `level` is 0 for the study itself, and one more for each level tuned within its trials. */
  parameters: { name: string; title: string; level: number }[];
  objectives: { label: string; title: string; direction: Direction; level: number }[];
  constraints: Limit[];
  /** How each level proposes its trials (`scan` and `evaluation` where nothing is searched); the
   * class of a strategy of one's own. */
  levels: { strategy: string; class: string | null }[];
  problem: string | null;
  evaluators: { binding: string; class: string }[];
  files: string[];
  /** `null` where fewer than two trials measured what it shows. */
  preview: Preview | null;
  /** The first digits of the SHA-256 of its current snapshot, which name it, and all of them. */
  snapshot: string;
  sha256: string;
  /** The SHA-256 of the averages made of that snapshot last; `null` if there are none. */
  effects: string | null;
  /** The SHA-256 of the commands to run its trials again; `null` if there are none. */
  commands: string | null;
}

export interface Limit {
  label: string;
  title: string;
  min: number | null;
  max: number | null;
  unit: string | null;
}

export function readEntry(value: unknown): Entry {
  const held = fields(value, "a study of the catalog");
  const id = text(held.id, "a study's id");
  const digest = text(fields(held.snapshot, `${id}'s snapshot`).sha256, `${id}'s sha256`);
  const digestOf = (key: "effects" | "commands") =>
    optional(held[key], `${id}'s ${key}`, (value, where) =>
      text(fields(value, where).sha256, `${where}' sha256`),
    );
  const effects = digestOf("effects");
  const commands = digestOf("commands");
  if (
    !ID.test(id) ||
    ![digest, effects, commands].every((each) => each === null || DIGEST.test(each))
  )
    throw new ReadError("the catalog names a study by no id or digest of k4opt's");
  const said = (key: string) => text(held[key], `${id}'s ${key}`);
  const texts = (key: string) =>
    list(held[key], `${id}'s ${key}`).map((each) => text(each, `${id}'s ${key}`));
  /** Each of a list, read by its keys: `is` for text, `may` for text or none, `level` for a number. */
  const each = <T>(key: string, read: (of: Reader) => T): T[] =>
    list(held[key], `${id}'s ${key}`).map((item) => read(readerOf(item, `${id}'s ${key}`)));
  const detector = readerOf(held.detector, `${id}'s detector`);
  const build = readerOf(held.key4hep, `${id}'s key4hep`);
  return {
    id,
    name: said("name"),
    title: said("title"),
    description: said("description"),
    authors: texts("authors"),
    topics: texts("topics"),
    published: said("published"),
    trials: finite(held.trials, `${id}'s trials`),
    infeasible: readerOf(held.outcomes, `${id}'s outcomes`).number("infeasible"),
    detector: { concept: detector.may("concept"), model: detector.is("model") },
    key4hep: { kind: build.is("kind"), date: build.may("date"), label: build.is("label") },
    samples: each("samples", (of) => ({
      name: of.is("name"),
      title: of.is("title"),
      particle: of.may("particle"),
    })),
    parameters: each("parameters", (of) => ({
      name: of.is("name"),
      title: of.is("title"),
      level: of.number("level"),
    })),
    objectives: each("objectives", (of) => ({
      label: of.is("label"),
      title: of.is("title"),
      direction: of.is("direction") === "maximize" ? "maximize" : "minimize",
      level: of.number("level"),
    })),
    constraints: each("constraints", (of) => ({
      label: of.is("label"),
      title: of.is("title"),
      min: of.mayNumber("min"),
      max: of.mayNumber("max"),
      unit: of.may("unit"),
    })),
    levels: each("levels", (of) => ({ strategy: of.is("strategy"), class: of.may("class") })),
    problem: optional(held.problem, `${id}'s problem`, text),
    evaluators: each("evaluators", (of) => ({
      binding: of.is("binding"),
      class: of.is("class"),
    })),
    files: texts("files"),
    preview: optional(held.preview, `${id}'s preview`, readPreview),
    snapshot: digest.slice(0, 16),
    sha256: digest,
    effects,
    commands,
  };
}

type Reader = ReturnType<typeof readerOf>;

function readerOf(value: unknown, where: string) {
  const held = fields(value, where);
  return {
    is: (key: string) => text(held[key], `${where}: ${key}`),
    may: (key: string) => optional(held[key], `${where}: ${key}`, text),
    number: (key: string) => finite(held[key], `${where}: ${key}`),
    mayNumber: (key: string) => optional(held[key], `${where}: ${key}`, finite),
  };
}
