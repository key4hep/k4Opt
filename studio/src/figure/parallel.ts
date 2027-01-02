// The trials of a study as lines, each through an axis for everything chosen of it: what
// k4opt.visualization.parallel_figure draws in Python, of the infeasible trials and those without a
// result as well. Plotly's own would need more than the policy of the page allows, and says of no line
// which trial it is.
//
// Here is all of it but the page: where axes, ticks and lines are, which line is nearest, and how they
// are painted, on the page and in an image alike.

import { parsed } from "../filter";
import { exact, number, type Scalar, shownUnit } from "../results/format";
import type { Results, Trial } from "../results/read";
import {
  FAINT,
  GROUPS,
  type Group,
  groupOf,
  isSeen,
  type Kept,
  missingOf,
  type Quantity,
  reachOf,
  titleOf,
} from "./draw";

export interface Axis {
  key: string;
  called: string;
  /** Its unit, and which way is better. */
  detail: string;
  /** The names to choose from, from the bottom up; none of a quantity on a scale. */
  choices: Scalar[] | null;
  /** The values at its ends. */
  low: number;
  high: number;
  /** Values written beside it, and where: from 0 at the bottom to 1 at the top. */
  ticks: { at: number; text: string }[];
}

export interface Line {
  trial: Trial;
  group: Group;
  /** Where it crosses each axis, from 0 to 1; `null` where the trial has no value. */
  places: (number | null)[];
  /** How strong its color is, from 0 to 1, if it has one of the scale. */
  shade: number | null;
}

/** What the colors say: strong is the end of an objective the study asks for, the highest value to
 * maximize and the lowest to minimize, as in k4opt's figure. It says nothing of the other objectives. */
export interface Scale {
  title: string;
  low: number;
  high: number;
  /** The end the study asks for; none of what is no objective. */
  wanted: "low" | "high" | null;
}

export interface Parallel {
  axes: Axis[];
  /** The trials with a value on any of the axes, whichever are kept. */
  lines: Line[];
  scale: Scale | null;
  /** What has no axis though it was asked for, and why. */
  left: string[];
}

/** So many axes at first: more are read only with difficulty, and can be asked for. */
const FIRST = 8;

/** The axes the lines start with: the objectives, which tell the trials apart, and as many of the
 * parameters as there is room for, those searched first. Parameters stand left of what they lead to. */
export function axesOf(quantities: Quantity[]): string[] {
  const varied = quantities.filter((quantity) => quantity.varies);
  const parameters = varied.filter((quantity) => quantity.kind === "parameter");
  const objectives = varied
    .filter((quantity) => quantity.kind === "objective")
    .slice(0, FIRST - Math.min(2, parameters.length));
  return [...parameters.slice(0, FIRST - objectives.length), ...objectives].map(({ key }) => key);
}

/** What the lines are colored by at first: the first objective, so that where the good trials run
 * shows on every axis. */
export function shadeOf(quantities: Quantity[]): string | null {
  return quantities.find((quantity) => quantity.kind === "objective")?.key ?? null;
}

/** Whether lines say more of a study than two axes do. */
export function hasLines(quantities: Quantity[]): boolean {
  return quantities.filter((quantity) => quantity.varies).length > 2;
}

/** `keys` in the order the axes stand in. */
export function inOrder(quantities: Quantity[], keys: ReadonlySet<string>): string[] {
  const rank = { trial: 0, parameter: 1, objective: 2, measured: 3 };
  return quantities
    .filter((quantity) => keys.has(quantity.key))
    .sort((a, b) => rank[a.kind] - rank[b.kind])
    .map(({ key }) => key);
}

/** The trials of `results` as lines through the axes `keys`, colored by the quantity `color`. */
export function parallelOf(
  results: Results,
  quantities: Quantity[],
  keys: string[],
  color: string | null,
): Parallel {
  const { trials } = results;
  const left: string[] = [];
  const asked = keys.flatMap((key) => {
    const quantity = quantities.find((each) => each.key === key);
    if (!quantity) return [];
    const units = new Set(trials.filter((t) => quantity.value(t) !== null).map(quantity.unit));
    if (units.size <= 1) return [{ quantity, unit: [...units][0] ?? null }];
    left.push(`${quantity.called} has no axis: it is recorded in several units`);
    return [];
  });
  const axes = asked.map(({ quantity, unit }) => axisOf(quantity, unit, trials));

  const shade = quantities.find((quantity) => quantity.key === color) ?? null;
  const isShaded = (trial: Trial) => ["front", "feasible"].includes(groupOf(trial));
  const shaded = shade === null ? [] : trials.filter(isShaded);
  const units = new Set(shaded.filter((t) => shade?.value(t) !== null).map((t) => shade?.unit(t)));
  if (shade !== null && units.size > 1)
    left.push(`No colors by ${shade.called}: it is recorded in several units`);
  const values = shaded.map((trial) => shade?.value(trial)).filter((v) => typeof v === "number");
  if (shade !== null && values.length === 0)
    left.push(`No colors by ${shade.called}: no feasible trial has a value of it`);
  const isColored = shade !== null && units.size <= 1 && values.length > 0;
  const [low, high] = values.reduce(
    ([least, most], value) => [Math.min(least, value), Math.max(most, value)],
    [Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY],
  );
  const wanted =
    shade === null || shade.direction === null
      ? null
      : shade.direction === "minimize"
        ? "low"
        : "high";
  const lines = trials.flatMap((trial): Line[] => {
    const places = asked.map(({ quantity }, at) =>
      placeOf(axes[at] as Axis, quantity.value(trial)),
    );
    if (places.every((place) => place === null)) return [];
    const value = isColored && isShaded(trial) ? shade.value(trial) : null;
    const along = low === high ? 0.5 : (Number(value) - low) / (high - low);
    const strength = typeof value !== "number" ? null : wanted === "low" ? 1 - along : along;
    return [{ trial, group: groupOf(trial), places, shade: strength }];
  });
  return {
    axes,
    lines,
    scale: isColored
      ? { title: titleOf(shade, shownUnit([...units][0] ?? null)), low, high, wanted }
      : null,
    left,
  };
}

function axisOf(quantity: Quantity, unit: string | null, trials: Trial[]): Axis {
  const { key, apart: called, direction } = quantity;
  const way = direction === null ? "" : direction === "maximize" ? "maximize ↑" : "minimize ↓";
  const detail = [unit === null ? "" : `[${unit}]`, way].filter(Boolean).join(" ");
  const values = [...new Set(trials.map(quantity.value))].filter((value) => value !== null);
  if (quantity.isCategorical || values.some((value) => typeof value !== "number")) {
    if (values.every((value) => typeof value === "number")) values.sort((a, b) => a - b);
    const ticks = values.map((value, at) => ({
      at: spread(at, values.length),
      text: exact(value),
    }));
    return { key, called, detail, choices: values, low: 0, high: values.length - 1, ticks };
  }
  const [least, most] = reachOf(quantity, trials) ?? [];
  if (least === undefined || most === undefined) {
    const [only] = values as number[]; // one value for every trial, if any
    const ticks = only === undefined ? [] : [{ at: 0.5, text: number(only) }];
    return { key, called, detail, choices: null, low: only ?? 0, high: only ?? 0, ticks };
  }
  const step = roundStep((most - least) / 5);
  const [from, to] = [Math.floor(clean(least / step)), Math.ceil(clean(most / step))];
  const round = Array.from({ length: to - from + 1 }, (_, at) => clean((from + at) * step));
  const [low, high] = [round[0] ?? least, round.at(-1) ?? most];
  // values so close that no round number parts them are the ends themselves
  const isWhole = low <= least && high >= most && new Set(round).size === round.length;
  const written = isWhole ? round : [least, most];
  const texts = textsOf(written);
  return {
    key,
    called,
    detail,
    choices: null,
    low: written[0] ?? least,
    high: written.at(-1) ?? most,
    ticks: texts.map((text, at) => ({ at: spread(at, texts.length), text })),
  };
}

/** `values` as Studio writes a number, in a few digits, if each is told from the others by them, and
 * in full if not. */
export function textsOf(values: number[]): string[] {
  const short = values.map((value) => number(value));
  const areTold = new Set(short).size === new Set(values).size;
  const areMeant = short.every((text, at) => parsed(text, null) === values[at]);
  return areTold && (areMeant || values.length <= 2) ? short : values.map(exact);
}

const spread = (at: number, count: number) => (count > 1 ? at / (count - 1) : 0.5);

/** The next larger of 1, 2, 5, 10 ... at least `rough`. */
export function roundStep(rough: number): number {
  const power = 10 ** Math.floor(Math.log10(rough));
  return ([1, 2, 5].find((factor) => factor * power >= rough * 0.999) ?? 10) * power;
}

/** `value` without what counting in steps that are no binary fraction leaves at its end. */
export const clean = (value: number) => Number(value.toPrecision(15));

/** Where `value` is on `axis`, from 0 to 1. */
export function placeOf(axis: Axis, value: Scalar | null): number | null {
  if (value === null) return null;
  if (axis.choices) {
    const at = axis.choices.indexOf(value);
    return at < 0 ? null : spread(at, axis.choices.length);
  }
  if (typeof value !== "number") return null;
  return axis.low === axis.high ? 0.5 : (value - axis.low) / (axis.high - axis.low);
}

/** The value at `place` of a scale `height` pixels high: the roundest there is within a pixel, as no
 * hand draws the end of a range more exactly, and it is what is then said of it. */
export function valueAt(axis: Axis, place: number, height: number): number {
  if (axis.high <= axis.low) return axis.low;
  const value = axis.low + place * (axis.high - axis.low);
  const pixel = (axis.high - axis.low) / Math.max(1, height);
  for (let power = Math.ceil(Math.log10(axis.high - axis.low)); ; power -= 1)
    for (const factor of [5, 2, 1]) {
      const step = factor * 10 ** power;
      const round = clean(Math.round(value / step) * step);
      if (Math.abs(round - value) <= pixel) return round;
      // between numbers as close as a computer has them there is no rounder one
      if (step < pixel / 10) return value;
    }
}

/** Where everything is, in pixels. */
export interface Places {
  xs: number[];
  top: number;
  bottom: number;
  width: number;
  height: number;
}

const SIDE = 64; // beside the first and the last axis, for what is written there
const WIDEST = 170; // what is written beside an axis at most
const GAP = 124; // between two axes at least: with more of them, the figure is wider than its place

export function placesOf(axes: Axis[], width: number, height: number): Places {
  const count = axes.length;
  // the first axis has what is written beside it at the edge of the figure, the others between lines
  const longest = Math.max(0, ...(axes[0]?.ticks.map(({ text }) => text.length) ?? []));
  const left = Math.max(SIDE, Math.min(WIDEST, longest * 6.5 + 18));
  const gap = count > 1 ? Math.max(GAP, (width - left - SIDE) / (count - 1)) : 0;
  return {
    xs: Array.from({ length: count }, (_, at) => (count > 1 ? left + at * gap : width / 2)),
    top: 46,
    bottom: Math.max(60, height - 12),
    width: Math.max(width, count > 1 ? left + SIDE + gap * (count - 1) : 0),
    height,
  };
}

/** How wide the title of the axis `index` may be, which stands above its middle: up to the next one, and
 * at the sides no further than the figure reaches. */
export function titleRoom({ xs, width }: Places, index: number): number {
  const x = xs[index] ?? 0;
  const gap = xs.length > 1 ? (xs[1] ?? 0) - (xs[0] ?? 0) : width;
  return Math.min(gap - 12, 2 * x - 8, 2 * (width - x) - 8);
}

/** How wide what is written beside the axis `index` may be: up to what is taken hold of at the one before,
 * or to the side of the figure. */
export function tickRoom({ xs }: Places, index: number): number {
  const x = xs[index] ?? 0;
  return Math.min(WIDEST, index === 0 ? x - 12 : x - (xs[index - 1] ?? 0) - 34);
}

/** Every how many-th of the values beside an axis is written: those there is room for. */
export function everyOf(axis: Axis, { top, bottom }: Places): number {
  return Math.max(1, Math.ceil((axis.ticks.length * 15) / Math.max(bottom - top, 1)));
}

/** How many pixels a canvas has for one of the page: as many as `wanted`, or as a browser allows one
 * so wide. */
export function sharpnessOf(width: number, height: number, wanted: number): number {
  return Math.min(wanted, 16_000 / width, Math.sqrt(16_000_000 / (width * height)));
}

export const heightAt = ({ top, bottom }: Places, place: number) => bottom - place * (bottom - top);

type Point = [x: number, y: number];

/** The way of `line`, piece by piece, broken where the trial has no value; and the values that stand
 * alone between two it has not, through which no line goes. */
export function wayOf({ places }: Line, at: Places): { pieces: Point[][]; alone: Point[] } {
  const pieces: Point[][] = [[]];
  places.forEach((place, axis) => {
    if (place === null) pieces.push([]);
    else pieces.at(-1)?.push([at.xs[axis] ?? 0, heightAt(at, place)]);
  });
  return {
    pieces: pieces.filter((piece) => piece.length > 1),
    alone: pieces.filter((piece) => piece.length === 1).flat(),
  };
}

/** How large the mark of a value that stands alone is. */
export const ALONE = 4;

const NEAR = 8; // pixels above or below a line
const BESIDE = 22; // and beside an axis, where a value may stand alone: as far as a finger takes hold of it

/** How far a point is from the line between two others, which ends at them. */
function farFrom([x, y]: Point, [fromX, fromY]: Point, [toX, toY]: Point): number {
  const [across, up] = [toX - fromX, toY - fromY];
  const along = ((x - fromX) * across + (y - fromY) * up) / (across ** 2 + up ** 2);
  const at = Math.min(1, Math.max(0, along));
  return Math.hypot(x - fromX - at * across, y - fromY - at * up);
}

/** The line nearest to a point, of those kept and the one `selected`, which is outlined and comes first
 * where several run together. The others are found only where none of these is. */
export function nearest(
  { lines }: Parallel,
  at: Places,
  [x, y]: [number, number],
  kept: Kept | null,
  selected?: number,
): Line | null {
  const { xs } = at;
  const [first, last] = [xs[0], xs.at(-1)];
  if (first === undefined || last === undefined) return null;
  if (x < first - BESIDE || x > last + BESIDE) return null;
  // the axes to its left and right: of one axis alone, that one twice
  const after = xs.findIndex((each) => each >= x);
  const right = after < 0 ? xs.length - 1 : Math.min(Math.max(1, after), xs.length - 1);
  const left = Math.max(0, right - 1);
  const [from, to] = [xs[left] ?? first, xs[right] ?? last];
  const found: { line: Line | null; far: number }[] = [true, false].map(() => ({
    line: null,
    far: Number.POSITIVE_INFINITY,
  }));
  for (const line of lines) {
    const { number } = line.trial;
    if (!isSeen(kept, number, selected)) continue;
    const isSelected = number === selected;
    const best = found[kept === null || kept.matching.has(number) || isSelected ? 0 : 1];
    const [a, b] = [line.places[left] ?? null, line.places[right] ?? null];
    let far: number;
    if (a !== null && b !== null && to > from) {
      far = farFrom([x, y], [from, heightAt(at, a)], [to, heightAt(at, b)]);
      if (far > NEAR) continue;
    } else {
      // the end of a line that stops here, or a value that stands alone. That is found from further
      // away, as a finger is wider than its mark; but the nearest is found, so that a line under the
      // pointer comes first
      const [value, axis] = a !== null ? [a, left] : [b, right];
      if (value === null) continue;
      far = Math.hypot(x - (xs[axis] ?? 0), heightAt(at, value) - y);
      const isAlone = [axis - 1, axis + 1].every(
        (beside) => (line.places[beside] ?? null) === null,
      );
      if (far > (isAlone ? BESIDE : NEAR)) continue;
    }
    if (best && (far < best.far || (far === best.far && isSelected)))
      Object.assign(best, { line, far });
  }
  return found[0]?.line ?? found[1]?.line ?? null;
}

/** Whether `line` has a value that stands alone within reach of a point: a mark on an axis. */
export function isMarkAt(line: Line, at: Places, [x, y]: [number, number]): boolean {
  return wayOf(line, at).alone.some(
    ([across, up]) => Math.abs(across - x) <= BESIDE && Math.abs(up - y) <= NEAR,
  );
}

/** What there is to say of the lines beside them. */
export function notesOf(results: Results, parallel: Parallel, kept: Kept | null): string[] {
  const asked = results.trials.filter((t) => kept === null || kept.matching.has(t.number));
  const missing = missingOf(
    asked,
    parallel.lines.map((line) => line.trial),
  );
  return [...parallel.left, ...(missing === null ? [] : [missing])];
}

type Color = (name: string) => string;

/** How the lines of a group are told apart: never by their color alone. */
export const STROKES: Record<Group, { width: number; dash: number[] }> = {
  front: { width: 2, dash: [] },
  feasible: { width: 1.25, dash: [] },
  infeasible: { width: 1.25, dash: [7, 4] },
  none: { width: 1.25, dash: [2, 3] },
};

/** The groups of the lines that are drawn, in the order of the key. */
export function groupsOf({ lines }: Parallel, kept: Kept | null): Group[] {
  const { faint, strong } = parted(lines, kept);
  const drawn = new Set([...faint, ...strong].map((line) => line.group));
  return (Object.keys(GROUPS) as Group[]).filter((group) => drawn.has(group));
}

/** How opaque each of so many lines is. */
export const strengthOf = (lines: number) => Math.max(0.15, Math.min(0.9, 5 / Math.sqrt(lines)));

/** And each of so many that are left out: never near as much as one that is kept. */
export const faintOf = (lines: number) => Math.min(FAINT, 0.4 * strengthOf(lines));

const STEPS = 24;
const MANY = 500;

/** The color at `place` of the scale, from 0 to 1. */
export const shadeAt = (place: number, color: Color) => `rgb(${mixedAt(place, color).join(", ")})`;

/** Its red, green and blue, each from 0 to 255. */
export function mixedAt(place: number, color: Color): number[] {
  const along = Math.min(Math.max(place, 0), 1) * 5;
  const at = Math.min(Math.floor(along), 4);
  const [from, to] = [at + 1, at + 2].map((step) => {
    const hex = color(`ramp-${step}`);
    return [1, 3, 5].map((start) => Number.parseInt(hex.slice(start, start + 2), 16));
  });
  return (from ?? []).map((part, each) =>
    Math.round(part + (along - at) * ((to?.[each] ?? 0) - part)),
  );
}

/** Paint `lines` in the colors of the page: many of them paler, so that where they run together shows. */
export function paint(
  context: CanvasRenderingContext2D,
  lines: Line[],
  at: Places,
  color: Color,
  isFaint: boolean,
): void {
  const alike = new Map<string, Line[]>();
  for (const line of lines) {
    const shade = line.shade === null ? "" : Math.round(line.shade * STEPS);
    const key = `${line.group}/${shade}`;
    const held = alike.get(key);
    if (held) held.push(line);
    else alike.set(key, [line]);
  }
  context.save();
  context.lineJoin = "round";
  // a line as thin as the screen has them is painted many times faster than a wider one: of so many,
  // none is told from the others by its width
  const fronts = lines.filter((line) => line.group === "front").length;
  const thin = lines.length > MANY ? 1 / context.getTransform().a : null;
  const strength = strengthOf(lines.length);
  const order = ["none", "infeasible", "feasible", "front"];
  const groups = [...alike.values()].sort(
    ([a], [b]) => order.indexOf(a?.group ?? "") - order.indexOf(b?.group ?? ""),
  );
  for (const group of groups) {
    const [first] = group;
    if (!first) continue;
    const { width, dash } = STROKES[first.group];
    // but the front, as long as it is small enough to stand out
    const standsOut = first.group === "front" && fronts <= MANY / 5;
    context.lineWidth = standsOut ? width : (thin ?? width);
    context.setLineDash(dash);
    context.globalAlpha = isFaint ? faintOf(lines.length) : first.group === "front" ? 1 : strength;
    context.strokeStyle =
      first.shade === null
        ? color(GROUPS[first.group].color)
        : shadeAt(Math.round(first.shade * STEPS) / STEPS, color);
    // a hundred at once: as one path they would not show through each other, one by one take long
    const ways = group.map((line) => wayOf(line, at));
    for (let start = 0; start < ways.length; start += 100) {
      context.beginPath();
      for (const { pieces } of ways.slice(start, start + 100))
        for (const piece of pieces)
          piece.forEach(([x, y], point) => {
            if (point === 0) context.moveTo(x, y);
            else context.lineTo(x, y);
          });
      context.stroke();
    }
    // the open mark of a trial without a result, as beside the other trials (draw.ts)
    const alone = ways.flatMap((way) => way.alone);
    if (alone.length === 0) continue;
    context.setLineDash([]);
    context.lineWidth = 1.5;
    context.beginPath();
    for (const [x, y] of alone) {
      context.moveTo(x + ALONE, y);
      context.arc(x, y, ALONE, 0, 2 * Math.PI);
    }
    context.stroke();
  }
  context.restore();
}

/** `lines` as they are kept: those left out, if they are to be seen, and the others. */
export function parted(lines: Line[], kept: Kept | null): { faint: Line[]; strong: Line[] } {
  if (kept === null) return { faint: [], strong: lines };
  const matches = (line: Line) => kept.matching.has(line.trial.number);
  return {
    faint: kept.showsExcluded ? lines.filter((line) => !matches(line)) : [],
    strong: lines.filter(matches),
  };
}
