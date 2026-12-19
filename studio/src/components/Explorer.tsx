import { useCallback, useDeferredValue, useMemo, useState } from "react";
import { type Choice, firstAxes, type Kept, quantitiesOf } from "../figure/draw";
import type { Theme } from "../figure/figure";
import { axesOf, shadeOf } from "../figure/parallel";
import { EVERYTHING, type Filter, matchingOf } from "../filter";
import { type Results, type TrialRef, trialOf } from "../results/read";
import { FigurePanel, type View } from "./FigurePanel";
import { Inspector } from "./Inspector";
import { TrialTable } from "./TrialTable";

/** What the reader chose to see of one study: what is drawn, and which trials are kept. */
export interface Exploration extends Choice {
  /** The axes of the lines, from left to right. */
  axes: string[];
  /** The quantity that shades the lines; none tells them apart by outcome. The marks have their own. */
  shade: string | null;
  filter: Filter;
}

interface Props {
  results: Results;
  opening: number;
  theme: Theme;
  view: View;
  onView: (view: View) => void;
  selected: TrialRef | null;
  onSelect: (ref: TrialRef) => void;
  inspector: boolean;
  onInspector: () => void;
}

/** The figure, the selected trial and the table of one study, which agree on its trials. Nothing here
 * outlives the study: the next one starts whole. */
export function Explorer(props: Props) {
  const { results, opening, theme, view, onView, selected, onSelect } = props;
  const { inspector, onInspector } = props;
  const quantities = useMemo(() => quantitiesOf(results), [results]);
  const [chosen, setChosen] = useState<Exploration>(() => ({
    ...firstAxes(quantities),
    color: null,
    axes: axesOf(quantities),
    shade: shadeOf(quantities),
    filter: EVERYTHING,
  }));
  const [hovered, setHovered] = useState<TrialRef | null>(null);
  const change = useCallback(
    (part: Partial<Exploration>) => setChosen((before) => ({ ...before, ...part })),
    [],
  );
  const { filter } = chosen;
  const kept = useMemo((): Kept | null => {
    const matching = matchingOf(results.trials, quantities, filter);
    return matching && { matching, showsExcluded: filter.showsExcluded };
  }, [results, quantities, filter]);
  // a range that is drawn moves the lines at once, and the table as soon as there is time
  const listed = useDeferredValue(kept);
  const shared = { results, selected, hovered, onSelect, onHover: setHovered };
  const trial = trialOf(results, selected);
  return (
    <>
      <FigurePanel
        {...shared}
        kept={kept}
        view={view}
        onView={onView}
        quantities={quantities}
        chosen={chosen}
        onChange={change}
        opening={opening}
        theme={theme}
      />
      <Inspector
        results={results}
        trial={trial}
        isExcluded={trial !== null && kept !== null && !kept.matching.has(trial.number)}
        isOpen={inspector}
        onToggle={onInspector}
      />
      <TrialTable {...shared} kept={listed} />
    </>
  );
}
