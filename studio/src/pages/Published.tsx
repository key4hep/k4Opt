import { useCallback, useEffect, useRef, useState } from "react";
import { Page } from "../components/Page";
import { StudyList, StudyMenu } from "../components/StudyList";
import { StudyView } from "../components/StudyView";
import {
  type Entry,
  fetchCatalog,
  fetchStudy,
  type Link,
  linkTo,
  namesOf,
  readLink,
} from "../publication";
import { ReadError, shortName, type TrialRef } from "../results/read";
import { useTheme } from "../theme";
import { useDroppedFile } from "../useDroppedFile";
import { useOpening } from "../useOpening";

const LOCAL = "local.html";

/** The published studies. The address names the one shown, and its selected trial, so that it can be
 * passed on: the snapshot in it keeps showing what it showed, whatever is published later. */
export function Published() {
  const [theme, setTheme] = useTheme();
  const { opened, selected, setSelected, problem, setProblem, isBusy, open, close } =
    useOpening<Link>();
  const [entries, setEntries] = useState<Entry[] | null>(null);
  const [isOut, setOut] = useState(false);
  // what is on screen now, for what is asked for later
  const shown = useRef({ opened, selected });
  shown.current = { opened, selected };

  /** Make the address name the study and trial on screen, if it names others: whichever request failed, the
   * address and what is shown agree. */
  const nameShown = useCallback(() => {
    const { opened: now, selected: chosen } = shown.current;
    const link = readLink(location.search);
    if (
      !now ||
      (link &&
        link.id === now.about.id &&
        link.snapshot === now.about.snapshot &&
        link.trial === (chosen?.[1] ?? null))
    )
      return;
    history.replaceState(null, "", linkTo({ ...now.about, trial: chosen?.[1] ?? null }));
  }, []);

  /** Show a study chosen on the page, and name it in the address once it is there. */
  const show = useCallback(
    async (entry: Entry, how: "pushState" | "replaceState") => {
      const link = { id: entry.id, snapshot: entry.snapshot, trial: null };
      const went = await open((signal) => fetchStudy(link, entry.sha256, signal), link, null);
      if (went === "opened") history[how](null, "", linkTo(link));
      else if (went === "failed") nameShown(); // as after a Back whose study did not come
    },
    [open, nameShown],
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
        const current = known.find((e) => e.id === link.id && e.snapshot === link.snapshot);
        const went = await open(
          (signal) => fetchStudy(link, current?.sha256, signal),
          link,
          link.trial,
        );
        if (went === "failed") close();
      }
    },
    [open, close, show, setProblem],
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
  const select = useCallback(
    (ref: TrialRef) => {
      if (isBusy) return;
      setSelected(ref);
      if (opened) history.replaceState(null, "", linkTo({ ...opened.about, trial: ref[1] }));
    },
    [opened, isBusy, setSelected],
  );
  // a file of the reader's is not opened here, where the page has a connection: not even looked at
  const isDragging = useDroppedFile(useCallback(() => location.assign(LOCAL), []));

  const choose = (entry: Entry) => void show(entry, "pushState");
  const current = entries?.find((entry) => entry.id === opened?.about.id);
  const isLatest = current?.snapshot === opened?.about.snapshot;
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
      {opened && entries && (
        <StudyView
          results={opened.results}
          opening={opened.opening}
          theme={theme}
          selected={selected}
          onSelect={select}
          title={
            <StudyMenu
              name={namesOf(entries).get(opened.results.id) ?? shortName(opened.results)}
              entries={entries}
              current={opened.about.id}
              onChoose={choose}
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
      {!opened && entries && !isBusy && (
        <main className="start">
          <h1>Published studies</h1>
          {entries.length > 0 ? (
            <StudyList entries={entries} current={null} onChoose={choose} />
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
      {!opened && !isOut && (entries === null || isBusy) && <p className="loading">Loading…</p>}
      {isDragging && (
        <div className="drop">
          Your own results open on a page without any connection. Drop the file to go there.
        </div>
      )}
    </Page>
  );
}
