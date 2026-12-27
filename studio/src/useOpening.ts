import { useCallback, useRef, useState } from "react";
import { mapOf } from "./map/model";
import { firstOf, type Level, type Levels, levelsOf, nameOf } from "./results/levels";
import { ReadError, type Results, type TrialRef } from "./results/read";

/** What is shown of a study: what it does (its map), or what its trials reached. */
export type View = "study" | "results";

/** `view` of `top`, as it can be shown: the results of a study whose map is refused. */
function possible(top: Results, view: View): View {
  return view === "study" && "problem" in mapOf(top) ? "results" : view;
}

/** The file shown, replaced as a whole: nothing of the one before it stays. */
export interface Opened<About> {
  /** Counts what was opened: another snapshot of one study is another opening, another level of it is not. */
  opening: number;
  /** The study the file is the export of. */
  top: Results;
  /** That study and those within it. */
  levels: Levels;
  about: About;
}

/** Where the reader is in the file. */
interface Shown<About> extends Opened<About> {
  level: Level;
  view: View;
  /** The trial selected last in each study seen so far, by its id; `null` for none. */
  trials: ReadonlyMap<string, number | null>;
  /** The studies whose trial was asked for, by the reader or a link; the others show the first. */
  chosen: ReadonlySet<string>;
}

/** How asking for a study went; `overtaken` when another was asked for since. */
type Outcome = "opened" | "failed" | "overtaken";

/** The trial asked for: by its number, `"none"` for none, or `null` where nothing is said of it. */
export type Wanted = number | "none" | null;

/** `shown` at the study `id`, with `trial` selected; if nothing is said of it, what was selected there last, be it
 * none, or at first the first to show. No other takes the place of one that is not there. */
function arrive<About>(
  shown: Opened<About> & Pick<Shown<About>, "trials" | "chosen" | "view">,
  id: string,
  trial: Wanted,
): { shown: Shown<About>; problem: string | null } {
  const level = shown.levels.get(id);
  if (level === undefined)
    throw new ReadError(
      `the study holds no inner study ${id}; open it from the list, and explore one of its trials`,
    );
  const left = shown.trials.get(id);
  const unsaid = left === undefined ? firstOf(level) : left;
  const wanted = trial === "none" ? null : (trial ?? unsaid);
  const isThere = level.results.trials.some((each) => each.number === wanted);
  return {
    shown: {
      ...shown,
      level,
      trials: new Map(shown.trials).set(id, isThere ? wanted : null),
      chosen: trial === null ? shown.chosen : new Set(shown.chosen).add(id),
    },
    problem:
      typeof trial === "number" && !isThere ? `${nameOf(level)} has no trial ${trial}` : null,
  };
}

const said = (error: unknown) =>
  error instanceof ReadError ? error.message : "it could not be read";

/** The one file a page shows, which study of it and which trial, and why the last one asked for was not
 * opened. */
export function useOpening<About>() {
  const [shown, setShown] = useState<Shown<About> | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [isBusy, setBusy] = useState(false);
  // what is shown as of now, also between two drawings of the page
  const latest = useRef(shown);
  const put = useCallback((next: Shown<About> | null) => {
    latest.current = next;
    setShown(next);
  }, []);
  const now = useCallback(() => latest.current, []);
  const requests = useRef(0);
  // what was asked for last, which is broken off once another is
  const asked = useRef<AbortController | null>(null);
  /** Give up what was asked for before: an answer that comes later is not shown. */
  const giveUp = useCallback(() => {
    asked.current?.abort();
    asked.current = null;
    requests.current += 1;
    setBusy(false);
  }, []);

  /** Open the file `read` gives, unless another was asked for since: at its study `inner`, or at the
   * top, with `trial` selected, in `view`. Says how that went. */
  const open = useCallback(
    async (
      read: (signal: AbortSignal) => Promise<Results>,
      about: About,
      { inner, trial, view }: { inner: string | null; trial: Wanted; view: View } = {
        inner: null,
        trial: null,
        view: "study",
      },
    ): Promise<Outcome> => {
      giveUp();
      const request = new AbortController();
      asked.current = request;
      const opening = requests.current;
      setBusy(true);
      try {
        const top = await read(request.signal);
        if (opening !== requests.current) return "overtaken";
        const opened = {
          opening,
          top,
          levels: levelsOf(top),
          about,
          trials: new Map(),
          chosen: new Set<string>(),
          view: possible(top, view),
        };
        const { shown, problem } = arrive(opened, inner ?? top.id, trial);
        put(shown);
        setProblem(problem);
        setBusy(false);
        return "opened";
      } catch (error) {
        if (opening !== requests.current) return "overtaken";
        setProblem(said(error));
        setBusy(false);
        return "failed";
      }
    },
    [giveUp, put],
  );
  /** Go to the study `id` of the file that is open, as `open` does, but with nothing to wait for: a
   * file asked for meanwhile is given up. Says whether there is such a study. Its results are shown,
   * unless another `view` is asked for, and `about` it stays what is known, unless it is given. */
  const go = useCallback(
    (id: string, trial: Wanted, view: View = "results", about?: About): boolean => {
      if (latest.current === null) return false;
      giveUp();
      try {
        const at = latest.current;
        const { shown, problem } = arrive(
          { ...at, about: about ?? at.about, view: possible(at.top, view) },
          id,
          trial,
        );
        put(shown);
        setProblem(problem);
        return true;
      } catch (error) {
        setProblem(said(error));
        return false;
      }
    },
    [giveUp, put],
  );
  /** Select a trial of the study shown, or `null` for none: one of another study, told late, is none of
   * its trials. */
  const select = useCallback(
    (ref: TrialRef | null) => {
      const at = latest.current;
      if (at === null) return;
      const { id } = at.level.results;
      if (ref === null || ref[0] === id)
        put({
          ...at,
          trials: new Map(at.trials).set(id, ref?.[1] ?? null),
          chosen: new Set(at.chosen).add(id),
        });
    },
    [put],
  );
  /** Select a trial of any study of the file, as the map does: the results then show that study, so
   * that they and the address name the same trial. */
  const pick = useCallback(
    ([id, trial]: TrialRef) => {
      const at = latest.current;
      const level = at?.levels.get(id);
      if (at === null || !level?.results.trials.some((each) => each.number === trial)) return;
      const trials = new Map(at.trials).set(id, trial);
      const chosen = new Set(at.chosen).add(id);
      for (let { above } = level; above !== null; above = above.level.above) {
        trials.set(above.level.results.id, above.trial.number);
        chosen.add(above.level.results.id);
      }
      put({ ...at, level, trials, chosen });
    },
    [put],
  );
  /** Show `view` of the study shown. */
  const see = useCallback(
    (view: View) => {
      const at = latest.current;
      if (at !== null && at.view !== possible(at.top, view))
        put({ ...at, view: possible(at.top, view) });
    },
    [put],
  );
  /** Show no study, and none asked for before. */
  const close = useCallback(() => {
    giveUp();
    put(null);
  }, [giveUp, put]);
  return { shown, now, problem, setProblem, isBusy, open, go, see, select, pick, close };
}

/** The trial selected of the study shown. */
export function selectedOf({ level, trials }: Pick<Shown<unknown>, "level" | "trials">) {
  const { id } = level.results;
  const trial = trials.get(id) ?? null;
  return trial === null ? null : ([id, trial] as const);
}

/** That trial and the study it is in, as a link names them. */
export function placeOf(shown: Pick<Shown<unknown>, "level" | "trials">) {
  const { above, results } = shown.level;
  return { inner: above === null ? null : results.id, trial: selectedOf(shown)?.[1] ?? null };
}
