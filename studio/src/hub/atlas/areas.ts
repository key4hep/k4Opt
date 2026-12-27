// The soft area around the entries of a detector: where they are dense enough.

import { clamp, smooth } from "./camera";
import { type Ink, rgb, sheet } from "./ink";
import type { Network } from "./network";
import type { Area, Plan, Point } from "./places";

/** From this density on, a place is seen as within the area. */
export const EDGE = 0.34;

const REACH = { few: 92, some: 80, many: 50 };

/** What the entries of `area` reach. */
function boxOf({ keys }: Area, { places }: Plan, { size }: Network) {
  const margin = REACH[size] * 3;
  const mine = keys.flatMap((key) => places.get(key) ?? []);
  const xs = mine.map(({ x }) => x);
  const ys = mine.map(({ y }) => y);
  const [x, y] = [Math.min(...xs) - margin, Math.min(...ys) - margin];
  const [right, bottom] = [Math.max(...xs) + margin, Math.max(...ys) + margin];
  const isWithin = (at: Point) => at.x > x && at.x < right && at.y > y && at.y < bottom;
  return { x, y, right, bottom, margin, isWithin };
}

/** How dense the entries of `area` are, on a grid that begins at `x`, `y`; of those that are there. */
export function densityOf(
  area: Area,
  plan: Plan,
  network: Network,
  isThere: (key: string) => boolean = () => true,
) {
  const { keys } = area;
  const { places } = plan;
  const own = new Set(keys);
  const reach = REACH[network.size];
  const { x, y, right, bottom, margin, isWithin } = boxOf(area, plan, network);
  const cell = Math.max(6, (right - x) / 260, (bottom - y) / 260);
  const columns = Math.ceil((right - x) / cell);
  const rows = Math.ceil((bottom - y) / cell);
  const values = new Float32Array(columns * rows);
  const add = (at: Point, weight: number, spread: number) => {
    const [cx, cy] = [(at.x - x) / cell, (at.y - y) / cell];
    const far = margin / cell;
    const scale = (cell * cell) / (2 * spread * spread);
    for (let j = Math.max(0, Math.floor(cy - far)); j < Math.min(rows, cy + far); j++)
      for (let i = Math.max(0, Math.floor(cx - far)); i < Math.min(columns, cx + far); i++) {
        const at = j * columns + i;
        const by = weight * Math.exp(-((i - cx) ** 2 + (j - cy) ** 2) * scale);
        values[at] = (values[at] ?? 0) + by;
      }
  };
  for (const key of keys) {
    const at = isThere(key) ? places.get(key) : undefined;
    if (at) add(at, 1, reach);
  }
  // the others push the border away, so that no area seems to hold them
  for (const [key, at] of places)
    if (!own.has(key) && isThere(key) && isWithin(at)) add(at, -1.7, reach * 0.62);
  return { x, y, cell, columns, rows, values };
}

/** How strong an area shines on paper: all of it, its rim, its middle, and around it. */
const LIGHT = [0.07, 0.15, 0.05, 0.11] as const;

/** An area as a picture at its place, and the place of its name: close above its entries. */
export interface Cloud {
  area: Area;
  image: HTMLCanvasElement;
  x: number;
  y: number;
  w: number;
  h: number;
  title: Point;
  /** Those of its entries that are there, and of all others: another picture is for others. */
  id: string;
  isEmpty: boolean;
}

/** Tells the pictures of an area on different days apart: by the entries that shape it. */
export function cloudId(area: Area, plan: Plan, network: Network, there: ReadonlySet<string>) {
  // before the first of its own is there, no other shapes it
  if (!area.keys.some((key) => there.has(key))) return "";
  const { isWithin } = boxOf(area, plan, network);
  return [...plan.places]
    .flatMap(([key, at]) => (there.has(key) && isWithin(at) ? key : []))
    .join();
}

export function cloudOf(
  area: Area,
  plan: Plan,
  network: Network,
  ink: Ink,
  there: ReadonlySet<string>,
): Cloud {
  const isThere = (key: string) => there.has(key);
  const { x, y, cell, columns, rows, values } = densityOf(area, plan, network, isThere);
  const [image, g] = sheet(columns, rows);
  const data = g.createImageData(columns, rows);
  const { isDark } = ink;
  const color = rgb((area.tone === null ? undefined : ink.auras[area.tone]) ?? ink.quiet);
  // light on paper needs more color than light in the dark
  const [all, rim, core, around] = isDark ? [0.1, 0.13, 0.09, 0.05] : LIGHT;
  values.forEach((value, i) => {
    const within = smooth(EDGE, 0.56, value);
    const edge = within * (1 - smooth(0.56, 0.95, value));
    const deep = smooth(0.8, 3.2, value);
    const share = within * all + edge * rim + deep * core + around * smooth(0.02, 0.4, value);
    data.data.set([...color, 255 * share * (area.tone !== null ? 1 : isDark ? 0.45 : 0.3)], i * 4);
  });
  g.putImageData(data, 0, 0);
  const seen = area.keys.filter(isThere);
  /** The upper border of the area between two places. */
  const topOf = (from: number, to: number) => {
    const [first, last] = [from, to].map((at) =>
      clamp(Math.round((at - x) / cell), 0, columns - 1),
    );
    const at = values.findIndex(
      (value, i) => value > EDGE && i % columns >= (first ?? 0) && i % columns <= (last ?? 0),
    );
    return at < 0 ? null : y + Math.floor(at / columns) * cell;
  };
  return {
    area,
    image,
    x,
    y,
    w: columns * cell,
    h: rows * cell,
    title: titleOf(seen.length > 0 ? { ...area, keys: seen } : area, plan, network, topOf),
    id: cloudId(area, plan, network, there),
    isEmpty: seen.length === 0,
  };
}

/** Close above the border of an area, where no other entry is. */
function titleOf(
  { name, keys }: Area,
  { places }: Plan,
  { size }: Network,
  topOf: (from: number, to: number) => number | null,
): Point {
  const points = keys.flatMap((key) => places.get(key) ?? []);
  const middle = points.reduce((sum, { x }) => sum + x, 0) / points.length;
  const top = Math.min(...points.map(({ y }) => y)) - REACH[size] * 1.35;
  const wide = name.length * (size === "many" ? 11 : 6) + 30;
  const isFree = (at: Point) =>
    [...places.values()].every(
      ({ x, y }) => Math.abs(x - at.x) > wide || y > at.y + 40 || y < at.y - 55,
    );
  for (let up = 0; up < 5; up++)
    for (const side of [0, -1, 1, -2, 2, -3, 3]) {
      const x = middle + side * 60;
      const border = topOf(x - wide, x + wide);
      if (border === null) continue;
      const at = { x, y: border - (size === "few" ? 10 : 20) - up * 30 };
      if (isFree(at)) return at;
    }
  return { x: middle, y: top };
}
