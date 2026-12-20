import { useCallback, useDeferredValue, useMemo, useState } from "react";
import { type Choice, firstAxes, type Kept, type Quantity, quantitiesOf } from "../figure/draw";
import type { Theme } from "../figure/figure";
import { axesOf, shadeOf } from "../figure/parallel";
import { EVERYTHING, type Filter, matchingOf } from "../filter";
import type { Sorting } from "../results/columns";
import { type Level, placeOf } from "../results/levels";
import { type TrialRef, trialOf } from "../results/read";
import { FigurePanel, type View } from "./FigurePanel";
import { Inspector } from "./Inspector";
import { TrialTable } from "./TrialTable";

/** What the reader chose to see of one study: what is drawn, which trials are kept, and their order. */
export interface Exploration extends Choice {
  view: View;
  /** The axes of the lines, from left to right. */
  axes: string[];
  /** The quantity that shades the lines; none tells them apart by outcome. The marks have their own. */
  shade: string | null;
  filter: Filter;
  sorting: Sorting;
}

interface Props {
  level: Level;
  opening: number;
  theme: Theme;
  /** The view chosen last, in which a study not seen before starts. */
  view: View;
  onView: (view: View) => void;
  selected: TrialRef | null;
  onSelect: (ref: TrialRef) => void;
  onGo: (study: string, trial: number | null) => void;
  inspector: boolean;
  onInspector: () => void;
}

/** The levels of one file, one at a time, each as the reader left it. Nothing here outlives the file:
 * the next one starts whole. */
export function Explorer({ view, onView, ...props }: Props) {
  const { results } = props.level;
  const { id } = results;
  const quantities = useMemo(() => quantitiesOf(results), [results]);
  const [explored, setExplored] = useState<ReadonlyMap<string, Exploration>>(() => new Map());
  const chosen = explored.get(id) ?? {
    ...firstAxes(quantities),
    color: null,
    view,
    axes: axesOf(quantities),
    shade: shadeOf(quantities),
    filter: EVERYTHING,
    sorting: { key: "number", descending: false },
  };
  // kept from the start, so that no choice made at another level changes how this one was left
  if (!explored.has(id)) setExplored(new Map(explored).set(id, chosen));
  const change = useCallback(
    (part: Partial<Exploration>) => {
      if (part.view) onView(part.view);
      setExplored((before) => {
        const own = before.get(id);
        return own ? new Map(before).set(id, { ...own, ...part }) : before;
      });
    },
    [id, onView],
  );
  return <Trials key={id} {...props} quantities={quantities} chosen={chosen} onChange={change} />;
}

interface TrialsProps extends Omit<Props, "view" | "onView"> {
  quantities: Quantity[];
  chosen: Exploration;
  onChange: (part: Partial<Exploration>) => void;
}

/** The figure, the selected trial and the table of one study, which agree on its trials. They are made
 * anew for another one: what is pointed at, dragged or still to be drawn here never gets there. */
function Trials(props: TrialsProps) {
  const { level, opening, theme, quantities, chosen, onChange, selected, onSelect, onGo } = props;
  const { inspector, onInspector } = props;
  const { results } = level;
  const [hovered, setHovered] = useState<TrialRef | null>(null);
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
        place={placeOf(level)}
        quantities={quantities}
        chosen={chosen}
        onChange={onChange}
        opening={opening}
        theme={theme}
      />
      <Inspector
        level={level}
        trial={trial}
        isExcluded={trial !== null && kept !== null && !kept.matching.has(trial.number)}
        isOpen={inspector}
        onToggle={onInspector}
        onSelect={onSelect}
        onGo={onGo}
      />
      <TrialTable
        {...shared}
        kept={listed}
        above={level.above?.trial ?? null}
        sorting={chosen.sorting}
        onSort={(sorting) => onChange({ sorting })}
        onGo={onGo}
      />
    </>
  );
}
