// The soft area around the entries of a detector: where they are dense enough.

import { smooth } from "./camera";
import { type Ink, rgb, sheet, toneOf } from "./ink";
import type { Network } from "./network";
import type { Area, Plan, Point } from "./places";

/** From this density on, a place is seen as within the area. */
export const EDGE = 0.34;

const REACH = { few: 92, some: 80, many: 50 };

/** How dense the entries of `area` are, on a grid that begins at `x`, `y`; of those that are there. */
export function densityOf(
  { keys }: Area,
  { places }: Plan,
  { size }: Network,
  isThere: (key: string) => boolean = () => true,
) {
  const own = new Set(keys);
  const reach = REACH[size];
  const margin = reach * 3;
  const mine = keys.flatMap((key) => places.get(key) ?? []);
  const xs = mine.map(({ x }) => x);
  const ys = mine.map(({ y }) => y);
  const [x, y] = [Math.min(...xs) - margin, Math.min(...ys) - margin];
  const [right, bottom] = [Math.max(...xs) + margin, Math.max(...ys) + margin];
  const cell = Math.max(6, (right - x) / 260);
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
    if (!own.has(key) && isThere(key) && at.x > x && at.x < right && at.y > y && at.y < bottom)
      add(at, -1.7, reach * 0.62);
  return { x, y, cell, columns, rows, values };
}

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

/** Tells the pictures of an area on different days apart. */
export const cloudId = ({ keys }: Area, there: ReadonlySet<string>) =>
  `${keys.filter((key) => there.has(key)).length}/${there.size}`;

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
  const color = rgb(toneOf(ink, area.tone));
  const { isDark } = ink;
  values.forEach((value, i) => {
    const within = smooth(EDGE, 0.56, value);
    const edge = within * (1 - smooth(0.56, 0.95, value));
    const deep = smooth(0.8, 3.2, value);
    const share =
      within * 0.1 +
      edge * (isDark ? 0.13 : 0.12) +
      deep * (isDark ? 0.09 : 0.05) +
      (isDark ? 0.05 * smooth(0.02, 0.4, value) : 0);
    data.data.set([...color, 255 * share * (area.tone === null ? 0.45 : 1)], i * 4);
  });
  g.putImageData(data, 0, 0);
  const seen = area.keys.filter(isThere);
  const title = titleOf(seen.length > 0 ? { ...area, keys: seen } : area, plan, network);
  const size = { w: columns * cell, h: rows * cell };
  return {
    area,
    image,
    x,
    y,
    ...size,
    title,
    id: cloudId(area, there),
    isEmpty: seen.length === 0,
  };
}

/** Close above the entries of an area, where no other entry is. */
function titleOf({ name, keys }: Area, { places }: Plan, { size }: Network): Point {
  const points = keys.flatMap((key) => places.get(key) ?? []);
  const middle = points.reduce((sum, { x }) => sum + x, 0) / points.length;
  const top = Math.min(...points.map(({ y }) => y)) - REACH[size] * 1.35;
  const wide = name.length * (size === "many" ? 11 : 6) + 30;
  const isFree = (at: Point) =>
    [...places.values()].every(
      ({ x, y }) => Math.abs(x - at.x) > wide || y > at.y + 40 || y < at.y - 55,
    );
  for (let up = 0; up < 5; up++)
    for (const side of [0, -1, 1, -2, 2]) {
      const at = { x: middle + side * 60, y: top - up * 30 };
      if (isFree(at)) return at;
    }
  return { x: middle, y: top };
}
