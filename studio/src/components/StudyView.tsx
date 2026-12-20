import { type ReactNode, type RefObject, useEffect, useRef, useState } from "react";
import type { Theme } from "../figure/figure";
import { type Level, wayTo } from "../results/levels";
import type { TrialRef } from "../results/read";
import { narrow } from "../theme";
import { Explorer } from "./Explorer";
import type { View } from "./FigurePanel";
import { Overview } from "./Overview";
import { Splitter } from "./Splitter";

interface Props {
  level: Level;
  /** Which opening of which file it is of: its levels are all of one. */
  opening: number;
  theme: Theme;
  selected: TrialRef | null;
  onSelect: (ref: TrialRef) => void;
  /** Go to another study of the file, at one of its trials: without one, where the reader was. */
  onGo: (study: string, trial: number | null) => void;
  /** The heading: the name of the study, and the choice of another. */
  title: ReactNode;
  /** Where the study comes from, in a few words and in whole. */
  origin: { short: string; whole: string; isChecked: boolean };
}

/** One study: what it is, its figure, its trials and the one selected. */
export function StudyView(props: Props) {
  const { level, opening, theme, selected, onSelect, onGo, title, origin } = props;
  const main = useRef<HTMLElement>(null);
  useFocusOfLevel(main, level, opening);
  // how the page is arranged stays from one study to the next
  const [overview, setOverview] = useState(() => narrow.matches || window.innerHeight >= 800);
  const [inspector, setInspector] = useState(() => !narrow.matches);
  const [view, setView] = useState<View>("scatter");
  return (
    <main className="study" key={opening} data-inspector={inspector} ref={main}>
      <Overview
        level={level}
        title={title}
        origin={origin}
        isOpen={overview}
        onToggle={() => setOverview(!overview)}
        onGo={onGo}
      />
      <Explorer
        level={level}
        opening={opening}
        theme={theme}
        view={view}
        onView={setView}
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
    </main>
  );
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
