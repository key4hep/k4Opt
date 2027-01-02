import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { PublishedPage } from "../components/PublishedPage";
import type { Sections } from "../components/Sections";
import type { Theme } from "../figure/figure";
import { Atlas } from "../hub/atlas/Atlas";
import { Hub, mapLink } from "../hub/Hub";
import { Item } from "../hub/Item";
import { linkToHub, readHubLink } from "../hub/link";
import type { Place } from "../hub/place";
import { entriesOf, type Hub as HubCatalog, readHub } from "../hub/read";
import { indexHub } from "../hub/search";
import { fetchHub } from "../publication";
import "../styles/hub.css";
import "../styles/schemes.css";

/** The catalog of k4OptHub once it was read, kept while the reader looks at results. */
let read: HubCatalog | null = null;

interface Props {
  theme: Theme;
  onTheme: (theme: Theme) => void;
  sections: Sections;
  /** The query of the address, one of the Hub, and how often the reader went elsewhere. */
  search: string;
  visit: number;
  /** The address of the list as it was left, and how to go there. */
  list: string;
  onList: () => void;
  /** Show this in the list, and keep where the reader is in it. */
  onAsk: (search: string, place: Place) => void;
  onPlace: (place: Place) => void;
  onGo: (search: string) => void;
}

/** What k4OptHub offers to reuse: the list of it, or the entry the address names. */
export function HubPage(props: Props) {
  const { theme, onTheme, sections, search, visit, list, onList, onAsk, onPlace, onGo } = props;
  const [hub, setHub] = useState(read);
  const [failed, setFailed] = useState<"out" | "unread" | null>(null);
  const load = useCallback(async () => {
    setFailed(null);
    let data: unknown;
    try {
      data = await fetchHub();
    } catch {
      return setFailed("out");
    }
    try {
      read = readHub(data);
      setHub(read);
    } catch (error) {
      console.warn(error); // for who looks after k4OptHub
      setFailed("unread");
    }
  }, []);
  useEffect(() => {
    if (read === null) void load();
  }, [load]);
  const entries = useMemo(() => (hub ? indexHub(hub) : []), [hub]);
  const link = useMemo(() => readHubLink(search), [search]);
  const key = link && "key" in link ? link.key : null;
  const entry = hub && key !== null ? entriesOf(hub).find((each) => each.key === key) : undefined;
  const isMap = link !== null && "view" in link;
  const wasMap = useRef(false);
  useEffect(() => {
    wasMap.current = isMap;
  }, [isMap]);
  const title = entry?.title ?? "Hub";
  useEffect(() => {
    const before = document.title;
    document.title = `${title} · ${before}`;
    return () => {
      document.title = before;
    };
  }, [title]);
  return (
    <PublishedPage
      theme={theme}
      onTheme={onTheme}
      sections={sections}
      problem={null}
      onDismiss={() => {}}
    >
      {hub && link && "query" in link && (
        <Hub
          key={visit}
          hub={hub}
          entries={entries}
          at={link}
          onMove={(to, place) => onAsk(linkToHub(to), place)}
          onPlace={onPlace}
          onOpen={(key) => onGo(linkToHub({ key }))}
          onView={(view) => onGo(mapLink(view))}
          isFromMap={wasMap.current}
        />
      )}
      {hub && link && "view" in link && (
        <Atlas
          key={visit}
          hub={hub}
          entries={entries}
          theme={theme}
          at={link}
          isStep={visit > 0}
          onMove={(to, place) => onAsk(linkToHub(to), place)}
          onPlace={onPlace}
          onGo={onGo}
        />
      )}
      {hub && entry && (
        <Item
          key={visit}
          hub={hub}
          entry={entry}
          theme={theme}
          list={list}
          onList={onList}
          onPlace={onPlace}
          onGo={onGo}
        />
      )}
      {hub && key !== null && !entry && (
        <main className="start">
          <h1>Not in the Hub</h1>
          <p>
            k4OptHub has no <code>{key}</code>. It may have been renamed or removed.
          </p>
          <button
            type="button"
            className="button"
            onClick={() => onGo(linkToHub({ query: wordsOf(key), kind: null }))}
          >
            Search for it
          </button>
        </main>
      )}
      {failed && !hub && (
        <main className="start">
          <h1>{failed === "out" ? "The Hub is out of reach" : "The Hub cannot be shown"}</h1>
          <p>
            {failed === "out" ? "Its catalog did not arrive." : "Studio cannot read its catalog."}{" "}
            The same entries are in{" "}
            <a href="https://github.com/key4hep/k4OptHub" target="_blank" rel="noreferrer">
              the k4OptHub repository
            </a>
            .
          </p>
          <button type="button" className="button" onClick={() => void load()}>
            Try again
          </button>
        </main>
      )}
      {!hub && !failed && <p className="loading">Loading…</p>}
    </PublishedPage>
  );
}

/** What to search for instead of `key`: the last part of a path, by its words. */
const wordsOf = (key: string) =>
  (key.split("/").at(-1) ?? key)
    .replace(/\.yaml$/, "")
    .replace(/[._-]+/g, " ")
    .trim();
