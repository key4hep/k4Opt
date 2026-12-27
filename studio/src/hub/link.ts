// The addresses of the Hub: a tab of its list, a search in it, and the page of one of its entries.

import type { Kind } from "./read";

export const ORDER: Kind[] = ["study", "problem", "samples", "evaluator"];

/** The list: one kind of entry, or with `null`, what `query` finds among all. */
export interface ListLink {
  query: string;
  kind: Kind | null;
}

/** The ways to arrange the map of the Hub. */
export const ARRANGEMENTS = ["map", "columns", "groups"] as const;
export type Arrangement = (typeof ARRANGEMENTS)[number];

/** The map: the entry that is chosen in it, and the kind that is highlighted. */
export interface MapLink {
  view: Arrangement;
  focus: string | null;
  kind: Kind | null;
}
export type HubLink = { key: string } | ListLink | MapLink;

/** What `search`, the query of an address, shows of the Hub; `null` if it is not of the Hub. A link to
 * a study's results is one, whatever else it says. */
export function readHubLink(search: string): HubLink | null {
  const asked = new URLSearchParams(search);
  const key = asked.get("hub");
  if (key === null || asked.has("study")) return null;
  if (key !== "") return { key };
  const query = asked.get("q") ?? "";
  const kind = ORDER.find((each) => each === asked.get("kind")) ?? null;
  const view = ARRANGEMENTS.find((each) => each === asked.get("view"));
  if (view) return { view, focus: asked.get("focus") || null, kind };
  return { query, kind: kind ?? (query.trim() === "" ? "study" : null) };
}

export function linkToHub(link: HubLink): string {
  if ("key" in link) return `?${new URLSearchParams({ hub: link.key })}`;
  if ("view" in link) {
    const said = new URLSearchParams({ view: link.view });
    if (link.focus !== null) said.set("focus", link.focus);
    if (link.kind !== null) said.set("kind", link.kind);
    return `?hub&${said}`;
  }
  const { query, kind } = link;
  const said = new URLSearchParams();
  if (query !== "") said.set("q", query);
  if (kind !== null && (kind !== "study" || query.trim() !== "")) said.set("kind", kind);
  return said.size === 0 ? "?hub" : `?hub&${said}`;
}

/** Names the class of an evaluator in a file of that content, which imports files of the contents
 * `helpers` beside it. */
export const codeOf = (sha256: string, name: string, helpers: string[] = []) =>
  [sha256, name, ...helpers.toSorted()].join(" ");
