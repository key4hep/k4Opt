// The colors of the map, from styles/atlas.css, and the marks drawn in them.

import type { Kind } from "../read";
import { smooth } from "./camera";

export const FONT = '"Inter Variable", ui-sans-serif, system-ui, sans-serif';
const NAMES = ["bg", "text", "soft", "muted", "quiet", "cast", "paper"] as const;
const KIND_NAMES: Kind[] = ["study", "problem", "samples", "evaluator"];

export type Ink = Record<(typeof NAMES)[number] | Kind, string> & {
  isDark: boolean;
  /** The colors of the detectors. */
  tones: string[];
  /** What a mark casts on paper. */
  shade: HTMLCanvasElement;
  /** A soft light in the color of each kind. */
  glows: Record<Kind, HTMLCanvasElement>;
  /** The marks drawn so far, by kind and size. */
  marks: Map<string, HTMLCanvasElement>;
};

/** `color`, written `#rrggbb` or `#rgb`, let through by `share`. */
export const alpha = (color: string, share: number) => `rgba(${rgb(color).join(",")},${share})`;
export function rgb(color: string) {
  const all = color.length === 4 ? color.replace(/[^#]/g, "$&$&") : color; // the build shortens it
  return [1, 3, 5].map((i) => Number.parseInt(all.slice(i, i + 2), 16)) as [number, number, number];
}

/** `color` on its way to `other`, written `#rrggbb`. */
export function mixed(color: string, other: string, share: number) {
  const [from, to] = [rgb(color), rgb(other)];
  const two = (value: number) => Math.round(value).toString(16).padStart(2, "0");
  return `#${from.map((value, i) => two(value + ((to[i] ?? 0) - value) * share)).join("")}`;
}

export function inkOf(element: HTMLElement): Ink {
  const css = getComputedStyle(element);
  const read = (name: string) => css.getPropertyValue(`--${name}`).trim();
  const kinds = Object.fromEntries(KIND_NAMES.map((kind) => [kind, read(kind)])) as Record<
    Kind,
    string
  >;
  return {
    ...(Object.fromEntries(NAMES.map((name) => [name, read(name)])) as Record<
      (typeof NAMES)[number],
      string
    >),
    ...kinds,
    isDark: css.colorScheme === "dark",
    shade: shade(read("cast")),
    tones: [0, 1, 2, 3, 4].map((i) => read(`tone-${i}`)),
    marks: new Map(),
    glows: Object.fromEntries(KIND_NAMES.map((kind) => [kind, glow(kinds[kind])])) as Ink["glows"],
  };
}

export const toneOf = ({ tones, quiet }: Ink, tone: number | null) =>
  (tone === null ? undefined : tones[tone]) ?? quiet;

export function sheet(width: number, height: number) {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  return [canvas, canvas.getContext("2d") as CanvasRenderingContext2D] as const;
}

function glow(color: string): HTMLCanvasElement {
  const [canvas, g] = sheet(128, 128);
  const light = g.createRadialGradient(64, 64, 0, 64, 64, 64);
  light.addColorStop(0, alpha(color, 0.6));
  light.addColorStop(0.18, alpha(color, 0.34));
  light.addColorStop(0.45, alpha(color, 0.1));
  light.addColorStop(1, alpha(color, 0));
  g.fillStyle = light;
  g.fillRect(0, 0, 128, 128);
  return canvas;
}

function shade(color: string): HTMLCanvasElement {
  const [canvas, g] = sheet(64, 64);
  const dark = g.createRadialGradient(32, 32, 12, 32, 32, 32);
  dark.addColorStop(0, alpha(color, 0.42));
  dark.addColorStop(0.5, alpha(color, 0.14));
  dark.addColorStop(1, alpha(color, 0));
  g.fillStyle = dark;
  g.fillRect(0, 0, 64, 64);
  return canvas;
}

/** A disc, a ring, a target or a donut: the kinds differ without their colors, too. `KindMark` draws
 * the same ones for the page. */
function flatMark(
  g: CanvasRenderingContext2D,
  ink: Ink,
  kind: Kind,
  x: number,
  y: number,
  r: number,
) {
  const circle = (radius: number) => {
    g.beginPath();
    g.arc(x, y, radius, 0, 2 * Math.PI);
  };
  const disc = (radius: number, color: string) => {
    circle(radius);
    g.fillStyle = color;
    g.fill();
  };
  const ring = (radius: number, width: number) => {
    circle(radius);
    g.lineWidth = width;
    g.strokeStyle = ink[kind];
    g.stroke();
  };
  if (!ink.isDark) disc(r + Math.min(2, 0.5 + r * 0.12), ink.paper); // a white rim
  if (kind === "study") return disc(r * 0.88, ink.study);
  if (r < 3.2 && kind !== "problem") return disc(r * 0.9, ink[kind]);
  disc(r * 0.9, ink.isDark ? ink.bg : ink.paper);
  if (kind === "problem") ring(r * 0.8, Math.max(1.1, r * 0.28));
  else if (kind === "evaluator") ring(r * 0.66, r * 0.58);
  else {
    disc(r * 0.52, ink.samples);
    ring(r * 0.92, Math.max(1, r * 0.14));
  }
}

/** A mark in the light that comes from the upper left, as all on the map: like glass in the dark, on
 * paper like a pin with its shadow. */
export function drawMark(
  g: CanvasRenderingContext2D,
  ink: Ink,
  kind: Kind,
  x: number,
  y: number,
  r: number,
) {
  const size = Math.max(2, Math.round(r * 4) / 4);
  const half = Math.ceil(size * 2.1 + 3);
  const id = `${kind}${size}`;
  let image = ink.marks.get(id);
  if (!image) {
    const [canvas, on] = sheet(4 * half, 4 * half); // for sharp screens
    on.scale(2, 2);
    on.translate(half, half);
    flatMark(on, ink, kind, 0, 0, size);
    on.globalCompositeOperation = "source-atop";
    // a slope of light, hardly any on a small one: that has to be bright and clear
    const share = smooth(3, 9, size);
    const light = on.createLinearGradient(-size * 0.7, -size * 0.7, size * 0.7, size * 0.7);
    light.addColorStop(0, `rgba(255,255,255,${share * (ink.isDark ? 0.42 : 0.3)})`);
    light.addColorStop(0.5, "rgba(255,255,255,0)");
    light.addColorStop(0.51, alpha(ink.cast, 0));
    light.addColorStop(1, alpha(ink.cast, share * (ink.isDark ? 0.34 : 0.22)));
    on.fillStyle = light;
    on.fillRect(-half, -half, 2 * half, 2 * half);
    if (!ink.isDark) {
      on.globalCompositeOperation = "destination-over";
      const wide = size * 1.8;
      on.drawImage(ink.shade, size * 0.22 - wide, size * 0.34 + 0.5 - wide, 2 * wide, 2 * wide);
    }
    image = canvas;
    ink.marks.set(id, image);
  }
  const wide = half * (r / size);
  g.drawImage(image, x - wide, y - wide, 2 * wide, 2 * wide);
}
