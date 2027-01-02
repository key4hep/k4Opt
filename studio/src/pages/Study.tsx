import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Entry } from "../catalog/entry";
import type { Indexed } from "../catalog/search";
import type { Asked } from "../components/Explorer";
import type { View as Figure } from "../components/FigurePanel";
import { PublishedPage } from "../components/PublishedPage";
import type { Rerun } from "../components/RunAgain";
import type { Sections } from "../components/Sections";
import type { Sheet } from "../components/Software";
import { StudyHeading } from "../components/StudyHeading";
import { StudyView } from "../components/StudyView";
import type { Theme } from "../figure/figure";
import type { Comparison } from "../hub/compare";
import { linkToHub } from "../hub/link";
import { findComparison, findMeasurements, findRecipe } from "../hub/recipe";
import { follow as followLink, isPlain } from "../links";
import type { Shelf } from "../map/trials";
import {
  addressOfCommands,
  fetchCommands,
  fetchSoftware,
  fetchStudy,
  type Link,
  linkTo,
  readLink,
  type Snapshot,
} from "../publication";
import type { Commands } from "../results/commands";
import { averagesIn } from "../results/effects";
import { type Fields, type Results, shortName, type TrialRef } from "../results/read";
import { placeOf, selectedOf, useOpening, type View, type Wanted } from "../useOpening";

/** The snapshot shown, and what the link followed asks for, if one was. */
interface About extends Snapshot {
  asked: Asked | null;
}

/** `fetch`, asked for once, and again if it failed. */
function once<T>(fetch: () => Promise<T>): () => Promise<T> {
  let asked: Promise<T> | null = null;
  return () => {
    asked ??= fetch().catch((error) => {
      asked = null;
      throw error;
    });
    return asked;
  };
}

/** The software sheet of a published study, asked for once, when someone opens it. The catalog names
 * that of its current snapshot alone. */
function useSheet(current: Entry | undefined, isLatest: boolean): Sheet | null {
  const { id, sha256, software } = current ?? {};
  return useMemo(() => {
    if (!isLatest || !id || !sha256 || !software) return null;
    return { study: id, load: once(() => fetchSoftware(id, sha256, software)) };
  }, [isLatest, id, sha256, software]);
}

/** The commands of a published study, asked for once, when someone opens them; again if they could not be
 * read. Those the catalog names are of its current snapshot alone. */
function useRerun(
  current: Entry | undefined,
  isLatest: boolean,
  sheet: Sheet | null,
): Rerun | null {
  const { id, sha256, commands } = current ?? {};
  return useMemo(() => {
    if (!isLatest || !id || !sha256 || !commands) return null;
    const load = once<Commands>(() => fetchCommands(id, sha256, commands));
    return { load, address: addressOfCommands(id, commands), sheet };
  }, [isLatest, id, sha256, commands, sheet]);
}

/** The address of what k4OptHub holds of the study of the file `file`, or of its problem, the file
 * `problem`, once it is known to hold it. */
function useRecipe(file: string | null, problem: string | null): string | null {
  const asked = file === null ? null : `${file} ${problem}`;
  const [found, setFound] = useState<{ asked: string; key: string | null } | null>(null);
  useEffect(() => {
    if (asked === null) return;
    let isWanted = true;
    void findRecipe(file, problem).then((key) => isWanted && setFound({ asked, key }));
    return () => {
      isWanted = false;
    };
  }, [asked, file, problem]);
  if (found === null || found.key === null || found.asked !== asked) return null;
  return linkToHub({ key: found.key });
}

/** How the files of the study `top` compare with those of k4OptHub, once it is known. */
function useComparison(top: Results | null): Comparison | null {
  const [found, setFound] = useState<{ top: Results; comparison: Comparison | null } | null>(null);
  useEffect(() => {
    if (top === null) return;
    let isWanted = true;
    const map = top.plan?.map as { measurements?: Fields } | null | undefined;
    const recipe = {
      file: top.problem,
      sources: top.sources,
      measurements: map ? (map.measurements ?? {}) : null,
    };
    void findComparison(recipe).then((comparison) => isWanted && setFound({ top, comparison }));
    return () => {
      isWanted = false;
    };
  }, [top]);
  return found?.top === top ? found.comparison : null;
}

/** What k4OptHub holds of the measurements, once it is known. */
function useShelf(onGo: Shelf["onGo"]): Shelf {
  const [measurements, setMeasurements] = useState<Shelf["measurements"]>(new Map());
  useEffect(() => {
    let isWanted = true;
    void findMeasurements().then((found) => isWanted && setMeasurements(found));
    return () => {
      isWanted = false;
    };
  }, []);
  return { measurements, onGo };
}

/** What an entry of the history says beside its address, where the reader left no trial selected: the
 * address alone, as a link is passed on, leaves open which one is. */
const NONE = { selected: "none" };
const saysNone = () => history.state?.selected === NONE.selected;

interface Props {
  studies: Indexed[];
  theme: Theme;
  onTheme: (theme: Theme) => void;
  /** The address of the list of studies as the reader left it, and how to go there. */
  list: string;
  onList: () => void;
  sections: Sections;
  /** The address names now what is shown. */
  onAddress: () => void;
  /** Go to an address of Studio. */
  onGo: (search: string) => void;
}

/** A published study. The address names it, the inner study of it the reader is in, and the selected
 * trial, so that it can be passed on. One that names a snapshot keeps showing what it showed, whatever
 * is published later; one that names none shows the latest. */
export function Study(props: Props) {
  const { studies, theme, onTheme, list, onList, sections, onAddress, onGo } = props;
  const { shown, now, problem, setProblem, isBusy, open, go, see, select, close } =
    useOpening<About>();
  const hasFailed = useRef(false); // also once its message is put away
  if (problem !== null) hasFailed.current = true;
  const isWanted = useRef(false); // whether averages are shown, also between two drawings of the page

  const entryOf = useCallback(
    (id: string | undefined) => studies.find(({ entry }) => entry.id === id)?.entry,
    [studies],
  );
  /** The snapshot a link names, or the one it stands for. */
  const snapshotOf = useCallback(
    ({ id, snapshot }: Link) => snapshot ?? entryOf(id)?.snapshot,
    [entryOf],
  );
  /** Whether the address names the study on screen, not another that is on its way. */
  const isNamed = useCallback(() => {
    const [named, about] = [readLink(location.search), now()?.about];
    return !!named && named.id === about?.id && snapshotOf(named) === about.snapshot;
  }, [now, snapshotOf]);

  /** The link to the study and trial on screen. */
  const linkShown = useCallback((): string | null => {
    const at = now();
    if (at === null) return null;
    const effects = at.view === "results" && isWanted.current;
    return linkTo({ ...at.about, ...placeOf(at), effects, view: at.view });
  }, [now]);

  /** What the entry of the history says of what is on screen. */
  const stateShown = useCallback(() => {
    const at = now();
    return at !== null && selectedOf(at) === null ? NONE : null;
  }, [now]);

  /** Make the address name the study and trial on screen, if it names others: whichever request failed, the
   * address and what is shown agree. */
  const nameShown = useCallback(() => {
    const [link, named] = [linkShown(), readLink(location.search)];
    const state = stateShown();
    if (link === null) return;
    if (!named || linkTo(named) !== link || saysNone() !== (state !== null))
      history.replaceState(state, "", link);
    onAddress();
  }, [linkShown, stateShown, onAddress]);

  /** Show a study chosen on the page, and name it in the address once it is there: as the one before
   * it is shown, by its map or its results. */
  const show = useCallback(
    async (entry: Entry) => {
      const about = { id: entry.id, snapshot: entry.snapshot, asked: null };
      const view = now()?.view ?? "study";
      const went = await open((signal) => fetchStudy(about, entry.sha256, signal), about, {
        inner: null,
        trial: null,
        view,
      });
      if (went === "opened") {
        history.pushState(
          null,
          "",
          linkTo({ id: entry.id, snapshot: null, inner: null, trial: null, effects: false, view }),
        );
        onAddress();
      } else if (went === "failed") nameShown(); // as after a Back whose study did not come
    },
    [now, open, nameShown, onAddress],
  );

  /** Show what the address names. If that fails, nothing else stays in its place: the address always
   * names what is shown. */
  const follow = useCallback(async () => {
    const link = readLink(location.search);
    if (link === null) return; // the list of studies, which takes the place of this page
    if (link === undefined) {
      close();
      setProblem("the address names no study as Studio names one");
      return;
    }
    const { id } = link;
    const snapshot = snapshotOf(link);
    if (snapshot === undefined) {
      close();
      setProblem("no such study is published");
      return;
    }
    const trial: Wanted = link.trial ?? (saysNone() ? "none" : null);
    const latest = entryOf(id);
    const current = latest?.snapshot === snapshot ? latest : undefined;
    const about = {
      id,
      snapshot,
      // the map says nothing of the figure, which stays as it was left
      asked: link.view === "study" ? null : { view: link.effects ? ("effects" as const) : null },
    };
    const shown = now()?.about;
    if (shown?.id === id && shown.snapshot === snapshot) {
      // it is here already: another study or trial of it
      if (!go(link.inner ?? id, trial, link.view, about)) close();
      return;
    }
    const went = await open((signal) => fetchStudy(about, current?.sha256, signal), about, {
      ...link,
      trial,
    });
    if (went === "failed") close();
  }, [now, open, go, close, setProblem, entryOf, snapshotOf]);

  useEffect(() => {
    void follow();
    const moved = () => void follow();
    window.addEventListener("popstate", moved);
    return () => {
      window.removeEventListener("popstate", moved);
      close(); // what is on its way is not waited for
    };
  }, [follow, close]);

  // while another study is on its way the address may name it already: the one still shown takes no
  // selection, which would name it there again (and the page shows it as taking none)
  const choose = useCallback(
    (ref: TrialRef | null) => {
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
      if (isNamed()) nameShown();
      if (!go(id, trial)) return;
      history.pushState(stateShown(), "", linkShown());
      onAddress();
    },
    [now, select, isNamed, nameShown, go, linkShown, stateShown, onAddress],
  );
  /** Show the map of the study or its results: a step of its own for Back and Forward. */
  const switchTo = useCallback(
    (view: View) => {
      const at = now();
      if (isBusy || at === null || at.view === view) return;
      nameShown();
      see(view);
      history.pushState(stateShown(), "", linkShown());
      onAddress();
    },
    [now, isBusy, nameShown, see, linkShown, stateShown, onAddress],
  );
  /** The figure shown, which the address names if it is of averages. */
  const seeFigure = useCallback(
    (view: Figure) => {
      isWanted.current = view === "effects";
      if (isNamed()) nameShown();
    },
    [isNamed, nameShown],
  );

  const current = entryOf(shown?.about.id);
  const title = shown && (current?.title ?? shortName(shown.top));
  const recipe = useRecipe(shown?.top.problem ?? null, current?.problem ?? null);
  const comparison = useComparison(recipe === null ? null : (shown?.top ?? null));
  useEffect(() => {
    if (title === null) return;
    const before = document.title;
    document.title = `${title} · ${before}`;
    return () => {
      document.title = before;
    };
  }, [title]);
  const shelf = useShelf(onGo);
  const isLatest = current?.snapshot === shown?.about.snapshot;
  const sheet = useSheet(current, isLatest);
  const rerun = useRerun(current, isLatest, sheet);
  const [top, levels] = [shown?.top, shown?.levels];
  const averages = useMemo(() => top && levels && averagesIn(top, levels), [top, levels]);
  return (
    <PublishedPage
      sections={sections}
      theme={theme}
      onTheme={onTheme}
      isBusy={isBusy}
      problem={problem}
      onDismiss={() => setProblem(null)}
    >
      {shown && averages && (
        <StudyView
          top={shown.top}
          levels={shown.levels}
          level={shown.level}
          opening={shown.opening}
          view={shown.view}
          onView={switchTo}
          averages={averages}
          rerun={rerun}
          sheet={sheet}
          shelf={shelf}
          asked={shown.about.asked}
          onFigure={seeFigure}
          theme={theme}
          selected={selectedOf(shown)}
          trials={shown.trials}
          onSelect={choose}
          onGo={move}
          title={
            <StudyHeading
              title={title ?? ""}
              studies={studies}
              current={shown.about.id}
              onChoose={(entry) => void show(entry)}
              list={list}
              onList={onList}
              recipe={recipe}
              onRecipe={onGo}
              comparison={comparison}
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
      {!shown && isBusy && <p className="loading">Loading…</p>}
      {!shown && !isBusy && hasFailed.current && (
        <main className="start">
          <h1>This study cannot be shown</h1>
          <p>The link may be incomplete, or the study is no longer published.</p>
          <a
            className="button"
            href={list || "./"}
            onClick={(event) => isPlain(event) && followLink(event, onList)}
          >
            All studies
          </a>
        </main>
      )}
    </PublishedPage>
  );
}
