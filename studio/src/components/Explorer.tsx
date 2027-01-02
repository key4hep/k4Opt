import { useCallback, useDeferredValue, useEffect, useMemo, useState } from "react";
import {
  type Choice,
  firstAxes,
  isSeen,
  type Kept,
  type Quantity,
  quantitiesOf,
} from "../figure/draw";
import { goalsOf, inputsOf } from "../figure/effects";
import type { Theme } from "../figure/figure";
import { axesOf, hasLines, shadeOf } from "../figure/parallel";
import { EVERYTHING, type Filter, matchingOf } from "../filter";
import type { Aim } from "../map/trials";
import type { Sorting } from "../results/columns";
import type { Averages } from "../results/effects";
import { type Level, placeOf } from "../results/levels";
import { type Results, type TrialRef, trialOf } from "../results/read";
import { FigurePanel, type View } from "./FigurePanel";
import { Inspector } from "./Inspector";
import type { Rerun } from "./RunAgain";
import { TrialTable } from "./TrialTable";

/** What the reader chose to see of one study: what is drawn, which trials are kept, and their order. */
export interface Exploration extends Choice {
  view: View;
  /** The axes of the lines, from left to right. */
  axes: string[];
  /** The quantity that shades the lines; none tells them apart by outcome. The marks have their own. */
  shade: string | null;
  /** The objective whose averages are shown, and by which parameters: the first ones until chosen. */
  effectOn: string | null;
  inputs: string[] | null;
  /** Whether the settings tried for each trial are drawn too. */
  tried: boolean;
  filter: Filter;
  sorting: Sorting;
}

interface Props {
  level: Level;
  opening: number;
  theme: Theme;
  /** The view chosen last, or asked for since, in which a study not seen before starts. */
  view: View;
  onView: (view: View) => void;
  /** What a link asks for: anew each time a link is followed. */
  asked: Asked | null;
  /** What the map leads to: another object each time. */
  aim: Aim | null;
  /** Called with the view that is shown, of whichever study. */
  onShown: (view: View) => void;
  averages: Averages;
  rerun: Rerun | null;
  selected: TrialRef | null;
  onSelect: (ref: TrialRef | null) => void;
  onGo: (study: string, trial: number | null) => void;
  inspector: boolean;
  onInspector: () => void;
}

/** The view a link asks for; `null` for any but that of averages, which it would name. */
export interface Asked {
  view: View | null;
}

/** The view after `asked` was followed, which was `view` before. */
export const viewAsked = (asked: Asked, view: View): View =>
  asked.view ?? (view === "effects" ? "scatter" : view);

/** The levels of one file, one at a time, each as the reader left it. Nothing here outlives the file:
 * the next one starts whole. */
export function Explorer({ view, onView, asked, aim, onShown, ...props }: Props) {
  const { results } = props.level;
  const { id } = results;
  const quantities = useMemo(() => quantitiesOf(results), [results]);
  const [explored, setExplored] = useState<ReadonlyMap<string, Exploration>>(() => new Map());
  const [followed, setFollowed] = useState(asked);
  const [reached, setReached] = useState<Aim | null>(null);
  const views = useMemo(() => viewsOf(results, quantities), [results, quantities]);
  const chosen = explored.get(id) ?? {
    ...firstAxes(quantities),
    color: null,
    view,
    axes: axesOf(quantities),
    shade: shadeOf(quantities),
    effectOn: null,
    inputs: null,
    tried: false,
    filter: EVERYTHING,
    sorting: { key: "number", descending: false },
  };
  // kept from the start, so that no choice made at another level changes how this one was left
  if (!explored.has(id)) setExplored(new Map(explored).set(id, chosen));
  if (asked !== followed) {
    setFollowed(asked);
    if (asked)
      setExplored(new Map(explored).set(id, { ...chosen, view: viewAsked(asked, chosen.view) }));
  }
  if (aim !== null && aim !== reached && aim.study === id) {
    setReached(aim);
    const y = `objective:${aim.objective}`;
    if (aim.objective !== null && quantities.some((q) => q.key === y)) {
      const x = chosen.x === y ? chosen.y : chosen.x;
      setExplored(new Map(explored).set(id, { ...chosen, x, y, view: "scatter" }));
    }
  }
  const shown = views.includes(chosen.view) ? chosen.view : "scatter";
  useEffect(() => onShown(shown), [onShown, shown]);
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
  return (
    <Trials
      key={id}
      {...props}
      quantities={quantities}
      views={views}
      chosen={shown === chosen.view ? chosen : { ...chosen, view: shown }}
      onChange={change}
    />
  );
}

/** The ways there are to look at the trials of `results`: lines say no more than two axes of a study of
 * one parameter and one objective, and the effect of the only parameter is what the scatter plot shows. */
function viewsOf(results: Results, quantities: Quantity[]): View[] {
  const hasEffects = goalsOf(quantities).length > 0 && inputsOf(results, null).length > 1;
  return [
    "scatter",
    ...(hasLines(quantities) ? (["parallel"] as const) : []),
    ...(hasEffects ? (["effects"] as const) : []),
  ];
}

interface TrialsProps extends Omit<Props, "view" | "onView" | "asked" | "aim" | "onShown"> {
  quantities: Quantity[];
  views: View[];
  chosen: Exploration;
  onChange: (part: Partial<Exploration>) => void;
}

/** The figure, the selected trial and the table of one study, which agree on its trials. They are made
 * anew for another one: what is pointed at, dragged or still to be drawn here never gets there. */
function Trials(props: TrialsProps) {
  const { level, opening, theme, quantities, chosen, onChange, selected, onSelect, onGo } = props;
  const { views, averages, rerun, inspector, onInspector } = props;
  const { results } = level;
  const [hovered, setHovered] = useState<TrialRef | null>(null);
  const { filter } = chosen;
  const kept = useMemo((): Kept | null => {
    const matching = matchingOf(results.trials, quantities, filter);
    return matching && { matching, showsExcluded: filter.showsExcluded };
  }, [results, quantities, filter]);
  // a range that is drawn moves the lines at once, and the table as soon as there is time
  const listed = useDeferredValue(kept);
  // a trial that is hidden once it is let go of is pointed at no more, though the pointer is still there
  const pointed = hovered && isSeen(kept, hovered[1], selected?.[1]) ? hovered : null;
  const shared = { results, selected, hovered: pointed, onSelect, onHover: setHovered };
  const trial = trialOf(results, selected);
  return (
    <>
      <FigurePanel
        {...shared}
        kept={kept}
        place={placeOf(level)}
        views={views}
        averages={averages}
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
        rerun={rerun}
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
