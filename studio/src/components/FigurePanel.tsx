import { type KeyboardEvent, useEffect, useMemo, useRef, useState } from "react";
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
  triedAxes,
} from "../figure/draw";
import { EffectsPlot } from "../figure/EffectsPlot";
import { chosenOf, flatOf, goalsOf, inputsOf, matrixOf } from "../figure/effects";
import { notesOf as effectNotesOf, STATUS, statusOf } from "../figure/effectsText";
import { pageColors, type Theme } from "../figure/figure";
import { ParallelPlot } from "../figure/ParallelPlot";
import { Plot, type PlotActions } from "../figure/Plot";
import { notesOf, parallelOf, type Scale, STROKES, shadeAt, textsOf } from "../figure/parallel";
import { type Filter, filterText, unitsOf } from "../filter";
import type { Averages } from "../results/effects";
import type { Results, Trial, TrialRef } from "../results/read";
import { Axes } from "./Axes";
import { Cuts } from "./Cuts";
import { EffectsStatus } from "./EffectsStatus";
import type { Exploration } from "./Explorer";
import { Icon } from "./Icon";
import { Inputs } from "./Inputs";
import { Mark } from "./Outcome";

/** How the trials are drawn. */
export type View = "scatter" | "parallel" | "effects";

const VIEWS = {
  scatter: "Scatter",
  parallel: "Parallel coordinates",
  effects: "Parameter effects",
} as const;

interface Props {
  results: Results;
  /** Which study of a nested one it is, which an image says; `null` for the top one. */
  place: string | null;
  quantities: Quantity[];
  /** The ways there are to look at them; `chosen` is one of these. */
  views: View[];
  averages: Averages;
  chosen: Exploration;
  onChange: (part: Partial<Exploration>) => void;
  /** The trials the reader keeps; `null` for all. */
  kept: Kept | null;
  /** Which opening of which study this is. */
  opening: number;
  theme: Theme;
  selected: TrialRef | null;
  hovered: TrialRef | null;
  onSelect: (ref: TrialRef | null) => void;
  onHover: (ref: TrialRef | null) => void;
}

/** The trials of a study, on two axes of the reader's choice, as lines through many, or with what they
 * say of the effect of each parameter. The key of the marks says which are shown. */
export function FigurePanel(props: Props) {
  const { results, place, quantities, chosen, onChange, kept, opening, theme } = props;
  const { selected, hovered, onSelect, onHover } = props;
  const shared = { selected, hovered, onSelect, onHover };
  const { views, averages } = props;
  const { view, x, y, color, axes, shade, tried, filter } = chosen;
  const isChoice = views.length > 1;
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
  const drawn = useMemo((): Figure | DrawError | null => {
    if (view !== "scatter") return null;
    try {
      return draw(results, quantities, { x, y, color }, pageColors(), kept, tried);
    } catch (error) {
      if (error instanceof DrawError) return error;
      throw error;
    }
  }, [view, results, quantities, x, y, color, kept, tried, theme]);
  const parallel = useMemo(
    () => (view === "parallel" ? parallelOf(results, quantities, axes, shade) : null),
    [view, results, quantities, axes, shade],
  );
  const goals = useMemo(() => goalsOf(quantities), [quantities]);
  const goal = goals.find(({ key }) => key === chosen.effectOn) ?? goals[0];
  const effects = useMemo(() => {
    if (view !== "effects" || !goal) return null;
    const label = goal.key.replace(/^(objective|measured):/, "");
    const effect =
      (averages.state === "there" && averages.effects.studies.get(results.id)?.get(label)) || null;
    const inputs = inputsOf(results, effect);
    const shown = chosenOf(inputs, chosen.inputs);
    const units = unitsOf(goal, results.trials);
    if (units.length > 1)
      return new DrawError(
        `${goal.called} is recorded in several units: they are not drawn on one scale.`,
      );
    const matrix = matrixOf(results, goal, shown, effect);
    return { asked: { averages, effect, inputs, results }, goal, shown, matrix };
  }, [view, results, goal, averages, chosen.inputs]);
  const panels = effects instanceof DrawError ? null : effects;
  const notes = useMemo(
    () =>
      panels
        ? effectNotesOf(panels.asked, flatOf(panels.matrix), kept !== null)
        : parallel
          ? notesOf(results, parallel, kept)
          : drawn === null || drawn instanceof DrawError
            ? []
            : drawn.notes,
    [results, parallel, drawn, panels, kept],
  );

  // what the page says beside the plot, and an image has to say itself
  const said = useMemo(() => {
    const filtered = kept && filterText(filter, quantities, results.trials, kept.matching);
    return [place, filtered].filter((text) => text !== null);
  }, [place, filter, quantities, results, kept]);

  const called = (key: string) => quantities.find((q) => q.key === key)?.called ?? key;
  // the controls of the plot shown; none while a figure cannot be drawn
  const refused =
    drawn instanceof DrawError ? drawn : effects instanceof DrawError ? effects : null;
  const plotted = refused === null ? actions : null;
  const status = panels && statusOf(panels.asked);
  const what = panels && `${headingOf(panels.goal, results.trials)}`;
  // a browser may refuse it (a phone, an embedding page): the button is then off, or does nothing
  const toggle = () =>
    void (full ? document.exitFullscreen() : panel.current?.requestFullscreen())?.catch(() => {});
  return (
    <section className="figure" aria-label="Figure" ref={panel}>
      <div className="key">
        {isChoice && <Tabs views={views} view={view} onView={(view) => onChange({ view })} />}
        {view === "effects" && goal && (
          <>
            <Axis
              label={goal.kind === "objective" ? "Objective" : "Value"}
              quantities={goals}
              trials={results.trials}
              value={goal.key}
              onChange={(effectOn) => onChange({ effectOn })}
            />
            {panels && (
              <>
                <Inputs
                  inputs={panels.asked.inputs}
                  shown={panels.shown}
                  onChange={(inputs) => onChange({ inputs })}
                />
                <EffectsStatus {...panels.asked} />
              </>
            )}
          </>
        )}
        {view === "parallel" && (
          <Axes quantities={quantities} axes={axes} onChange={(axes) => onChange({ axes })} />
        )}
        {view === "scatter" && results.scope.isNested && (
          <button
            type="button"
            className="button quiet small"
            aria-pressed={tried}
            title="Draw every setting tried for each trial"
            onClick={() =>
              onChange({ tried: !tried, ...(!tried && triedAxes(results, quantities, { x, y })) })
            }
          >
            Settings tried
          </button>
        )}
        <Groups
          results={results}
          filter={filter}
          lines={parallel && (parallel.scale ? "shaded" : "plain")}
          onChange={(filter) => onChange({ filter })}
        />
        {view !== "effects" && (
          <label className="pick">
            <span>Color</span>
            <select
              aria-label="Color"
              value={(view === "scatter" ? color : shade) ?? ""}
              onChange={(event) => {
                const key = event.target.value || null;
                onChange(view === "scatter" ? { color: key } : { shade: key });
              }}
            >
              <option value="">by outcome</option>
              {quantities
                .filter((quantity) => !quantity.isCategorical)
                .map((quantity) => (
                  <option key={quantity.key} value={quantity.key}>
                    {quantity.kind === "trial" ? "by trial number" : `by ${quantity.apart}`}
                  </option>
                ))}
            </select>
            <Icon name="down" />
          </label>
        )}
        <div className="tools">
          {view === "scatter" &&
            (["zoom", "pan"] as const).map((mode) => (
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
          {view === "scatter" && (
            <Tool
              name="reset"
              label="Reset the axes"
              isOff={plotted === null}
              onClick={() => plotted?.reset()}
            />
          )}
          <Tool
            name="download"
            label="Download as PNG"
            isOff={plotted === null}
            onClick={() =>
              plotted?.download(
                (view === "scatter"
                  ? `${called(y)} ${called(x)}`
                  : view === "parallel"
                    ? VIEWS.parallel
                    : `${panels?.goal.called} ${VIEWS.effects}`
                )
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
        cue={
          view === "parallel" ? "Each line is one trial. Drag along an axis to keep a range." : null
        }
        onChange={(filter) => onChange({ filter })}
      />
      <div
        className="view"
        data-view={view}
        {...(isChoice && { role: "tabpanel", id: "view", "aria-label": VIEWS[view] })}
      >
        {view === "scatter" && (
          <Axis
            label="Vertical axis"
            isUpright
            quantities={quantities}
            trials={results.trials}
            value={y}
            onChange={(y) => onChange({ y })}
          />
        )}
        {refused && (
          <p className="plot notice" role="status">
            {refused.message}
          </p>
        )}
        {panels && what && (
          <EffectsPlot
            {...shared}
            results={results}
            matrix={panels.matrix}
            kept={kept}
            title={status === null ? what : `${what} · ${STATUS[status].name.toLowerCase()}`}
            notes={notes}
            said={said}
            theme={theme}
            label={`${panels.goal.called} by ${panels.shown.map((p) => p.called).join(", ")}. Every trial is also in the table.`}
            onReady={setActions}
          />
        )}
        {drawn !== null && !(drawn instanceof DrawError) && (
          <Plot
            {...shared}
            figure={drawn}
            said={said}
            theme={theme}
            revision={`${opening}/${x}/${y}`}
            dragmode={dragmode}
            label={`${drawn.titles.y} against ${drawn.titles.x}. Every trial is also in the table.`}
            onReady={setActions}
          />
        )}
        {parallel && (
          <ParallelPlot
            {...shared}
            results={results}
            quantities={quantities}
            parallel={parallel}
            filter={filter}
            kept={kept}
            notes={[...said, ...notes]}
            theme={theme}
            label={`${parallel.axes.map((axis) => axis.called).join(", ")} of each trial, as a line. Every trial is also in the table.`}
            onFilter={(filter) => onChange({ filter })}
            onReady={setActions}
          />
        )}
        <div className="under">
          {view === "scatter" && (
            <Axis
              label="Horizontal axis"
              quantities={quantities}
              trials={results.trials}
              value={x}
              onChange={(x) => onChange({ x })}
            />
          )}
          {parallel?.scale && <ScaleBar {...parallel.scale} />}
          {!panels &&
            notes.map((note) => (
              <p key={note} className="note">
                {note}
              </p>
            ))}
        </div>
      </div>
    </section>
  );
}

/** The ways to look at the trials, one at a time. */
function Tabs(props: { views: View[]; view: View; onView: (view: View) => void }) {
  const { views, view, onView } = props;
  const list = useRef<HTMLDivElement>(null);
  const move = (event: KeyboardEvent) => {
    const by = { ArrowRight: 1, ArrowLeft: -1 }[event.key];
    const next = by && views[(views.indexOf(view) + by + views.length) % views.length];
    if (!next) return;
    onView(next);
    list.current?.querySelector<HTMLElement>(`[data-view="${next}"]`)?.focus();
  };
  return (
    <div className="tabs" role="tablist" aria-label="Figure" ref={list} onKeyDown={move}>
      {views.map((each) => (
        <button
          key={each}
          type="button"
          role="tab"
          data-view={each}
          aria-selected={each === view}
          aria-controls="view"
          tabIndex={each === view ? 0 : -1}
          onClick={() => onView(each)}
        >
          <Icon name={each} />
          {VIEWS[each]}
        </button>
      ))}
    </div>
  );
}

/** A line as those of a group are drawn. */
function Stroke({ group, isShaded }: { group: Group; isShaded: boolean }) {
  const { width, dash } = STROKES[group];
  const name =
    isShaded && (group === "front" || group === "feasible") ? "ramp-4" : GROUPS[group].color;
  return (
    <svg className="stroke" viewBox="0 0 20 12" aria-hidden="true">
      <path
        d="M0 6H20"
        stroke={`var(--${name})`}
        strokeWidth={width * 1.25}
        strokeDasharray={dash.join(" ")}
      />
    </svg>
  );
}

/** What the colors of the lines say. */
function ScaleBar({ title, low, high, wanted }: Scale) {
  const color = pageColors();
  const [least, most] = textsOf([low, high]);
  const steps = [0, 0.2, 0.4, 0.6, 0.8, 1].map((place) => shadeAt(place, color)).join(", ");
  return (
    <p className="scale">
      {title}
      <small>{least}</small>
      <i
        style={{
          background: `linear-gradient(to ${wanted === "low" ? "left" : "right"}, ${steps})`,
        }}
      />
      <small>{most}</small>
    </p>
  );
}

const KINDS = {
  objective: "Objectives",
  measured: "Measured",
  parameter: "Parameters",
  trial: "Order",
};

/** The title of an axis, which is also the choice of what it shows. */
function Axis(props: {
  label: string;
  /** Whether it is written upwards, beside the axis. */
  isUpright?: boolean;
  quantities: Quantity[];
  trials: Trial[];
  value: string;
  onChange: (key: string) => void;
}) {
  const { label, quantities, trials, value, onChange } = props;
  const chosen = quantities.find(({ key }) => key === value);
  const options = (kind: Quantity["kind"]) =>
    quantities
      .filter((quantity) => quantity.kind === kind)
      .map((quantity) => (
        <option key={quantity.key} value={quantity.key}>
          {headingOf(quantity, trials)}
        </option>
      ));
  return (
    <span className={`pick axis${props.isUpright ? " upright" : ""}`}>
      <select
        aria-label={label}
        title={chosen && headingOf(chosen, trials)} // in full, where there is no room for all of it
        value={value}
        onChange={(event) => onChange(event.target.value)}
      >
        {(["objective", "measured", "parameter", "trial"] as const).map((kind) => {
          const found = options(kind);
          return (
            found.length > 0 && (
              <optgroup key={kind} label={KINDS[kind]}>
                {found}
              </optgroup>
            )
          );
        })}
      </select>
      <Icon name="down" />
    </span>
  );
}

/** Which mark is which, how many trials there are of each, and whether they are kept. */
function Groups(props: {
  results: Results;
  filter: Filter;
  /** Whether the trials are lines, and those of a color or shaded; `null` for marks. */
  lines: "plain" | "shaded" | null;
  onChange: (filter: Filter) => void;
}) {
  const { results, filter, lines, onChange } = props;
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
              {lines === null ? (
                <Mark kind={group === "front" ? "pareto" : group} />
              ) : (
                <Stroke group={group} isShaded={lines === "shaded"} />
              )}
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
