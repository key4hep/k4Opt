// The colors of the map, from styles/schemes.css and atlas.css, and the marks drawn in them.

import type { Kind } from "../read";

export const FONT = '"Inter Variable", ui-sans-serif, system-ui, sans-serif';
const NAMES = ["bg", "text", "soft", "muted", "quiet", "paper"] as const;
const KIND_NAMES: Kind[] = ["study", "problem", "samples", "measurement"];

export type Ink = Record<(typeof NAMES)[number] | Kind, string> & {
  isDark: boolean;
  /** What the middle of a mark has: a tone of its color. */
  cores: Record<Kind, string>;
  /** The colors of the detectors. */
  tones: string[];
  /** The same for their names, dark enough to read. */
  names: string[];
  /** The light that shines from them. */
  auras: string[];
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
  const mixed = a.map((each, i) => Math.round(each + ((b[i] ?? 0) - each) * share));
  return `#${mixed.map((each) => each.toString(16).padStart(2, "0")).join("")}`;
}

/** A color of a detector in the light theme, for its name. */
export const nameTone = (tone: string) => toward("#000000", tone, 0.3);

export function inkOf(element: HTMLElement): Ink {
  const css = getComputedStyle(element);
  const read = (name: string) => css.getPropertyValue(`--${name}`).trim();
  const kinds = Object.fromEntries(KIND_NAMES.map((kind) => [kind, read(kind)])) as Record<
    Kind,
    string
  >;
  // not `color-scheme`, which high contrast changes
  const isDark = document.documentElement.dataset.theme === "dark";
  const tones = [0, 1, 2, 3, 4].map((i) => read(`tone-${i}`));
  // on white, light is paler than what it comes from
  const lit = (color: string, share: number) => (isDark ? color : toward("#ffffff", color, share));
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
      measurement: gap("measurement"),
    },
    tones,
    names: isDark ? tones : tones.map(nameTone),
    auras: tones.map((tone) => lit(tone, 0.3)),
    glows: Object.fromEntries(
      KIND_NAMES.map((kind) => [kind, glow(lit(kinds[kind], 0.22))]),
    ) as Ink["glows"],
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

/** How much of a mark its middle takes: the kinds differ without their colors, too. */
export const CORES = { study: 0, problem: 0.5, samples: 0.72, measurement: 0.82 };
/** Samples have a point in it, measurements nearly fill it. */
export const POINTS = { study: 0, problem: 0, samples: 0.46, measurement: 0.63 };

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
  // a white rim keeps it clear of its own light
  if (!ink.isDark) disc(r + Math.min(1.6, 0.4 + r * 0.1), ink.paper);
  const size = r * 0.92;
  disc(size, ink[kind]);
  if (kind === "study" || (r < 3.2 && kind !== "problem")) return;
  disc(size * CORES[kind], ink.cores[kind]);
  if (kind !== "problem") disc(size * POINTS[kind], ink[kind]);
}
