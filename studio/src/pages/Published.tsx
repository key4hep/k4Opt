import { useCallback, useEffect, useState } from "react";
import { Page } from "../components/Page";
import { StudyList, StudyMenu } from "../components/StudyList";
import { StudyView } from "../components/StudyView";
import { type Entry, fetchCatalog, fetchStudy, type Link, linkTo, readLink } from "../publication";
import { ReadError, shortName, type TrialRef } from "../results/read";
import { useTheme } from "../theme";
import { useDroppedFile } from "../useDroppedFile";
import { useOpening } from "../useOpening";

const LOCAL = "local.html";

/** The published studies. The address names the one shown, and its selected trial, so that it can be
 * passed on: the snapshot in it keeps showing what it showed, whatever is published later. */
export function Published() {
  const [theme, setTheme] = useTheme();
  const { opened, selected, setSelected, problem, setProblem, isBusy, open } = useOpening<Link>();
  const [entries, setEntries] = useState<Entry[] | null>(null);
  const [isOut, setOut] = useState(false);

  /** Show what `link` names; `how` says what becomes of the address. */
  const show = useCallback(
    async (link: Link, how: "pushState" | "replaceState" | null) => {
      const found = await open(() => fetchStudy(link), link, link.trial);
      if (found && how) history[how](null, "", linkTo(link));
    },
    [open],
  );

  const load = useCallback(async () => {
    setOut(false);
    try {
      const found = await fetchCatalog();
      setEntries(found);
      const link = readLink(location.search);
      const [newest] = found;
      if (link) await show(link, null);
      else if (link === undefined) setProblem("the address names no study as Studio names one");
      else if (newest) await show({ ...newest, trial: null }, "replaceState");
    } catch (error) {
      setProblem(error instanceof ReadError ? error.message : "the catalog could not be read");
      setOut(true);
    }
  }, [show, setProblem]);

  useEffect(() => void load(), [load]);
  useEffect(() => {
    const moved = () => {
      const link = readLink(location.search);
      if (link) void show(link, null);
    };
    window.addEventListener("popstate", moved);
    return () => window.removeEventListener("popstate", moved);
  }, [show]);

  const select = useCallback(
    (ref: TrialRef) => {
      setSelected(ref);
      if (opened) history.replaceState(null, "", linkTo({ ...opened.about, trial: ref[1] }));
    },
    [opened, setSelected],
  );
  // a file of the reader's is not opened here, where the page has a connection: not even looked at
  const isDragging = useDroppedFile(useCallback(() => location.assign(LOCAL), []));

  const choose = (entry: Entry) => void show({ ...entry, trial: null }, "pushState");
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
              name={shortName(opened.results)}
              entries={entries}
              current={opened.about.id}
              onChoose={choose}
            />
          }
          origin={{
            short: isLatest ? "Published" : "Published, an earlier version",
            whole:
              "k4Opt checked this study when it was published, and the file is the one that was: its checksum says so.",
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
