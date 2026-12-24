import { type ComponentType, useCallback, useEffect, useRef, useState } from "react";
import { hrefOf } from "../catalog/Card";
import { Catalog, type Place } from "../catalog/Catalog";
import { type Indexed, indexed } from "../catalog/search";
import { PublishedPage } from "../components/PublishedPage";
import { fetchCatalog } from "../publication";
import { ReadError } from "../results/read";
import { useTheme } from "../theme";
import type { Study } from "./Study";

type StudyPage = ComponentType<Parameters<typeof Study>[0]>;

/** The page of a study, with all that draws its map and its figures: loaded when a study is wanted. */
const loadStudy = () => import("./Study").then((module): StudyPage => module.Study);

const namesStudy = (search: string) => new URLSearchParams(search).has("study");

/** The published studies: the list of them, or the one the address names. */
export function Published() {
  const [theme, setTheme] = useTheme();
  // where the reader is, and how often they went elsewhere
  const [at, setAt] = useState({ search: location.search, visit: 0 });
  const isStudy = namesStudy(at.search);
  const [studies, setStudies] = useState<Indexed[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [isOut, setOut] = useState(false);
  const [page, setPage] = useState<{ Study: StudyPage } | "failed" | null>(null);
  // the list as it was left, to come back to
  const list = useRef<{ search: string; state: unknown }>({ search: "", state: null });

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
  useEffect(() => void load(), [load]);

  useEffect(() => {
    if (isStudy)
      loadStudy().then(
        (Study) => setPage({ Study }),
        () => setPage("failed"),
      );
  }, [isStudy]);

  useEffect(() => {
    const moved = () => setAt(({ visit }) => ({ search: location.search, visit: visit + 1 }));
    window.addEventListener("popstate", moved);
    return () => window.removeEventListener("popstate", moved);
  }, []);
  const go = useCallback((search: string, state: unknown) => {
    history.pushState(state, "", search || location.pathname);
    window.scrollTo(0, 0);
    setAt(({ visit }) => ({ search, visit: visit + 1 }));
  }, []);
  /** Write the list as it is now into its entry of the history. */
  const keep = useCallback((search: string, state: unknown) => {
    if (namesStudy(location.search)) return; // it was left meanwhile
    list.current = { search, state };
    try {
      history.replaceState(state, "", search || location.pathname);
    } catch {
      // a browser allows only so many in a while: the next one says it all
    }
  }, []);
  const ask = useCallback(
    (search: string) => {
      keep(search, null);
      setAt((at) => ({ ...at, search }));
    },
    [keep],
  );
  const place = useCallback((place: Place) => keep(at.search, place), [keep, at.search]);

  if (isStudy && studies && page !== null && page !== "failed")
    return (
      <page.Study
        studies={studies}
        theme={theme}
        onTheme={setTheme}
        list={list.current.search}
        onList={() => go(list.current.search, list.current.state)}
      />
    );
  const isLost = isStudy && page === "failed" && !isOut;
  return (
    <PublishedPage
      theme={theme}
      onTheme={setTheme}
      problem={problem}
      onDismiss={() => setProblem(null)}
    >
      {studies && !isStudy && (
        <Catalog
          key={at.visit}
          studies={studies}
          search={at.search}
          onSearch={ask}
          onPlace={place}
          onOpen={(entry) => go(hrefOf(entry), null)}
          onNear={() => void loadStudy().catch(() => {})} // asked for again once it is wanted
        />
      )}
      {isOut && (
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
      {!isOut && !isLost && (isStudy || studies === null) && <p className="loading">Loading…</p>}
    </PublishedPage>
  );
}
