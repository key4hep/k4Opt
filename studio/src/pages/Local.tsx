import { useCallback, useMemo } from "react";
import { Page } from "../components/Page";
import { StudyView } from "../components/StudyView";
import { readCommands } from "../results/commands";
import { averagesIn } from "../results/effects";
import { LARGEST, parseResults, ReadError, shortName } from "../results/read";
import { useTheme } from "../theme";
import { useDroppedFile } from "../useDroppedFile";
import { selectedOf, useOpening } from "../useOpening";

/** The reader's own results, on a page that cannot connect to anything (vite.config.ts): a file opened
 * here stays in the browser, and nothing of it is kept or put into the address. */
export function Local() {
  const [theme, setTheme] = useTheme();
  const { shown, problem, setProblem, isBusy, open, go, see, select } = useOpening<null>();
  const openFile = useCallback(
    (file: File) =>
      void open(async () => {
        if (file.size > LARGEST)
          throw new ReadError(
            `the file has ${Math.ceil(file.size / 1024 ** 2)} MB; Studio opens files up to ${LARGEST / 1024 ** 2} MB`,
          );
        return parseResults(await file.text());
      }, null),
    [open],
  );
  const [top, levels] = [shown?.top, shown?.levels];
  const averages = useMemo(() => top && levels && averagesIn(top, levels), [top, levels]);
  const rerun = useMemo(
    () =>
      top && top.commands !== null
        ? { load: async () => readCommands(top.commands), isChecked: false }
        : null,
    [top],
  );
  const isDragging = useDroppedFile(openFile);
  const picker = (
    <label className="button primary">
      Open a file…
      <input
        type="file"
        accept=".json,application/json"
        onChange={(event) => {
          const file = event.target.files?.[0];
          event.target.value = ""; // the same file can be opened again
          if (file) openFile(file);
        }}
      />
    </label>
  );
  return (
    <Page
      theme={theme}
      onTheme={setTheme}
      isBusy={isBusy}
      problem={problem}
      onDismiss={() => setProblem(null)}
      sections={{ results: "./", hub: "./?hub" }}
      action={shown && picker}
    >
      {shown && averages ? (
        <StudyView
          top={shown.top}
          levels={shown.levels}
          level={shown.level}
          opening={shown.opening}
          view={shown.view}
          onView={see}
          averages={averages}
          rerun={rerun}
          theme={theme}
          selected={selectedOf(shown)}
          trials={shown.trials}
          onSelect={select}
          onGo={go}
          title={<h1>{shown.top.title ?? shortName(shown.top)}</h1>}
          origin={{
            short: "Your file, not checked by k4Opt",
            whole:
              "Studio checked only that the file has the structure of a k4Opt result. Whether its values hold together, k4Opt checks when it reads the file.",
            isChecked: false,
          }}
        />
      ) : (
        <main className="start">
          <h1>Open your own results</h1>
          <p>
            Drop a file here, or choose one. It stays in your browser: this page cannot connect to
            anything.
          </p>
          {picker}
          <p>Export a study of yours with</p>
          <pre>k4opt study export runs/my-study --format json --output my-study.json</pre>
        </main>
      )}
      {isDragging && (
        <div className="drop">Drop a result to open it. It stays in this browser.</div>
      )}
    </Page>
  );
}
