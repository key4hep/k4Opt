import { useEffect, useMemo, useRef, useState } from "react";
import {
  DrawError,
  draw,
  type Figure,
  GROUPS,
  type Group,
  groupOf,
  headingOf,
  type Kept,
  NAMES,
  type Quantity,
} from "../figure/draw";
import { pageColors, type Theme } from "../figure/figure";
import { Plot, type PlotActions } from "../figure/Plot";
import { type Filter, filterText } from "../filter";
import type { Results, Trial, TrialRef } from "../results/read";
import { Cuts } from "./Cuts";
import type { Exploration } from "./Explorer";
import { Icon } from "./Icon";
import { Mark } from "./Outcome";

interface Props {
  results: Results;
  quantities: Quantity[];
  chosen: Exploration;
  onChange: (part: Partial<Exploration>) => void;
  /** The trials the reader keeps; `null` for all. */
  kept: Kept | null;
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
export function FigurePanel(props: Props) {
  const { results, quantities, chosen, onChange, kept, opening, theme, ...shared } = props;
  const { x, y, color, filter } = chosen;
  const panel = useRef<HTMLElement>(null);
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
      return draw(results, quantities, { x, y, color }, pageColors(), kept);
    } catch (error) {
      if (error instanceof DrawError) return error;
      throw error;
    }
  }, [results, quantities, x, y, color, kept, theme]);

  const filtered = useMemo(
    () => kept && filterText(filter, quantities, results.trials, kept.matching),
    [filter, quantities, results, kept],
  );

  const called = (key: string) => quantities.find((q) => q.key === key)?.called ?? key;
  // the controls of the plot shown; none while a figure cannot be drawn
  const plotted = drawn instanceof DrawError ? null : actions;
  // a browser may refuse it (a phone, an embedding page): the button is then off, or does nothing
  const toggle = () =>
    void (full ? document.exitFullscreen() : panel.current?.requestFullscreen())?.catch(() => {});
  return (
    <section className="figure" aria-label="Figure" ref={panel}>
      <div className="key">
        <Axis
          label="Vertical axis"
          quantities={quantities}
          trials={results.trials}
          value={y}
          onChange={(y) => onChange({ y })}
        />
        <Groups results={results} filter={filter} onChange={(filter) => onChange({ filter })} />
        <label className="pick">
          <span>Color</span>
          <select
            aria-label="Color"
            value={color ?? ""}
            onChange={(event) => onChange({ color: event.target.value || null })}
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
          <Tool
            name="reset"
            label="Reset the axes"
            isOff={plotted === null}
            onClick={() => plotted?.reset()}
          />
          <Tool
            name="download"
            label="Download as PNG"
            isOff={plotted === null}
            onClick={() =>
              plotted?.download(
                `${called(y)} ${called(x)}`
                  .replaceAll(/[^\p{L}\p{N}]+/gu, "-")
                  .replaceAll(/^-|-$/g, ""),
              )
            }
          />
          <Tool
            name={full ? "shrink" : "expand"}
            label={full ? "Leave full screen" : "Full screen"}
            isOff={!document.fullscreenEnabled}
            onClick={toggle}
          />
        </div>
      </div>
      <Cuts
        quantities={quantities}
        trials={results.trials}
        filter={filter}
        matching={kept?.matching ?? null}
        onChange={(filter) => onChange({ filter })}
      />
      {drawn instanceof DrawError ? (
        <p className="plot notice" role="status">
          {drawn.message}
        </p>
      ) : (
        <Plot
          {...shared}
          figure={drawn}
          filtered={filtered}
          theme={theme}
          revision={`${opening}/${x}/${y}`}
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
          value={x}
          onChange={(x) => onChange({ x })}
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

/** Which mark is which, how many trials there are of each, and whether they are kept. */
function Groups(props: { results: Results; filter: Filter; onChange: (filter: Filter) => void }) {
  const { results, filter, onChange } = props;
  const counts = new Map<Group, number>();
  for (const trial of results.trials)
    counts.set(groupOf(trial), (counts.get(groupOf(trial)) ?? 0) + 1);
  return (
    <div className="groups">
      {(Object.keys(GROUPS) as Group[])
        .filter((group) => counts.has(group))
        .map((group) => {
          const isKept = !filter.without.has(group);
          return (
            <button
              key={group}
              type="button"
              aria-pressed={isKept}
              title={`${isKept ? "Leave out" : "Keep"} these trials`}
              onClick={() => {
                const without = new Set(filter.without);
                if (isKept) without.add(group);
                else without.delete(group);
                onChange({ ...filter, without });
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

function Tool(props: {
  name: Parameters<typeof Icon>[0]["name"];
  label: string;
  isOff?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      className="button square quiet"
      aria-label={props.label}
      title={props.label}
      disabled={props.isOff}
      onClick={props.onClick}
    >
      <Icon name={props.name} />
    </button>
  );
}
