import { useEffect, useMemo, useRef, useState } from "react";
import {
  type Choice,
  DrawError,
  draw,
  type Figure,
  firstAxes,
  GROUPS,
  type Group,
  groupOf,
  headingOf,
  type Quantity,
  quantitiesOf,
} from "../figure/draw";
import { pageColors, type Theme } from "../figure/figure";
import { Plot, type PlotActions } from "../figure/Plot";
import type { Results, Trial, TrialRef } from "../results/read";
import { Icon } from "./Icon";
import { Mark } from "./Outcome";

interface Props {
  results: Results;
  /** Which opening of which study this is. */
  opening: number;
  theme: Theme;
  selected: TrialRef | null;
  hovered: TrialRef | null;
  onSelect: (ref: TrialRef) => void;
  onHover: (ref: TrialRef | null) => void;
}

/** The trials of a study on two axes of the reader's choice. The titles of the axes choose them, and
 * the key of the marks says which are shown. */
export function FigurePanel({ results, opening, theme, ...shared }: Props) {
  const panel = useRef<HTMLElement>(null);
  const quantities = useMemo(() => quantitiesOf(results), [results]);
  const [choice, setChoice] = useState<Choice>(() => ({
    ...firstAxes(quantities),
    color: null,
    hidden: new Set(),
  }));
  const [dragmode, setDragmode] = useState<"zoom" | "pan">("zoom");
  const [actions, setActions] = useState<PlotActions | null>(null);
  const [full, setFull] = useState(false);

  useEffect(() => {
    const changed = () => setFull(document.fullscreenElement !== null);
    document.addEventListener("fullscreenchange", changed);
    return () => document.removeEventListener("fullscreenchange", changed);
  }, []);

  // biome-ignore lint/correctness/useExhaustiveDependencies: the theme changes the page's colors, which are read here
  const drawn = useMemo((): Figure | DrawError => {
    try {
      return draw(results, quantities, choice, pageColors());
    } catch (error) {
      if (error instanceof DrawError) return error;
      throw error;
    }
  }, [results, quantities, choice, theme]);

  const views = viewsOf(quantities);
  const called = (key: string) => quantities.find((q) => q.key === key)?.called ?? key;
  const toggle = () => void (full ? document.exitFullscreen() : panel.current?.requestFullscreen());
  return (
    <section className="figure" aria-label="Figure" ref={panel}>
      <div className="toolbar">
        <fieldset className="views">
          <legend className="hidden">View</legend>
          {views.map(({ title, x, y }) => (
            <label key={title}>
              <input
                type="radio"
                name="view"
                checked={choice.x === x && choice.y === y}
                onChange={() => setChoice({ ...choice, x, y })}
              />
              <span>{title}</span>
            </label>
          ))}
        </fieldset>
        <div className="tools">
          {(["zoom", "pan"] as const).map((mode) => (
            <button
              key={mode}
              type="button"
              className="button square quiet"
              aria-pressed={dragmode === mode}
              aria-label={mode === "zoom" ? "Drag to zoom" : "Drag to pan"}
              title={mode === "zoom" ? "Drag to zoom" : "Drag to pan"}
              onClick={() => setDragmode(mode)}
            >
              <Icon name={mode} />
            </button>
          ))}
          <Tool name="reset" label="Reset the axes" onClick={() => actions?.reset()} />
          <Tool
            name="download"
            label="Download as PNG"
            onClick={() =>
              actions?.download(
                `${called(choice.y)} ${called(choice.x)}`.replaceAll(/[^\p{L}\p{N}]+/gu, "-"),
              )
            }
          />
          <Tool
            name={full ? "shrink" : "expand"}
            label={full ? "Leave full screen" : "Full screen"}
            onClick={toggle}
          />
        </div>
      </div>
      <div className="key">
        <Axis
          label="Vertical axis"
          quantities={quantities}
          trials={results.trials}
          value={choice.y}
          onChange={(y) => setChoice({ ...choice, y })}
        />
        <Groups results={results} choice={choice} onChange={setChoice} />
        <label className="pick">
          <span>Color</span>
          <select
            aria-label="Color"
            value={choice.color ?? ""}
            onChange={(event) => setChoice({ ...choice, color: event.target.value || null })}
          >
            <option value="">by outcome</option>
            {quantities
              .filter((quantity) => !quantity.isCategorical)
              .map((quantity) => (
                <option key={quantity.key} value={quantity.key}>
                  {quantity.kind === "trial" ? "by trial number" : `by ${quantity.called}`}
                </option>
              ))}
          </select>
          <Icon name="down" />
        </label>
      </div>
      {drawn instanceof DrawError ? (
        <p className="plot notice" role="status">
          {drawn.message}
        </p>
      ) : (
        <Plot
          {...shared}
          figure={drawn}
          theme={theme}
          revision={`${opening}/${choice.x}/${choice.y}`}
          dragmode={dragmode}
          label={`${drawn.titles.y} against ${drawn.titles.x}. Every trial is also in the table.`}
          onReady={setActions}
        />
      )}
      <div className="under">
        <Axis
          label="Horizontal axis"
          quantities={quantities}
          trials={results.trials}
          value={choice.x}
          onChange={(x) => setChoice({ ...choice, x })}
        />
        {!(drawn instanceof DrawError) &&
          drawn.notes.map((note) => (
            <p key={note} className="note">
              {note}
            </p>
          ))}
      </div>
    </section>
  );
}

/** The views offered by name: the first two objectives against each other, and each of the first
 * objectives against the first parameter. Any other is chosen by its axes. */
function viewsOf(quantities: Quantity[]): { title: string; x: string; y: string }[] {
  const objectives = quantities.filter((q) => q.kind === "objective");
  const other = quantities.find((q) => q.kind !== "objective");
  const single = objectives
    .slice(0, 3)
    .map((o) => ({ title: o.called, x: other?.key ?? "trial", y: o.key }));
  return objectives.length > 1
    ? [{ title: "Trade-off", ...firstAxes(quantities) }, ...single]
    : single;
}

/** The title of an axis, which is also the choice of what it shows. */
function Axis(props: {
  label: string;
  quantities: Quantity[];
  trials: Trial[];
  value: string;
  onChange: (key: string) => void;
}) {
  const { label, quantities, trials, value, onChange } = props;
  const options = (kind: Quantity["kind"]) =>
    quantities
      .filter((quantity) => quantity.kind === kind)
      .map((quantity) => (
        <option key={quantity.key} value={quantity.key}>
          {headingOf(quantity, trials)}
        </option>
      ));
  return (
    <span className="pick axis">
      <select aria-label={label} value={value} onChange={(event) => onChange(event.target.value)}>
        <optgroup label="Objectives">{options("objective")}</optgroup>
        <optgroup label="Parameters">{options("parameter")}</optgroup>
        <optgroup label="Order">{options("trial")}</optgroup>
      </select>
      <Icon name="down" />
    </span>
  );
}

/** Which mark is which, how many trials there are of each, and whether they are shown. */
function Groups(props: { results: Results; choice: Choice; onChange: (choice: Choice) => void }) {
  const { results, choice, onChange } = props;
  const counts = new Map<Group, number>();
  for (const trial of results.trials)
    counts.set(groupOf(trial), (counts.get(groupOf(trial)) ?? 0) + 1);
  return (
    <div className="groups">
      {(Object.keys(GROUPS) as Group[])
        .filter((group) => counts.has(group))
        .map((group) => {
          const isShown = !choice.hidden.has(group);
          return (
            <button
              key={group}
              type="button"
              aria-pressed={isShown}
              title={`${isShown ? "Hide" : "Show"} these trials in the figure`}
              onClick={() => {
                const hidden = new Set(choice.hidden);
                if (isShown) hidden.add(group);
                else hidden.delete(group);
                onChange({ ...choice, hidden });
              }}
            >
              <Mark kind={group === "front" ? "pareto" : group} />
              {NAMES[group]} <small>{counts.get(group)}</small>
            </button>
          );
        })}
    </div>
  );
}

const NAMES: Record<Group, string> = {
  front: "Pareto front",
  feasible: "feasible",
  infeasible: "infeasible",
  none: "no result",
};

function Tool(props: {
  name: Parameters<typeof Icon>[0]["name"];
  label: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      className="button square quiet"
      aria-label={props.label}
      title={props.label}
      onClick={props.onClick}
    >
      <Icon name={props.name} />
    </button>
  );
}
