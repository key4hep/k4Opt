import { useCallback, useEffect, useRef, useState } from "react";
import { Page } from "../components/Page";
import { StudyList, StudyMenu } from "../components/StudyList";
import { StudyView } from "../components/StudyView";
import {
  type Entry,
  fetchCatalog,
  fetchStudy,
  linkTo,
  namesOf,
  readLink,
  type Snapshot,
} from "../publication";
import { ReadError, shortName, type TrialRef } from "../results/read";
import { useTheme } from "../theme";
import { useDroppedFile } from "../useDroppedFile";
import { selectedOf, useOpening, type View } from "../useOpening";

const LOCAL = "local.html";

/** The published studies. The address names the one shown, the inner study of it the reader is in, and
 * the selected trial, so that it can be passed on: the snapshot in it keeps showing what it showed,
 * whatever is published later. */
export function Published() {
  const [theme, setTheme] = useTheme();
  const { shown, now, problem, setProblem, isBusy, open, go, see, select, close } =
    useOpening<Snapshot>();
  const [entries, setEntries] = useState<Entry[] | null>(null);
  const [isOut, setOut] = useState(false);

  /** The link to the study and trial on screen. */
  const linkShown = useCallback((): string | null => {
    const at = now();
    if (at === null) return null;
    const inner = at.level.above === null ? null : at.level.results.id;
    return linkTo({ ...at.about, inner, trial: selectedOf(at)?.[1] ?? null, view: at.view });
  }, [now]);

  /** Make the address name the study and trial on screen, if it names others: whichever request failed, the
   * address and what is shown agree. */
  const nameShown = useCallback(() => {
    const [link, named] = [linkShown(), readLink(location.search)];
    if (link !== null && (!named || linkTo(named) !== link)) history.replaceState(null, "", link);
  }, [linkShown]);

  /** Show a study chosen on the page, and name it in the address once it is there: as the one before
   * it is shown, by its map or its results, and the first by its map. */
  const show = useCallback(
    async (entry: Entry, how: "pushState" | "replaceState") => {
      const about = { id: entry.id, snapshot: entry.snapshot };
      const view = now()?.view ?? "study";
      const went = await open((signal) => fetchStudy(about, entry.sha256, signal), about, {
        inner: null,
        trial: null,
        view,
      });
      if (went === "opened")
        history[how](null, "", linkTo({ ...about, inner: null, trial: null, view }));
      else if (went === "failed") nameShown(); // as after a Back whose study did not come
    },
    [now, open, nameShown],
  );

  /** Show what the address names. If that fails, nothing else stays in its place: the address always
   * names what is shown. */
  const follow = useCallback(
    async (known: Entry[]) => {
      const link = readLink(location.search);
      const [newest] = known;
      if (link === null) {
        if (newest) await show(newest, "replaceState");
      } else if (link === undefined) {
        close();
        setProblem("the address names no study as Studio names one");
      } else {
        const { id, snapshot } = link;
        const about = now()?.about;
        if (about?.id === id && about.snapshot === snapshot) {
          // it is here already: another study or trial of it
          if (!go(link.inner ?? id, link.trial, link.view)) close();
          return;
        }
        const current = known.find((e) => e.id === id && e.snapshot === snapshot);
        const went = await open(
          (signal) => fetchStudy(link, current?.sha256, signal),
          { id, snapshot },
          link,
        );
        if (went === "failed") close();
      }
    },
    [now, open, go, close, show, setProblem],
  );

  // asking for the catalog again (Try again) makes an earlier answer late, which is left alone
  const loads = useRef(0);
  const load = useCallback(async () => {
    loads.current += 1;
    const load = loads.current;
    setOut(false);
    try {
      const found = await fetchCatalog();
      if (load !== loads.current) return;
      setEntries(found);
      await follow(found);
    } catch (error) {
      if (load !== loads.current) return;
      setProblem(error instanceof ReadError ? error.message : "the catalog could not be read");
      setOut(true);
    }
  }, [follow, setProblem]);

  useEffect(() => void load(), [load]);
  // the address is followed against the catalog, whose checksums a study is checked with: before
  // the catalog is there, load() follows it
  useEffect(() => {
    if (entries === null) return;
    const moved = () => void follow(entries);
    window.addEventListener("popstate", moved);
    return () => window.removeEventListener("popstate", moved);
  }, [follow, entries]);

  // while another study is on its way the address may name it already: the one still shown takes no
  // selection, which would name it there again (and the page shows it as taking none)
  const choose = useCallback(
    (ref: TrialRef) => {
      if (isBusy) return;
      select(ref);
      nameShown();
    },
    [isBusy, select, nameShown],
  );
  /** Go to another level of the study: a step of its own for Back and Forward, after the one that names
   * what is left as it was. */
  const move = useCallback(
    (id: string, trial: number | null) => {
      const at = now();
      const above = at?.levels.get(id)?.above;
      // on the way in, the trial left is the one gone into, also while no other selection is taken
      if (at && above?.level === at.level) select([at.level.results.id, above.trial.number]);
      const named = readLink(location.search); // it may be that of another study, on its way
      if (named?.id === at?.about.id && named?.snapshot === at?.about.snapshot) nameShown();
      if (go(id, trial)) history.pushState(null, "", linkShown());
    },
    [now, select, nameShown, go, linkShown],
  );
  /** Show the map of the study or its results: a step of its own for Back and Forward. */
  const switchTo = useCallback(
    (view: View) => {
      const at = now();
      if (isBusy || at === null || at.view === view) return;
      nameShown();
      see(view);
      history.pushState(null, "", linkShown());
    },
    [now, isBusy, nameShown, see, linkShown],
  );
  // a file of the reader's is not opened here, where the page has a connection: not even looked at
  const isDragging = useDroppedFile(useCallback(() => location.assign(LOCAL), []));

  const openEntry = (entry: Entry) => void show(entry, "pushState");
  const current = entries?.find((entry) => entry.id === shown?.about.id);
  const isLatest = current?.snapshot === shown?.about.snapshot;
  return (
    <Page
      theme={theme}
      onTheme={setTheme}
      isBusy={isBusy}
      problem={problem}
      onDismiss={() => setProblem(null)}
      action={
        <a className="button primary" href={LOCAL}>
          Open your results…
        </a>
      }
    >
      {shown && entries && (
        <StudyView
          top={shown.top}
          level={shown.level}
          opening={shown.opening}
          view={shown.view}
          onView={switchTo}
          theme={theme}
          selected={selectedOf(shown)}
          onSelect={choose}
          onGo={move}
          title={
            <StudyMenu
              name={namesOf(entries).get(shown.top.id) ?? shortName(shown.top)}
              entries={entries}
              current={shown.about.id}
              onChoose={openEntry}
            />
          }
          origin={{
            short: isLatest ? "Published" : "Published, not the catalog's version",
            whole: isLatest
              ? "k4Opt checked this study when it was published, and the file has the checksum the catalog gives."
              : "k4Opt checked this study when it was published. This snapshot is not the one the catalog names now, usually because the study was published again since; this file has the digits of the checksum that name it.",
            isChecked: true,
          }}
        />
      )}
      {!shown && entries && !isBusy && (
        <main className="start">
          <h1>Published studies</h1>
          {entries.length > 0 ? (
            <StudyList entries={entries} current={null} onChoose={openEntry} />
          ) : (
            <p>No study is published yet.</p>
          )}
        </main>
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
      {!shown && !isOut && (entries === null || isBusy) && <p className="loading">Loading…</p>}
      {isDragging && (
        <div className="drop">
          Your own results open on a page without any connection. Drop the file to go there.
        </div>
      )}
    </Page>
  );
}
