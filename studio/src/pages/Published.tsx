import { type ComponentType, useCallback, useEffect, useRef, useState } from "react";
import { hrefOf } from "../catalog/Card";
import { Catalog, type Place } from "../catalog/Catalog";
import { type Indexed, indexed } from "../catalog/search";
import { PublishedPage } from "../components/PublishedPage";
import type { Section, Sections } from "../components/Sections";
import { readHubLink } from "../hub/link";
import type { Place as HubPlace } from "../hub/place";
import { fetchCatalog } from "../publication";
import { ReadError } from "../results/read";
import { useTheme } from "../theme";
import type { HubPage } from "./HubPage";
import type { Study } from "./Study";

type StudyPage = ComponentType<Parameters<typeof Study>[0]>;
type Hub = ComponentType<Parameters<typeof HubPage>[0]>;

/** The page of a study, with all that draws its map and its figures: loaded when a study is wanted. */
const loadStudy = () => import("./Study").then((module): StudyPage => module.Study);

/** The Hub, which someone who looks at results needs nothing of. */
const loadHub = () => import("./HubPage").then((module): Hub => module.HubPage);

/** What an address shows: a study, the list of them, an entry of the Hub, or the list of those. */
function shownAt(search: string): "study" | "results" | "entry" | "hub" {
  if (new URLSearchParams(search).has("study")) return "study";
  const link = readHubLink(search);
  if (link === null) return "results";
  return "key" in link ? "entry" : "hub";
}

/** The part of Studio that an address belongs to. */
const partOf = (search: string): Section => (readHubLink(search) === null ? "results" : "hub");

/** Write the page's entry of the browser's history anew. */
function replace(state: unknown, search: string) {
  try {
    history.replaceState(state, "", search || location.pathname);
  } catch {
    // a browser allows only so many in a while: the next one says it all
  }
}

/** The page that has a connection: the published studies, the list of them or the one the address
 * names, and the Hub. Each is loaded once it is wanted. */
export function Published() {
  const [theme, setTheme] = useTheme();
  // where the reader is, and how often they went elsewhere
  const [at, setAt] = useState({ search: location.search, visit: 0 });
  const shown = shownAt(at.search);
  const isStudy = shown === "study";
  const isHub = shown === "hub" || shown === "entry";
  const [studies, setStudies] = useState<Indexed[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [isOut, setOut] = useState(false);
  const [page, setPage] = useState<{ Study: StudyPage } | "failed" | null>(null);
  const [Hub, setHub] = useState<{ Page: Hub } | "failed" | null>(null);
  // the lists as they were left, to come back to
  const lists = useRef<Record<Section, { search: string; state: unknown }>>({
    results: { search: "", state: null },
    hub: { search: "?hub", state: null },
  });
  // what was shown last of each part, a list or not: the way from one part to the other leads there
  const lasts = useRef({ ...lists.current });

  // asking again (Try again) makes an earlier answer late, which is left alone
  const loads = useRef(0);
  const load = useCallback(async () => {
    loads.current += 1;
    const load = loads.current;
    setProblem(null);
    setOut(false);
    try {
      const found = (await fetchCatalog()).map(indexed);
      if (load === loads.current) setStudies(found);
    } catch (error) {
      if (load !== loads.current) return;
      setProblem(error instanceof ReadError ? error.message : "the catalog could not be read");
      setOut(true);
    }
  }, []);
  useEffect(() => {
    if (!isHub && loads.current === 0) void load();
  }, [isHub, load]);

  useEffect(() => {
    if (isStudy)
      loadStudy().then(
        (Study) => setPage({ Study }),
        () => setPage("failed"),
      );
  }, [isStudy]);
  useEffect(() => {
    if (isHub)
      loadHub().then(
        (Page) => setHub({ Page }),
        () => setHub("failed"),
      );
  }, [isHub]);

  useEffect(() => {
    const moved = () => setAt(({ visit }) => ({ search: location.search, visit: visit + 1 }));
    window.addEventListener("popstate", moved);
    return () => window.removeEventListener("popstate", moved);
  }, []);
  const go = useCallback((search: string, state: unknown) => {
    // a study changes its address as the reader looks at it
    lasts.current[partOf(location.search)] = { search: location.search, state: history.state };
    // to where one is already is no step for Back
    if (search === location.search) history.replaceState(state, "", search || location.pathname);
    else history.pushState(state, "", search || location.pathname);
    window.scrollTo(0, 0);
    setAt(({ visit }) => ({ search, visit: visit + 1 }));
  }, []);
  // a list that a link or Back led to is left as it was found, unless something is done in it
  useEffect(() => {
    const now = { search: at.search, state: history.state };
    lasts.current[partOf(at.search)] = now;
    if (shown === "results" || shown === "hub") lists.current[shown] = now;
  }, [shown, at]);
  /** Write the list `of` as it is now into its entry of the history. */
  const keep = useCallback((of: Section, search: string, state: unknown) => {
    if (shownAt(location.search) !== of) return; // it was left meanwhile
    lists.current[of] = { search, state };
    lasts.current[of] = { search, state };
    replace(state, search);
  }, []);
  const ask = useCallback(
    (of: Section, search: string, state: unknown = null) => {
      keep(of, search, state);
      setAt((at) => ({ ...at, search }));
    },
    [keep],
  );
  const askResults = useCallback((search: string) => ask("results", search), [ask]);
  const askHub = useCallback((search: string, place: HubPlace) => ask("hub", search, place), [ask]);
  /** Note how a page that is no list has named itself in the address, which it does on its own. */
  const note = useCallback(() => {
    lasts.current[partOf(location.search)] = { search: location.search, state: history.state };
  }, []);
  const placeResults = useCallback(
    (place: Place) => keep("results", at.search, place),
    [keep, at.search],
  );
  const placeHub = useCallback(
    (place: HubPlace) => {
      if (shownAt(at.search) === "hub") return keep("hub", at.search, place);
      if (location.search !== at.search) return; // it was left meanwhile
      lasts.current.hub = { search: at.search, state: place };
      replace(place, at.search);
    },
    [keep, at.search],
  );
  const toList = (of: Section) => go(lists.current[of].search, lists.current[of].state);
  const goTo = (to: Section) => {
    if (to !== partOf(at.search)) go(lasts.current[to].search, lasts.current[to].state);
    else if (shown !== to) toList(to);
    else go(to === "hub" ? "?hub" : "", null); // it is shown already: all of it
  };
  const sections: Sections = {
    current: isHub ? "hub" : "results",
    // of the list that is shown, all of it
    results: shown === "results" ? "" : (isHub ? lasts : lists).current.results.search,
    hub: shown === "hub" ? "?hub" : (isHub ? lists : lasts).current.hub.search,
    onGo: goTo,
    onHome: () => go("", null),
  };

  if (isHub && Hub !== null && Hub !== "failed")
    return (
      <Hub.Page
        theme={theme}
        onTheme={setTheme}
        sections={sections}
        search={at.search}
        visit={at.visit}
        list={lists.current.hub.search}
        onList={() => toList("hub")}
        onAsk={askHub}
        onPlace={placeHub}
        onGo={(search) => go(search, null)}
      />
    );
  if (isStudy && studies && page !== null && page !== "failed")
    return (
      <page.Study
        studies={studies}
        theme={theme}
        onTheme={setTheme}
        list={lists.current.results.search}
        onList={() => toList("results")}
        sections={sections}
        onAddress={note}
        onGo={(search) => go(search, null)}
      />
    );
  const isLost = isHub ? Hub === "failed" : isStudy && page === "failed" && !isOut;
  const isOff = isOut && !isHub;
  return (
    <PublishedPage
      theme={theme}
      onTheme={setTheme}
      sections={sections}
      problem={isHub ? null : problem}
      onDismiss={() => setProblem(null)}
    >
      {studies && shown === "results" && (
        <Catalog
          key={at.visit}
          studies={studies}
          search={at.search}
          onSearch={askResults}
          onPlace={placeResults}
          onOpen={(entry) => go(hrefOf(entry), null)}
          onNear={() => void loadStudy().catch(() => {})} // asked for again once it is wanted
        />
      )}
      {isOff && (
        <main className="start">
          <h1>The published studies are out of reach</h1>
          <p>
            Nothing is wrong with your browser: the server that holds them does not answer. Your own
            results open all the same.
          </p>
          <button type="button" className="button" onClick={() => void load()}>
            Try again
          </button>
        </main>
      )}
      {isLost && (
        <main className="start">
          <h1>Studio has to be loaded again</h1>
          <p>A part of it did not arrive, or a newer version has taken its place.</p>
          <button type="button" className="button" onClick={() => location.reload()}>
            Reload
          </button>
        </main>
      )}
      {!isOff && !isLost && (shown !== "results" || studies === null) && (
        <p className="loading">Loading…</p>
      )}
    </PublishedPage>
  );
}
