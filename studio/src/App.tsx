import { useCallback, useEffect, useRef, useState } from "react";
import { FigurePanel, NoFigure } from "./components/FigurePanel";
import { Header } from "./components/Header";
import { Icon } from "./components/Icon";
import { Inspector } from "./components/Inspector";
import { Overview } from "./components/Overview";
import { Splitter } from "./components/Splitter";
import { TrialTable } from "./components/TrialTable";
import { example } from "./examples";
import { belongs, type View } from "./figure/figure";
import {
  LARGEST,
  parseResults,
  ReadError,
  type Results,
  readResults,
  type TrialRef,
  trialOf,
} from "./results/read";
import { narrow, useTheme } from "./theme";

/** The study shown, replaced as a whole: nothing of the one before it stays. */
interface Opened {
  /** Counts what was opened: another snapshot of one study is another opening. */
  opening: number;
  results: Results;
  /** The figures drawn of exactly these results; none for a file of the user's. */
  views: View[] | null;
  isExample: boolean;
}

export function App() {
  const [theme, setTheme] = useTheme();
  const [opened, setOpened] = useState<Opened | null>(null);
  const [selected, setSelected] = useState<TrialRef | null>(null);
  const [hovered, setHovered] = useState<TrialRef | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  // how the page is arranged stays from one study to the next
  const [overview, setOverview] = useState(() => narrow.matches || window.innerHeight >= 800);
  const [inspector, setInspector] = useState(() => !narrow.matches);
  const openings = useRef(0);

  /** Open what `read` gives, unless something else was asked for since. */
  const open = useCallback(async (read: () => Promise<Omit<Opened, "opening">>) => {
    openings.current += 1;
    const opening = openings.current;
    try {
      const found = await read();
      if (opening !== openings.current) return;
      const { id, trials } = found.results;
      const first = trials.find((trial) => trial.pareto) ?? trials[0];
      setOpened({ ...found, opening });
      setSelected(first ? [id, first.number] : null);
      setHovered(null);
      setProblem(null);
    } catch (error) {
      if (opening !== openings.current) return;
      setProblem(error instanceof ReadError ? error.message : "it could not be read");
    }
  }, []);

  const openExample = useCallback(
    () =>
      open(async () => {
        const { result, views } = await example.load();
        const results = readResults(result);
        return { results, views: belongs(views, results) ? views : null, isExample: true };
      }),
    [open],
  );

  const openFile = useCallback(
    (file: File) =>
      open(async () => {
        if (file.size > LARGEST)
          throw new ReadError(
            `the file has ${Math.ceil(file.size / 1024 ** 2)} MB; Studio opens files up to ${LARGEST / 1024 ** 2} MB`,
          );
        return { results: parseResults(await file.text()), views: null, isExample: false };
      }),
    [open],
  );

  useEffect(() => void openExample(), [openExample]);
  const dragging = useDroppedFile(openFile);

  return (
    <div className="app" data-figure={opened !== null && opened.views !== null}>
      <Header
        theme={theme}
        onTheme={setTheme}
        onFile={openFile}
        onExample={openExample}
        isExample={opened?.isExample !== false}
      />
      {problem !== null && (
        <div className="problem" role="alert">
          <span>
            <strong>Not opened:</strong> {problem}.
          </span>
          <button
            type="button"
            className="button square quiet"
            aria-label="Dismiss"
            onClick={() => setProblem(null)}
          >
            <Icon name="close" />
          </button>
        </div>
      )}
      {opened !== null && (
        <main key={opened.opening} data-inspector={inspector}>
          <Overview
            results={opened.results}
            isExample={opened.isExample}
            isOpen={overview}
            onToggle={() => setOverview(!overview)}
          />
          {opened.views ? (
            <FigurePanel
              views={opened.views}
              opening={opened.opening}
              theme={theme}
              selected={selected}
              hovered={hovered}
              onSelect={setSelected}
              onHover={setHovered}
            />
          ) : (
            <NoFigure />
          )}
          <Inspector
            results={opened.results}
            trial={trialOf(opened.results, selected)}
            isOpen={inspector}
            onToggle={() => setInspector(!inspector)}
          />
          {inspector && (
            <Splitter
              panel=".inspector"
              axis="x"
              property="--inspector"
              label="Width of the selected trial"
              smallest={260}
            />
          )}
          <TrialTable
            results={opened.results}
            selected={selected}
            hovered={hovered}
            onSelect={setSelected}
            onHover={setHovered}
          />
          {opened.views && (
            <Splitter
              panel=".trials"
              axis="y"
              property="--trials"
              label="Height of the table"
              smallest={100}
            />
          )}
        </main>
      )}
      {dragging && <div className="drop">Drop a result to open it. It stays in this browser.</div>}
    </div>
  );
}

/** Open a file dropped anywhere on the page; whether one is being dragged over it. */
function useDroppedFile(onFile: (file: File) => void): boolean {
  const [dragging, setDragging] = useState(false);
  useEffect(() => {
    const over = (event: DragEvent) => {
      if (!event.dataTransfer?.types.includes("Files")) return;
      event.preventDefault();
      setDragging(true);
    };
    const leave = (event: DragEvent) => {
      if (event.relatedTarget === null) setDragging(false);
    };
    const drop = (event: DragEvent) => {
      event.preventDefault();
      setDragging(false);
      const file = event.dataTransfer?.files[0];
      if (file) onFile(file);
    };
    window.addEventListener("dragover", over);
    window.addEventListener("dragleave", leave);
    window.addEventListener("drop", drop);
    return () => {
      window.removeEventListener("dragover", over);
      window.removeEventListener("dragleave", leave);
      window.removeEventListener("drop", drop);
    };
  }, [onFile]);
  return dragging;
}
