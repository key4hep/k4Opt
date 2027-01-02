// The figure of the trials of a study, on two axes of the reader's choice: what
// k4opt.visualization.trials_figure draws in Python, which tests/figures.json compares it with.
//
// It arranges what the study recorded and works nothing out: which trials are feasible and which are
// on the Pareto front is the study's own.

import { count, exact, number, parameterText, type Scalar, shownUnit } from "../results/format";
import { distinct } from "../results/names";
import type { Results, Trial } from "../results/read";

export type Attributes = Record<string, unknown>;

/** Something a trial has a value of: an axis to draw it on, or a color to shade it by. */
export interface Quantity {
  key: string;
  called: string;
  /** What it is called where nothing beside it says which of two called alike it is. */
  apart: string;
  kind: "objective" | "measured" | "parameter" | "trial";
  direction: string | null;
  isCategorical: boolean;
  /** Whether the study looks for or measures it, trial by trial: not one value it holds for all. */
  varies: boolean;
  value: (trial: Trial) => Scalar | null;
  unit: (trial: Trial) => string | null;
  uncertainty: (trial: Trial) => number | null;
}

/** How the trials are told apart, in the order of the key. They are drawn the other way around, the
 * Pareto front on top. */
export const GROUPS = {
  front: { called: "on the Pareto front", symbol: "circle", size: 11, color: "front" },
  feasible: { called: "complete", symbol: "circle", size: 8, color: "feasible" },
  infeasible: {
    called: "infeasible (a limit violated)",
    symbol: "x-thin-open",
    size: 9,
    color: "infeasible",
  },
  none: { called: "no result", symbol: "circle-open", size: 8, color: "feasible" },
} as const;
export type Group = keyof typeof GROUPS;

/** What the page calls them. */
export const NAMES: Record<Group, string> = {
  front: "Pareto front",
  feasible: "complete",
  infeasible: "infeasible",
  none: "no result",
};

export interface Choice {
  x: string;
  y: string;
  /** The quantity that shades the feasible trials; none tells them apart by group alone. */
  color: string | null;
}

/** The trials the reader keeps, by their numbers, and whether the others are drawn, faint. */
export interface Kept {
  matching: ReadonlySet<number>;
  showsExcluded: boolean;
}

/** Whether the trial `number` is to be seen in a figure: also the one `selected` that the filter hides,
 * which stays outlined. */
export function isSeen(kept: Kept | null, number: number, selected?: number): boolean {
  return kept === null || kept.showsExcluded || kept.matching.has(number) || number === selected;
}

/** One of the settings tried for a trial, by the study of the level below. */
interface Tried {
  /** The trial it was tried for. */
  above: Trial;
  trial: Trial;
}

/** What was tried for each of `trials` and came to a result. */
const triedFor = (trials: Trial[]): Tried[] =>
  trials.flatMap((above) =>
    (above.inner?.trials ?? [])
      .filter((trial) => ["front", "feasible", "infeasible"].includes(groupOf(trial)))
      .map((trial) => ({ above, trial })),
  );

/** Which of the two has the `quantity` of a setting tried: its number is that of the trial above. */
const holderOf = (quantity: Quantity, { above, trial }: Tried): Trial =>
  quantity.kind === "trial" ? above : trial;

/** The axes that show the settings tried for each trial: `chosen`, if they have values on both. Or else
 * the one that has, against the first parameter searched or what they were chosen by (a parameter tuned,
 * if they have no value of that). */
export function triedAxes(
  results: Results,
  quantities: Quantity[],
  chosen: { x: string; y: string },
): { x: string; y: string } {
  const tried = triedFor(results.trials);
  const has = (each: Tried, key: string) => {
    const quantity = quantities.find((q) => q.key === key);
    return quantity !== undefined && quantity.value(holderOf(quantity, each)) !== null;
  };
  const shows = (x: string, y: string) =>
    x !== y && tried.some((each) => has(each, x) && has(each, y));
  if (tried.length === 0 || shows(chosen.x, chosen.y)) return chosen;
  const named = (role: string) =>
    results.parameters.filter((p) => p.role === role).map((p) => `parameter:${p.name}`);
  const objectives = quantities.filter((q) => q.kind === "objective").map((q) => q.key);
  const ys = [chosen.y, ...objectives, ...named("tuned")];
  // an objective on the horizontal axis goes to the vertical one, against what is searched
  const xs = [...(objectives.includes(chosen.x) ? [] : [chosen.x]), ...named("searched")];
  for (const x of xs) for (const y of ys) if (shows(x, y)) return { x, y };
  return chosen;
}

/** The opacity of a trial left out: `_FAINT` in k4opt/visualization/trials.py. */
export const FAINT = 0.18;

export interface Figure {
  data: Attributes[];
  axes: { x: Attributes; y: Attributes };
  /** The titles of the axes and of the colors, as plain text. */
  titles: { x: string; y: string; color: string | null };
  /** The values the colors reach from and to: of every trial that has a place, kept or not. */
  shades: readonly [low: number, high: number] | null;
  /** The trials left out and not drawn, as they would be: where the selected one is, if it is one. */
  excluded: Attributes[];
  /** What the figure does not show, or shows only in part. */
  notes: string[];
}

/** The quantities of `results`: the objectives, the parameters, those searched first, and the order
 * in which the trials were proposed. */
export function quantitiesOf(results: Results): Quantity[] {
  const searched = results.parameters.filter((p) => p.role === "searched");
  const others = results.parameters.filter((p) => p.role !== "searched");
  const quantities: Omit<Quantity, "apart">[] = [
    ...results.objectives.map((o): Omit<Quantity, "apart"> => {
      const held = (trial: Trial) => trial.objectives.get(o.label);
      return {
        key: `objective:${o.label}`,
        called: o.called,
        kind: "objective",
        direction: o.direction,
        isCategorical: false,
        varies: true,
        value: (trial) => held(trial)?.value ?? null,
        unit: (trial) => shownUnit(held(trial)?.unit ?? null),
        uncertainty: (trial) => held(trial)?.uncertainty ?? null,
      };
    }),
    ...[...searched, ...others].map(
      (p): Omit<Quantity, "apart"> => ({
        key: `parameter:${p.name}`,
        called: p.called,
        kind: "parameter",
        direction: null,
        isCategorical: p.isCategorical,
        varies: p.role !== "fixed",
        value: (trial) => trial.candidate.get(p.name) ?? null,
        unit: () => shownUnit(p.unit),
        uncertainty: () => null,
      }),
    ),
    ...measuredOf(results),
    {
      key: "trial",
      called: "Trial",
      kind: "trial",
      direction: null,
      isCategorical: false,
      varies: false,
      value: (trial) => trial.number,
      unit: () => null,
      uncertainty: () => null,
    },
  ];
  // an objective and a parameter may have one title: of those alone, what each is says which is meant
  const names = distinct(
    new Map(quantities.map((q) => [q.key, [q.called, `${q.called} (${q.kind})`, q.key]])),
  );
  return quantities.map((q) => ({ ...q, apart: names.get(q.key) ?? q.called }));
}

/** What the trials measured apart from their objectives, each value by its name. */
function measuredOf(results: Results): Omit<Quantity, "apart">[] {
  const labels = new Map<string, string>();
  for (const trial of results.trials)
    for (const each of trial.others) labels.set(each.label, each.called);
  return [...labels].map(([label, called]): Omit<Quantity, "apart"> => {
    const held = (trial: Trial) => trial.others.find((each) => each.label === label);
    return {
      key: `measured:${label}`,
      called,
      kind: "measured",
      direction: null,
      isCategorical: false,
      varies: true,
      value: (trial) => held(trial)?.value ?? null,
      unit: (trial) => shownUnit(held(trial)?.unit ?? null),
      uncertainty: (trial) => held(trial)?.uncertainty ?? null,
    };
  });
}

/** The axes a figure starts with: the first two objectives, or the only one against the first
 * parameter searched; in a scan, the first value it measured against the first parameter. */
export function firstAxes(quantities: Quantity[]): { x: string; y: string } {
  const measured = quantities.filter((q) => q.kind === "measured");
  const parameters = quantities.filter((q) => q.kind === "parameter");
  if (!quantities.some((q) => q.kind === "objective") && measured[0] && parameters[0])
    return { x: parameters[0].key, y: measured[0].key };
  const objectives = quantities.filter((q) => q.kind === "objective");
  const others = quantities.filter((q) => q.kind !== "objective");
  const [x, y] = objectives.length > 1 ? objectives : [others[0], objectives[0] ?? others[1]];
  return { x: x?.key ?? "trial", y: y?.key ?? "trial" };
}

/** `quantity` as the title of an axis: with its unit and direction, the unit left out where the
 * trials have several. */
export function headingOf(quantity: Quantity, trials: Trial[]): string {
  const units = new Set(trials.filter((t) => quantity.value(t) !== null).map(quantity.unit));
  return titleOf(quantity, units.size === 1 ? ([...units][0] ?? null) : null);
}

export function groupOf(trial: Trial): Group {
  if (trial.pareto) return "front";
  if (trial.outcome === "complete") return "feasible";
  return trial.outcome === "infeasible" ? "infeasible" : "none";
}

export class DrawError extends Error {}

/** The one unit `trials` have `quantity` in, those that have a value of it: values in several are never
 * drawn on one scale. */
function unitOf(quantity: Quantity, trials: Trial[]): string | null {
  const units = new Set(trials.filter((t) => quantity.value(t) !== null).map(quantity.unit));
  if (units.size > 1) {
    const named = [...units].map((unit) => unit ?? "none").sort();
    throw new DrawError(
      `${quantity.called} is recorded in several units (${named.join(", ")}): values in different units are not drawn on one scale.`,
    );
  }
  return [...units][0] ?? null;
}

export function titleOf(quantity: Quantity, unit: string | null): string {
  const direction = quantity.direction === null ? "" : `, ${quantity.direction}`;
  return `${quantity.called}${unit === null ? "" : ` [${unit}]`}${direction}`;
}

/** The trials of `results` as `choice` asks, in the colors `color` gives by name. Those not `kept`
 * are faint and without error bars, as `highlight` does in Python, or not to be seen; either way they
 * count for the axes and the colors, whose scales stay where they are. With `showsTried`, the settings
 * tried for each trial are small marks below them. Throws a `DrawError` for what cannot be drawn. */
export function draw(
  results: Results,
  quantities: Quantity[],
  choice: Choice,
  color: (name: string) => string,
  kept: Kept | null = null,
  showsTried = false,
): Figure {
  const find = (key: string) => {
    const found = quantities.find((q) => q.key === key);
    if (found === undefined) throw new DrawError("The study has no such axis.");
    return found;
  };
  const [x, y] = [find(choice.x), find(choice.y)];
  const shade = choice.color === null ? null : find(choice.color);
  const matches = (trial: Trial) => kept === null || kept.matching.has(trial.number);
  const isShown = (trial: Trial) => matches(trial) || kept?.showsExcluded === true;
  const drawable = results.trials.filter((t) => x.value(t) !== null && y.value(t) !== null);
  const of = (group: Group) => drawable.filter((trial) => groupOf(trial) === group);

  const front = of("front");
  const objectives = quantities.filter((q) => q.kind === "objective");
  const isWhole =
    objectives.length === 2 && x.kind === "objective" && y.kind === "objective" && x !== y;
  const tried = (showsTried ? triedFor(results.trials) : []).filter(
    (each) =>
      [x, y].every((q) => q.value(holderOf(q, each)) !== null) &&
      // the one chosen, where both axes are parameters: under the trial, which has to answer there
      [x, y].some((q) => q.value(holderOf(q, each)) !== q.value(each.above)),
  );
  const data = tracesOfTried(results, tried, [x, y, shade], color, matches);
  if (isWhole && front.length > 1 && front.every(isShown)) {
    // the study's own front, whichever of its trials are kept: never that of those left
    // from one trial of the front to the next, along x first: what the front bounds, in the
    // direction each objective is optimized in
    const better = (q: Quantity) => (trial: Trial) =>
      (q.direction === "maximize" ? -1 : 1) * Number(q.value(trial));
    const [byX, byY] = [better(x), better(y)];
    const steps = [...front].sort((a, b) => byX(a) - byX(b) || byY(a) - byY(b));
    data.push({
      type: "scatter",
      mode: "lines",
      uid: "line",
      name: "Pareto front",
      x: steps.map(x.value),
      y: steps.map(y.value),
      line: { shape: "hv", width: 2, color: faint(color(shade ? "feasible" : "front")) },
      hoverinfo: "skip",
      showlegend: false,
    });
  }
  const room: Attributes[] = [];
  const unseen: Attributes[] = [];
  for (const [rank, group] of [...(Object.keys(GROUPS) as Group[]).entries()].reverse()) {
    const style = GROUPS[group];
    const shades = shade !== null && (group === "front" || group === "feasible") ? shade : null;
    const isOpen = style.symbol.endsWith("-open");
    const marks = (trials: Trial[], hasBar: (trial: Trial) => boolean): Attributes => {
      const bars = (q: Quantity) => {
        const array = trials.map((trial) => (hasBar(trial) ? q.uncertainty(trial) : null));
        if (array.every((length) => length === null)) return undefined;
        // no caps: Plotly takes a missing length for 0, and would draw them
        const bar = color(shades ? "feasible" : style.color);
        return { type: "data", array, color: bar, thickness: 1.5, width: 0 };
      };
      return {
        type: "scatter",
        mode: "markers",
        x: trials.map((trial) => placed(x, trial)),
        y: trials.map((trial) => placed(y, trial)),
        error_x: bars(x),
        error_y: bars(y),
        marker: {
          symbol: shades && group === "front" ? "diamond" : style.symbol,
          size: shades && group === "front" ? 12 : style.size,
          color: shades ? trials.map(shades.value) : color(style.color),
          ...(shades && { coloraxis: "coloraxis" }),
          // a ring of the background around a filled mark, so that overlapping ones part
          line: isOpen
            ? { width: 1.5, color: color(style.color) }
            : { width: 2, color: color("surface") },
        },
        customdata: trials.map((trial) => [results.id, trial.number]),
      };
    };
    const trials = of(group).filter(isShown);
    if (trials.length > 0) {
      const trace = marks(trials, matches);
      data.push({
        ...trace,
        uid: group, // its own: Plotly would give it that of the trace in its place before
        name: style.called,
        legendrank: rank + 1,
        marker: {
          ...(trace.marker as Attributes),
          ...(kept && { opacity: trials.map((trial) => (matches(trial) ? 1 : FAINT)) }),
        },
        hovertext: trials.map((trial) => hoverOf(results, trial)),
        hoverinfo: "text",
      });
    }
    const excluded = of(group).filter((trial) => !matches(trial));
    if (excluded.length > 0 && !kept?.showsExcluded)
      unseen.push({
        ...marks(excluded, () => false),
        hovertext: excluded.map((trial) => hoverOf(results, trial)),
      });
    if (excluded.length > 0)
      // unseen, with their error bars: they keep the axes as wide as without a filter
      room.push({
        ...marks(outermost(excluded, [x, y]), () => true),
        customdata: undefined, // they stand for no trial
        uid: `${group}-room`,
        opacity: 0,
        hoverinfo: "skip",
        showlegend: false,
      });
  }
  data.push(...room);
  const isShaded = (trial: Trial) => ["front", "feasible"].includes(groupOf(trial));
  const shaded = [
    ...drawable.filter(isShaded),
    ...(shade ? tried.filter((each) => isShaded(each.trial)).map((t) => holderOf(shade, t)) : []),
  ];
  const on = (q: Quantity) => [...drawable, ...tried.map((each) => holderOf(q, each))];
  return {
    data,
    excluded: unseen,
    axes: { x: scaleOf(x, on(x)), y: scaleOf(y, on(y)) },
    titles: {
      x: titleOf(x, unitOf(x, on(x))),
      y: titleOf(y, unitOf(y, on(y))),
      color: shade && titleOf(shade, unitOf(shade, shaded)),
    },
    shades: shade && reachOf(shade, shaded),
    notes: [
      ...notesOf(results, drawable, matches, front.length > 0 && !isWhole, objectives.length),
      ...(showsTried
        ? [
            tried.length > 0
              ? "Small marks: the settings tried for each trial, on the events they were chosen by"
              : "No setting tried has values on these axes",
          ]
        : []),
    ],
  };
}

/** The settings `tried`, as small marks: those of the trials that match, and the others unseen, so
 * that the axes stay as wide. They answer for no trial of the study. One without a value of `shade`,
 * which only the trials above may measure, has the color of a figure without shades. */
function tracesOfTried(
  results: Results,
  tried: Tried[],
  [x, y, shade]: [Quantity, Quantity, Quantity | null],
  color: (name: string) => string,
  matches: (trial: Trial) => boolean,
): Attributes[] {
  const traces: Attributes[] = [];
  const kindOf = (each: Tried) => {
    if (groupOf(each.trial) === "infeasible") return "infeasible";
    return shade && shade.value(holderOf(shade, each)) !== null ? "shaded" : "feasible";
  };
  for (const kind of ["shaded", "feasible", "infeasible"] as const) {
    const of = tried.filter((each) => kindOf(each) === kind);
    const group = kind === "infeasible" ? kind : "feasible";
    const by = kind === "shaded" ? shade : null;
    for (const isMatching of [true, false]) {
      const shown = of.filter(({ above }) => matches(above) === isMatching);
      if (shown.length === 0) continue;
      traces.push({
        type: "scatter",
        mode: "markers",
        uid: `tried-${kind}${isMatching ? "" : "-room"}`,
        name: group === "feasible" ? "settings tried" : "settings tried, infeasible",
        x: shown.map((each) => placed(x, holderOf(x, each))),
        y: shown.map((each) => placed(y, holderOf(y, each))),
        opacity: isMatching ? (by ? 0.85 : 0.6) : 0,
        marker: {
          symbol: GROUPS[group].symbol,
          size: 6,
          color: by
            ? shown.map((each) => by.value(holderOf(by, each)))
            : color(GROUPS[group].color),
          ...(by && { coloraxis: "coloraxis" }),
          line: { width: group === "infeasible" ? 1.5 : 0, color: color(GROUPS[group].color) },
        },
        ...(isMatching
          ? { hovertext: shown.map((each) => hoverOfTried(results, each)), hoverinfo: "text" }
          : { hoverinfo: "skip", showlegend: false }),
      });
    }
  }
  return traces;
}

/** The lowest and the highest value `trials` recorded of `quantity`. */
export function reachOf(quantity: Quantity, trials: Trial[]): readonly [number, number] | null {
  let [low, high] = [Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY];
  for (const trial of trials) {
    const value = quantity.value(trial);
    if (typeof value === "number") [low, high] = [Math.min(low, value), Math.max(high, value)];
  }
  return low < high ? [low, high] : null; // of one value alone, Plotly makes a scale itself
}

/** Those of `trials` at the ends of a quantity, with their uncertainties: all an axis depends on. Of
 * names to choose from, one of each. */
function outermost(trials: Trial[], quantities: Quantity[]): Trial[] {
  const ends = new Set<Trial>();
  for (const quantity of quantities) {
    const held = new Map<Scalar | null, Trial>();
    let [low, high] = [Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY];
    let [lowest, highest]: (Trial | null)[] = [null, null];
    for (const trial of trials) {
      const value = quantity.value(trial);
      if (typeof value !== "number" || quantity.isCategorical) {
        held.set(value, trial);
        continue;
      }
      const bar = quantity.uncertainty(trial) ?? 0;
      if (value - bar < low) [low, lowest] = [value - bar, trial];
      if (value + bar > high) [high, highest] = [value + bar, trial];
    }
    for (const trial of [lowest, highest, ...held.values()]) if (trial) ends.add(trial);
  }
  return [...ends];
}

/** Where `trial` is on an axis: a choice by its name, as it is, so that no two share a place. */
function placed(quantity: Quantity, trial: Trial): Scalar | null {
  const value = quantity.value(trial);
  return quantity.isCategorical && value !== null ? exact(value) : value;
}

/** The scale of an axis: numbers, or names in their order. */
function scaleOf(quantity: Quantity, trials: Trial[]): Attributes {
  if (!quantity.isCategorical) return {};
  const values = [...new Set(trials.map(quantity.value))].filter((value) => value !== null);
  if (values.every((value) => typeof value === "number")) values.sort((a, b) => a - b);
  return {
    type: "category",
    categoryorder: "array",
    categoryarray: values.map((value) => exact(value)),
  };
}

/** Which of `trials` are not drawn for want of a value, counted by how they ended; none if all are. */
export function missingOf(trials: Trial[], drawable: Trial[]): string | null {
  const missing = new Map<string, number>();
  const held = new Set(drawable);
  for (const trial of trials)
    if (!held.has(trial)) missing.set(trial.outcome, (missing.get(trial.outcome) ?? 0) + 1);
  if (missing.size === 0) return null;
  const counts = [...missing]
    .sort(([a], [b]) => (a < b ? -1 : 1))
    .map(([name, n]) => `${n} ${name}`);
  return `Not shown, without a value on these axes: ${counts.join(", ")}`;
}

function notesOf(
  results: Results,
  drawable: Trial[],
  matches: (trial: Trial) => boolean,
  isPart: boolean,
  objectives: number,
) {
  const notes: string[] = [];
  if (drawable.length === 0) notes.push("No trial has values on these axes yet");
  if (isPart) {
    const limits =
      results.constraints > 0 ? ` and ${count(results.constraints, "constraint")}` : "";
    notes.push(
      `Pareto front of its ${count(objectives, "objective")}${limits}, projected on these axes`,
    );
  }
  const missing = missingOf(results.trials.filter(matches), drawable);
  if (missing !== null) notes.push(missing);
  return notes;
}

/** `color` (`#rrggbb`) paler, for the line the error bars have to be seen on. */
function faint(color: string): string {
  return `${color}66`;
}

/** `text` with nothing in it that Plotly, which reads a little HTML, would take for a tag. */
export function escaped(text: string): string {
  return text
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#x27;");
}

// said once of a trial, however often it is drawn
const said = new WeakMap<Trial, string>();

/** What a trial was measured with and found, as said when it is pointed at. */
function hoverOf(results: Results, trial: Trial): string {
  const text = said.get(trial) ?? wordsOf(results, trial);
  said.set(trial, text);
  return text;
}

/** The same of a setting tried, and for which trial. */
function hoverOfTried(results: Results, { above, trial }: Tried): string {
  const inner = above.inner ?? results;
  const [state, ...lines] = factsOf(inner, trial, inner.objectives.length > 1).map(escaped);
  const name = `<b>setting ${trial.number}, tried for trial ${above.number}</b>: ${state}`;
  return [name, ...lines].join("<br>");
}

function wordsOf(results: Results, trial: Trial): string {
  const [state, ...lines] = factsOf(results, trial).map(escaped);
  return [`<b>trial ${trial.number}</b>: ${state}`, ...lines].join("<br>");
}

/** How a trial ended, then a line each of what it was measured with and found, as plain text. */
export function factsOf(results: Results, trial: Trial, saysFront = true): string[] {
  const lines = [`${trial.outcome}${saysFront && trial.pareto ? ", on the Pareto front" : ""}`];
  for (const p of results.parameters) {
    const value = trial.candidate.get(p.name);
    if (value !== undefined) lines.push(`${p.called} = ${parameterText(p, value)}`);
  }
  if (trial.objectives.size > 0) {
    for (const o of results.objectives) {
      const held = trial.objectives.get(o.label);
      if (held) lines.push(`${o.called} = ${number(held.value, held.unit, held.uncertainty)}`);
    }
    for (const limit of trial.limits)
      if (limit.satisfied === false && limit.margin !== null)
        lines.push(
          `violates ${limit.called} ${limit.bound} ${number(limit.limit, limit.unit)} by ${number(limit.margin, limit.unit)}`,
        );
  } else if (trial.message !== null) lines.push(trial.message.slice(0, 200));
  return lines;
}
