// The lines of a study as an image that stands alone: what the page says beside them is in it.

import type { Cut, Filter } from "../filter";
import { GROUPS, type Kept, type Quantity } from "./draw";
import { linesOf, NOTE } from "./figure";
import {
  type Axis,
  everyOf,
  groupsOf,
  heightAt,
  type Parallel,
  type Places,
  paint,
  parted,
  placeOf,
  placesOf,
  STROKES,
  shadeAt,
  sharpnessOf,
  textsOf,
  tickRoom,
  titleRoom,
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

const ROW = 22; // pixels
const SPACE = 18;

/** Which of entries so wide stand in which row of `room`, in their order; one wider than that alone. */
export function rowsOf(widths: number[], room: number): number[][] {
  const rows: number[][] = [];
  let left = Number.NEGATIVE_INFINITY;
  widths.forEach((width, entry) => {
    if (width > left) {
      rows.push([]);
      left = room;
    }
    rows.at(-1)?.push(entry);
    left -= width + SPACE;
  });
  return rows;
}

interface Entry {
  width: number;
  draw: (x: number, y: number) => void;
}

/** Which line is which, and what their colors say. */
function keyOf(
  parallel: Parallel,
  kept: Kept | null,
  context: CanvasRenderingContext2D,
  color: Color,
  font: (size: number) => void,
  room: number,
): Entry[] {
  const { scale } = parallel;
  const entries: Entry[] = [];
  const wide = (text: string, size: number) => {
    font(size);
    return context.measureText(text).width;
  };
  const say = (text: string, size: number, name: string, x: number, y: number) => {
    font(size);
    context.fillStyle = color(name);
    context.fillText(text, x, y);
  };
  if (scale) {
    const ends = textsOf([scale.low, scale.high]);
    const [low = "", high = ""] = ends;
    const bar = 8 + wide(low, 12) + 6 + 120 + 6 + wide(high, 12);
    const [title = ""] = titleLines(scale.title, 1, (line) => wide(line, 13) <= room - bar);
    const width = wide(title, 13);
    entries.push({
      width: width + bar,
      draw: (x, y) => {
        say(title, 13, "text", x, y);
        say(low, 12, "muted", x + width + 8, y);
        const from = x + width + 8 + wide(low, 12) + 6;
        const ramp = context.createLinearGradient(from, 0, from + 120, 0);
        for (let step = 0; step <= 10; step += 1)
          ramp.addColorStop(
            step / 10,
            shadeAt(scale.wanted === "low" ? 1 - step / 10 : step / 10, color),
          );
        context.fillStyle = ramp;
        context.fillRect(from, y - 5, 120, 10);
        say(high, 12, "muted", from + 126, y);
      },
    });
  }
  for (const group of groupsOf(parallel, kept)) {
    const isShaded = scale !== null && (group === "front" || group === "feasible");
    const { width, dash } = STROKES[group];
    const { called } = GROUPS[group];
    entries.push({
      width: 30 + wide(called, 13),
      draw: (x, y) => {
        context.strokeStyle = color(isShaded ? "ramp-4" : GROUPS[group].color);
        context.lineWidth = width;
        context.setLineDash(dash);
        context.beginPath();
        context.moveTo(x, y);
        context.lineTo(x + 24, y);
        context.stroke();
        context.setLineDash([]);
        say(called, 13, "text", x + 30, y);
      },
    });
  }
  return entries;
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
  const { axes, lines } = parallel;
  const at: Places = placesOf(axes, asked.width, asked.height);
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
  const entries = keyOf(parallel, kept, context, color, font, at.width - 32);
  const rows = rowsOf(
    entries.map(({ width }) => width),
    at.width - 32,
  );
  const key = 12 + ROW * Math.max(1, rows.length); // above the axes
  const full = key + at.height + 12 + NOTE.height * notes.length + 10;
  const sharp = sharpnessOf(at.width, full, 2);
  canvas.width = Math.round(at.width * sharp);
  canvas.height = Math.round(full * sharp); // which clears its state: the fonts are set from here on
  context.scale(sharp, sharp);
  context.fillStyle = color("surface");
  context.fillRect(0, 0, at.width, full);
  context.textBaseline = "middle";
  rows.forEach((row, index) => {
    let x = 16;
    for (const entry of row) {
      entries[entry]?.draw(x, 18 + ROW * index);
      x += (entries[entry]?.width ?? 0) + SPACE;
    }
  });

  context.translate(0, key);
  const { faint, strong } = parted(lines, kept);
  paint(context, faint, at, color, true);
  paint(context, strong, at, color, false);
  axes.forEach((axis, index) => {
    const along = at.xs[index] ?? 0;
    const room = titleRoom(at, index);
    context.textAlign = "center";
    context.fillStyle = color("text");
    font(12, 500);
    const title = titleLines(axis.called, 2, (line) => context.measureText(line).width <= room);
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
    const every = everyOf(axis, at);
    axis.ticks.forEach(({ at: place, text: whole }, tick) => {
      if (tick % every !== 0) return;
      const [text = ""] = titleLines(
        whole,
        1,
        (line) => context.measureText(line).width <= tickRoom(at, index),
      );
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
