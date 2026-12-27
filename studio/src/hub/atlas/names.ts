// The names on the map: which are shown, on which side of their mark, and how they are written.

import { count } from "../../results/format";
import type { Arrangement } from "../link";
import type { Kind } from "../read";
import { KINDS } from "../words";
import { type Dot, dotAt, dotSize, type Frame, nearness, type Side } from "./camera";
import { alpha, FONT, type Ink, sheet } from "./ink";
import { type Connected, isCommon, type Mark, type Network } from "./network";

/** Left, top, right and bottom. */
export type Box = readonly [number, number, number, number];
const meet = (a: Box, b: Box) => a[0] < b[2] && a[2] > b[0] && a[1] < b[3] && a[3] > b[1];

export function boxAt(dot: Dot, side: Side, { w, h }: { w: number; h: number }, frame: Frame): Box {
  const { x, y } = dotAt(dot, frame);
  const r = dotSize(dot, frame) + 5;
  switch (side) {
    case "below":
      return [x - w / 2, y + r, x + w / 2, y + r + h];
    case "above":
      return [x - w / 2, y - r - h, x + w / 2, y - r];
    case "right":
      return [x + r + 2, y - h / 2, x + r + 2 + w, y + h / 2];
    case "left":
      return [x - r - 2 - w, y - h / 2, x - r - 2, y + h / 2];
  }
}

interface Asked {
  dots: Dot[];
  frame: Frame;
  /** What is connected to the chosen entry, and the kind that is highlighted: others are dim. */
  connected: Connected | null;
  kind: Kind | null;
  /** The entries that are chosen or pointed at: they are named whatever is in the way. */
  first: ReadonlySet<string>;
  /** What names must not cover: titles, and the parts of the page over the map. */
  taken: Box[];
  sizeOf: (dot: Dot) => { w: number; h: number };
}

/** How many connections an entry must have to be named. A large Hub is quiet from afar: names come
 * with zooming in, the most connected first. */
function leastOf(frame: Frame, kind: Kind | null) {
  if (frame.size !== "many" || kind !== null) return 0;
  const near = nearness(frame);
  return near < 1.6 ? Number.POSITIVE_INFINITY : near < 2.3 ? 7 : near < 3 ? 4 : 0;
}

/** The side of each entry on which its name has room. A name never covers another one. */
export function placeNames(asked: Asked): Map<Dot, Side> {
  const { dots, frame, connected, kind, first, sizeOf } = asked;
  const { width, height, isColumns } = frame;
  const isMany = frame.size === "many";
  const taken = [...asked.taken];
  const steps = (dot: Dot) =>
    dot.mark.key === connected?.key ? 0 : connected?.steps.get(dot.mark.key);
  const active = dots.filter(
    (dot) =>
      first.has(dot.mark.key) ||
      (connected ? steps(dot) !== undefined : kind === null || dot.mark.kind === kind),
  );
  const near = nearness(frame);
  const least = leastOf(frame, kind);
  const isQuiet = (dot: Dot) => {
    if (!connected) return dot.degree < least;
    // many connections are named once they are near enough to be read
    return isMany && connected.steps.size > 14 && near < (steps(dot) === 1 ? 1.8 : 2.6);
  };
  const score = (dot: Dot) =>
    (first.has(dot.mark.key) ? 1e6 : 0) +
    (steps(dot) === 1 ? 500 : 0) +
    dot.degree +
    (dot.mark.kind === "problem" ? 0.5 : 0) +
    (dot.side ? 0.4 : 0); // what is named stays so
  const marks = active.map((dot) => {
    const { x, y } = dotAt(dot, frame);
    const r = dotSize(dot, frame);
    return { dot, box: [x - r, y - r, x + r, y + r] as const };
  });
  const found = new Map<Dot, Side>();
  const order = [...active].sort(
    (a, b) => score(b) - score(a) || (a.mark.key < b.mark.key ? -1 : 1),
  );
  for (const dot of order) {
    const { x, y } = dotAt(dot, frame);
    const isFirst = first.has(dot.mark.key);
    if (x < 0 || y < 0 || x > width || y > height || (!isFirst && isQuiet(dot))) continue;
    const size = sizeOf(dot);
    const usual: Side = !isColumns || dot.mark.kind === "problem" ? "below" : sideOf(dot.mark);
    const sides = new Set<Side>([dot.side ?? usual, usual, "below", "right", "left", "above"]);
    let best: { side: Side; box: Box } | null = null;
    // no name lies over a mark; only the most connected may cover a single small one, or they would
    // stay without a name the longest
    let fewest = isMany && !connected && dot.degree >= 9 ? 2 : 1;
    for (const side of [...sides].slice(0, isColumns ? 2 : undefined)) {
      const box = boxAt(dot, side, size, frame);
      const isOut = box[0] < 6 || box[2] > width - 6 || box[1] < 4 || box[3] > height - 4;
      if (isOut || taken.some((other) => meet(other, box))) continue;
      let covers = 0;
      for (const other of marks)
        if (other.dot !== dot && meet(other.box, box)) covers += other.dot.degree >= 5 ? 9 : 1;
      if (covers < fewest) {
        best = { side, box };
        fewest = covers;
      }
      if (covers === 0) break;
    }
    if (!best && isFirst) best = { side: usual, box: boxAt(dot, usual, size, frame) };
    if (!best) continue;
    found.set(dot, best.side);
    taken.push(best.box);
  }
  return found;
}

const sideOf = ({ kind }: Mark): Side => (kind === "study" ? "left" : "right");

/** What is said of an entry that is chosen or pointed at. */
export function factsOf({ kind, usedBy, studies, problems }: Mark): string {
  const { one } = KINDS[kind];
  if (kind === "study") return one;
  if (kind === "problem")
    return `${one}, ${usedBy.length === 0 ? "no study yet" : count(studies, "study", "studies")}`;
  return `${one}, ${problems === 0 ? "not used yet" : `used by ${count(problems, "problem")}`}`;
}

interface Text {
  lines: string[];
  w: number;
}
export interface Name {
  title: Text;
  detail: Text | null;
  font: string;
  /** The size of the letters. */
  letters: number;
  isFirst: boolean;
  w: number;
  h: number;
}

const DETAIL_LEAD = 15.5;

/** Writes names. Each is written once and then shown as a picture, which keeps zooming fluid. */
export class Names {
  private ruler = sheet(1, 1)[1];
  private wrapped = new Map<string, Text>();
  private pictures = new Map<string, { image: HTMLCanvasElement; w: number; h: number }>();

  constructor(private network: Network) {}

  /** The font or the colors have changed. */
  clear() {
    this.wrapped.clear();
    this.pictures.clear();
  }

  /** `text` on up to two lines of up to `most` pixels, as even as they can be. */
  private wrap(text: string, font: string, most: number): Text {
    const id = `${font}/${most}/${text}`;
    const known = this.wrapped.get(id);
    if (known) return known;
    this.ruler.font = font;
    const widthOf = (line: string) => this.ruler.measureText(line).width;
    const cut = (line: string) => {
      if (widthOf(line) <= most) return line;
      let kept = line;
      while (kept !== "" && widthOf(`${kept}…`) > most) kept = kept.slice(0, -1);
      return `${kept.trimEnd()}…`;
    };
    const words = text.split(" ");
    let lines = [text];
    if (widthOf(text) > most) {
      const splits = words
        .slice(1)
        .map((_, i) => [words.slice(0, i + 1).join(" "), words.slice(i + 1).join(" ")]);
      const longest = (split: string[]) => Math.max(...split.map(widthOf));
      const even = splits.toSorted((a, b) => longest(a) - longest(b))[0] ?? lines;
      // what is too long fills the first line
      const full = splits.findLast(([first = ""]) => widthOf(first) <= most) ?? lines;
      lines = (longest(even) <= most ? even : full).map(cut);
    }
    const made = { lines, w: Math.max(...lines.map(widthOf)) };
    this.wrapped.set(id, made);
    return made;
  }

  of(
    { mark, degree }: Dot,
    at: { near: number; view: Arrangement; isFirst: boolean; isFocused: boolean },
  ): Name {
    const { size, detectors } = this.network;
    const { near, view, isFirst, isFocused } = at;
    const isFew = size === "few";
    const isLarge = size === "many" && degree >= 9;
    const letters = isFew ? 13.5 : isLarge || isFirst ? 12.5 : 11.5;
    const font = `${isFirst ? 620 : isLarge || isFew ? 500 : 420} ${letters}px ${FONT}`;
    const most = isFew ? 200 : 172;
    // within its area an entry need not say its detector again
    const isWithin = !isFirst && view === "map" && detectors.length > 1 && mark.detector !== null;
    const title = this.wrap(isWithin ? without(mark.title, mark.detector) : mark.title, font, most);
    const said = isFirst
      ? factsOf(mark)
      : isCommon(mark) && !isFocused
        ? `Used by ${count(mark.problems, "problem")}`
        : !isFew && near <= 5
          ? ""
          : mark.isUnused
            ? "Not used yet"
            : mark.line;
    const detail = said === "" ? null : this.wrap(said, detailFont(isFew), most);
    return {
      ...{ title, detail, font, letters, isFirst },
      w: Math.max(title.w, detail?.w ?? 0),
      h: title.lines.length * letters * 1.25 + (detail ? detail.lines.length * DETAIL_LEAD + 1 : 0),
    };
  }

  picture(name: Name, side: Side, ink: Ink) {
    const align = side === "right" ? "left" : side === "left" ? "right" : "center";
    const { title, detail, font, letters, isFirst } = name;
    const id = [...title.lines, "/", ...(detail?.lines ?? []), font, align].join("|");
    const known = this.pictures.get(id);
    if (known) return known;
    if (this.pictures.size > 1500) this.pictures.clear();
    const dots = Math.min(2, window.devicePixelRatio || 1);
    const [w, h] = [Math.ceil(name.w) + 8, Math.ceil(name.h) + 10];
    const [image, g] = sheet(w * dots, h * dots);
    g.scale(dots, dots);
    g.textAlign = align;
    g.lineJoin = "round";
    // a soft edge in the color of the ground, no outline
    g.lineWidth = 3;
    g.strokeStyle = alpha(ink.bg, 0.6);
    g.shadowColor = ink.bg;
    const x = align === "left" ? 4 : align === "right" ? w - 4 : w / 2;
    let y = 4;
    const write = (line: string, font: string, letters: number, lead: number, color: string) => {
      g.font = font;
      g.fillStyle = color;
      g.shadowBlur = 5 * dots;
      g.strokeText(line, x, y + letters);
      g.shadowBlur = 0;
      g.fillText(line, x, y + letters);
      y += lead;
    };
    for (const line of title.lines)
      write(line, font, letters, letters * 1.25, isFirst ? ink.text : ink.soft);
    for (const line of detail?.lines ?? [])
      write(line, detailFont(this.network.size === "few"), 12.5, DETAIL_LEAD, ink.muted);
    const made = { image, w, h };
    this.pictures.set(id, made);
    return made;
  }
}

const detailFont = (isFew: boolean) => `400 ${isFew ? 12 : 11}px ${FONT}`;

function without(title: string, detector: string | null) {
  const left = title
    .split(" ")
    .filter((word) => word !== detector && word !== `${detector}:`)
    .join(" ");
  return left === "" ? title : left.charAt(0).toUpperCase() + left.slice(1);
}
