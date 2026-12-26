// The addresses of the Hub: its list, searched or not, and the page of one of its entries.

export type HubLink = { key: string } | { query: string };

/** What `search`, the query of an address, shows of the Hub; `null` if it is not of the Hub. A link to
 * a study's results is one, whatever else it says. */
export function readHubLink(search: string): HubLink | null {
  const query = new URLSearchParams(search);
  const key = query.get("hub");
  if (key === null || query.has("study")) return null;
  return key === "" ? { query: query.get("q") ?? "" } : { key };
}

export function linkToHub(link: HubLink): string {
  if ("key" in link) return `?${new URLSearchParams({ hub: link.key })}`;
  return link.query === "" ? "?hub" : `?hub&${new URLSearchParams({ q: link.query })}`;
}
