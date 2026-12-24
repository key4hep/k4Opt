import { type ReactNode, type RefObject, useEffect, useMemo, useRef, useState } from "react";
import type { Theme } from "../figure/figure";
import { mapOf } from "../map/model";
import { StudyMap } from "../map/StudyMap";
import type { Averages } from "../results/effects";
import { type Level, wayTo } from "../results/levels";
import { type Results, shortName, type TrialRef } from "../results/read";
import { narrow } from "../theme";
import type { View as Shown } from "../useOpening";
import { type Asked, Explorer, viewAsked } from "./Explorer";
import type { View } from "./FigurePanel";
import { Overview } from "./Overview";
import { Splitter } from "./Splitter";

interface Props {
  /** The study the file is the export of, whose map is shown. */
  top: Results;
  level: Level;
  /** Which opening of which file it is of: its levels are all of one. */
  opening: number;
  theme: Theme;
  selected: TrialRef | null;
  onSelect: (ref: TrialRef | null) => void;
  /** Go to another study of the file, at one of its trials: without one, where the reader was. */
  onGo: (study: string, trial: number | null) => void;
  /** The heading: the name of the study, and the choice of another. */
  title: ReactNode;
  /** Where the study comes from, in a few words and in whole. */
  origin: { short: string; whole: string; isChecked: boolean };
  /** What is shown of it: its map, or its results. */
  view: Shown;
  onView: (view: Shown) => void;
  averages: Averages;
  /** The figure a link asks for, and what is told of the one shown (Explorer.tsx). */
  asked?: Asked | null;
  onFigure?: (view: View) => void;
}

const ignore = () => {};

/** One study: what it does, on its map; or what it reached: its figure, its trials and the one
 * selected. The results are drawn when they are first shown, and kept as they are when the map is. */
export function StudyView(props: Props) {
  const { top, level, opening, theme, selected, onSelect, onGo, title, origin, onView } = props;
  const main = useRef<HTMLElement>(null);
  useFocusOfLevel(main, level, opening);
  // how the page is arranged stays from one study to the next
  const [overview, setOverview] = useState(() => narrow.matches || window.innerHeight >= 800);
  const [inspector, setInspector] = useState(() => !narrow.matches);
  const [view, setView] = useState<View>("scatter");
  const [followed, setFollowed] = useState<Asked | null>(null);
  if (props.asked && props.asked !== followed) {
    setFollowed(props.asked);
    setView(viewAsked(props.asked, view));
  }
  const map = useMemo(() => mapOf(top), [top]);
  // a study whose map is refused still shows its results
  const shown = "model" in map ? props.view : "results";
  useDeselection(shown === "results" && selected !== null, onSelect);
  const [drawnFor, setDrawnFor] = useState<number | null>(null);
  if (shown === "results" && drawnFor !== opening) setDrawnFor(opening);
  const hasResults = shown === "results" || drawnFor === opening;
  return (
    <main className="study" key={opening} data-view={shown} data-inspector={inspector} ref={main}>
      <Overview
        level={shown === "study" ? (wayTo(level)[0] ?? level) : level}
        title={title}
        origin={origin}
        isOpen={overview}
        onToggle={() => setOverview(!overview)}
        onGo={onGo}
        view={shown}
        onView={onView}
        refused={"problem" in map ? map.problem : null}
      />
      {"model" in map && (
        <StudyMap
          model={map.model}
          title={shortName(top)}
          theme={theme}
          isShown={shown === "study"}
        />
      )}
      {hasResults && (
        <>
          <Explorer
            level={level}
            opening={opening}
            theme={theme}
            view={view}
            onView={setView}
            asked={props.asked ?? null}
            onShown={props.onFigure ?? ignore}
            averages={props.averages}
            selected={selected}
            onSelect={onSelect}
            onGo={onGo}
            inspector={inspector}
            onInspector={() => setInspector(!inspector)}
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
          <Splitter
            panel=".trials"
            axis="y"
            property="--trials"
            label="Height of the table"
            smallest={136} // of which the footer covers 36
          />
        </>
      )}
    </main>
  );
}

/** Escape lets go of the selected trial, unless something else on the page has a use for the key. */
function useDeselection(isOn: boolean, onSelect: Props["onSelect"]) {
  useEffect(() => {
    if (!isOn) return;
    const press = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      const isField = event.target instanceof Element && event.target.matches("input, select");
      // an open menu is closed by the browser, after this
      if (!isField && !document.querySelector(":popover-open")) onSelect(null);
    };
    window.addEventListener("keydown", press);
    return () => window.removeEventListener("keydown", press);
  }, [isOn, onSelect]);
}

/** Keep the keyboard on the page when a change of level takes away the control that had it: on the way
 * back it is on the way in again, and otherwise on the name of the level. */
function useFocusOfLevel(main: RefObject<HTMLElement | null>, level: Level, opening: number) {
  const before = useRef({ level, opening });
  useEffect(() => {
    const left = before.current;
    before.current = { level, opening };
    if (left.opening !== opening || left.level === level) return;
    if (document.activeElement !== null && document.activeElement !== document.body) return;
    const isBack = wayTo(left.level).includes(level);
    const find = (selector: string) => main.current?.querySelector<HTMLElement>(selector);
    const place =
      (isBack ? find(".explore") : null) ?? find("[aria-current=page]") ?? find(".explore");
    (place ?? find("tr[aria-selected=true]"))?.focus();
  }, [main, level, opening]);
}
