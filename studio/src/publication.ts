// The published studies (`k4opt publish`), as the server of this page passes them on: their catalog,
// and the snapshot of each, the JSON export of the study under a name its content gives.

import { type Effects, readPublished } from "./results/effects";
import type { Levels } from "./results/levels";
import {
  fields,
  finite,
  LARGEST,
  list,
  optional,
  parseResults,
  ReadError,
  type Results,
  shortName,
  text,
} from "./results/read";
import type { View } from "./useOpening";

const CATALOG_FORMAT = "k4opt.catalog/1";
const ID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
const DIGEST = /^[0-9a-f]{64}$/;
const SNAPSHOT = /^[0-9a-f]{16}$/;

/** A published study, as the catalog lists it. */
export interface Entry {
  id: string;
  name: string;
  detector: string;
  trials: number;
  published: string;
  /** The first digits of the SHA-256 of its current snapshot, which name it, and all of them. */
  snapshot: string;
  sha256: string;
  /** The SHA-256 of the averages made of that snapshot last; `null` if there are none. */
  effects: string | null;
}

/** Which snapshot of which published study. */
export interface Snapshot {
  id: string;
  snapshot: string;
}

/** What an address names: a snapshot, the study within it, a trial of that study, and what of it is
 * shown. */
export interface Link extends Snapshot {
  /** The id of an inner study, looked up in the snapshot and never asked for; `null` for the study itself. */
  inner: string | null;
  trial: number | null;
  /** The first digits of the SHA-256 of the averages that are shown, which stay those of the link when
   * others are made later; `null` if none are. */
  effects: string | null;
  view: View;
}

/** What a link shows unless it says otherwise: the map of a study, the results where it names a
 * trial, an inner study or averages. */
function viewOf({ inner, trial, effects }: Pick<Link, "inner" | "trial" | "effects">): View {
  return inner === null && trial === null && effects === null ? "study" : "results";
}

/** The studies of a catalog, the last published first. */
export function readCatalog(data: unknown): Entry[] {
  const catalog = fields(data, "the catalog");
  if (catalog.format !== CATALOG_FORMAT)
    throw new ReadError("the catalog of the published studies has a format Studio does not read");
  return list(catalog.studies, "the catalog's studies")
    .map((value): Entry => {
      const held = fields(value, "a study of the catalog");
      const id = text(held.id, "a study's id");
      const digest = text(fields(held.snapshot, `${id}'s snapshot`).sha256, `${id}'s sha256`);
      const effects = optional(held.effects, `${id}'s averages`, (value, where) =>
        text(fields(value, where).sha256, `${where}' sha256`),
      );
      if (!ID.test(id) || !DIGEST.test(digest) || (effects !== null && !DIGEST.test(effects)))
        throw new ReadError("the catalog names a study by no id or digest of k4opt's");
      return {
        id,
        name: text(held.name, `${id}'s name`),
        detector: text(held.geometry, `${id}'s geometry`)
          .replace(/^.*\//, "")
          .replace(/\.xml$/, ""),
        trials: finite(held.trials, `${id}'s trials`),
        published: text(held.published, `${id}'s publication`),
        snapshot: digest.slice(0, 16),
        sha256: digest,
        effects,
      };
    })
    .sort((a, b) => b.published.localeCompare(a.published));
}

/** What each study is called in a list: its name without the end of its id, but where two would be
 * called alike, with it. */
export function namesOf(entries: Entry[]): Map<string, string> {
  const short = new Map(entries.map((entry) => [entry.id, shortName(entry)]));
  const counts = new Map<string, number>();
  for (const name of short.values()) counts.set(name, (counts.get(name) ?? 0) + 1);
  return new Map(
    entries.map(({ id }) => {
      const name = short.get(id) ?? id;
      return [id, (counts.get(name) ?? 0) > 1 ? `${name} · ${id.slice(0, 8)}` : name];
    }),
  );
}

/** The bytes at `path` of the publication. The path is made here, never taken from what is read. */
async function read(path: string, signal?: AbortSignal, what = "study"): Promise<ArrayBuffer> {
  let response: Response;
  try {
    response = await fetch(`data/${path}`, { credentials: "omit", redirect: "error", signal });
  } catch {
    throw new ReadError("the published studies cannot be reached just now");
  }
  if (response.status === 404) throw new ReadError(`the publication holds no such ${what}`);
  if (!response.ok) throw new ReadError("the published studies cannot be reached just now");
  return withinLimit(response);
}

/** The bytes of `response`, as long as they are no more than Studio opens. They are counted as they
 * come: what a server says of their number may be missing, or that of their compressed form. */
async function withinLimit(response: Response): Promise<ArrayBuffer> {
  const tooLarge = () =>
    new ReadError(`the study is larger than the ${LARGEST / 1024 ** 2} MB Studio opens`);
  if (Number(response.headers.get("Content-Length") ?? 0) > LARGEST) throw tooLarge();
  if (response.body === null) return response.arrayBuffer(); // nothing to count as it comes
  const reader = response.body.getReader();
  const parts: Uint8Array<ArrayBuffer>[] = [];
  let size = 0;
  try {
    for (let part = await reader.read(); !part.done; part = await reader.read()) {
      size += part.value.byteLength;
      if (size > LARGEST) throw tooLarge();
      parts.push(part.value);
    }
  } catch (error) {
    void reader.cancel().catch(() => {});
    if (error instanceof ReadError) throw error;
    throw new ReadError("the published studies cannot be reached just now"); // broken off
  }
  return new Blob(parts).arrayBuffer();
}

export async function fetchCatalog(): Promise<Entry[]> {
  let data: unknown;
  try {
    data = JSON.parse(new TextDecoder().decode(await read("catalog.json")));
  } catch (error) {
    if (error instanceof ReadError) throw error;
    throw new ReadError("the catalog of the published studies is not JSON");
  }
  return readCatalog(data);
}

/** The study `id` as its `snapshot` holds it, once its bytes have the checksum `sha256`, which the
 * catalog gives of the current one; of an earlier one only the digits that name it are known. */
export async function fetchStudy(
  { id, snapshot }: Snapshot,
  sha256: string = snapshot,
  signal?: AbortSignal,
): Promise<Results> {
  const bytes = await read(`studies/${id}/snapshots/${snapshot}.json`, signal);
  const found = await digestOf(bytes);
  if (!found.startsWith(sha256) || !found.startsWith(snapshot))
    throw new ReadError("the study is not the one that was published: its checksum differs");
  const results = parseResults(new TextDecoder().decode(bytes));
  if (results.id !== id) throw new ReadError("the snapshot holds another study");
  return results;
}

async function digestOf(bytes: ArrayBuffer): Promise<string> {
  if (globalThis.crypto?.subtle === undefined)
    throw new ReadError("a published study can be checked only on a page served over HTTPS");
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  return [...digest].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}

/** The averages `effects` of a snapshot, of which `levels` are the studies, once their bytes have the
 * checksum that names them. They are never others: not of another snapshot, nor made later. */
export async function fetchEffects(
  { id, snapshot }: Snapshot,
  effects: string,
  levels: Levels,
  signal?: AbortSignal,
): Promise<Effects> {
  const path = `studies/${id}/effects/${effects.slice(0, 16)}.json`;
  const bytes = await read(path, signal, "averages");
  if (!(await digestOf(bytes)).startsWith(effects))
    throw new ReadError("they are not those that were published: their checksum differs");
  let data: unknown;
  try {
    data = JSON.parse(new TextDecoder().decode(bytes));
  } catch {
    throw new ReadError("they are not JSON");
  }
  return readPublished(data, snapshot, levels);
}

/** The link in `search`, the query of an address; `null` without one, `undefined` for one that is no
 * link to a study. */
export function readLink(search: string): Link | null | undefined {
  const query = new URLSearchParams(search);
  if (!query.has("study")) return null;
  const names = ["study", "snapshot", "inner", "trial", "effects", "view"];
  if (names.some((name) => query.getAll(name).length > 1)) return undefined; // which one is meant?
  const [id = "", snapshot = "", inner, trial, effects, view] = names.map(
    (name) => query.get(name) ?? undefined,
  );
  if (!ID.test(id) || !SNAPSHOT.test(snapshot)) return undefined;
  if (inner !== undefined && !ID.test(inner)) return undefined;
  if (trial !== undefined && !/^\d{1,9}$/.test(trial)) return undefined;
  if (effects !== undefined && !SNAPSHOT.test(effects)) return undefined;
  if (view !== undefined && view !== "study" && view !== "results") return undefined;
  const link = {
    id,
    snapshot,
    inner: inner === undefined || inner === id ? null : inner,
    trial: trial === undefined ? null : Number(trial),
    effects: effects ?? null,
  };
  return { ...link, view: view ?? viewOf(link) };
}

export function linkTo({ id, snapshot, inner, trial, effects, view }: Link): string {
  const query = new URLSearchParams({ study: id, snapshot });
  if (inner !== null) query.set("inner", inner);
  if (trial !== null) query.set("trial", String(trial));
  if (effects !== null) query.set("effects", effects);
  if (view !== viewOf({ inner, trial, effects })) query.set("view", view);
  return `?${query}`;
}
