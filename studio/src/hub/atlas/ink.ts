// The colors of the map, from styles/atlas.css, and the marks drawn in them.

import type { Kind } from "../read";

export const FONT = '"Inter Variable", ui-sans-serif, system-ui, sans-serif';
const NAMES = ["bg", "text", "soft", "muted", "quiet", "cast", "paper"] as const;
const KIND_NAMES: Kind[] = ["study", "problem", "samples", "evaluator"];

export type Ink = Record<(typeof NAMES)[number] | Kind, string> & {
  isDark: boolean;
  /** What the middle of a mark has: a tone of its color. */
  cores: Record<Kind, string>;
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

/** `color`, with a `share` of another one. */
function toward(other: string, color: string, share: number) {
  const [a, b] = [rgb(color), rgb(other)];
  return `rgb(${a.map((each, i) => Math.round(each + ((b[i] ?? 0) - each) * share)).join(",")})`;
}

export function inkOf(element: HTMLElement): Ink {
  const css = getComputedStyle(element);
  const read = (name: string) => css.getPropertyValue(`--${name}`).trim();
  const kinds = Object.fromEntries(KIND_NAMES.map((kind) => [kind, read(kind)])) as Record<
    Kind,
    string
  >;
  // not `color-scheme`, which high contrast changes
  const isDark = document.documentElement.dataset.theme === "dark";
  const gap = (kind: Kind) =>
    toward(isDark ? "#000000" : "#ffffff", kinds[kind], isDark ? 0.6 : 0.75);
  return {
    ...(Object.fromEntries(NAMES.map((name) => [name, read(name)])) as Record<
      (typeof NAMES)[number],
      string
    >),
    ...kinds,
    isDark,
    cores: {
      study: kinds.study,
      problem: toward("#ffffff", kinds.problem, isDark ? 0.75 : 0.7),
      samples: gap("samples"),
      evaluator: gap("evaluator"),
    },
    shade: shade(read("cast")),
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

/** How much of a mark its middle takes: the kinds differ without their colors, too. */
export const CORES = { study: 0, problem: 0.5, samples: 0.72, evaluator: 0.82 };
/** Samples have a point in it, evaluators nearly fill it. */
export const POINTS = { study: 0, problem: 0, samples: 0.46, evaluator: 0.63 };

/** A disc in the color of its kind, with a middle in a tone of it. `KindMark` (atlas.css) and `Picture`
 * draw the same ones for the page. */
export function drawMark(
  g: CanvasRenderingContext2D,
  ink: Ink,
  kind: Kind,
  x: number,
  y: number,
  r: number,
) {
  const disc = (radius: number, color: string) => {
    g.beginPath();
    g.arc(x, y, radius, 0, 2 * Math.PI);
    g.fillStyle = color;
    g.fill();
  };
  if (!ink.isDark) {
    // it lies on the paper, with a white rim
    g.drawImage(ink.shade, x - r * 1.75, y - r * 1.75 + r * 0.28 + 0.5, r * 3.5, r * 3.5);
    disc(r + Math.min(2, 0.5 + r * 0.12), ink.paper);
  }
  const size = r * 0.92;
  disc(size, ink[kind]);
  if (kind === "study" || (r < 3.2 && kind !== "problem")) return;
  disc(size * CORES[kind], ink.cores[kind]);
  if (kind !== "problem") disc(size * POINTS[kind], ink[kind]);
}
