// The lines of a study as an image that stands alone: what the page says beside them is in it.

import type { Cut, Filter } from "../filter";
import { number } from "../results/format";
import { GROUPS, type Group, type Kept, type Quantity } from "./draw";
import { linesOf, NOTE } from "./figure";
import {
  type Axis,
  heightAt,
  type Parallel,
  type Places,
  paint,
  parted,
  placeOf,
  placesOf,
  STROKES,
  shadeAt,
} from "./parallel";

type Color = (name: string) => string;

/** The part of `axis` a cut keeps, from its lower to its upper end; `null` without a range on it. */
export function rangeOf(axis: Axis, cut: Cut | undefined): [from: number, to: number] | null {
  if (!cut || "choices" in cut || axis.choices) return null;
  const within = (value: number | null, open: number) =>
    value === null ? open : Math.min(1, Math.max(0, placeOf(axis, value) ?? open));
  return [within(cut.low, 0), within(cut.high, 1)];
}

/** `text` in at most `rows` lines of `width`, the last cut short where that is not all of it. */
export function titleLines(text: string, rows: number, fits: (line: string) => boolean): string[] {
  const lines = linesOf(text, fits);
  if (lines.length <= rows) return lines;
  let last = lines[rows - 1] ?? "";
  while (last !== "" && !fits(`${last}…`)) last = last.slice(0, -1);
  return [...lines.slice(0, rows - 1), `${last}…`];
}

export function imageOf(
  parallel: Parallel,
  asked: {
    quantities: Quantity[];
    filter: Filter;
    kept: Kept | null;
    notes: string[];
    color: Color;
    width: number;
    height: number;
  },
): HTMLCanvasElement {
  const { filter, kept, color } = asked;
  const { axes, lines, scale } = parallel;
  const at: Places = placesOf(axes.length, asked.width, asked.height);
  const canvas = document.createElement("canvas");
  const context = canvas.getContext("2d");
  if (!context) throw new Error("no canvas");
  const font = (size: number, weight = 400) => {
    context.font = `${weight} ${size}px ${color("font")}`;
  };
  font(NOTE.size);
  const notes = asked.notes.flatMap((note) =>
    linesOf(note, (line) => context.measureText(line).width <= at.width - 32),
  );
  const key = 34; // above the axes
  const full = key + at.height + 12 + NOTE.height * notes.length + 10;
  const sharp = 2;
  canvas.width = at.width * sharp;
  canvas.height = full * sharp; // which clears its state: the fonts are set from here on
  context.scale(sharp, sharp);
  context.fillStyle = color("surface");
  context.fillRect(0, 0, at.width, full);
  context.textBaseline = "middle";

  // which line is which, or what their colors say
  let x = 16;
  const say = (text: string, name: string) => {
    context.fillStyle = color(name);
    context.fillText(text, x, 18);
    x += context.measureText(text).width;
  };
  font(13);
  if (scale) {
    say(`${scale.title}  `, "text");
    font(12);
    say(number(scale.low), "muted");
    const ramp = context.createLinearGradient(x + 6, 0, x + 126, 0);
    for (let step = 0; step <= 10; step += 1)
      ramp.addColorStop(
        step / 10,
        shadeAt(scale.wanted === "low" ? 1 - step / 10 : step / 10, color),
      );
    context.fillStyle = ramp;
    context.fillRect(x + 6, 13, 120, 10);
    x += 132;
    say(number(scale.high), "muted");
    x += 20;
    font(13);
  }
  for (const group of Object.keys(GROUPS) as Group[]) {
    if (!lines.some((line) => line.group === group)) continue;
    const isShaded = scale !== null && (group === "front" || group === "feasible");
    const { width, dash } = STROKES[group];
    context.strokeStyle = color(isShaded ? "ramp-4" : GROUPS[group].color);
    context.lineWidth = width;
    context.setLineDash(dash);
    context.beginPath();
    context.moveTo(x, 18);
    context.lineTo(x + 24, 18);
    context.stroke();
    context.setLineDash([]);
    x += 30;
    say(GROUPS[group].called, "text");
    x += 18;
  }

  context.translate(0, key);
  const { faint, strong } = parted(lines, kept);
  paint(context, faint, at, color, true);
  paint(context, strong, at, color, false);
  axes.forEach((axis, index) => {
    const along = at.xs[index] ?? 0;
    const gap = (at.xs[1] ?? at.width) - (at.xs[0] ?? 0) - 12;
    context.textAlign = "center";
    context.fillStyle = color("text");
    font(12, 500);
    const title = titleLines(axis.called, 2, (line) => context.measureText(line).width <= gap);
    title.forEach((line, row) => {
      context.fillText(line, along, (title.length > 1 ? 4 : 12) + 14 * row);
    });
    font(11);
    context.fillStyle = color("muted");
    context.fillText(axis.detail, along, title.length > 1 ? 33 : 28);

    context.fillStyle = color("border-strong");
    context.fillRect(along - 0.5, at.top, 1, at.bottom - at.top);
    const cut = filter.cuts.get(axis.key);
    const range = rangeOf(axis, cut);
    if (range) {
      const [low, high] = range.map((place) => heightAt(at, place)) as [number, number];
      context.globalAlpha = 0.35;
      context.fillStyle = color("accent");
      context.fillRect(along - 5, high, 10, Math.max(2, low - high));
      context.globalAlpha = 1;
    }
    context.textAlign = "right";
    font(11);
    axis.ticks.forEach(({ at: place, text }, tick) => {
      const isKept =
        !cut || !("choices" in cut) || !axis.choices || cut.choices.has(axis.choices[tick] ?? "");
      const y = heightAt(at, place);
      context.fillStyle = color("border-strong");
      context.fillRect(along - 4, y - 0.5, 4, 1);
      // on a ground of its own, as lines run below it
      context.strokeStyle = color("surface");
      context.lineWidth = 3;
      context.strokeText(text, along - 8, y);
      context.globalAlpha = isKept ? 1 : 0.4;
      context.fillStyle = color("text");
      context.fillText(text, along - 8, y);
      context.globalAlpha = 1;
    });
  });

  font(NOTE.size);
  context.textAlign = "left";
  context.fillStyle = color("muted");
  notes.forEach((note, row) => {
    context.fillText(note, 16, at.height + 18 + NOTE.height * row);
  });
  return canvas;
}
