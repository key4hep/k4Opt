// The panels of an objective as an image that stands alone: what the page says beside them is in it.

import { GROUPS, type Group, type Kept } from "./draw";
import {
  crossed,
  dot,
  hatch,
  type Mark,
  type Matrix,
  type Places,
  paint,
  placesOf,
} from "./effects";
import { linesOf, NOTE } from "./figure";
import { shadeAt, sharpnessOf, textsOf } from "./parallel";
import { rowsOf } from "./parallelImage";

type Color = (name: string) => string;

/** Which marks and patterns the panels drawn have, for the key beside them. */
export interface Key {
  groups: { group: Group; mark: Pick<Mark, "group" | "trial">; called: string }[];
  isWeak: boolean;
  isBlank: boolean;
  isInvalid: boolean;
  /** Whether a surface is drawn, or trials in its colors. */
  hasColors: boolean;
}

const called = ({ group, trial }: Mark) =>
  group === "none"
    ? ["invalid", "rejected"].includes(trial.outcome)
      ? trial.outcome
      : GROUPS.none.called
    : group === "front"
      ? "Pareto front"
      : group;

export function keyOf(matrix: Matrix, at: Places, kept: Kept | null): Key {
  const averages = at.boxes.flatMap(({ panel }) => panel.average ?? []);
  const has = (state: string) => averages.some((a) => a.support.some((s) => s === state));
  const groups = new Map<string, Key["groups"][number]>();
  for (const mark of matrix.marks)
    if (kept === null || kept.showsExcluded || kept.matching.has(mark.trial.number))
      groups.set(called(mark), { group: mark.group, mark, called: called(mark) });
  const order = Object.keys(GROUPS);
  return {
    groups: [...groups.values()].sort((a, b) => order.indexOf(a.group) - order.indexOf(b.group)),
    isWeak: has("w"),
    isBlank: has("n"),
    isInvalid: has("x"),
    hasColors: matrix.shades !== null && at.boxes.some(({ panel }) => panel.across !== panel.up),
  };
}

export const KEY = {
  weak: "few trials nearby",
  blank: "no trials nearby",
  invalid: "known to be invalid",
};

const ROW = 22;

export function imageOf(
  matrix: Matrix,
  asked: {
    filling: string | null;
    kept: Kept | null;
    /** What the colors are of, and what there is: `Resolved fraction, predicted averages`. */
    title: string;
    notes: string[];
    color: Color;
    width: number;
    height: number;
  },
): HTMLCanvasElement {
  const { kept, color, title } = asked;
  const at = placesOf(matrix, asked.width, asked.height, asked.filling);
  const canvas = document.createElement("canvas");
  const context = canvas.getContext("2d");
  if (!context) throw new Error("no canvas");
  const font = (size: number, weight = 400) => {
    context.font = `${weight} ${size}px ${color("font")}`;
  };
  const wide = (text: string, size: number) => {
    font(size);
    return context.measureText(text).width;
  };
  const say = (text: string, x: number, y: number, name = "text", size = 12) => {
    font(size);
    context.fillStyle = color(name);
    context.fillText(text, x, y);
  };
  const room = at.width - 32;
  font(14, 500);
  const heads = linesOf(title, (line) => context.measureText(line).width <= room);
  const notes = asked.notes.flatMap((note) => {
    font(NOTE.size);
    return linesOf(note, (line) => context.measureText(line).width <= room);
  });

  const key = keyOf(matrix, at, kept);
  const entries: { width: number; draw: (x: number, y: number) => void }[] = [];
  const { shades } = matrix;
  if (shades && key.hasColors) {
    const [low = "", high = ""] = textsOf([shades.low, shades.high]);
    const from = wide(low, 12) + 6;
    entries.push({
      width: from + 126 + wide(high, 12),
      draw: (x, y) => {
        say(low, x, y, "muted");
        const ramp = context.createLinearGradient(x + from, 0, x + from + 120, 0);
        for (let step = 0; step <= 10; step += 1)
          ramp.addColorStop(
            step / 10,
            shadeAt(shades.wanted === "low" ? 1 - step / 10 : step / 10, color),
          );
        context.fillStyle = ramp;
        context.fillRect(x + from, y - 5, 120, 10);
        say(high, x + from + 126, y, "muted");
      },
    });
  }
  for (const { mark, called } of key.groups)
    entries.push({
      width: 14 + wide(called, 12),
      draw: (x, y) => {
        dot(context, mark, [x + 5, y], 3.5, color);
        say(called, x + 14, y);
      },
    });
  const swatch = (called: string, draw: (box: Places["boxes"][number]["box"]) => void) =>
    entries.push({
      width: 24 + wide(called, 12),
      draw: (x, y) => {
        const box = { x, y: y - 6, width: 18, height: 12 };
        context.save();
        context.beginPath();
        context.rect(box.x, box.y, box.width, box.height);
        context.clip();
        draw(box);
        context.restore();
        context.strokeStyle = color("border-strong");
        context.lineWidth = 1;
        context.strokeRect(x + 0.5, y - 5.5, 17, 11);
        say(called, x + 24, y);
      },
    });
  if (key.isWeak)
    swatch(KEY.weak, (box) => {
      context.fillStyle = color("ramp-3");
      context.fillRect(box.x, box.y, box.width, box.height);
      hatch(context, box, color);
    });
  if (key.isBlank) swatch(KEY.blank, () => {});
  if (key.isInvalid) swatch(KEY.invalid, (box) => crossed(context, box, color));

  const rows = rowsOf(
    entries.map(({ width }) => width),
    room,
  );
  const above = 16 + 20 * heads.length + ROW * rows.length + 4;
  const full = above + at.height + NOTE.height * notes.length + 14;
  const sharp = sharpnessOf(at.width, full, 2);
  canvas.width = Math.round(at.width * sharp);
  canvas.height = Math.round(full * sharp); // which clears its state: the fonts are set from here on
  context.scale(sharp, sharp);
  context.fillStyle = color("surface");
  context.fillRect(0, 0, at.width, full);
  context.textBaseline = "middle";
  context.fillStyle = color("text");
  font(14, 500);
  heads.forEach((line, row) => {
    context.fillText(line, 16, 20 + 20 * row);
  });
  rows.forEach((row, index) => {
    let x = 16;
    for (const entry of row) {
      entries[entry]?.draw(x, 16 + 20 * heads.length + 12 + ROW * index);
      x += (entries[entry]?.width ?? 0) + 18;
    }
  });
  context.save();
  context.translate(0, above);
  paint(context, matrix, at, color, kept);
  context.restore();
  context.textAlign = "left";
  notes.forEach((note, row) => {
    say(note, 16, above + at.height + 8 + NOTE.height * row, "muted", NOTE.size);
  });
  return canvas;
}
