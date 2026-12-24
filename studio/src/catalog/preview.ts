// The small plot of a study in the catalog, as `k4opt/publication/preview.py` writes it: what is
// plotted, and which trials are best, is decided there.

import type { Scalar } from "../results/format";
import { fields, finite, list, optional, ReadError, scalar, text } from "../results/read";

const KINDS = ["front", "parameter", "progress", "dots", "strips"] as const;
const DIGITS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";

export type Direction = "minimize" | "maximize";

export interface Axis {
  title: string;
  unit: string | null;
  /** Which way is better; `null` for a parameter or the number of the trial. */
  direction: Direction | null;
  /** The values at its two ends, or the choices that have a column each. */
  ends: readonly [low: number, high: number] | null;
  choices: Scalar[] | null;
}

/** The positions of the trials on the front (or the best), the other feasible and the infeasible ones,
 * as they are written: `positions` reads them. */
export type Marks = Record<"front" | "feasible" | "infeasible", string>;

export interface Preview {
  kind: (typeof KINDS)[number];
  axes: Axis[];
  /** Of all axes together, or for `strips` of each by itself. */
  points: Marks[];
  /** The best so far, each time it changed. */
  line: string | null;
  /** How many trials are on the front, and how many infeasible ones lie beyond the axes. */
  front: number;
  outside: number;
}

export function readPreview(value: unknown, where: string): Preview {
  const held = fields(value, where);
  const kind = KINDS.find((each) => each === held.kind);
  const axes = list(held.axes, `${where}'s axes`).map((axis) => readAxis(axis, `${where}'s axis`));
  const points = list(held.points, `${where}'s points`).map((each): Marks => {
    const marks = fields(each, `${where}'s points`);
    const read = (of: string) => text(marks[of], `${where}'s ${of} points`);
    return { front: read("front"), feasible: read("feasible"), infeasible: read("infeasible") };
  });
  const isDrawn =
    axes.length === (kind === "strips" ? points.length : kind === "dots" ? 1 : 2) &&
    points.length === (kind === "strips" ? axes.length : 1);
  if (kind === undefined || !isDrawn)
    throw new ReadError(`${where} is of a kind Studio does not draw`);
  return {
    kind,
    axes,
    points,
    line: optional(held.line, `${where}'s line`, text),
    front: finite(held.front, `${where}'s front`),
    outside: finite(held.outside, `${where}'s outside`),
  };
}

function readAxis(value: unknown, where: string): Axis {
  const held = fields(value, where);
  const direction = held.direction ?? null;
  const ends = optional(held.ends, where, list)?.map((end) => finite(end, where));
  if (direction !== null && direction !== "minimize" && direction !== "maximize")
    throw new ReadError(`${where} has no direction Studio knows`);
  return {
    title: text(held.title, where),
    unit: optional(held.unit, where, text),
    direction,
    ends: ends?.[0] === undefined || ends[1] === undefined ? null : [ends[0], ends[1]],
    choices: optional(held.choices, where, list)?.map((each) => scalar(each, where)) ?? null,
  };
}

/** Where the marks `written` are, each by its place on every one of `axes` axes, 0 to 1: two digits to
 * the base 64 for each. */
export function positions(written: string, axes: number): number[][] {
  const found: number[][] = [];
  for (let at = 0; at + 2 * axes <= written.length; at += 2 * axes)
    found.push(
      Array.from({ length: axes }, (_, axis) => {
        const [high = "", low = ""] = [written[at + 2 * axis], written[at + 2 * axis + 1]];
        return (DIGITS.indexOf(high) * 64 + DIGITS.indexOf(low)) / 4095;
      }),
    );
  return found;
}
