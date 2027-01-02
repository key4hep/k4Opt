// Where every card of the map stands, and the wires between them. The steps of a study stand in
// columns, the same in every pass (Vary, Build, Run, Measure, Combine, Decide), so that folding or
// opening something moves only what is below it.

import { modelOf } from "./detectors";
import { linesOf, widthOf } from "./measure";
import {
  type End,
  type EndGroup,
  type Geometry,
  type Loop,
  type Measurement,
  type Model,
  type Param,
  type Pass,
  type Stage,
  type Strip,
  type Value,
  whole,
} from "./model";

export const SIZE = {
  param: 204,
  geometry: 204,
  tile: 148,
  gap: 24,
  measurement: 200,
  gather: 214,
  end: 240,
  pad: 14,
};

/** The frame of a loop: what it takes around the passes, the height of its name, and how far the
 * outermost one stands above and below them. */
const LOOP = { pad: 16, head: 42, top: 84, low: 46 };

/** What is folded: pipelines and what decides by key, passes by level; and groups of samples shown
 * each. */
export interface Folds {
  pipes: ReadonlySet<string>;
  passes: ReadonlySet<number>;
  /** Cards of what decides, of which the heading alone is left. */
  ends: ReadonlySet<string>;
  /** Groups of alike samples shown one row each, by the key of their pipeline. */
  stacks: ReadonlySet<string>;
}

export const NO_FOLDS: Folds = {
  pipes: new Set(),
  passes: new Set(),
  ends: new Set(),
  stacks: new Set(),
};

interface Place {
  key: string;
  x: number;
  y: number;
  w: number;
  h: number;
  /** The level of the pass it stands in; `null` for what stands left of all passes. */
  level: number | null;
}

export type Box = Place &
  (
    | { kind: "param"; param: Param }
    | { kind: "value"; value: Value }
    | { kind: "geometry"; geometry: Geometry }
    | { kind: "pipeline"; strip: Strip }
    | { kind: "measurement"; measurement: Measurement }
    | { kind: "end"; end: End }
    | { kind: "ends"; group: EndGroup }
    | { kind: "pass" | "folded"; pass: Pass }
    | { kind: "loop"; loop: Loop }
  );

type XY = [number, number];

export interface Wire {
  key: string;
  kind: "sets" | "reads" | "measures";
  /** Its path, in SVG. */
  d: string;
  /** The edges of the map it stands for: one wire may stand for several. */
  pairs: [string, string][];
  /** The level whose color it has, or none. */
  tone: number | "plain";
  /** Whether it is drawn over the cards: wires from a parameter to the stage under it. */
  isOver: boolean;
  start: XY;
  /** Where its arrow points, and the angle it points in. */
  end: [number, number, number];
}

export interface Deck {
  boxes: Box[];
  wires: Wire[];
  /** The names of the columns, and where they stand. */
  heads: { text: string; x: number }[];
  /** What comes after each round of the outermost loop, and where its wire says so. */
  again: { text: string; x: number; y: number; d: string; end: [number, number, number] } | null;
  /** Where it starts left of and above the first card. */
  x: number;
  y: number;
  w: number;
  h: number;
  /** What its height is made of. */
  stack: Stack;
}

/** The heights a map is made of: of each open pass, by level, what runs and what stands beside it,
 * the higher of which counts; of all the passes; and of what stands left of them. */
interface Stack {
  open: ReadonlyMap<number, { runs: number; beside: number }>;
  passes: number;
  left: number;
}

/** Where wires attach to a card, or to a part of one. */
interface Spot {
  key: string;
  left: XY;
  right: XY;
  top: XY;
  bottom: XY;
  /** How far right of `top` a wire may still arrive on it. */
  most: number;
  /** Its upper left corner, where others stand over it in its card: a wire from above comes down
   * beside them, and arrives there. */
  under?: XY;
}

function bend(a: XY, b: XY): string {
  const k = Math.max(26, Math.min(90, (b[0] - a[0]) * 0.5));
  return `M${a[0]} ${a[1]}C${a[0] + k} ${a[1]} ${b[0] - k} ${b[1]} ${b[0]} ${b[1]}`;
}

/** A path through `points` whose corners are rounded. */
function corner(points: XY[], radius = 14): string {
  return points
    .map((p, i) => {
      const before = points[i - 1];
      const after = points[i + 1];
      if (!before) return `M${p[0]} ${p[1]}`;
      if (!after) return `L${p[0]} ${p[1]}`;
      const toward = (q: XY): XY => {
        const length = Math.hypot(q[0] - p[0], q[1] - p[1]) || 1;
        const k = Math.min(radius, length / 2) / length;
        return [p[0] + (q[0] - p[0]) * k, p[1] + (q[1] - p[1]) * k];
      };
      const [s, e] = [toward(before), toward(after)];
      return `L${s[0]} ${s[1]}Q${p[0]} ${p[1]} ${e[0]} ${e[1]}`;
    })
    .join("");
}

/** The stages of the study, in the order they run: every pipeline puts each in the same column. */
export function stageNamesOf(model: Model): string[] {
  return [
    ...new Set(
      model.passes.flatMap((pass) =>
        [...pass.strips]
          .sort((a, b) => b.stages.length - a.stages.length)
          .flatMap((strip) => strip.stages.map((stage) => stage.title)),
      ),
    ),
  ];
}

/** Whether anything is measured beside what runs, and not only of several results at once. */
const measures = (model: Model) =>
  model.passes.some(
    (pass) =>
      pass.strips.some((strip) => strip.measurements.length > 0) ||
      pass.measurements.some((e) => e.gathers === 0),
  );

/** How wide what runs is: its tiles, and the cards that stand over it. */
export function runWidth(model: Model): number {
  const names = stageNamesOf(model);
  const tiles = names.length * (SIZE.tile + SIZE.gap);
  // past the name of a sample, where arrows come down beside several measurements
  const isDeep = model.passes.some((pass) => pass.strips.some((s) => s.measurements.length > 1));
  // without a measurement beside its tiles, still as wide as the heading of a pipeline
  const own =
    2 * SIZE.pad +
    (measures(model)
      ? Math.max(tiles, isDeep ? 212 : 0) + SIZE.measurement
      : Math.max(tiles - SIZE.gap, 344));
  // the controls that stand over a pass, side by side after the pass's heading
  const over = model.passes.length > 1 ? [] : model.outer.filter((p) => skipsGeometry(model, p));
  return Math.max(
    own,
    ...model.passes.map(
      (pass) =>
        CONTROLS + (pass.values.length + pass.params.length + over.length) * (SIZE.param + 12) - 12,
    ),
  );
}

/** Where controls may start at the earliest, from the left of what runs: after a pass's heading. */
const CONTROLS = 184;

/** The inside of a pipeline: where its tiles, its measurements and the rows of an open group stand. */
export function pipeOf(model: Model, strip: Strip, names: string[], folds: Folds, w: number) {
  const { tile, gap, measurement, pad } = SIZE;
  const isFolded = folds.pipes.has(strip.key);
  const isMany = strip.members.length > 1;
  const isOpen = isMany && folds.stacks.has(strip.key) && !isFolded;
  const head = 44;
  const chips = isMany && !isFolded ? 36 : 0;
  const pass = model.passes.find((p) => p.strips.includes(strip));
  // higher where one names what sets it
  const isNamed = strip.measurements.some((e) => pass && setBeside(model, pass, e).length > 0);
  const measurementH = isNamed ? 64 : 48;
  const measurements = strip.measurements.length * (measurementH + 8) - 8;
  const body = Math.max(76, measurements);
  const top = head + chips;
  const rows = isOpen ? strip.members.length * 30 + 12 : 0;
  return {
    w,
    h: isFolded ? head : top + body + pad + rows,
    isFolded,
    isMany,
    isOpen,
    top,
    body,
    tileX: (name: string) => pad + names.indexOf(name) * (tile + gap),
    measurementX: w - pad - measurement,
    measurementH,
    measurementY: (i: number) => top + (body - measurements) / 2 + i * (measurementH + 8),
    rowY: (i: number) => top + body + 12 + i * 30,
  };
}

/** How high the top of the geometry's card is: a model of the detector, or a plain panel. */
const pictureHeight = (model: Model) => (modelOf(model.geometry.file) === undefined ? 112 : 172);

/** Whether `param` sets something, but nothing of the geometry: it then stands over what it sets. */
export function skipsGeometry(model: Model, param: Param): boolean {
  const kinds = model.map.edges
    .filter((e) => e.kind === "sets" && e.parameter === param.name)
    .map((e) => model.map.nodes.get(e.target)?.kind);
  return kinds.length > 0 && !kinds.includes("geometry");
}

/** Whether `end` shows the values the trials reached. */
export function hasPlot(model: Model, end: End): boolean {
  return end.kind === "objective" && model.tried.some((t) => t.objectives.has(end.label));
}

/** Whether `end`, a choice, shows how often each value was chosen: of one parameter that has
 * values to choose from, once something was chosen. */
export function hasHistogram(end: End): boolean {
  const [param, ...others] = end.chooses;
  return (
    end.kind === "choice" &&
    param !== undefined &&
    param.domain !== null &&
    others.length === 0 &&
    (end.chosen.get(param.name)?.length ?? 0) > 0
  );
}

/** What decides in `pass`, a card each: those that ask the same of alike samples share one, unless
 * these are shown each. */
export function decidersOf(pass: Pass, folds: Folds): (End | EndGroup)[] {
  const shared = new Map<End, EndGroup>();
  for (const group of pass.groups)
    if (folds.pipes.has(group.strip) || !folds.stacks.has(group.strip))
      for (const end of group.ends) shared.set(end, group);
  return [...new Set(pass.ends.map((end) => shared.get(end) ?? end))];
}

/** Whether the card of `item` has more than its heading, and can be folded to it. */
export const canFold = (model: Model, item: End | EndGroup) =>
  "ends" in item || hasPlot(model, item) || hasHistogram(item);

/** How high the row of `end` is in the card it shares. */
export const rowHeight = (model: Model, end: End) => (hasPlot(model, end) ? 78 : 31);

/** A part of a step that parameters may set. */
type Part = Stage | Measurement;

/** Whether `param` sets `part`, or what runs within it: a particle gun has no tile of its own. */
const isSetBy = (model: Model, part: Part, param: Param) =>
  model.map.edges.some(
    (e) =>
      e.kind === "sets" &&
      e.parameter === param.name &&
      (part.ids.includes(e.target) ||
        part.ids.includes(model.map.nodes.get(e.target)?.inside ?? "")),
  );

/** What a parameter or value that stands over `pass` sends its one arrow to: the first part it sets,
 * from the first sample down. Into a sample below another one, the arrow goes round and ends at its
 * edge, at none of its parts. */
function aimOf(model: Model, pass: Pass, param: Param) {
  for (const [i, strip] of pass.strips.entries()) {
    const part = [...strip.stages, ...strip.measurements].find((p) => isSetBy(model, p, param));
    if (part) return { part, isAtEdge: i > 0 };
  }
  const loose = [...pass.measurements].sort((a, b) => Math.sign(a.gathers) - Math.sign(b.gathers));
  const part = loose.find((e) => isSetBy(model, e, param));
  return part && { part, isAtEdge: false };
}

/** The parts of `pass` that an arrow from `param` ends at. */
export function arrowEnds(model: Model, pass: Pass, param: Param): string[] {
  const isNested = model.passes.length > 1;
  if ((param.level ?? 0) === 0) {
    // beside the geometry, its arrow goes there
    if (!skipsGeometry(model, param)) return [];
    // past the geometry, to the left of a card: into a sample, to its edge
    if (isNested) {
      const key = aimOf(model, pass, param)?.part.key;
      return pass.measurements.some((e) => e.key === key) && key !== undefined ? [key] : [];
    }
  }
  const isOver =
    !isNested || pass.params.includes(param) || pass.values.some((v) => v.param === param);
  const aim = isOver ? aimOf(model, pass, param) : undefined;
  return aim && !aim.isAtEdge ? [aim.part.key] : [];
}

/** The parameters that set `part` of `pass` without an arrow that ends there: the part shows them
 * itself. All that set it where no arrows are drawn, as on a phone. */
export function setBeside(model: Model, pass: Pass, part: Part, hasArrows = true): Param[] {
  return model.params.filter(
    (param) =>
      isSetBy(model, part, param) &&
      !(hasArrows && arrowEnds(model, pass, param).includes(part.key)),
  );
}

const looseH = (model: Model, pass: Pass, measurement: Measurement) =>
  setBeside(model, pass, measurement).length > 0 ? 66 : 50;

/** How high a title of what decides is in `width` px, as many lines as are shown of it (map.css),
 * with the line below it. */
const headingOf = (title: string, width: number) =>
  Math.min(2, linesOf(title, 15, 640, width)) * 19 + 17;

/** What the card of a parameter without a range shows: the values it is chosen from, or its own. */
export function chipsOf(param: Param): string[] {
  const values = param.values ?? (param.fixed === null ? [] : [param.fixed]);
  return values.length > 7 ? [...values.slice(0, 7), `+${values.length - 7}`] : values;
}

/** How much the values of `param` take below their first line (map.css). */
function wrapped(param: Param): number {
  if (param.range) return 0;
  const room = SIZE.param - 28;
  const widths = chipsOf(param).map((text) => widthOf(text, 11.5, 600) + 14);
  if (param.values === null) widths.unshift(widthOf(param.held, 11.5) + 14);
  if (param.unit) widths.push(widthOf(param.unit, 11.5, 400));
  let [lines, used] = [1, 0];
  for (const width of widths.map((each) => Math.min(room, Math.ceil(each)))) {
    if (used > 0 && used + 4 + width > room) [lines, used] = [lines + 1, width];
    else used += (used > 0 ? 4 : 0) + width;
  }
  return (lines - 1) * 24;
}

const heightOf = {
  param: (p: Param) => (p.title.length > 19 ? 114 : 98) + wrapped(p),
  control: (p: Param) => (p.title.length > 19 ? 94 : 84) + (p.range ? 12 : 0) + wrapped(p),
  geometry: (model: Model) =>
    pictureHeight(model) +
    (model.isSearched ? 84 : 64) +
    (model.geometry.settings.length || model.geometry.changes.length ? 22 : 0),
  end: (model: Model, end: End, isFolded: boolean) => {
    if (end.kind === "choice")
      return 98 + end.within.length * 18 + (hasHistogram(end) && !isFolded ? 70 : 0);
    if (hasPlot(model, end) && !isFolded) return 158;
    const room = canFold(model, end) ? 142 : 172;
    return Math.max(end.kind === "constraint" ? 66 : 70, 24 + headingOf(whole(end.title), room));
  },
  // its heading, its rows and its footer
  ends: (model: Model, group: EndGroup, isFolded: boolean) =>
    24 +
    headingOf(group.title, 138) +
    (isFolded ? 0 : 32 + group.ends.reduce((h, end) => h + rowHeight(model, end), 0)),
};

/** Tops of `items`, each near where it wants its middle, in order and none over another. */
function settle(items: { h: number; want: number }[], gap: number): number[] {
  const blocks: { at: number; n: number; top: number; h: number }[] = [];
  items.forEach((item, i) => {
    let block = { at: i, n: 1, top: item.want - item.h / 2, h: item.h + gap };
    for (let last = blocks.at(-1); last && last.top + last.h > block.top; last = blocks.at(-1)) {
      blocks.pop();
      block = {
        at: last.at,
        n: last.n + block.n,
        h: last.h + block.h,
        top: (last.top * last.n + (block.top - last.h) * block.n) / (last.n + block.n),
      };
    }
    blocks.push(block);
  });
  const tops: number[] = [];
  for (const block of blocks) {
    let y = block.top;
    for (let i = block.at; i < block.at + block.n; i++) {
      tops[i] = y;
      y += (items[i]?.h ?? 0) + gap;
    }
  }
  return tops;
}

/** The measurements of `pass` that combine others, in the columns they stand in: each right of those
 * it reads. */
function combinedOf(model: Model, pass: Pass): Measurement[][] {
  const combined = pass.measurements.filter((e) => e.gathers > 0);
  const columns: Measurement[][] = [];
  const known = new Map<Measurement, number>();
  const columnOf = (measurement: Measurement): number => {
    const found = known.get(measurement);
    if (found !== undefined) return found;
    known.set(measurement, 0); // should they read each other, which k4opt refuses
    const before = combined.filter((other) =>
      model.map.edges.some(
        (e) =>
          e.kind === "reads" && measurement.ids.includes(e.target) && other.ids.includes(e.source),
      ),
    );
    const column = Math.max(-1, ...before.map(columnOf)) + 1;
    known.set(measurement, column);
    return column;
  };
  for (const measurement of combined) {
    const column = columnOf(measurement);
    while (columns.length <= column) columns.push([]);
    columns[column]?.push(measurement);
  }
  return columns;
}

/** Where every card stands with `folds`, and the wires between them. */
export function layDeck(model: Model, folds: Folds): Deck {
  const { pad } = SIZE;
  const { nodes, edges } = model.map;
  const names = stageNamesOf(model);
  const boxes: Box[] = [];
  const wires = new Map<string, Wire>();
  const spots = new Map<string, Spot>();
  const isNested = model.passes.length > 1;
  const pipeW = runWidth(model);
  // a parameter that sets nothing of the geometry stands over what it sets, in a study of one pass
  // (in a nested one those fixed stand first: the outermost loop comes back to those it searches)
  const beside = isNested
    ? [...model.outer].sort((a, b) => Number(a.level !== null) - Number(b.level !== null))
    : model.outer.filter((p) => !skipsGeometry(model, p));
  const over = isNested ? [] : model.outer.filter((p) => skipsGeometry(model, p));
  const inset = isNested ? 22 : 0;
  // each loop but the outermost, which is around everything, takes some room around the passes
  const depth = model.passes.length - 1;
  const inner = model.loops.length > 1 ? model.loops.slice(1) : [];
  const rim = inner.length * LOOP.pad;
  const xVary = 0;
  // without parameters beside the geometry, the map starts at it
  const xBuild = beside.length > 0 ? SIZE.param + 48 : 0;
  const xRun = xBuild + SIZE.geometry + 54 + inset + rim;
  const combined = new Map(model.passes.map((pass) => [pass, combinedOf(model, pass)]));
  const columns = Math.max(0, ...[...combined.values()].map((each) => each.length));
  // where each column of measurements that combine others stands, and what comes after the last
  const xCombine = (column: number) => xRun + pipeW + 52 + column * (SIZE.gather + 52);
  const xDecide = xCombine(columns);
  const passX = xRun - inset;
  const decides = model.passes.some((pass) => pass.ends.length > 0);
  // where nothing is decided, the map ends at what is measured
  const xEnd = decides ? xDecide + SIZE.end : xDecide - 52;
  const passW = xEnd + inset - passX;

  const put = <B extends Box>(box: B): B => {
    boxes.push(box);
    return box;
  };
  const side = (b: Place, y = b.y + b.h / 2): Spot => ({
    key: b.key,
    left: [b.x, y],
    right: [b.x + b.w, y],
    top: [b.x + b.w / 2, b.y],
    bottom: [b.x + b.w / 2, b.y + b.h],
    most: b.x + b.w - 12,
  });
  const gates = new Map<number, Spot>();
  const takes: { value: Value; at: Spot }[] = [];
  const open = new Map<number, { runs: number; beside: number }>();
  // the loops all open above the deepest pass, and each closes after the pass of its own level
  const loops = new Map(
    inner.map((loop, i) => {
      const out = (depth - loop.level) * LOOP.pad;
      const box = { x: passX - out, y: i * LOOP.head, w: passW + 2 * out, h: 0 };
      return [
        loop.level,
        put({ ...box, key: `loop/${loop.level}`, kind: "loop", level: null, loop }),
      ];
    }),
  );
  /** Where the next pass starts, after that of `level` ended at `low`. */
  const after = (level: number, low: number) => {
    const loop = loops.get(level);
    if (loop) loop.h = low + LOOP.pad - loop.y;
    return low + (loop ? LOOP.pad : 0) + 34;
  };
  let y = inner.length * LOOP.head;

  for (const pass of model.passes) {
    const level = pass.level;
    const y0 = y;
    if (isNested && folds.passes.has(level)) {
      const b = put({
        key: `pass/${level}`,
        kind: "folded",
        x: passX,
        y,
        w: passW,
        h: 76,
        level,
        pass,
      });
      for (const id of pass.ids)
        if (!id.endsWith("/geometry"))
          spots.set(id, { ...side(b), bottom: [b.x + b.w - 140, b.y + b.h] });
      const choice = [...nodes.values()].find((n) => n.kind === "choice" && n.level === level);
      gates.set(level, (choice && spots.get(choice.id)) ?? side(b));
      for (const value of pass.values) takes.push({ value, at: side(b) });
      y = after(level, y + 76);
      continue;
    }
    const frame = isNested
      ? put({ key: `pass/${level}`, kind: "pass", x: passX, y, w: passW, h: 0, level, pass })
      : null;

    // what is set within the pass stands over the step it sets
    const controls = [
      ...pass.values.map((value) => ({ key: value.key, value, param: value.param, h: 62 })),
      ...[...pass.params, ...over].map((param) => ({
        key: param.key,
        value: null,
        param,
        h: heightOf.control(param),
      })),
    ]
      .map((control) => {
        const targets = edges
          .filter(
            (e) =>
              e.kind === "sets" &&
              e.parameter === control.param.name &&
              e.target.startsWith(`${level}/`),
          )
          .map((e) => nodes.get(e.target));
        const stage = names.findIndex((name) =>
          targets.some((t) => t?.kind === "stage" && t.name === name),
        );
        const column =
          stage >= 0
            ? xRun + pad + stage * (SIZE.tile + SIZE.gap)
            : xRun + pipeW - pad - SIZE.measurement;
        // how far down its sample the measurement is that its arrow goes to
        const part = aimOf(model, pass, control.param)?.part;
        const depth = pass.strips[0]?.measurements.findIndex((e) => e.key === part?.key) ?? 0;
        return { ...control, column, depth };
      })
      // over one column the deepest first, so that no arrow crosses another
      .sort((a, b) => a.column - b.column || b.depth - a.depth);
    const tallest = Math.max(0, ...controls.map((c) => c.h));
    const headH = isNested
      ? Math.max(
          // as many lines as are shown of them, at most (map.css)
          6 +
            Math.min(6, linesOf(pass.title, 16, 660, 138)) * 20 +
            Math.min(5, linesOf(pass.why, 12, 500, 138)) * 16.5,
          tallest,
        )
      : tallest;
    // each over the column it sets, unless they would then run past what runs: then side by side,
    // ending where it ends
    const room = xRun + pipeW - controls.length * (SIZE.param + 12) + 12;
    // never over the heading of a pass
    const earliest = isNested ? xRun + CONTROLS : Number.NEGATIVE_INFINITY;
    const start = Math.max(
      earliest,
      Math.min(controls[0]?.column ?? 0, Math.max(room, xRun + CONTROLS)),
    );
    const lefts = (crowded: boolean) => {
      let cx = start;
      return controls.map((control) => {
        const x = crowded ? cx : Math.max(control.column, cx);
        cx = x + SIZE.param + 12;
        return x;
      });
    };
    const aligned = lefts(false);
    const xs = Math.max(...aligned, -Infinity) + SIZE.param > xRun + pipeW ? lefts(true) : aligned;
    const cy = y + (isNested ? 20 : 0);
    const placed = controls.map((control, i) => {
      const x = xs[i] ?? start;
      const place = {
        key: control.key,
        x,
        y: cy + headH - control.h,
        w: SIZE.param,
        h: control.h,
        level,
      };
      const box =
        control.value === null
          ? put({ ...place, kind: "param", param: control.param })
          : put({ ...place, kind: "value", value: control.value });
      return { control, box };
    });

    const top = cy + headH + (headH ? 26 : 0);
    // what decides stands beside the controls, too
    const upper = isNested ? cy + 26 : cy;
    const lead = top - upper;
    const pipes = pass.strips.map((strip) => ({
      strip,
      g: pipeOf(model, strip, names, folds, pipeW),
    }));
    const loose = pass.measurements.filter((e) => e.gathers === 0);
    const combines = combined.get(pass) ?? [];
    const runH =
      pipes.reduce((h, { g }) => h + g.h + 14, -14) +
      loose.reduce((h, e) => h + looseH(model, pass, e) + 16, 0);
    const deciders = decidersOf(pass, folds).map((item) =>
      "ends" in item
        ? { item, h: heightOf.ends(model, item, folds.ends.has(item.key)) }
        : { item, h: heightOf.end(model, item, folds.ends.has(item.key)) },
    );
    const endsH = deciders.reduce((h, d) => h + d.h + 14, -14);
    const besideH = Math.max(endsH, ...combines.map((each) => each.length * 102 - 14)) - lead;
    const bodyH = Math.max(runH, besideH);
    open.set(level, { runs: runH, beside: besideH });
    let ry = top + (bodyH - runH) / 2;
    // the controls right above what they set, except under the heading of a pass
    if (!isNested) for (const { box } of placed) box.y += ry - top;

    for (const { strip, g } of pipes) {
      const b = put({
        key: strip.key,
        kind: "pipeline",
        x: xRun,
        y: ry,
        w: g.w,
        h: g.h,
        level,
        strip,
      });
      const mid = ry + (g.isFolded ? g.h / 2 : g.top + g.body / 2);
      for (const id of strip.ids) spots.set(id, side(b, mid));
      for (const stage of strip.stages)
        for (const id of stage.ids)
          spots.set(
            id,
            g.isFolded
              ? side(b)
              : {
                  key: strip.key,
                  left: [xRun, mid],
                  right: [xRun + g.w, mid],
                  top: [xRun + g.tileX(stage.title) + 26, ry + g.top + (g.body - 76) / 2],
                  bottom: [xRun + g.tileX(stage.title) + 26, ry + g.top + (g.body + 76) / 2],
                  most: xRun + g.tileX(stage.title) + SIZE.tile - 12,
                },
          );
      strip.measurements.forEach((measurement, i) => {
        measurement.ids.forEach((id, k) => {
          const ey = g.isFolded
            ? mid
            : g.isOpen
              ? ry + g.rowY(k) + 13
              : ry + g.measurementY(i) + g.measurementH / 2;
          spots.set(
            id,
            g.isFolded
              ? side(b)
              : {
                  key: strip.key,
                  left: [xRun, mid],
                  right: [xRun + g.w, ey],
                  // between the events and the button of the heading above it
                  top: [xRun + g.measurementX + 81, ry + g.measurementY(i)],
                  bottom: [xRun + g.measurementX + 26, ry + g.measurementY(i) + g.measurementH],
                  // left of the button that folds the sample
                  most: xRun + g.measurementX + SIZE.measurement - 34,
                  under: i > 0 ? [xRun + g.measurementX, ry + g.measurementY(i)] : undefined,
                },
          );
        });
      });
      ry += g.h + 14;
    }
    for (const measurement of loose) {
      const x = xRun + pipeW - pad - SIZE.measurement;
      const w = SIZE.measurement + pad;
      const b = put({
        key: measurement.key,
        kind: "measurement",
        x,
        y: ry + 2,
        w,
        h: looseH(model, pass, measurement),
        level,
        measurement,
      });
      for (const id of measurement.ids) spots.set(id, side(b));
      ry += looseH(model, pass, measurement) + 16;
    }

    /** Where the middle of `id` wants to be: beside what leads to it. */
    const want = (id: string, kinds: string[]) => {
      const ys = edges
        .filter((e) => e.target === id && kinds.includes(e.kind) && !e.implied)
        .flatMap((e) => spots.get(e.source)?.right[1] ?? []);
      return ys.length ? ys.reduce((a, b) => a + b, 0) / ys.length : top + bodyH / 2;
    };
    /** `tops` moved, all together, to within the pass. */
    const keep = (tops: number[], hs: number[]) => {
      const lo = Math.min(...tops);
      const hi = Math.max(...tops.map((t, i) => t + (hs[i] ?? 0)));
      const shift =
        lo < upper ? upper - lo : hi > top + bodyH ? Math.max(upper - lo, top + bodyH - hi) : 0;
      return tops.map((t) => t + shift);
    };

    // column by column: each beside what it reads, which stands by then
    combines.forEach((measurements, column) => {
      const gathering = measurements
        .map((measurement) => ({ measurement, want: want(measurement.key, ["reads"]) }))
        .sort((a, b) => a.want - b.want);
      const gatherTops = keep(
        settle(
          gathering.map((g) => ({ h: 88, want: g.want })),
          14,
        ),
        gathering.map(() => 88),
      );
      gathering.forEach(({ measurement }, i) => {
        const box = {
          key: measurement.key,
          x: xCombine(column),
          y: gatherTops[i] ?? top,
          w: SIZE.gather,
          h: 88,
        };
        const b = put({ ...box, kind: "measurement", level, measurement });
        for (const id of measurement.ids) spots.set(id, side(b));
      });
    });

    const deciding = deciders
      .map(({ item, h }) => {
        const wants = item.ids.map((id) => want(id, ["measures"]));
        return { item, h, want: wants.reduce((a, b) => a + b, 0) / wants.length };
      })
      .sort((a, b) => a.want - b.want);
    const endTops = keep(
      settle(
        deciding.map((d) => ({ h: d.h, want: d.want })),
        14,
      ),
      deciding.map((d) => d.h),
    );
    deciding.forEach(({ item, h }, i) => {
      const box = { key: item.key, x: xDecide, y: endTops[i] ?? top, w: SIZE.end, h, level };
      const isGroup = "ends" in item;
      const b = put(
        isGroup ? { ...box, kind: "ends", group: item } : { ...box, kind: "end", end: item },
      );
      const isAtHead = isGroup || item.kind === "objective";
      for (const id of item.ids) spots.set(id, side(b, isAtHead ? b.y + 35 : b.y + b.h / 2));
      if (item.kind === "choice") gates.set(level, side(b));
    });

    // a control sends one wire, to the first card it sets; the others show it on their tile
    let rounds = -1;
    // those that come down beside other measurements, to the lowest one first, each in its own lane
    const lanes = placed
      .flatMap(({ control }) => {
        const aim = aimOf(model, pass, control.param);
        const under = spots.get(aim?.part.ids[0] ?? "")?.under;
        return under && !aim?.isAtEdge ? [{ control, y: under[1] }] : [];
      })
      .sort((a, b) => b.y - a.y)
      .map((lane) => lane.control);
    /** The step from lane to lane, where all of them share `room`. */
    const step = (room: number) => Math.min(4, room / Math.max(1, lanes.length - 1));
    for (const { control, box } of placed) {
      const at = side(box);
      if (control.value !== null) takes.push({ value: control.value, at });
      else spots.set(control.key, at);
      const hits = edges.filter(
        (e) =>
          e.kind === "sets" &&
          e.parameter === control.param.name &&
          e.target.startsWith(`${level}/`),
      );
      const aim = aimOf(model, pass, control.param);
      const first = spots.get(aim?.part.ids[0] ?? "");
      if (!first) continue;
      const own = boxes.find((b) => b.key === first.key);
      if (!own) continue;
      const clamp = (x: number) => Math.min(box.x + box.w - 20, Math.max(box.x + 20, x));
      // side by side where several arrive, all of them on the part
      const same = controls.filter((c) => aimOf(model, pass, c.param)?.part === aim?.part);
      const apart = Math.min(22, (first.most - first.top[0]) / Math.max(1, same.length - 1));
      const shift = same.indexOf(control) * apart;
      const s: XY = [clamp(clamp(first.top[0]) + shift), box.y + box.h];
      const t: XY = [first.top[0] + shift, first.top[1]];
      const lane = lanes.indexOf(control);
      const isUnder = first.under !== undefined;
      if (first.under) {
        t[0] = first.under[0];
        t[1] = first.under[1] + 9 + (lanes.length - 1 - lane) * step(8);
      }
      const isAround = boxes.some(
        (o) =>
          (o.kind === "pipeline" || o.kind === "measurement") &&
          o.level === level &&
          o.x < t[0] + 8 &&
          o.x + o.w > t[0] - 8 &&
          o.y > s[1] &&
          o.y + o.h < t[1],
      );
      if (isAround) rounds += 1;
      const gx = xRun - 9 - rounds * 5;
      const ty = own.kind === "pipeline" ? own.y + 22 : own.y + 12;
      if (isAround) {
        t[0] = own.x;
        t[1] = ty;
      }
      const drop = s[1] + 10 + rounds * 6;
      // between the last stage and the measurements: the leftmost lane goes down furthest
      const lx = t[0] - 14 - (lanes.length - 1 - lane) * step(8);
      const ly = s[1] + 17 + lane * step(6);
      const d = isAround
        ? corner([s, [s[0], drop], [gx, drop], [gx, ty], [own.x - 3, ty]], 9)
        : isUnder
          ? corner([s, [s[0], ly], [lx, ly], [lx, t[1]], [t[0] - 3, t[1]]], 9)
          : Math.abs(s[0] - t[0]) < 2
            ? `M${s[0]} ${s[1]}V${t[1]}`
            : corner([s, [s[0], s[1] + 14], [t[0], s[1] + 14], t], 10);
      wires.set(`c|${control.key}`, {
        key: `c|${control.key}`,
        kind: "sets",
        d,
        // from a value a pass takes, the card is where the wire starts: what it carries is its own
        pairs: hits.map((e) => [control.value?.key ?? e.source, e.target]),
        tone: control.param.level ?? 0,
        isOver: true,
        start: s,
        end: [t[0], t[1], isAround || isUnder ? 0 : 90],
      });
    }
    const low = top + bodyH + (isNested ? 22 : 0);
    if (frame) frame.h = low - y0;
    y = isNested ? after(level, low) : low;
  }

  // the geometry beside the middle of the passes, the parameters beside it, all within the map
  const passes = y - (isNested ? 34 : 0);
  const gh = heightOf.geometry(model);
  const heights = beside.map((p) => heightOf.param(p));
  const column = heights.reduce((a, h) => a + h + 14, -14);
  const total = Math.max(passes, gh, column);
  const within = (top: number, h: number) => Math.max(0, Math.min(top, total - h));
  const geometry = put({
    key: "geometry",
    kind: "geometry",
    x: xBuild,
    y: within(passes / 2 - gh / 2, gh),
    w: SIZE.geometry,
    h: gh,
    level: null,
    geometry: model.geometry,
  });
  const anchor = geometry.y + pictureHeight(model) / 2 + 20;
  for (const id of model.geometry.ids) spots.set(id, side(geometry, anchor));
  let py = within(anchor - column / 2, column);
  beside.forEach((param, i) => {
    const h = heights[i] ?? 0;
    const b = put({
      key: param.key,
      kind: "param",
      x: xVary,
      y: py,
      w: SIZE.param,
      h,
      level: null,
      param,
    });
    spots.set(param.key, side(b));
    py += h + 14;
  });

  // the wires, one between two places however many edges it stands for
  const wire = (
    kind: Wire["kind"],
    a: Spot,
    b: Spot,
    pair: [string, string],
    tone: Wire["tone"],
    d?: string,
    end?: [number, number, number],
    start: XY = a.right,
  ) => {
    const key = `${kind}|${a.key}|${start.join()}|${b.key}|${b.left.join()}`;
    const known = wires.get(key);
    if (known) {
      known.pairs.push(pair);
      return;
    }
    wires.set(key, {
      key,
      kind,
      pairs: [pair],
      tone,
      isOver: false,
      d: d ?? bend(a.right, [b.left[0] - 3, b.left[1]]),
      start,
      end: end ?? [b.left[0], b.left[1], 0],
    });
  };
  const places = Array.from({ length: columns }, (_, column) => xCombine(column));
  for (const edge of edges) {
    if (edge.implied) continue;
    const a = spots.get(edge.source);
    const b = spots.get(edge.target);
    if (!a || !b || a.key === b.key) continue;
    const pair: [string, string] = [edge.source, edge.target];
    if (edge.kind === "sets") {
      const param = model.params.find((p) => p.name === edge.parameter);
      if (param === undefined) continue;
      const tone = param.level ?? 0;
      if (edge.target.endsWith("/geometry")) wire("sets", a, b, pair, tone);
      else if (beside.includes(param) && edge.source === param.key && skipsGeometry(model, param)) {
        // past the geometry, into the first card it sets of a step; the others show it themselves
        const pass = model.passes.find((p) => edge.target.startsWith(`${p.level}/`));
        const first = spots.get((pass && aimOf(model, pass, param)?.part.ids[0]) ?? "");
        if (!first) continue;
        const n = beside.indexOf(param);
        const low = first.left[1] + 14;
        const x0 = xVary + SIZE.param + 14 + n * 5;
        const x1 = xBuild + SIZE.geometry + 14 + n * 5;
        const isFree = low < geometry.y - 8 || low > geometry.y + geometry.h + 8;
        const way = isFree ? low : geometry.y + geometry.h + 14 + n * 5;
        const path = corner([
          a.right,
          [x0, a.right[1]],
          [x0, way],
          [x1, way],
          [x1, low],
          [first.left[0] - 3, low],
        ]);
        const into: [number, number, number] = [first.left[0], low, 0];
        wire("sets", a, { ...first, left: [first.left[0], low] }, pair, tone, path, into);
      }
      continue;
    }
    if (edge.kind === "reads" && edge.source.endsWith("/geometry")) {
      const x = passX - 22;
      const path =
        b.left[0] > xRun + 10
          ? `${bend(a.right, [x + 22, b.left[1]])}H${b.left[0] - 3}`
          : undefined;
      wire("reads", a, b, pair, "plain", path);
      continue;
    }
    // past the columns of measurements that combine others, between them
    const past = places.filter((x) => x > a.right[0] && x + SIZE.gather < b.left[0]);
    const [first, last] = [past[0], past.at(-1)];
    if (first !== undefined && last !== undefined) {
      const near = boxes.filter(
        (o) =>
          o.kind === "measurement" &&
          past.includes(o.x) &&
          o.y < Math.max(a.right[1], b.left[1]) + 200 &&
          o.y + o.h > Math.min(a.right[1], b.left[1]) - 200,
      );
      const isFree = (v: number) => near.every((o) => v < o.y - 6 || v > o.y + o.h + 6);
      const cost = (v: number) => Math.abs(v - a.right[1]) + Math.abs(v - b.left[1]);
      const way =
        [a.right[1], b.left[1], ...near.flatMap((o) => [o.y - 7, o.y + o.h + 7])]
          .filter(isFree)
          .sort((p, q) => cost(p) - cost(q))[0] ?? a.right[1];
      const out = bend([last + SIZE.gather + 4, way], [b.left[0] - 3, b.left[1]]);
      const path = `${bend(a.right, [first - 4, way])}H${last + SIZE.gather + 4}${out.replace(/^M\S+ \S+?(?=C)/, "")}`;
      wire(edge.kind, a, b, pair, "plain", path);
    } else wire(edge.kind, a, b, pair, "plain");
  }
  // from the choice of a pass down into the pass that takes what it chose
  for (const { value, at } of takes) {
    if (!value.isChosen) continue;
    const from = Number(value.from.split("/")[0]);
    const gate = gates.get(from);
    const frame = boxes.find((b) => b.key === `pass/${from}`);
    if (!gate || !frame) continue;
    const s = gate.bottom;
    const t = at.top;
    const isInto = at.key.startsWith("pass/");
    const x = isInto ? s[0] : t[0];
    const gap = frame.y + frame.h + (loops.has(from) ? LOOP.pad : 0) + 17;
    wires.set(`v|${value.key}`, {
      key: `v|${value.key}`,
      kind: "sets",
      d: isInto
        ? `M${s[0]} ${s[1]}V${t[1] - 3}`
        : corner([s, [s[0], gap], [x, gap], [x, t[1] - 3]], 16),
      pairs: [[value.from, value.key]],
      tone: from,
      isOver: false,
      start: s,
      end: [x, t[1], 90],
    });
  }
  // the outermost loop is around everything, and goes from what decides back to what varies
  const right = Math.max(xEnd + inset, ...boxes.map((b) => b.x + b.w));
  const [outermost] = model.loops;
  let again: Deck["again"] = null;
  const x = outermost ? xVary - 40 : 0;
  if (outermost) {
    const last = boxes.findLast((b) => b.kind === "param" && b.level === null);
    const low = total + 24;
    boxes.unshift({
      key: "loop/0",
      kind: "loop",
      x,
      y: -LOOP.top,
      w: right + 22 - x,
      h: total + LOOP.top + LOOP.low,
      level: null,
      loop: outermost,
    });
    if (last) {
      const [from, to] = [xDecide + SIZE.end / 2, last.x + last.w / 2];
      const up = last.y + last.h;
      again = {
        text: outermost.next,
        x: (xBuild + xDecide) / 2,
        y: low,
        d: corner(
          [
            [from, passes],
            [from, low],
            [to, low],
            [to, up + 3],
          ],
          16,
        ),
        end: [to, up, -90],
      };
    }
  }
  return {
    boxes,
    wires: [...wires.values()],
    again,
    x,
    y: outermost ? 42 - LOOP.top : 0,
    w: outermost ? right + 22 : right,
    h: outermost ? total + LOOP.low : total,
    stack: { open, passes, left: Math.max(gh, column) },
    heads: [
      ...(beside.length > 0 ? [{ text: "Vary", x: xVary }] : []),
      { text: "Build", x: xBuild },
      ...(names.length > 0 ? [{ text: "Run", x: xRun + pad }] : []),
      ...(measures(model) ? [{ text: "Measure", x: xRun + pipeW - pad - SIZE.measurement }] : []),
      ...(columns > 0 ? [{ text: "Combine", x: xCombine(0) }] : []),
      ...(decides ? [{ text: "Decide", x: xDecide }] : []),
    ],
  };
}

/** Every node a box shows. */
export function idsOfBox(box: Box): string[] {
  switch (box.kind) {
    case "pipeline":
      return [
        ...box.strip.ids,
        ...box.strip.stages.flatMap((s) => s.ids),
        ...box.strip.measurements.flatMap((e) => e.ids),
      ];
    case "param":
      return box.param.ids;
    case "value":
      return box.value.ids;
    case "geometry":
      return box.geometry.ids;
    case "measurement":
      return box.measurement.ids;
    case "end":
      return box.end.ids;
    case "ends":
      return box.group.ids;
    case "loop":
      return [];
    default:
      return box.pass.ids;
  }
}

/** The least a map is drawn at with nothing folded: below, its names are too small to read. */
const LEAST = 0.72;

/** The folds a study starts with: none, unless its names would then be too small to read on a
 * frame of `w` × `h`. The map is laid out a few times at most, however many samples it has. */
export function firstFolds(model: Model, w: number, h: number): Folds {
  const fits = (deck: Deck) =>
    Math.min((w - 60) / (deck.w - deck.x), (h - 150) / (deck.h - deck.y)) >= LEAST;
  if (fits(layDeck(model, NO_FOLDS))) return NO_FOLDS;
  const pipes = {
    ...NO_FOLDS,
    pipes: new Set(model.passes.flatMap((pass) => pass.strips.map((strip) => strip.key))),
  };
  const deck = layDeck(model, pipes);
  if (model.passes.length === 1 || fits(deck)) return opened(model, pipes, deck, w, h);
  const folded = {
    ...pipes,
    passes: new Set(model.passes.filter((pass) => pass.level > 0).map((pass) => pass.level)),
  };
  return opened(model, folded, layDeck(model, folded), w, h);
}

/** `folds`, which `deck` is laid out with, without the pipelines there is room to open on a frame of
 * `w` × `h`, those of the last pass first. Beside what decides, one often makes the map no higher
 * open than folded. */
function opened(model: Model, folds: Folds, deck: Deck, w: number, h: number): Folds {
  const { stack } = deck;
  const heightOfAll = (passes: number) => Math.max(passes, stack.left);
  // how high all of it may get: as it is, or as high as still fits the frame
  const isWide = (w - 60) / (deck.w - deck.x) >= LEAST;
  const around = deck.h - deck.y - heightOfAll(stack.passes);
  const most = Math.max(heightOfAll(stack.passes), isWide ? (h - 150) / LEAST - around : 0);
  const names = stageNamesOf(model);
  const pipeW = runWidth(model);
  const pipes = new Set(folds.pipes);
  let passes = stack.passes;
  for (const pass of [...model.passes].reverse()) {
    const own = stack.open.get(pass.level);
    let runs = own?.runs ?? 0;
    for (const strip of [...pass.strips].reverse()) {
      const more =
        pipeOf(model, strip, names, NO_FOLDS, pipeW).h -
        pipeOf(model, strip, names, folds, pipeW).h;
      // within a folded pass, it is not drawn
      const taller = own ? Math.max(runs + more, own.beside) - Math.max(runs, own.beside) : 0;
      if (heightOfAll(passes + taller) > most) continue;
      pipes.delete(strip.key);
      runs += more;
      passes += taller;
    }
  }
  return { ...folds, pipes };
}
