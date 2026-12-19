import { useCallback, useRef, useState } from "react";
import { ReadError, type Results, type TrialRef } from "./results/read";

/** The study shown, replaced as a whole: nothing of the one before it stays. */
export interface Opened<About> {
  /** Counts what was opened: another snapshot of one study is another opening. */
  opening: number;
  results: Results;
  about: About;
}

/** How asking for a study went; `overtaken` when another was asked for since. */
type Outcome = "opened" | "failed" | "overtaken";

/** The one study a page shows, the trial selected of it, and why the last one was not opened. */
export function useOpening<About>() {
  const [opened, setOpened] = useState<Opened<About> | null>(null);
  const [selected, setSelected] = useState<TrialRef | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [isBusy, setBusy] = useState(false);
  const openings = useRef(0);

  /** Open the study `read` gives, unless another was asked for since, with `trial` selected: the
   * first on the Pareto front if it names none. Says how that went. */
  const open = useCallback(
    async (read: () => Promise<Results>, about: About, trial: number | null): Promise<Outcome> => {
      openings.current += 1;
      const opening = openings.current;
      setBusy(true);
      try {
        const results = await read();
        if (opening !== openings.current) return "overtaken";
        const { id, trials } = results;
        const first =
          trial === null
            ? (trials.find((each) => each.pareto) ?? trials[0])
            : trials.find((each) => each.number === trial);
        setOpened({ opening, results, about });
        setSelected(first ? [id, first.number] : null);
        setProblem(trial !== null && !first ? `the study has no trial ${trial}` : null);
        setBusy(false);
        return "opened";
      } catch (error) {
        if (opening !== openings.current) return "overtaken";
        setProblem(error instanceof ReadError ? error.message : "it could not be read");
        setBusy(false);
        return "failed";
      }
    },
    [],
  );
  /** Show no study, and none asked for before: an answer that comes later is not shown. */
  const close = useCallback(() => {
    openings.current += 1;
    setOpened(null);
    setSelected(null);
    setBusy(false);
  }, []);
  return { close, opened, selected, setSelected, problem, setProblem, isBusy, open };
}
