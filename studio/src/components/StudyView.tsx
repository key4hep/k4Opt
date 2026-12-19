import { type ReactNode, useState } from "react";
import type { Theme } from "../figure/figure";
import type { Results, TrialRef } from "../results/read";
import { narrow } from "../theme";
import { Explorer } from "./Explorer";
import type { View } from "./FigurePanel";
import { Overview } from "./Overview";
import { Splitter } from "./Splitter";

interface Props {
  results: Results;
  opening: number;
  theme: Theme;
  selected: TrialRef | null;
  onSelect: (ref: TrialRef) => void;
  /** The heading: the name of the study, and the choice of another. */
  title: ReactNode;
  /** Where the study comes from, in a few words and in whole. */
  origin: { short: string; whole: string; isChecked: boolean };
}

/** One study: what it is, its figure, its trials and the one selected. */
export function StudyView({ results, opening, theme, selected, onSelect, title, origin }: Props) {
  // how the page is arranged stays from one study to the next
  const [overview, setOverview] = useState(() => narrow.matches || window.innerHeight >= 800);
  const [inspector, setInspector] = useState(() => !narrow.matches);
  const [view, setView] = useState<View>("scatter");
  return (
    <main className="study" key={opening} data-inspector={inspector}>
      <Overview
        results={results}
        title={title}
        origin={origin}
        isOpen={overview}
        onToggle={() => setOverview(!overview)}
      />
      <Explorer
        results={results}
        opening={opening}
        theme={theme}
        view={view}
        onView={setView}
        selected={selected}
        onSelect={onSelect}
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
