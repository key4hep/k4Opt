// The published studies (`k4opt publish`), as the server of this page passes them on: their catalog,
// and the snapshot of each, the JSON export of the study under a name its content gives.

import { type Entry, ID, readEntry } from "./catalog/entry";
import { type Commands, readPublishedCommands } from "./results/commands";
import { type Effects, readPublished } from "./results/effects";
import type { Levels } from "./results/levels";
import { fields, LARGEST, list, parseResults, ReadError, type Results } from "./results/read";
import type { View } from "./useOpening";

const CATALOG_FORMAT = "k4opt.catalog/1";
const SNAPSHOT = /^[0-9a-f]{16}$/;

/** Which snapshot of which published study. */
export interface Snapshot {
  id: string;
  snapshot: string;
}

/** What an address names: a study as one snapshot holds it or the latest, the study within it, a trial
 * of that study, and what of it is shown. */
export interface Link {
  id: string;
  /** `null` for the latest, whichever that is when the link is followed. */
  snapshot: string | null;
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
    .map(readEntry)
    .sort((a, b) => b.published.localeCompare(a.published));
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

/** The catalog of k4OptHub, as its CI publishes it (`k4opt hub export`). */
export async function fetchHub(): Promise<unknown> {
  try {
    return JSON.parse(new TextDecoder().decode(await read("hub.json")));
  } catch {
    throw new ReadError("the catalog of k4OptHub cannot be read just now");
  }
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

/** Where the commands of the study `id` with the checksum `sha256` are published. */
const commandsOf = (id: string, sha256: string) =>
  `studies/${id}/commands/${sha256.slice(0, 16)}.json`;

/** Their whole address, which a shell can download them from. */
export const addressOfCommands = (id: string, sha256: string) =>
  new URL(`data/${commandsOf(id, sha256)}`, document.baseURI).href;

/** The commands to run the trials of the study `id` again, made of the snapshot with the checksum
 * `snapshot`, once their bytes have their own, `sha256`. */
export async function fetchCommands(
  id: string,
  snapshot: string,
  sha256: string,
): Promise<Commands> {
  const bytes = await read(commandsOf(id, sha256), undefined, "commands");
  if ((await digestOf(bytes)) !== sha256)
    throw new ReadError("they are not those that were published: their checksum differs");
  let data: unknown;
  try {
    data = JSON.parse(new TextDecoder().decode(bytes));
  } catch {
    throw new ReadError("they are not JSON");
  }
  return readPublishedCommands(data, snapshot);
}

/** The link in `search`, the query of an address; `null` without one, `undefined` for one that is no
 * link to a study. */
export function readLink(search: string): Link | null | undefined {
  const query = new URLSearchParams(search);
  if (!query.has("study")) return null;
  const names = ["study", "snapshot", "inner", "trial", "effects", "view"];
  if (names.some((name) => query.getAll(name).length > 1)) return undefined; // which one is meant?
  const [id = "", snapshot, inner, trial, effects, view] = names.map(
    (name) => query.get(name) ?? undefined,
  );
  if (!ID.test(id) || (snapshot !== undefined && !SNAPSHOT.test(snapshot))) return undefined;
  if (inner !== undefined && !ID.test(inner)) return undefined;
  if (trial !== undefined && !/^\d{1,9}$/.test(trial)) return undefined;
  // averages are those of one snapshot
  if (effects !== undefined && (snapshot === undefined || !SNAPSHOT.test(effects)))
    return undefined;
  if (view !== undefined && view !== "study" && view !== "results") return undefined;
  const link = {
    id,
    snapshot: snapshot ?? null,
    inner: inner === undefined || inner === id ? null : inner,
    trial: trial === undefined ? null : Number(trial),
    effects: effects ?? null,
  };
  return { ...link, view: view ?? viewOf(link) };
}

export function linkTo({ id, snapshot, inner, trial, effects, view }: Link): string {
  const query = new URLSearchParams({ study: id });
  if (snapshot !== null) query.set("snapshot", snapshot);
  if (inner !== null) query.set("inner", inner);
  if (trial !== null) query.set("trial", String(trial));
  if (effects !== null) query.set("effects", effects);
  if (view !== viewOf({ inner, trial, effects })) query.set("view", view);
  return `?${query}`;
}
