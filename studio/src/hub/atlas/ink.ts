// The colors of the map, from styles/atlas.css, and the marks drawn in them.

import type { Kind } from "../read";

export const FONT = '"Inter Variable", ui-sans-serif, system-ui, sans-serif';
const NAMES = ["bg", "text", "soft", "muted", "quiet", "shadow", "paper"] as const;
const KIND_NAMES: Kind[] = ["study", "problem", "samples", "evaluator"];

export type Ink = Record<(typeof NAMES)[number] | Kind, string> & {
  isDark: boolean;
  /** The colors of the detectors. */
  tones: string[];
  /** What a mark casts on paper. */
  shade: HTMLCanvasElement;
  /** A soft light in the color of each kind. */
  glows: Record<Kind, HTMLCanvasElement>;
};

/** `color`, written `#rrggbb` or `#rgb`, let through by `share`. */
export const alpha = (color: string, share: number) => `rgba(${rgb(color).join(",")},${share})`;
export function rgb(color: string) {
  const all = color.length === 4 ? color.replace(/[^#]/g, "$&$&") : color; // the build shortens it
  return [1, 3, 5].map((i) => Number.parseInt(all.slice(i, i + 2), 16)) as [number, number, number];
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
    shade: shade(read("shadow")),
    tones: [0, 1, 2, 3, 4].map((i) => read(`tone-${i}`)),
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
export function drawMark(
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
  if (!ink.isDark) {
    // it lies on the paper, with a white rim
    g.drawImage(ink.shade, x - r * 1.75, y - r * 1.75 + r * 0.28 + 0.5, r * 3.5, r * 3.5);
    disc(r + Math.min(2, 0.5 + r * 0.12), ink.paper);
  }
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
