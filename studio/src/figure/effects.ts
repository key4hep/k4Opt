// How an objective changes with one or two parameters, whatever the others are, as a matrix of panels:
// a curve for each parameter, and below the curves a surface for each two of them, with the trials that
// were measured. The averages are k4opt's (results/effects.ts); without them the panels hold the trials
// alone.
//
// Here is all of it but the page: which panels there are, where everything is, what is at a point, and
// how it is painted, on the page and in an image alike.

import { type Average, type Band, type Effect, keyOf, type Support } from "../results/effects";
import { number, parameterText, type Scalar } from "../results/format";
import type { Parameter, Results, Trial } from "../results/read";
import {
  FAINT,
  GROUPS,
  type Group,
  groupOf,
  isSeen,
  type Kept,
  type Quantity,
  reachOf,
} from "./draw";
import { clean, mixedAt, roundStep, shadeAt, textsOf } from "./parallel";
import { titleLines } from "./parallelImage";
import { contoursOf, cellAt as indexAt, type Point, type Surface, valuesAt } from "./smooth";

/** So many parameters at first, and at most: with more, the panels are too small to read. */
export const FIRST = 4;
export const MOST = 5;

export interface Axis {
  parameter: Parameter;
  title: string;
  /** The values listed for it, which stand beside each other, equally far apart; none of a range. */
  listed: Scalar[] | null;
  low: number;
  high: number;
  ticks: { at: number; text: string }[];
}

/** The scale of the objective, which all curves share. */
export interface Scale {
  title: string;
  low: number;
  high: number;
  ticks: { at: number; text: string }[];
}

/** What the colors say: strong is better, as in the other figures. */
export interface Shades {
  low: number;
  high: number;
  wanted: "low" | "high";
}

export interface Panel {
  key: string;
  /** The axes it is of, by their places: across, and up. Both are the same one of a curve. */
  across: number;
  up: number;
  /** Turned if need be, so that its first parameter is the one across. */
  average: Average | null;
  /** The average of two parameters as it is drawn: without steps where a model has values in between. */
  surface: Surface | null;
}

export interface Mark {
  trial: Trial;
  group: Group;
  value: number | null;
  uncertainty: number | null;
  /** Where it is on each axis, from 0 to 1. */
  places: (number | null)[];
}

export interface Matrix {
  axes: Axis[];
  panels: Panel[];
  marks: Mark[];
  scale: Scale;
  /** What the colors of the surfaces say; or, where there are no averages, those of the trials. */
  shades: Shades | null;
  /** The values of the lines on the surfaces, the same ones on all, and how far apart they are. */
  contours: { levels: number[]; step: number } | null;
  /** Whether the panels of two parameters have averages: a study of many has curves alone. */
  hasSurfaces: boolean;
  /** Whether every combination was measured, so that nothing here is of a model. */
  isExact: boolean;
  unit: string | null;
}

/** The parameters of `results` that can be an axis: those it searched that had more than one value,
 * whether or not a trial with the other one gave a result; never one with a single value to take. Those
 * the averages of `effect` are by, if it has any. */
export function inputsOf(results: Results, effect: Effect | null): Parameter[] {
  const varied = results.parameters.filter((p) => {
    if (p.role !== "searched" || p.reach === null) return false;
    if ("values" in p.reach && p.reach.values.length < 2) return false;
    const values = new Set(results.trials.map((trial) => trial.candidate.get(p.name)));
    values.delete(undefined);
    return values.size > 1;
  });
  if (effect === null || effect.status === "measured") return varied;
  return varied.filter((p) => !effect.held.has(p.name));
}

/** What the effects are shown of: the objectives, or in a scan, which has none, each value it measured. */
export function goalsOf(quantities: Quantity[]): Quantity[] {
  const objectives = quantities.filter(({ kind }) => kind === "objective");
  return objectives.length > 0 ? objectives : quantities.filter(({ kind }) => kind === "measured");
}

/** `inputs` as the reader chose them, by their names and in that order, or the first ones. */
export function chosenOf(inputs: Parameter[], names: string[] | null): Parameter[] {
  const chosen = (names ?? []).flatMap((name) => inputs.find((p) => p.name === name) ?? []);
  return chosen.length > 0 ? chosen.slice(0, MOST) : inputs.slice(0, FIRST);
}

/** The panels of `objective` for the parameters `inputs`. */
export function matrixOf(
  results: Results,
  objective: Quantity,
  inputs: Parameter[],
  effect: Effect | null,
): Matrix {
  const axes = inputs.map(axisOf);
  const found = new Map((effect?.averages ?? []).map((a) => [keyOf(a.parameters), a]));
  const panels = axes.flatMap((_, up) =>
    axes.slice(0, up + 1).map((_, across): Panel => {
      const names = [...new Set([across, up])].map((at) => inputs[at]?.name ?? "");
      const average = found.get(keyOf(names));
      const turned = average && average.parameters[0] !== names[0] ? transposed(average) : average;
      const surface =
        turned && across !== up
          ? surfaceOf(turned, [axes[across] as Axis, axes[up] as Axis], effect?.status !== "exact")
          : null;
      return { key: names.join(" × "), across, up, average: turned ?? null, surface };
    }),
  );
  const marks = results.trials.map((trial): Mark => {
    const value = objective.value(trial);
    return {
      trial,
      group: groupOf(trial),
      value: typeof value === "number" ? value : null,
      uncertainty: objective.uncertainty(trial),
      places: axes.map((axis) => placeOn(axis, trial.candidate.get(axis.parameter.name) ?? null)),
    };
  });
  const surfaces = [...found.values()].filter((a) => a.parameters.length === 2);
  const hasSurfaces = surfaces.length > 0;
  const measured = reachOf(objective, results.trials);
  const shown = hasSurfaces ? endsOf(surfaces.flatMap((a) => a.mean)) : measured;
  const unit = marks.flatMap(({ trial, value }) => (value === null ? [] : [trial]))[0];
  return {
    axes,
    panels,
    marks,
    scale: scaleOf(objective, marks, [...found.values()], unit ? objective.unit(unit) : null),
    shades: shown && {
      low: shown[0],
      high: shown[1],
      wanted: objective.direction === "minimize" ? "low" : "high",
    },
    contours: shown && panels.some(hasLines) ? levelsOf(...shown) : null,
    hasSurfaces,
    isExact: effect?.status === "exact",
    unit: unit ? objective.unit(unit) : null,
  };
}

/** `average` as a surface. If a model made it, it has no steps along the parameters with values between
 * those it lists: not names or listed values, nor whole numbers that are all there. */
function surfaceOf({ grids, mean }: Average, axes: [Axis, Axis], isModel: boolean): Surface {
  const [across, up] = axes.map((axis, i) => {
    const grid = grids[i] ?? [];
    const isWhole = axis.parameter.isInteger && axis.high - axis.low + 1 <= grid.length;
    return {
      places: grid.map((value) => placeOn(axis, value) ?? 0),
      cells: cellsOf(axis, grid),
      isSmooth: isModel && axis.listed === null && grid.length > 1 && !isWhole,
    };
  }) as [Surface["across"], Surface["up"]];
  return { across, up, values: mean };
}

/** Whether lines of equal value are drawn on `panel`. */
export const hasLines = ({ surface }: Panel) =>
  Boolean(surface?.across.isSmooth && surface.up.isSmooth);

/** Round values between `low` and `high`, some eight of them. None is at an end: where an average is as
 * good as constant, the line of that constant goes anywhere. */
function levelsOf(low: number, high: number): Matrix["contours"] {
  if (!(high > low)) return null;
  const step = roundStep((high - low) / 10);
  const [from, to] = [Math.ceil(low / step + 0.05), Math.floor(high / step - 0.05)];
  const levels = Array.from({ length: Math.max(0, to - from + 1) }, (_, i) =>
    clean((from + i) * step),
  );
  return levels.length > 0 ? { levels, step } : null;
}

function endsOf(values: (number | null)[]): readonly [number, number] | null {
  let [low, high] = [Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY];
  for (const value of values)
    if (value !== null) [low, high] = [Math.min(low, value), Math.max(high, value)];
  return low <= high ? [low, high] : null;
}

/** A surface with its two parameters the other way round. */
function transposed({ parameters, grids, mean, support }: Average): Average {
  const [rows = [], columns = []] = grids;
  const turn = <T>(values: T[]) =>
    columns.flatMap((_, column) =>
      rows.map((_, row) => values[row * columns.length + column] as T),
    );
  return {
    parameters: [...parameters].reverse(),
    grids: [columns, rows],
    mean: turn(mean),
    support: turn(support),
  };
}

/** Round numbers from `low` to `high`, about `asked` of them, and where they are between the two. */
function ticksOf(low: number, high: number, asked = 4): { at: number; text: string }[] {
  if (!(high > low)) return [{ at: 0.5, text: number(low) }];
  const within = (parts: number) => {
    const step = roundStep((high - low) / parts);
    const [from, to] = [Math.ceil(clean(low / step)), Math.floor(clean(high / step))];
    return Array.from({ length: Math.max(0, to - from + 1) }, (_, i) => clean((from + i) * step));
  };
  // in smaller steps where but one of the larger ones is between the two
  const values = within(asked).length > 1 ? within(asked) : within(2 * asked);
  const held = values.length > 1 && new Set(values).size === values.length ? values : [low, high];
  const texts = textsOf(held);
  return held.map((value, i) => ({ at: (value - low) / (high - low), text: texts[i] ?? "" }));
}

function axisOf(parameter: Parameter): Axis {
  const { reach, called, unit } = parameter;
  const title = unit === null || unit === "1" || unit === "" ? called : `${called} [${unit}]`;
  if (reach !== null && "low" in reach)
    return { parameter, title, listed: null, ...reach, ticks: ticksOf(reach.low, reach.high) };
  const listed = [...(reach?.values ?? [])];
  if (listed.every((value) => typeof value === "number")) listed.sort((a, b) => a - b);
  const texts = parameter.isCategorical
    ? listed.map((value) => parameterText({ isCategorical: true, unit: null }, value))
    : listed.map((value) => number(value));
  const ticks = texts.map((text, i) => ({ at: (i + 0.5) / listed.length, text }));
  return { parameter, title, listed, low: 0, high: listed.length, ticks };
}

function scaleOf(
  { apart, direction }: Quantity,
  marks: Mark[],
  averages: Average[],
  unit: string | null,
): Scale {
  const ends = endsOf([
    ...marks.flatMap(({ value, uncertainty }) =>
      value === null ? [] : [value - (uncertainty ?? 0), value + (uncertainty ?? 0)],
    ),
    ...averages
      .filter((a) => a.parameters.length === 1)
      .flatMap((a) => [...a.mean, ...(a.band ?? []).flatMap((ends) => ends ?? [])]),
  ]) ?? [0, 1];
  const room = (ends[1] - ends[0]) * 0.06 || Math.abs(ends[0]) * 0.1 || 1;
  const [low, high] = [ends[0] - room, ends[1] + room];
  const way = direction === null ? "" : direction === "maximize" ? " ↑" : " ↓";
  return {
    title: `${apart}${unit === null ? "" : ` [${unit}]`}${way}`,
    low,
    high,
    ticks: ticksOf(low, high, 3),
  };
}

/** Where `value` is on `axis`, from 0 to 1; nowhere if it is none of its values. */
const numbered = new WeakMap<Scalar[], Map<Scalar, number>>(); // looked up at every move of the pointer

/** Where each of `listed` is among them. */
function numbersOf(listed: Scalar[]): Map<Scalar, number> {
  const known = numbered.get(listed) ?? new Map(listed.map((value, at) => [value, at]));
  numbered.set(listed, known);
  return known;
}

export function placeOn({ listed, low, high }: Axis, value: Scalar | null): number | null {
  if (value === null) return null;
  if (listed) {
    const at = numbersOf(listed).get(value);
    return at === undefined ? null : (at + 0.5) / listed.length;
  }
  if (typeof value !== "number") return null;
  return high > low ? (value - low) / (high - low) : 0.5;
}

/** The part of `axis` each value of `grid` stands for: up to halfway to the next one. */
export function cellsOf(axis: Axis, grid: Scalar[]): [from: number, to: number][] {
  if (axis.listed) {
    const { length } = axis.listed;
    const numbers = numbersOf(axis.listed);
    // each ends exactly where the next one starts
    return grid
      .map((value) => numbers.get(value) ?? 0)
      .map((at) => [at / length, (at + 1) / length]);
  }
  const places = grid.map((value) => placeOn(axis, value) ?? 0);
  const between = places.slice(1).map((place, i) => (place + (places[i] ?? 0)) / 2);
  return places.map((_, i) => [between[i - 1] ?? 0, between[i] ?? 1]);
}

// Where everything is

export interface Box {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface Places {
  width: number;
  height: number;
  /** The panels drawn, in the order of the matrix, or the one that fills the figure. */
  boxes: { panel: Panel; box: Box }[];
  /** Whether one panel fills the figure, or there is but one. */
  isSingle: boolean;
  /** The free places to the right of the first curve, of the first two, and so on: each is narrower
   * and higher than the one before. */
  corners: Box[];
}

const LEFT = 84; // for the values and the title of an axis up
const RIGHT = 58; // for the values of the last curve
const BELOW = 42;
const ABOVE = 6;
const APART = 10;
const BEYOND = 3; // how far the values below a panel may go beyond its sides
const LEAST_TEXT = 30; // of a value below a panel, before others are left out for it
const LEAST = { width: 128, height: 72 };

/** Where the panels are in a figure of `width` × `height`, which is larger where they need more; with
 * `filling`, one of them alone. */
export function placesOf(
  { axes, panels }: Pick<Matrix, "axes" | "panels">,
  width: number,
  height: number,
  filling: string | null = null,
): Places {
  const one = panels.length === 1 ? panels[0] : panels.find((panel) => panel.key === filling);
  if (one) {
    const wide = Math.max(width, LEFT + 20 + LEAST.width);
    const high = Math.max(height, ABOVE + BELOW + LEAST.height);
    const box = { x: LEFT, y: ABOVE, width: wide - LEFT - 20, height: high - ABOVE - BELOW };
    return {
      width: wide,
      height: high,
      boxes: [{ panel: one, box }],
      isSingle: true,
      corners: [],
    };
  }
  const n = Math.max(1, axes.length);
  const gaps = APART * (n - 1);
  const across = Math.max(LEAST.width, (width - LEFT - RIGHT - gaps) / n);
  const up = Math.max(LEAST.height, (height - ABOVE - BELOW - gaps) / n);
  const boxes = panels.map((panel) => ({
    panel,
    box: {
      x: LEFT + panel.across * (across + APART),
      y: ABOVE + panel.up * (up + APART),
      width: across,
      height: up,
    },
  }));
  const whole = LEFT + RIGHT + gaps + n * across;
  return {
    width: whole,
    height: ABOVE + BELOW + gaps + n * up,
    boxes,
    isSingle: false,
    corners: Array.from({ length: n - 1 }, (_, row) => {
      const x = LEFT + (row + 1) * across + row * APART + RIGHT + 6;
      return { x, y: ABOVE, width: whole - x - 8, height: (row + 1) * up + row * APART };
    }),
  };
}

const INSET = 7; // pixels between the frame of a panel and the ends of its axes, for the marks there

export const xOf = (box: Box, place: number) => box.x + INSET + place * (box.width - 2 * INSET);
export const yOf = (box: Box, place: number) =>
  box.y + box.height - INSET - place * (box.height - 2 * INSET);
const onScale = ({ low, high }: Scale, value: number) => (value - low) / (high - low);

/** Where `mark` is in `panel`, if it has a value there. A trial without a result has no height on the
 * scale of a curve: it stands at the foot of it. */
export function pointOf(
  { scale }: Matrix,
  { across, up }: Panel,
  box: Box,
  mark: Mark,
): [x: number, y: number] | null {
  const [x, y] = [mark.places[across] ?? null, mark.places[up] ?? null];
  if (x === null || y === null) return null;
  if (across !== up) return [xOf(box, x), yOf(box, y)];
  return [xOf(box, x), mark.value === null ? yOf(box, 0) : yOf(box, onScale(scale, mark.value))];
}

const REACH = 9; // pixels

/** The trial at a point of a panel: the nearest of those kept and the one `selected`, which is outlined
 * and comes first where several are at one place. The others only where none of these is. */
export function markAt(
  matrix: Matrix,
  { panel, box }: Places["boxes"][number],
  [x, y]: [number, number],
  kept: Kept | null,
  selected?: number,
): Mark | null {
  const found: { mark: Mark | null; far: number }[] = [0, 1].map(() => ({
    mark: null,
    far: REACH,
  }));
  for (const mark of matrix.marks) {
    const { number } = mark.trial;
    if (!isSeen(kept, number, selected)) continue;
    const isFirst = kept === null || kept.matching.has(number) || number === selected;
    const at = pointOf(matrix, panel, box, mark);
    const best = found[isFirst ? 0 : 1];
    if (!at || !best) continue;
    const far = Math.hypot(at[0] - x, at[1] - y);
    const isTaken = best.mark !== null && best.mark.trial.number === selected; // at the same place
    if (far < best.far || (far === best.far && !isTaken)) Object.assign(best, { mark, far });
  }
  return found[0]?.mark ?? found[1]?.mark ?? null;
}

/** Which average of `panel` is at a point: its place across, and up in a surface. */
export interface Cell {
  panel: string;
  across: number;
  up: number;
  /** The very place that was pointed at, from 0 to 1, where a surface has values between its averages. */
  at?: Point;
}

export function cellAt(
  { axes }: Matrix,
  { panel, box }: Places["boxes"][number],
  [x, y]: [number, number],
): Cell | null {
  const { average } = panel;
  const [across, up] = [axes[panel.across], axes[panel.up]];
  if (!average || !across || !up) return null;
  const within = (place: number) => Math.min(1, Math.max(0, place));
  const at: Point = [
    within((x - xOf(box, 0)) / (xOf(box, 1) - xOf(box, 0))),
    within((y - yOf(box, 0)) / (yOf(box, 1) - yOf(box, 0))),
  ];
  const { surface } = panel;
  const isBetween = surface !== null && (surface.across.isSmooth || surface.up.isSmooth);
  if (isBetween) {
    if (surface.across.isSmooth) at[0] = wholeAt(across, at[0]);
    if (surface.up.isSmooth) at[1] = wholeAt(up, at[1]);
  }
  const column = indexAt(cellsOf(across, average.grids[0] ?? []), at[0]);
  const row = panel.across === panel.up ? 0 : indexAt(cellsOf(up, average.grids[1] ?? []), at[1]);
  if (column < 0 || row < 0) return null;
  const cell = { panel: panel.key, across: column, up: row };
  if (!isBetween) return cell;
  if (!surface.across.isSmooth) at[0] = surface.across.places[column] ?? at[0];
  if (!surface.up.isSmooth) at[1] = surface.up.places[row] ?? at[1];
  return { ...cell, at };
}

/** `place`, or that of the nearest whole number on an axis of whole numbers. */
function wholeAt({ parameter, low, high }: Axis, place: number): number {
  if (!parameter.isInteger || !(high > low)) return place;
  return (Math.round(low + place * (high - low)) - low) / (high - low);
}

/** The average so many steps from `cell`, within its panel. */
export function moved(panel: Panel, cell: Cell, across: number, up: number): Cell {
  const [columns = [], rows = [0]] = panel.average?.grids ?? [];
  const within = (at: number, size: number) => Math.min(size - 1, Math.max(0, at));
  return {
    panel: cell.panel,
    across: within(cell.across + across, columns.length),
    up: within(cell.up + up, rows.length),
  };
}

export const STATES: Record<Support, string> = {
  s: "Enough trials nearby.",
  w: "Weakly supported: may be wrong.",
  n: "No valid trials nearby.",
  x: "Trials here or nearby were invalid.",
};

export interface Reading {
  at: string[];
  mean: string | null;
  /** Where the objective is for most settings of the other parameters. */
  band: string | null;
  state: string;
  nearby: Mark[];
}

export const NEARBY = 1 / 8; // as in k4opt/run/effects.py

/** What there is to say of `cell`: its average, or that at the very place in it, how the trials support
 * it, and the nearest of them. */
export function readingOf(matrix: Matrix, cell: Cell): Reading | null {
  const { isExact } = matrix;
  const panel = matrix.panels.find((each) => each.key === cell.panel);
  const average = panel?.average;
  if (!panel || !average) return null;
  const [columns = [], rows] = average.grids;
  // of another objective, or made again, it may have fewer values
  if (cell.across >= columns.length || cell.up >= (rows?.length ?? 1)) return null;
  const index = cell.across * (rows?.length ?? 1) + cell.up;
  const shown = [...new Set([panel.across, panel.up])].map((place, i) => {
    const axis = matrix.axes[place] as Axis;
    const value = (i === 0 ? columns[cell.across] : rows?.[cell.up]) as Scalar;
    const at = cell.at?.[i];
    if (at === undefined || axis.listed) return { place, axis, value };
    const between = axis.low + at * (axis.high - axis.low);
    return { place, axis, value: axis.parameter.isInteger ? Math.round(between) : between };
  });
  const { surface } = panel;
  const drawn = cell.at && surface ? valuesAt(surface, [cell.at[0]], [cell.at[1]])[0] : undefined;
  const mean = drawn === undefined ? (average.mean[index] ?? null) : drawn;
  const far = (mark: Mark) =>
    Math.max(
      ...shown.map(({ place, axis, value }) => {
        const [is, here] = [mark.places[place] ?? null, placeOn(axis, value)];
        if (is === null || here === null) return Number.POSITIVE_INFINITY;
        if (isExact || (axis.listed && axis.parameter.isCategorical))
          return is === here ? 0 : Number.POSITIVE_INFINITY;
        return distance(axis, mark.trial.candidate.get(axis.parameter.name), value);
      }),
    );
  const nearby = matrix.marks
    // an exact average is of those with a value alone; near a predicted one, the others say something too
    .filter((mark) => !isExact || mark.value !== null)
    .map((mark) => ({ mark, far: far(mark) }))
    .filter((each) => each.far <= NEARBY + 1e-9)
    .sort((a, b) => a.far - b.far || a.mark.trial.number - b.mark.trial.number);
  return {
    at: shown.map(
      ({ axis, value }) => `${axis.parameter.called} ${parameterText(axis.parameter, value)}`,
    ),
    mean: mean === null || Number.isNaN(mean) ? null : number(mean, matrix.unit),
    band: bandText(average.band?.[index] ?? null, matrix),
    state: isExact
      ? "Mean of the combinations with these values."
      : STATES[average.support[index] ?? "n"],
    nearby: nearby.map(({ mark }) => mark),
  };
}

/** What a band has in it. That of a model is estimated: of its predictions for some of all settings. */
export const bandCalled = ({ isExact }: Matrix) =>
  isExact ? "at least 68% of combinations" : "about 68% of predictions";

const bandText = (band: Band, matrix: Matrix) =>
  band &&
  `${bandCalled(matrix)}: ${number(band[0], matrix.unit)} to ${number(band[1], matrix.unit)}`;

/** How far two values are from each other, as a share of what is searched. Listed numbers are equally far
 * apart, as in k4opt/run/effects.py. */
function distance({ listed, low, high }: Axis, one: Scalar | undefined, two: Scalar): number {
  if (typeof one !== "number" || typeof two !== "number") return Number.POSITIVE_INFINITY;
  if (listed) {
    const numbers = numbersOf(listed);
    const apart = Math.abs((numbers.get(one) ?? Number.NaN) - (numbers.get(two) ?? Number.NaN));
    return listed.length > 1 ? apart / (listed.length - 1) : 0;
  }
  return high > low ? Math.abs(one - two) / (high - low) : 0;
}

/** The parameters whose curve spans less than a tenth of the scale it is drawn on. */
export function flatOf({ panels, axes, scale }: Matrix): string[] {
  return panels.flatMap(({ across, up, average }) => {
    const ends = across === up && average ? endsOf(average.mean) : null;
    const isFlat = ends !== null && ends[1] - ends[0] < 0.1 * (scale.high - scale.low);
    return isFlat ? [axes[across]?.parameter.called ?? ""] : [];
  });
}

// How it is painted

type Color = (name: string) => string;

const DOT = 3.5; // the radius of a trial
const HATCH = 6;

/** Paint the panels, their axes and the trials. */
export function paint(
  context: CanvasRenderingContext2D,
  matrix: Matrix,
  at: Places,
  color: Color,
  kept: Kept | null,
): void {
  context.save();
  context.textBaseline = "middle";
  for (const { panel, box } of at.boxes) {
    context.save();
    context.beginPath();
    context.rect(box.x, box.y, box.width, box.height);
    context.clip();
    const isCurve = panel.across === panel.up;
    if (isCurve) {
      ground(context, matrix, panel, box, color);
      band(context, matrix, panel, box, color);
    }
    if (!isCurve) surface(context, matrix, panel, box, color, at.isSingle);
    // a few trials are seen on a curve, and the curve only before many
    const isCrowded = sizeOf(matrix, panel, box) < DOT;
    if (isCurve && !isCrowded) curve(context, matrix, panel, box, color, false);
    trials(context, matrix, panel, box, color, kept);
    if (isCurve && isCrowded) curve(context, matrix, panel, box, color, true);
    context.restore();
    context.strokeStyle = color("border-strong");
    context.lineWidth = 1;
    context.strokeRect(box.x + 0.5, box.y + 0.5, box.width - 1, box.height - 1);
    written(context, matrix, at, panel, box, color);
  }
  context.restore();
}

/** Diagonal lines over `box`, which say that what is below them is weakly supported. */
export function hatch(context: CanvasRenderingContext2D, box: Box, color: Color): void {
  context.beginPath();
  for (let along = -box.height; along < box.width; along += HATCH) {
    context.moveTo(box.x + along, box.y + box.height);
    context.lineTo(box.x + along + box.height, box.y);
  }
  context.strokeStyle = color("surface");
  context.lineWidth = 1.25;
  context.stroke();
}

export function crossed(context: CanvasRenderingContext2D, box: Box, color: Color): void {
  context.fillStyle = color("sunken");
  context.fillRect(box.x, box.y, box.width, box.height);
  context.beginPath();
  context.moveTo(box.x, box.y);
  context.lineTo(box.x + box.width, box.y + box.height);
  context.moveTo(box.x + box.width, box.y);
  context.lineTo(box.x, box.y + box.height);
  context.strokeStyle = color("border-strong");
  context.lineWidth = 1;
  context.stroke();
}

const strengthOf = ({ low, high, wanted }: Shades, value: number) => {
  const along = high > low ? (value - low) / (high - low) : 0.5;
  return wanted === "low" ? 1 - along : along;
};

function surface(
  context: CanvasRenderingContext2D,
  matrix: Matrix,
  panel: Panel,
  box: Box,
  color: Color,
  isLarge: boolean,
) {
  const { axes, shades } = matrix;
  const { average } = panel;
  const [x, y] = [axes[panel.across], axes[panel.up]];
  if (!average || !x || !y) return;
  const [columns = [], rows = []] = average.grids;
  const [wide, high] = [cellsOf(x, columns), cellsOf(y, rows)];
  const cells = wide.flatMap(([left, right], column) =>
    high.map(([bottom, top], row) => {
      // on whole pixels, so that no line of the ground shows between two of them
      const [from, to] = [Math.round(xOf(box, left)), Math.round(xOf(box, right))];
      const [upper, lower] = [Math.round(yOf(box, top)), Math.round(yOf(box, bottom))];
      const index = column * rows.length + row;
      return {
        cell: { x: from, y: upper, width: to - from, height: lower - upper },
        support: average.support[index],
      };
    }),
  );
  if (panel.surface && shades) gradient(context, panel.surface, shades, box, color);
  context.save();
  context.beginPath();
  for (const { cell, support } of cells)
    if (support === "w") context.rect(cell.x, cell.y, cell.width, cell.height);
  context.clip();
  hatch(context, box, color);
  context.restore();
  lines(context, matrix, panel, box, color, isLarge);
  for (const { cell, support } of cells) if (support === "x") crossed(context, cell, color);
}

const SHADES = 256;

/** The colors of `surface`, a pixel at a time. */
function gradient(
  context: CanvasRenderingContext2D,
  surface: Surface,
  shades: Shades,
  box: Box,
  color: Color,
) {
  const [left, right] = [Math.round(xOf(box, 0)), Math.round(xOf(box, 1))];
  const [top, bottom] = [Math.round(yOf(box, 1)), Math.round(yOf(box, 0))];
  const [width, height] = [right - left, bottom - top];
  const middles = (count: number) => Array.from({ length: count }, (_, i) => (i + 0.5) / count);
  const values = valuesAt(surface, middles(width), middles(height));
  const colors = Array.from({ length: SHADES }, (_, i) => mixedAt(i / (SHADES - 1), color));
  const canvas = document.createElement("canvas");
  Object.assign(canvas, { width, height });
  const own = canvas.getContext("2d");
  if (!own) return;
  const image = own.createImageData(width, height);
  for (let column = 0; column < width; column += 1)
    for (let row = 0; row < height; row += 1) {
      const value = values[column * height + height - 1 - row] ?? Number.NaN;
      if (Number.isNaN(value)) continue;
      const strength = Math.min(1, Math.max(0, strengthOf(shades, value)));
      const [red = 0, green = 0, blue = 0] = colors[Math.round(strength * (SHADES - 1))] ?? [];
      const at = 4 * (row * width + column);
      image.data[at] = red;
      image.data[at + 1] = green;
      image.data[at + 2] = blue;
      image.data[at + 3] = 255;
    }
  own.putImageData(image, 0, 0);
  context.drawImage(canvas, left, top);
}

const drawnLines = new WeakMap<Panel, ReturnType<typeof contoursOf>>(); // found once, painted often

/** The lines of equal value, with the values on them where the panel is large. */
function lines(
  context: CanvasRenderingContext2D,
  matrix: Matrix,
  panel: Panel,
  box: Box,
  color: Color,
  isLarge: boolean,
) {
  const { shades, contours } = matrix;
  if (!panel.surface || !shades || !contours || !hasLines(panel)) return;
  const { levels } = contours;
  const taken: Point[] = !isLarge
    ? []
    : [
        [box.x + box.width - 16, box.y + 16], // the button
        ...matrix.marks.flatMap((mark) => {
          const at = pointOf(matrix, panel, box, mark);
          return at ? [at] : [];
        }),
      ];
  const found = drawnLines.get(panel) ?? contoursOf(panel.surface, levels);
  drawnLines.set(panel, found);
  const texts = textsOf(levels);
  context.lineJoin = "round";
  const drawn = found.map(({ level, line }) => {
    const strength = strengthOf(shades, level);
    const way = line.map(([across, up]): Point => [xOf(box, across), yOf(box, up)]);
    // from the other end of the scale, to be seen on this one
    return { level, strength, way, own: color(strength < 0.5 ? "ramp-6" : "ramp-1") };
  });
  for (const { way, own } of drawn) {
    rounded(context, way);
    context.strokeStyle = own;
    context.lineWidth = isLarge ? 1.25 : 1;
    context.stroke();
  }
  if (!isLarge) return;
  // then the values, which no line crosses
  for (const { level, strength, way, own } of drawn) {
    const place = labelOf(way, box, taken);
    if (!place) continue;
    taken.push(place.at);
    context.save();
    context.translate(...place.at);
    context.rotate(place.turn);
    context.font = `500 11px ${color("font")}`;
    context.textAlign = "center";
    context.lineJoin = "round";
    context.lineWidth = 6;
    const text = texts[levels.indexOf(level)] ?? "";
    context.fillStyle = own;
    context.strokeStyle = shadeAt(strength, color);
    context.strokeText(text, 0, 0);
    context.fillText(text, 0, 0);
    context.restore();
  }
}

/** A path along `way` without corners: from the middle of each piece to that of the next. */
function rounded(context: CanvasRenderingContext2D, way: Point[]) {
  const middle = (i: number): Point => {
    const [[x, y], [nextX, nextY]] = [way[i] as Point, way[i + 1] as Point];
    return [(x + nextX) / 2, (y + nextY) / 2];
  };
  const last = way.length - 1;
  const isRing = way[0]?.[0] === way[last]?.[0] && way[0]?.[1] === way[last]?.[1];
  context.beginPath();
  if (last < 1) return;
  context.moveTo(...(isRing ? middle(0) : (way[0] as Point)));
  for (let i = 1; i < last; i += 1) context.quadraticCurveTo(...(way[i] as Point), ...middle(i));
  if (isRing) context.quadraticCurveTo(...(way[last] as Point), ...middle(0));
  else context.lineTo(...(way[last] as Point));
}

const LABELED = 120; // pixels a line needs for its value
const CLEAR = 24; // around it, where there is room
const TIGHT = 15; // the least: a value is not written over a trial or another value

/** Where the value of the line `way` is written, away from what is `taken` and near the middle, and how it
 * is turned to be read; nowhere if there is no room. */
export function labelOf(
  way: Point[],
  box: Box,
  taken: Point[],
): { at: Point; turn: number } | null {
  const lengths = way.slice(1).map(([x, y], i) => {
    const [fromX, fromY] = way[i] ?? [x, y];
    return Math.hypot(x - fromX, y - fromY);
  });
  const whole = lengths.reduce((sum, each) => sum + each, 0);
  if (whole < LABELED) return null;
  /** The point so many pixels from the start. */
  const along = (far: number): Point => {
    let [left, index] = [far, 0];
    while (index < lengths.length - 1 && (lengths[index] ?? 0) < left) {
      left -= lengths[index] ?? 0;
      index += 1;
    }
    const [from, to] = [way[index] as Point, way[index + 1] as Point];
    const share = left / (lengths[index] || 1);
    return [from[0] + share * (to[0] - from[0]), from[1] + share * (to[1] - from[1])];
  };
  let best = { far: 0.5 * whole, free: Number.NEGATIVE_INFINITY };
  for (const share of [0.5, 0.42, 0.58, 0.34, 0.66, 0.26, 0.74, 0.18, 0.82]) {
    const [x, y] = along(share * whole);
    let free = Math.min(CLEAR, x - box.x, box.x + box.width - x, y - box.y, box.y + box.height - y);
    for (const [otherX, otherY] of taken) free = Math.min(free, Math.hypot(otherX - x, otherY - y));
    if (free > best.free) best = { far: share * whole, free };
  }
  if (best.free < TIGHT) return null;
  const [before, after] = [along(best.far - 14), along(best.far + 14)];
  const turn = Math.atan2(after[1] - before[1], after[0] - before[0]);
  const upright = Math.abs(turn) > Math.PI / 2 ? turn - Math.sign(turn) * Math.PI : turn;
  return { at: along(best.far), turn: upright };
}

/** What is behind the trials of a curve: the lines of its scale, and where designs were invalid. */
function ground(
  context: CanvasRenderingContext2D,
  { axes, scale }: Matrix,
  { across, average }: Panel,
  box: Box,
  color: Color,
) {
  context.fillStyle = color("grid");
  for (const { at } of scale.ticks) context.fillRect(box.x, Math.round(yOf(box, at)), box.width, 1);
  const axis = axes[across];
  if (!average || !axis) return;
  cellsOf(axis, average.grids[0] ?? []).forEach(([from, to], i) => {
    if (average.support[i] !== "x") return;
    const x = xOf(box, from);
    crossed(context, { x, y: box.y, width: xOf(box, to) - x, height: box.height }, color);
  });
}

/** Half the width of the bar that stands for one value of an axis, whose cell is `from` to `to`. */
const halfOf = (box: Box, [from, to]: [number, number]) =>
  Math.max(3, Math.min(28, 0.32 * (xOf(box, to) - xOf(box, from))));

export const BAND = 0.28; // how much of its color shows

/** Where the objective is as the other parameters vary, behind the curve. */
function band(
  context: CanvasRenderingContext2D,
  { axes, scale }: Matrix,
  { across, average }: Panel,
  box: Box,
  color: Color,
) {
  const axis = axes[across];
  if (!average?.band || !axis) return;
  const [grid = []] = average.grids;
  const cells = cellsOf(axis, grid);
  const ends = average.band.map((each, i) =>
    each
      ? {
          x: xOf(box, placeOn(axis, grid[i] ?? null) ?? 0),
          low: yOf(box, onScale(scale, each[0])),
          high: yOf(box, onScale(scale, each[1])),
        }
      : null,
  );
  context.beginPath(); // one of all, so that no two pieces show through each other
  ends.forEach((from, i) => {
    if (!from) return;
    const to = ends[i + 1];
    if (axis.listed || (!to && !ends[i - 1])) {
      const half = halfOf(box, cells[i] ?? [0, 0]);
      context.rect(from.x - half, from.high, 2 * half, from.low - from.high);
    } else if (!ends[i - 1]) {
      let last = i; // of a range, up to the next value without one
      while (ends[last + 1]) last += 1;
      const piece = ends.slice(i, last + 1).flatMap((each) => each ?? []);
      context.moveTo(from.x, from.low);
      for (const { x, high } of piece) context.lineTo(x, high);
      for (const { x, low } of piece.reverse()) context.lineTo(x, low);
      context.closePath();
    }
  });
  context.globalAlpha = BAND;
  context.fillStyle = color("ramp-3");
  context.fill();
  context.globalAlpha = 1;
}

function curve(
  context: CanvasRenderingContext2D,
  { axes, scale }: Matrix,
  { across, average }: Panel,
  box: Box,
  color: Color,
  isApart: boolean,
) {
  const axis = axes[across];
  if (!average || !axis) return;
  const [grid = []] = average.grids;
  const cells = cellsOf(axis, grid);
  const points = grid.map((value, i) => {
    const mean = average.mean[i] ?? null;
    return mean === null
      ? null
      : { x: xOf(box, placeOn(axis, value) ?? 0), y: yOf(box, onScale(scale, mean)) };
  });
  context.lineJoin = "round";
  const stroke = (isWeak: boolean, way: () => void) => {
    context.beginPath();
    way();
    if (isApart) {
      context.strokeStyle = color("surface"); // from the trials behind it
      context.lineWidth = isWeak ? 4 : 5;
      context.stroke();
    }
    context.strokeStyle = color("text");
    context.lineWidth = isWeak ? 1.75 : 2.25;
    context.setLineDash(isWeak ? [4, 4] : []);
    context.stroke();
    context.setLineDash([]);
  };
  // values to choose from have nothing between them: a bar for each, and no line from one to the next;
  // of a range, one with none beside it to draw a line to
  points.forEach((point, i) => {
    if (!point || !(axis.listed || (!points[i - 1] && !points[i + 1]))) return;
    const half = halfOf(box, cells[i] ?? [0, 0]);
    stroke(average.support[i] === "w", () => {
      context.moveTo(point.x - half, point.y);
      context.lineTo(point.x + half, point.y);
    });
  });
  if (!axis.listed)
    for (const isWeak of [true, false])
      stroke(isWeak, () => {
        let last = -1; // a line goes on from it: dashes begin anew wherever another one starts
        points.slice(1).forEach((to, i) => {
          const from = points[i];
          const weak = average.support[i] === "w" || average.support[i + 1] === "w";
          if (!from || !to || weak !== isWeak) return;
          if (last !== i) context.moveTo(from.x, from.y);
          context.lineTo(to.x, to.y);
          last = i + 1;
        });
      });
}

/** The radius of the trials in `panel`: less where they are many for its size. */
function sizeOf({ hasSurfaces, marks }: Matrix, { across, up }: Panel, box: Box): number {
  const room = Math.sqrt((box.width * box.height) / Math.max(1, marks.length));
  return Math.min(hasSurfaces || across === up ? DOT : 5, Math.max(1.5, 0.18 * room));
}

function trials(
  context: CanvasRenderingContext2D,
  matrix: Matrix,
  panel: Panel,
  box: Box,
  color: Color,
  kept: Kept | null,
) {
  const { shades, hasSurfaces, marks, scale } = matrix;
  const order: Group[] = ["none", "infeasible", "feasible", "front"];
  const matches = ({ trial }: Mark) => kept === null || kept.matching.has(trial.number);
  const drawn = marks
    .filter((mark) => matches(mark) || kept?.showsExcluded)
    .sort(
      (a, b) =>
        Number(matches(a)) - Number(matches(b)) || order.indexOf(a.group) - order.indexOf(b.group),
    );
  const size = sizeOf(matrix, panel, box);
  for (const mark of drawn) {
    const point = pointOf(matrix, panel, box, mark);
    if (!point) continue;
    context.globalAlpha = matches(mark) ? 1 : FAINT;
    if (panel.across === panel.up && mark.value !== null && mark.uncertainty && matches(mark)) {
      const [low, high] = [-1, 1].map((way) =>
        yOf(box, onScale(scale, (mark.value ?? 0) + way * (mark.uncertainty ?? 0))),
      ) as [number, number];
      context.strokeStyle = color(GROUPS[mark.group].color);
      context.lineWidth = 1.25;
      context.beginPath();
      context.moveTo(point[0], low);
      context.lineTo(point[0], high);
      context.stroke();
    }
    const isShaded =
      !hasSurfaces && shades !== null && mark.value !== null && panel.across !== panel.up;
    const filled = isShaded ? shadeAt(strengthOf(shades, mark.value ?? 0), color) : null;
    dot(context, mark, point, size, color, filled);
  }
  context.globalAlpha = 1;
}

/** The mark of a trial, as the table and the other figures have it; `filled` in a color of the scale,
 * which leaves its shape to tell the Pareto front. */
export function dot(
  context: CanvasRenderingContext2D,
  { group, trial }: Pick<Mark, "group" | "trial">,
  [x, y]: [number, number],
  size: number,
  color: Color,
  filled: string | null = null,
): void {
  const own = color(GROUPS[group].color);
  const way = (lines: [number, number][][]) => {
    for (const isGround of [true, false]) {
      context.beginPath();
      for (const line of lines)
        line.forEach(([dx, dy], i) => {
          if (i === 0) context.moveTo(x + dx * size, y + dy * size);
          else context.lineTo(x + dx * size, y + dy * size);
        });
      context.strokeStyle = isGround ? color("surface") : (filled ?? own);
      context.lineWidth = 1.75 + (isGround ? 2 * Math.min(1.125, 0.35 * size) : 0);
      context.stroke();
    }
  };
  if (group === "infeasible") {
    const reach = 1.05;
    way([
      [
        [-reach, -reach],
        [reach, reach],
      ],
      [
        [reach, -reach],
        [-reach, reach],
      ],
    ]);
    return;
  }
  const isOpen = group === "none";
  const outline = (reach: number) => {
    context.beginPath();
    if (filled === null || group !== "front") {
      context.arc(x, y, reach, 0, 2 * Math.PI);
      return;
    }
    const far = 1.4 * reach;
    context.moveTo(x, y - far);
    context.lineTo(x + far, y);
    context.lineTo(x, y + far);
    context.lineTo(x - far, y);
    context.closePath();
  };
  outline(size + (isOpen ? 0 : Math.min(1, 0.35 * size)));
  context.fillStyle = color("surface");
  context.fill();
  outline(size);
  if (!isOpen) {
    context.fillStyle = filled ?? own;
    context.fill();
    return;
  }
  context.strokeStyle = own;
  context.lineWidth = 1.5;
  context.stroke();
  if (trial.outcome !== "invalid") return;
  const reach = trial.outcome === "invalid" ? 0.7 : 0;
  context.beginPath();
  context.moveTo(x - 0.7 * size, y + reach * size);
  context.lineTo(x + 0.7 * size, y - reach * size);
  context.stroke();
}

/** The values and the titles of the axes beside a panel: across below the last row, up beside the first
 * column, and of the objective at the right of each curve, where no panel is. */
function written(
  context: CanvasRenderingContext2D,
  matrix: Matrix,
  { isSingle }: Places,
  panel: Panel,
  box: Box,
  color: Color,
) {
  const font = (size: number, weight = 400) => {
    context.font = `${weight} ${size}px ${color("font")}`;
  };
  const fits = (room: number) => (line: string) => context.measureText(line).width <= room;
  const cut = (text: string, room: number) => titleLines(text, 1, fits(room))[0] ?? "";
  const { axes, scale } = matrix;
  const [across, up] = [axes[panel.across], axes[panel.up]];
  if (!across || !up) return;
  const isCurve = panel.across === panel.up;
  const foot = box.y + box.height;

  if (isSingle || panel.up === axes.length - 1) {
    font(11);
    context.textAlign = "center";
    context.fillStyle = color("muted");
    const slot = across.listed ? (box.width - 2 * INSET) / across.listed.length : 66;
    // names are cut to what there is room for; of so many that little would be left, some are written
    const isWide = across.ticks.some(({ text }) => context.measureText(text).width >= LEAST_TEXT);
    const widest = isWide
      ? LEAST_TEXT
      : across.ticks.reduce((most, { text }) => Math.max(most, context.measureText(text).width), 0);
    const every = across.listed ? Math.max(1, Math.ceil((widest + 6) / slot)) : 1;
    let last = Number.NEGATIVE_INFINITY;
    across.ticks.forEach(({ at, text }, i) => {
      if (i % every !== 0) return;
      const shown = cut(text, slot * every - 6);
      const half = context.measureText(shown).width / 2;
      // clear of those of the panels beside it
      const x = Math.max(
        box.x - BEYOND + half,
        Math.min(xOf(box, at), box.x + box.width + BEYOND - half),
      );
      if (x - half < last + 6) return;
      last = x + half;
      context.fillText(shown, x, foot + 12);
    });
    font(12, 500);
    context.fillStyle = color("text");
    context.fillText(cut(across.title, box.width), box.x + box.width / 2, foot + 29);
  }

  const atSide = isCurve ? isSingle : isSingle || panel.across === 0;
  const side = isCurve ? scale : up;
  if (atSide) {
    font(11);
    context.textAlign = "right";
    context.fillStyle = color("muted");
    const every = Math.max(1, Math.ceil((side.ticks.length * 14) / box.height));
    side.ticks.forEach(({ at, text }, i) => {
      if (i % every === 0) context.fillText(cut(text, LEFT - 44), box.x - 6, yOf(box, at));
    });
    context.save();
    context.translate(18, box.y + box.height / 2);
    context.rotate(-Math.PI / 2);
    context.textAlign = "center";
    font(12, 500);
    context.fillStyle = color("text");
    const lines = titleLines(side.title, 2, fits(box.height));
    lines.forEach((line, row) => {
      context.fillText(line, 0, 14 * (row - (lines.length - 1) / 2));
    });
    context.restore();
  } else if (isCurve) {
    font(11);
    context.textAlign = "left";
    context.fillStyle = color("muted");
    for (const { at, text } of scale.ticks)
      context.fillText(cut(text, RIGHT - 10), box.x + box.width + 6, yOf(box, at));
  }
}
