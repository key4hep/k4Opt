// What an area is made of: gas that is lit from within in the dark, land in relief on paper. Its height
// is the density of its entries with some chance to it, and the light comes from the upper left.

import { clamp, mix, smooth } from "./camera";
import { rgb, sheet } from "./ink";
import { hash } from "./network";

const SIDE = 256; // of the tile of chance, which fits to itself on all sides
let tile: Float32Array | null = null;

/** Clouds from chance, 0 to 1: some large, ever smaller ones on them, and drawn out by others. */
function chance(): Float32Array {
  if (tile) return tile;
  const layer = (name: string, most: number) => {
    const all = new Float32Array(SIDE * SIDE);
    for (let count = 4, weight = 0.5; count <= most; count *= 2, weight *= 0.42) {
      const knots = Float32Array.from({ length: count * count }, (_, i) =>
        hash(`${name}${count}/${i}`),
      );
      const scale = count / SIDE;
      /** Halts at each knot, so that none is a corner. */
      const soft = (value: number) => (value | 0) + smooth(0, 1, value % 1);
      for (let at = 0; at < all.length; at++) {
        const [x, y] = [soft((at % SIDE) * scale), soft(((at / SIDE) | 0) * scale)];
        all[at] = (all[at] ?? 0) + weight * sample(knots, count, x, y, count);
      }
    }
    return all;
  };
  const [base, right, down] = [layer("a", 64), layer("b", 8), layer("c", 8)];
  tile = base.map((_, at) => {
    const i = (at % SIDE) + 90 * ((right[at] ?? 0) - 0.5);
    const j = ((at / SIDE) | 0) + 90 * ((down[at] ?? 0) - 0.5);
    return sample(base, SIDE, i + SIDE, j + SIDE, SIDE);
  });
  return tile;
}

/** `values`, a grid as wide as `columns`, between its points; it repeats after `period`. */
function sample(values: Float32Array, columns: number, x: number, y: number, period = 1 << 30) {
  const i = x | 0;
  const j = y | 0;
  const s = x - i;
  const t = y - j;
  const left = i % period;
  const right = (i + 1) % period;
  const upper = (j % period) * columns;
  const lower = ((j + 1) % period) * columns;
  const a = values[upper + left] ?? 0;
  const b = values[upper + right] ?? 0;
  const c = values[lower + left] ?? 0;
  const d = values[lower + right] ?? 0;
  return (a + (b - a) * s) * (1 - t) + (c + (d - c) * s) * t;
}

type Color = [number, number, number];
const WARM: Color = [255, 253, 246];
const blend = (from: Color, to: Color, share: number): Color => [
  mix(from[0], to[0], share),
  mix(from[1], to[1], share),
  mix(from[2], to[2], share),
];

interface Ground {
  /** How dense the entries are, on a grid; one step of it is `cell` of the map. */
  values: Float32Array;
  columns: number;
  rows: number;
  cell: number;
  /** How far an entry reaches. */
  reach: number;
  /** The density at the border. */
  edge: number;
  color: string;
  cast: string;
  isDark: boolean;
  /** What is not used yet is no land: it has no relief. */
  isFlat: boolean;
  /** It is soon replaced: without the finest detail. */
  isBrief: boolean;
}

/** Light and shade of an area; on paper, they lie on its color. */
export function reliefOf(ground: Ground): HTMLCanvasElement {
  const { values, columns, rows, cell, reach, edge, isDark } = ground;
  const fine = ground.isBrief ? 1 : clamp(Math.round(420 / Math.max(columns, rows)), 1, 3);
  const [wide, high] = [columns * fine, rows * fine];
  const [image, g] = sheet(wide, high);
  if (ground.isFlat && !isDark) return image;
  const data = g.createImageData(wide, high);
  const pixels = data.data;
  const clouds = chance();
  const step = cell / fine;
  const grain = (SIDE / (reach * 9)) * step;
  const dense = new Float32Array(wide * high);
  const gas = new Float32Array(wide * high);
  const height = new Float32Array(wide * high);
  for (let j = 0; j < high; j++)
    for (let i = 0; i < wide; i++) {
      const at = j * wide + i;
      const value = sample(values, columns, i / fine, j / fine);
      if (value < 0.01) continue;
      const cloud = sample(clouds, SIDE, i * grain, j * grain, SIDE);
      dense[at] = value;
      gas[at] = cloud;
      height[at] = (2.3 * value) / (value + 1.6) + cloud * 1.5 * smooth(edge * 0.8, 1.1, value);
    }

  const tone = rgb(ground.color);
  const gray = (tone[0] + tone[1] + tone[2]) / 3;
  const pure = tone.map((value) => clamp(gray + (value - gray) * 1.45, 0, 255)) as Color;
  const cast = rgb(ground.cast);
  // as painters of maps do it: shade is cool, light is warm
  const shade = blend(tone, cast, 0.45);
  const deep = blend(pure, [56, 74, 190], 0.55);
  const bright = blend(pure, [255, 244, 236], 0.42);
  const glows = Array.from({ length: 65 }, (_, i) =>
    i < 26 ? blend(deep, pure, i / 26) : blend(pure, bright, (i - 26) / 38),
  );
  const slope = (0.7 * reach) / (2 * step);
  const away = Math.round((0.16 * reach) / step) * (wide + 1); // its shadow falls so far
  // where names stand on it, the gas is thinner
  const most = ground.isFlat ? 102 : isDark && reach > 60 ? 205 : 255;
  for (let j = 1; j < high - 1; j++)
    for (let i = 1; i < wide - 1; i++) {
      const at = j * wide + i;
      const value = dense[at] ?? 0;
      const above = isDark ? 0 : (dense[at - away] ?? 0);
      if (value === 0 && above === 0) continue;
      const east = (height[at + 1] ?? 0) - (height[at - 1] ?? 0);
      const south = (height[at + wide] ?? 0) - (height[at - wide] ?? 0);
      const lit = slope * (east + south);
      const within = smooth(edge * 0.97, edge * 1.06, value);
      let color = cast;
      let share: number;
      if (isDark) {
        const cloud = smooth(0.28, 0.7, gas[at] ?? 0);
        const light = clamp(0.5 + lit * 0.4, 0, 1);
        const rim = 1 - smooth(edge, edge * 2.4, value);
        const glow = cloud * light;
        color = glows[Math.round(glow * 64)] ?? pure;
        share =
          0.1 * smooth(0.01, edge, value) +
          within * (0.08 + 0.15 * cloud + 0.13 * glow + rim * (0.05 + 0.26 * light * light));
      } else if (within < 0.5)
        share = 0.3 * smooth(edge * 0.35, edge * 1.5, above) * (1 - 2 * within);
      else {
        color = lit > 0 ? WARM : shade;
        // never as deep as to hide a name
        share = ((lit > 0 ? 0.8 : 0.4) * Math.abs(lit) * (2 * within - 1)) / (0.9 + Math.abs(lit));
      }
      const to = at * 4;
      pixels[to] = color[0];
      pixels[to + 1] = color[1];
      pixels[to + 2] = color[2];
      pixels[to + 3] = most * share + ((i * 7 + j * 13) % 5) * 0.2; // no steps in faint light
    }
  g.putImageData(data, 0, 0);
  return image;
}
