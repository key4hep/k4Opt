// The map of the Hub on its canvas: one camera, and three arrangements between which the entries move.
// Nothing is drawn while nothing moves. Atlas.tsx is the page around it.

import type { Arrangement } from "../link";
import type { Kind } from "../read";
import { type Cloud, cloudId, cloudOf } from "./areas";
import {
  type Camera,
  clamp,
  type Dot,
  dotAt,
  dotSize,
  dotsOf,
  type Frame,
  fitTo,
  mix,
  nearness,
  type Room,
  seenAt,
  smooth,
} from "./camera";
import { DUST } from "./dust";
import { alpha, drawMark, FONT, type Ink, inkOf, mixed, toneOf } from "./ink";
import {
  backOf,
  type Curve,
  type Flight,
  flown,
  NOTCH,
  PUSH,
  partOf,
  pieceOf,
  pointOn,
  pushed,
  type Speed,
  STILL,
  speedOf,
  spring,
  type Trace,
  thrown,
  timeFor,
} from "./motion";
import { type Box, boxAt, Names, placeNames } from "./names";
import {
  type Connected,
  connectedTo,
  degreeOf,
  hash,
  isCommon,
  type Line,
  type Mark,
  type Network,
  radiusOf,
} from "./network";
import { type Area, gatesOf, type Plan, type Point, planOf } from "./places";

/** What the map shows. */
export interface Look {
  view: Arrangement;
  chosen: string | null;
  kind: Kind | null;
}

/** Where the reader is on the map: its middle, and the zoom. */
export interface Spot {
  x: number;
  y: number;
  zoom: number;
  /** Whether the map is fitted to the window, which the reader has not changed. */
  isFitted: boolean;
  /** And whether to the chosen entry with its connections, not to all. */
  isNear: boolean;
  /** The window and the Hub it was in: in others, a fitted map is fitted anew. */
  width: number;
  height: number;
  entries: number;
}

interface Events {
  onChoose: (key: string | null) => void;
  /** The arrow keys lead to this entry, or away from all. */
  onReach: (mark: Mark | null) => void;
  onMoved: () => void;
}

interface Wire extends Line {
  a: Dot;
  b: Dot;
  kind: Kind;
  /** Where the light on it begins. */
  phase: number;
  /** Shown only for a chosen entry, as very many lead to the same. */
  isQuiet: boolean;
}

interface Title extends Point {
  name: string;
  letters: number;
  color: string;
  shown: number;
  cloud: Cloud | null;
}

const LIGHT = 7000; // ms that light runs for a chosen entry
const STEP = 170; // ms after which the light of a choice goes on from an entry to the next ones
const REACH = 300; // ms that it takes along a line
const SPREAD = 1200; // ms until it is everywhere
const OPENING = 380; // ms until the last entry has appeared
const GROWTH = 450; // ms in which the lines of a new entry reach what it is connected to
const ARRIVAL = 900; // ms that a new entry is ringed
const PIECES = 5; // of a line at rest
const CROWD_PIECES = [[0, 0.2] as const, [0.2, 0.4] as const, [0.4, 1] as const];
/** How a line in focus is drawn: how much wider, how clearly, and whether as paper. */
const DARK_STROKES: [number, number, boolean][] = [
  [11, 0.05, false],
  [5, 0.12, false],
  [0, 1, false],
];
const PAPER_STROKES: [number, number, boolean][] = [
  [2.8, 0.85, true],
  [0, 1, false],
];
const PANEL = 372; // what the panel covers of a wide window: styles/atlas.css
const NARROW = 760; // from here on the panel is below: styles/atlas.css, too
const ARROWS: Record<string, [number, number]> = {
  ArrowRight: [1, 0],
  ArrowLeft: [-1, 0],
  ArrowDown: [0, 1],
  ArrowUp: [0, -1],
};

export class Engine {
  private g: CanvasRenderingContext2D;
  private over: CanvasRenderingContext2D;
  private stop = new AbortController();
  private sizes = new ResizeObserver(() => this.resize());
  private still = window.matchMedia("(prefers-reduced-motion: reduce)");
  private dots: Dot[];
  private byKey: Map<string, Dot>;
  private wires: Wire[];
  private names: Names;
  private ink: Ink;
  private plan: Plan;
  private clouds: Cloud[] = [];
  /** What gives way to others: how clearly it was seen, and since when. */
  private before: { clouds: Cloud[]; boxes: Plan["boxes"]; fade: number; at: number } | null = null;
  /** The entries and connections of the day that is shown; places are those of today. */
  private today: Network;
  private gates = new Map<string, Point>();
  private look: Look;
  private frame: Frame;
  /** What the footer and the strip of time cover. */
  private footer = 0;
  private strip = 0;
  /** The reader has not moved the map: it is fitted to the window anew. */
  private isFitted = true;
  /** It is fitted to the chosen entry with its connections, not to all. */
  private isNear = false;

  private pointed: string | null = null;
  private hinted: string | null = null;
  private connected: Connected | null = null;
  private connectedAt = 0;
  private isLit = false;
  /** Since when light spreads from the chosen entry, and whether its connections were seen before, as
   * it was pointed at. */
  private spread = { at: Number.NEGATIVE_INFINITY, isSeen: false };

  private flight: Flight | null = null;
  /** How fast the map moved in the last frame, and where it was. */
  private speed: Speed = STILL;
  private seen: Camera | null = null;
  /** Since when the entries are on their way to another arrangement. */
  private glide: { at: number; isFirst: boolean } | null = null;
  /** How clearly the areas of this arrangement are seen. */
  private fade = 1;
  /** How much what is not in focus steps back: a little for a pointer, much for a choice. */
  private hush = 0;
  /** When the last entry of the opening has appeared: those that come later are new. */
  private opened = Number.NEGATIVE_INFINITY;
  /** The areas that stay clearer then. */
  private inFocus = new Set<Area>();
  private lean: Point = { x: 0, y: 0 };
  private request = 0;
  private last = 0;
  private namedAt = 0;
  private isChanged = true;
  /** Pixels of the canvas for one of the page. */
  private sharpness = 1;

  private touches = new Map<number, Point>();
  private press: {
    at: Point;
    camera: Camera;
    isMoved: boolean;
    isPinch: boolean;
    isCatch: boolean;
  } | null = null;
  /** Where a finger or the mouse was in the last moments of a drag, for the speed it lets go with. */
  private trail: Trace[] = [];
  private wait = 0;
  private finish = 0;

  constructor(
    private canvas: HTMLCanvasElement,
    private light: HTMLCanvasElement,
    private network: Network,
    day: Network,
    look: Look,
    private events: Events,
    spot: Spot | null,
  ) {
    this.g = canvas.getContext("2d") as CanvasRenderingContext2D;
    this.over = light.getContext("2d") as CanvasRenderingContext2D;
    this.today = network;
    this.names = new Names(network);
    this.ink = inkOf(canvas);
    this.look = look;
    this.dots = dotsOf(network);
    this.byKey = new Map(this.dots.map((dot) => [dot.mark.key, dot]));
    this.wires = network.lines.flatMap((line): Wire[] => {
      const [a, b] = [this.byKey.get(line.from), this.byKey.get(line.to)];
      if (!a || !b) return [];
      const kind = a.mark.kind === "study" ? "study" : b.mark.kind;
      return [{ ...line, a, b, kind, phase: hash(line.id), isQuiet: isCommon(b.mark) }];
    });
    this.frame = {
      ...{
        width: 1,
        height: 1,
        camera: { x: 0, y: 0, z: 1 },
        whole: 1,
        tilt: { x: 0, y: 0 },
        rush: 0,
        bend: 0,
      },
      ...{ size: network.size, isColumns: look.view === "columns" },
    };
    this.plan = planOf(network, look.view);
    this.showDay(day);
    this.measure();
    this.connect();
    this.arrange(true, spot !== null);
    const { width, height } = this.frame;
    const isSame =
      spot?.width === width && spot.height === height && spot.entries === network.marks.length;
    this.isNear = spot?.isFitted === true && spot.isNear && look.chosen !== null;
    if (spot?.isFitted && !isSame) this.see(this.fitted(this.isNear ? this.around() : this.dots));
    else if (spot) {
      this.isFitted = spot.isFitted;
      this.see({
        z: spot.zoom,
        x: width / 2 - spot.x * spot.zoom,
        y: height / 2 - spot.y * spot.zoom,
      });
    }
    this.listen();
    this.sizes.observe(canvas);
    this.watchSharpness();
    document.fonts.load(`500 12px ${FONT}`).then(
      () => {
        if (this.stop.signal.aborted) return;
        this.names.clear();
        this.wake();
      },
      () => {}, // the names stay in the font that is there
    );
  }

  destroy() {
    this.stop.abort();
    this.sizes.disconnect();
    cancelAnimationFrame(this.request);
    clearTimeout(this.wait);
    clearTimeout(this.finish);
  }

  // ---------------------------------------------------------------------------- what is asked of it

  show(look: Look) {
    const before = this.look;
    this.look = look;
    if (look.chosen !== before.chosen) {
      this.pointed = this.hinted = null;
      this.measureStrip(); // on a phone, the panel takes its place
      this.spread = { at: performance.now(), isSeen: look.chosen === this.connected?.key };
      this.connect();
    }
    if (look.chosen === null && this.isNear) {
      // it stays where it is, also in a window of another size
      this.isNear = false;
      this.isFitted = false;
    }
    if (look.view !== before.view) this.arrange(false);
    else if (look.chosen !== before.chosen && look.chosen !== null) this.approach();
    this.wake();
  }

  /** Shows the entries of another day: they come and go where they belong, and none moves. */
  showDay(network: Network) {
    if (network === this.today) return;
    const now = performance.now();
    this.today = network;
    for (const dot of this.dots) {
      const mark = network.byKey.get(dot.mark.key);
      if (mark) {
        dot.mark = mark;
        dot.degree = degreeOf(mark);
        dot.radius = radiusOf(this.network, mark);
        if (!dot.isThere) dot.since = now;
      }
      dot.isThere = mark !== undefined;
    }
    for (const wire of this.wires) wire.isQuiet = isCommon(wire.b.mark);
    if (this.pointed !== null && !network.byKey.has(this.pointed)) this.pointed = null;
    this.connected = null;
    this.connect();
    this.connectedAt = Math.min(this.connectedAt, now - LIGHT);
    this.spread.at = Math.min(this.spread.at, now - LIGHT);
    this.cover(true);
    this.wake();
  }

  /** Something beside the map has another size: there may be room for more names, or less. */
  makeRoom() {
    this.wake();
  }

  /** Points out an entry that is named beside the map. */
  hint(key: string | null) {
    if (key === this.hinted) return;
    this.hinted = key;
    this.wake();
  }

  zoom(by: number) {
    const { width, height } = this.frame;
    this.nearer(by, { x: width / 2, y: height / 2 }, true);
  }

  all() {
    this.isFitted = true;
    this.isNear = false;
    this.fly(this.fitted(this.dots));
  }

  /** The colors have changed. */
  recolor() {
    this.ink = inkOf(this.canvas);
    this.names.clear();
    this.clouds = [];
    this.cover();
    this.wake();
  }

  spot(): Spot {
    const { width, height } = this.frame;
    const { x, y, z } = this.flight?.to ?? this.frame.camera;
    return {
      x: (width / 2 - x) / z,
      y: (height / 2 - y) / z,
      zoom: z,
      isFitted: this.isFitted,
      isNear: this.isNear,
      width,
      height,
      entries: this.network.marks.length,
    };
  }

  // ------------------------------------------------------------------------------------ arrangement

  /** `isBrief` while days are played: the finest detail follows when they rest. */
  private cover(isBrief = false, boxes: Plan["boxes"] = []) {
    clearTimeout(this.finish);
    if (isBrief) this.finish = window.setTimeout(() => this.refine(), 350);
    const { plan, network, ink, clouds, fade } = this;
    const there = new Set(this.today.byKey.keys());
    this.clouds = plan.areas.map((area) => {
      const known = clouds.find((cloud) => cloud.area === area);
      const id = cloudId(area, plan, network, there);
      if (known?.id === id && (isBrief || !known.isBrief)) return known;
      return cloudOf(area, plan, network, ink, there, isBrief);
    });
    const old = clouds.filter((cloud) => !this.clouds.includes(cloud));
    this.before =
      old.length + boxes.length > 0 && !this.still.matches
        ? { clouds: old, boxes, fade, at: performance.now() }
        : null;
    this.gates = gatesOf(this.plan, this.network);
  }

  private refine() {
    this.cover();
    this.before = null; // it looks the same, only finer
    this.wake();
  }

  private arrange(isFirst: boolean, isBack = false) {
    const { boxes } = this.plan;
    this.plan = planOf(this.network, this.look.view);
    this.frame.isColumns = this.look.view === "columns";
    this.cover(false, isFirst ? [] : boxes);
    const places = [...this.plan.places.values()];
    const middle = {
      x: places.reduce((sum, { x }) => sum + x, 0) / (places.length || 1),
      y: places.reduce((sum, { y }) => sum + y, 0) / (places.length || 1),
    };
    for (const dot of this.dots) {
      dot.to = this.plan.places.get(dot.mark.key) ?? middle;
      if (isFirst) Object.assign(dot, dot.to);
    }
    if (isFirst && !isBack && !this.still.matches) this.open(middle);
    this.glide = { at: performance.now(), isFirst };
    this.fade = 0;
    if (this.still.matches) this.land();
    this.frame.whole = this.fitted(this.dots, false).z;
    const { chosen } = this.look;
    this.isFitted = true;
    this.isNear = chosen !== null;
    const to = this.fitted(this.isNear ? this.around() : this.dots);
    if (!isFirst) return this.fly(to, 620);
    this.see(to);
    if (isBack) return;
    // it comes a little nearer meanwhile
    const { width, height } = this.frame;
    const by = (at: number, middle: number) => middle - (middle - at) * 0.9;
    this.frame.camera = { z: to.z * 0.9, x: by(to.x, width / 2), y: by(to.y, height / 2) };
    this.fly(to, 900);
  }

  /** The entries appear from the middle outwards, in columns from the left, and then their lines. */
  private open(middle: Point) {
    const now = performance.now();
    const left = Math.min(...this.dots.map(({ to }) => to.x));
    const farOf = ({ to }: Dot) =>
      this.frame.isColumns ? to.x - left : Math.hypot(to.x - middle.x, to.y - middle.y);
    const all = this.dots.map(farOf);
    const least = Math.min(...all);
    const most = Math.max(least + 1, ...all);
    for (const dot of this.dots) {
      dot.since = now + (OPENING * (farOf(dot) - least)) / (most - least);
      dot.x = mix(middle.x, dot.to.x, 0.86);
      dot.y = mix(middle.y, dot.to.y, 0.86);
    }
    this.spread = { at: now + OPENING / 2, isSeen: false };
    this.opened = now + OPENING;
  }

  private land() {
    for (const dot of this.dots) Object.assign(dot, dot.to, { speed: { x: 0, y: 0 } });
    this.frame.bend = this.frame.isColumns ? 1 : 0;
    this.fade = 1;
    this.glide = null;
  }

  /** The chosen entry with all that is connected to it. */
  private around() {
    const { chosen } = this.look;
    if (chosen === null || !this.today.byKey.has(chosen)) return this.dots;
    const { steps } = connectedTo(this.today, chosen);
    return this.dots.filter(({ mark: { key } }) => key === chosen || steps.has(key));
  }

  private connect() {
    const key = this.pointed ?? this.look.chosen;
    if (key === (this.connected?.key ?? null)) return;
    this.connected =
      key === null || !this.today.byKey.has(key) ? null : connectedTo(this.today, key);
    this.connectedAt = performance.now();
    this.wake();
  }

  /** How far the light of a choice has come on a line that ends `step` steps away; beyond 1 it has
   * arrived. */
  private reach(step: number, now: number): number {
    if (this.still.matches || this.connected?.key !== this.look.chosen) return 9;
    return Math.max(0, (now - this.spread.at - (step - 1) * STEP) / REACH);
  }

  private leave() {
    this.hinted = null;
    this.point(null);
    this.events.onReach(null);
  }

  private point(key: string | null) {
    this.pointed = key;
    this.connect();
    this.wake();
  }

  // ----------------------------------------------------------------------------------------- camera

  private room(hasPanel = this.look.chosen !== null): Room {
    const { width, height } = this.frame;
    const isWide = width > NARROW;
    const below = isWide
      ? 58 + this.footer + this.strip
      : hasPanel
        ? height * 0.48
        : 58 + this.strip;
    return {
      left: 20,
      top: 62,
      right: width - (hasPanel && isWide ? PANEL : 20),
      bottom: height - below,
    };
  }

  private fitted(dots: Dot[], hasPanel?: boolean): Camera {
    if (dots.length === 0) return { x: this.frame.width / 2, y: this.frame.height / 2, z: 1 };
    const points = dots.map(({ to }) => to);
    return fitTo(points, this.room(hasPanel), this.frame);
  }

  private see(camera: Camera) {
    this.frame.camera = camera;
    this.flight = null;
    this.events.onMoved();
    this.wake();
  }

  private fly(to: Camera, ms = timeFor(this.frame.camera, to, this.frame)) {
    this.set({ from: this.frame.camera, to, at: performance.now(), ms, speed: this.speed });
  }

  private set(flight: Flight) {
    if (this.still.matches) return this.see(flight.to);
    this.flight = flight;
    this.events.onMoved();
    this.wake();
  }

  /** Shows the chosen entry with its connections, unless they are in sight already. */
  approach() {
    const to = this.fitted(this.around());
    const room = this.room();
    const { camera } = this.frame;
    const isSeen = this.around().every((dot) => {
      const { x, y } = seenAt(dot.to, this.frame);
      return x > room.left + 20 && x < room.right - 30 && y > room.top && y < room.bottom;
    });
    if (!isSeen || to.z > camera.z * 1.3) {
      this.isFitted = true;
      this.isNear = true;
      this.fly(to);
    }
  }

  /** Zooms, and brings what was at `from` to `at`. */
  private nearer(by: number, at: Point, isSoft = false, from = at) {
    const { camera, whole } = this.frame;
    const base = this.flight?.to ?? camera;
    const z = clamp(base.z * by, whole * 0.6, Math.max(2.4, whole * 9));
    const k = z / base.z;
    const to = { z, x: at.x - (from.x - base.x) * k, y: at.y - (from.y - base.y) * k };
    this.isFitted = false;
    if (isSoft) this.set({ to, slows: NOTCH });
    else this.see(to);
  }

  private measureStrip() {
    const strip = this.canvas.parentElement?.querySelector<HTMLElement>(".atlas-time");
    this.strip = strip?.offsetHeight ? strip.offsetHeight + 8 : 0;
  }

  /** Takes the size of the page. */
  private measure() {
    const { canvas, frame } = this;
    frame.width = Math.max(1, canvas.clientWidth);
    frame.height = Math.max(1, canvas.clientHeight);
    this.footer = Number.parseFloat(getComputedStyle(canvas).getPropertyValue("--footer")) || 0;
    this.measureStrip();
    this.sharpness = sharpnessNow();
    for (const each of [canvas, this.light]) {
      each.width = frame.width * this.sharpness;
      each.height = frame.height * this.sharpness;
    }
  }

  /** Another screen may be sharper, with the page as large as before. */
  private watchSharpness() {
    const { signal } = this.stop;
    const changed = () => {
      this.resize();
      this.watchSharpness();
    };
    window
      .matchMedia(`(resolution: ${window.devicePixelRatio}dppx)`)
      .addEventListener("change", changed, { once: true, signal });
  }

  private resize() {
    const { canvas, frame } = this;
    const isAsSharp = this.sharpness === sharpnessNow();
    if (canvas.clientWidth === frame.width && canvas.clientHeight === frame.height && isAsSharp)
      return;
    const { x, y, zoom } = this.spot();
    this.measure();
    if (!isAsSharp) this.names.clear();
    frame.whole = this.fitted(this.dots, false).z;
    this.see(
      this.isFitted
        ? this.fitted(this.isNear ? this.around() : this.dots)
        : { z: zoom, x: frame.width / 2 - x * zoom, y: frame.height / 2 - y * zoom },
    );
    // at once: a new size has emptied the canvas, which would be seen until the next frame
    cancelAnimationFrame(this.request);
    this.tick(performance.now());
  }

  // --------------------------------------------------------------------------------------- one frame

  private wake() {
    this.isChanged = true;
    this.namedAt = 0;
    if (this.request !== 0) return;
    this.last = performance.now();
    this.request = requestAnimationFrame(this.tick);
  }

  private tick = (now: number) => {
    this.request = 0;
    const { frame, look, connected } = this;
    const passed = Math.min(60, Math.max(0, now - this.last));
    this.last = now;
    const isStill = this.still.matches;
    let isBusy = false;
    /** `value` on its way to `goal`. */
    const near = (value: number, goal: number, ms: number, enough: number) => {
      if (isStill || Math.abs(goal - value) <= enough) return goal;
      isBusy = true;
      return value + (goal - value) * (1 - Math.exp(-passed / ms));
    };

    if (this.glide) {
      let far = 0;
      for (const dot of this.dots) if (now > dot.since) far = Math.max(far, spring(dot, passed));
      frame.bend = near(frame.bend, frame.isColumns ? 1 : 0, 130, 0.002);
      // the areas come once most entries are in their place
      this.fade = this.glide.isFirst
        ? smooth(0, 600, now - this.glide.at)
        : smooth(120, 520, now - this.glide.at);
      if (far * frame.camera.z > 0.3 || this.fade < 1) isBusy = true;
      else this.land();
    }
    if (this.flight) {
      const at = flown(this.flight, frame.camera, now, passed, frame);
      frame.camera = at ?? this.flight.to;
      if (at) isBusy = true;
      else this.flight = null;
    }
    this.speed =
      passed < 1 ? STILL : speedOf(this.seen ?? frame.camera, frame.camera, passed, frame);
    this.seen = frame.camera;
    if (this.before) isBusy = true;
    const leans = isStill || frame.isColumns ? 0 : 1;
    frame.tilt = {
      x: near(frame.tilt.x, (this.lean.x + clamp(this.speed.x * 0.7, -2, 2)) * leans, 160, 0.004),
      y: near(frame.tilt.y, (this.lean.y + clamp(this.speed.y * 0.7, -2, 2)) * leans, 160, 0.004),
    };
    frame.rush = near(frame.rush, clamp(this.speed.z * 30, -0.12, 0.12) * leans, 120, 0.0004);
    if (now - this.namedAt > 110 || !isBusy) {
      this.placeNames();
      this.namedAt = now;
    }
    const hushed = !connected ? 0 : look.chosen === null ? 0.6 : 1;
    this.hush = near(this.hush, hushed, 90, 0.005);
    if (!isStill && now - this.spread.at < SPREAD) isBusy = true;
    const pointed = isStill ? undefined : this.byKey.get(this.pointed ?? this.hinted ?? "");
    const other = connected ? mix(1, 0.13, hushed) : 0.13;
    for (const dot of this.dots) {
      const { key, kind } = dot.mark;
      const isOn =
        key === this.hinted ||
        (connected
          ? key === connected.key || connected.steps.has(key)
          : look.kind === null || kind === look.kind);
      const step = connected?.steps.get(key) ?? 0;
      const isReached = step === 0 || this.spread.isSeen || this.reach(step, now) > 0.6;
      dot.shown = near(
        dot.shown,
        !dot.isThere || now < dot.since ? 0 : isOn ? (isReached ? 1 : 0.4) : other,
        90,
        0.01,
      );
      // what is pointed at grows, and what is connected to it leans towards it
      dot.lift = near(dot.lift, dot === pointed ? 1 : 0, 55, 0.01);
      const isPulled = pointed?.mark.key === connected?.key && connected?.steps.get(key) === 1;
      const [dx, dy] = isPulled && pointed ? [pointed.x - dot.x, pointed.y - dot.y] : [0, 0];
      const pull =
        Math.min(5, Math.hypot(dx, dy) * frame.camera.z * 0.15) / (Math.hypot(dx, dy) || 1);
      dot.pull.x = near(dot.pull.x, dx * pull, 80, 0.05);
      dot.pull.y = near(dot.pull.y, dy * pull, 80, 0.05);
      if (!isStill && now - dot.since < ARRIVAL) isBusy = true;
      dot.named = near(dot.named, dot.side && isReached && now >= dot.since ? 1 : 0, 90, 0.01);
    }
    const isFresh = connected !== null && now - this.connectedAt < 400;
    if (isBusy || this.isChanged || isFresh) this.draw(now, isBusy);
    this.isChanged = isBusy;
    if (this.run(now) || isFresh) isBusy = true;
    if (isBusy) this.request = requestAnimationFrame(this.tick);
    else this.speed = STILL;
  };

  private first() {
    return new Set([this.look.chosen, this.pointed, this.hinted].filter((key) => key !== null));
  }

  private nameOf(dot: Dot) {
    return this.names.of(dot, {
      near: nearness(this.frame),
      view: this.look.view,
      isFirst: this.first().has(dot.mark.key),
      isFocused: this.connected !== null,
    });
  }

  private placeNames() {
    const { frame, dots, connected, look } = this;
    const origin = this.canvas.getBoundingClientRect();
    const covers = this.canvas.parentElement?.querySelectorAll("[data-over]") ?? [];
    const taken = [...covers].flatMap((element): Box[] => {
      const { left, top, right, bottom, width } = element.getBoundingClientRect();
      if (width === 0) return [];
      const [x, y] = [origin.left, origin.top];
      return [[left - x - 6, top - y - 6, right - x + 6, bottom - y + 6]];
    });
    if (this.footer > 0)
      taken.push([0, frame.height - this.footer, frame.width, frame.height + this.footer]);
    if (look.chosen === null) for (const title of this.titles()) taken.push(boxOfTitle(title));
    const sides = placeNames({
      ...{ frame, connected, kind: look.kind, taken, first: this.first() },
      dots: dots.filter(({ isThere }) => isThere),
      sizeOf: (dot) => this.nameOf(dot),
    });
    for (const dot of dots) dot.side = sides.get(dot) ?? null;
  }

  /** The line between two entries: its start, two points that bend it, and its end. */
  private curve({ a, b }: Wire) {
    const { frame } = this;
    const { bend } = frame;
    const from = dotAt(a, frame);
    const to = dotAt(b, frame);
    const { detector, kind } = a.mark;
    // lines that leave an area run together first
    const gate =
      kind === "problem" && detector !== null && b.mark.detector !== detector
        ? this.gates.get(detector)
        : undefined;
    if (gate && !frame.isColumns) {
      const at = seenAt(gate, frame);
      return [
        ...[from.x, from.y, mix(from.x, at.x, 0.72), mix(from.y, at.y, 0.72)],
        ...[mix(to.x, at.x, 0.55), mix(to.y, at.y, 0.55), to.x, to.y],
      ] as Curve;
    }
    const [dx, dy] = [to.x - from.x, to.y - from.y];
    const x = (from.x + to.x) / 2 - dy * 0.09;
    const y = (from.y + to.y) / 2 + dx * 0.09;
    const third = 2 / 3;
    return [
      from.x,
      from.y,
      mix(mix(from.x, x, third), from.x + dx / 2, bend),
      mix(mix(from.y, y, third), from.y, bend),
      mix(mix(to.x, x, third), to.x - dx / 2, bend),
      mix(mix(to.y, y, third), to.y, bend),
      to.x,
      to.y,
    ] as Curve;
  }

  /** The light at the ends of the lines that grow in this frame. */
  private sparks: (Point & { kind: Kind; shown: number })[] = [];

  /** A line that has just come begins at the entry that is new. */
  private grow(wire: Wire, now: number, follow: (curve: Curve) => void) {
    const { a, b } = wire;
    const share = this.still.matches ? 1 : (now - Math.max(a.since, b.since)) / GROWTH;
    const curve = this.curve(wire);
    if (share >= 1) follow(curve);
    else if (share > 0) {
      const part = partOf(b.since > a.since ? backOf(curve) : curve, share);
      follow(part);
      this.sparks.push({
        kind: wire.kind,
        x: part[6],
        y: part[7],
        shown: Math.sin(Math.PI * share),
      });
    }
  }

  /** The same, from what is nearer to the chosen entry. */
  private wayOf(wire: Wire): Curve {
    const curve = this.curve(wire);
    const stepsTo = (key: string) => this.connected?.steps.get(key) ?? 0;
    return stepsTo(wire.from) <= stepsTo(wire.to) ? curve : backOf(curve);
  }

  private draw(now: number, isMoving: boolean) {
    const { g, ink, frame, look, connected, fade, hush } = this;
    const { width, height, camera, tilt } = frame;
    const { isDark } = ink;
    const isMany = frame.size === "many";
    const { sharpness } = this;
    g.setTransform(sharpness, 0, 0, sharpness, 0, 0);
    g.clearRect(0, 0, width, height);
    if (isDark) {
      const wrap = (value: number, most: number) => ((value % most) + most) % most;
      g.fillStyle = "#cfd8e6";
      for (const { x, y, depth, r, shown } of DUST) {
        g.globalAlpha = shown;
        const at = wrap(x * width + camera.x * depth - tilt.x * 5, width);
        const down = wrap(y * height + camera.y * depth - tilt.y * 5, height);
        g.beginPath();
        if (r < 0.8) g.rect(at - r, down - r, 2 * r, 2 * r);
        else g.arc(at, down, r, 0, 2 * Math.PI);
        g.fill();
      }
    }

    const dim = mix(1, 0.4, hush);
    g.imageSmoothingQuality = isMoving ? "low" : "high";
    const { before } = this;
    const arrived = before ? clamp((now - before.at) / 260, 0, 1) : 1;
    const leaving = (1 - arrived) * (before?.fade ?? 0);
    const isKept = ({ area }: Cloud) => before?.clouds.some((cloud) => cloud.area === area);
    const shown = [
      ...(before?.clouds ?? []).map((cloud) => ({ cloud, share: leaving })),
      ...this.clouds.map((cloud) => ({ cloud, share: fade * (isKept(cloud) ? arrived : 1) })),
    ];
    // an area with an entry in focus stays clearer
    const isOn = (key: string) => key === connected?.key || connected?.steps.has(key);
    if (connected) this.inFocus = new Set(this.plan.areas.filter(({ keys }) => keys.some(isOn)));
    for (const { cloud, share } of shown)
      this.drawArea(cloud, share * mix(1, this.inFocus.has(cloud.area) ? 0.75 : 0.4, hush));
    if (arrived === 1) this.before = null;
    g.lineWidth = 1;
    const boxes = [
      ...(before?.boxes ?? []).map((box) => ({ box, share: leaving })),
      ...this.plan.boxes.map((box) => ({ box, share: fade })),
    ];
    for (const { box, share } of boxes) {
      const { key, tone, x, y, w, h } = box;
      const isOn = connected && (key === connected.key || connected.steps.has(key));
      const at = seenAt({ x: x - w / 2, y: y - h / 2 }, frame);
      const color = toneOf(ink, tone);
      g.globalAlpha = share * (isOn ? 1 : dim) * (this.byKey.get(key)?.isThere ? 1 : 0);
      const shape = (by: number) => {
        g.beginPath();
        const round = Math.min(28, 60 * camera.z);
        g.roundRect(at.x + by, at.y + by * 1.5, w * camera.z, h * camera.z, round);
      };
      if (!isDark) {
        g.fillStyle = alpha(ink.cast, 0.045);
        for (const by of [3, 2, 1]) {
          shape(by);
          g.fill();
        }
      }
      shape(0);
      if (!isDark) {
        g.fillStyle = alpha(ink.paper, 0.9);
        g.fill();
      }
      g.fillStyle = alpha(color, isDark ? 0.11 : 0.09);
      g.fill();
      g.strokeStyle = alpha(color, isDark ? 0.28 : 0.45);
      g.stroke();
    }

    // lines: quiet at rest, clear for the entry in focus
    g.lineCap = "round";
    const follow = ([x, y, ...rest]: Curve) => {
      g.moveTo(x, y);
      g.bezierCurveTo(...rest);
    };
    // light adds up where many lines run together, ink does not
    const isCrowd = connected !== null && connected.steps.size > 40;
    if (isDark && !isCrowd) g.globalCompositeOperation = "lighter";
    g.lineWidth = isMany ? 0.9 : 1.2;
    const rest =
      (isMany ? (frame.isColumns ? 0.22 : 0.36) : 0.62) *
      mix(look.kind ? 0.4 : 1, isCrowd ? 0 : 0.2, hush) *
      (isDark ? 1 : 1.5);
    const curves: { kind: Kind; curve: Curve }[] = [];
    if (rest > 0.002)
      for (const wire of this.wires)
        if (!wire.isQuiet && wire.a.isThere && wire.b.isThere)
          this.grow(wire, now, (curve) => curves.push({ kind: wire.kind, curve }));
    // they grow stronger towards what is used: drawn in pieces, as a gradient for each takes too long
    const pieces = connected ? 1 : PIECES; // behind others it is not seen
    g.lineCap = "butt";
    for (const kind of ["study", "samples", "evaluator", "problem"] as const) {
      g.strokeStyle = ink[kind];
      for (let i = 0; i < pieces; i++) {
        g.globalAlpha = rest * (kind === "study" ? 0.8 : mix(0.28, 1, ((i + 0.5) / pieces) ** 2));
        g.beginPath();
        for (const each of curves)
          if (each.kind === kind) follow(pieceOf(each.curve, i / pieces, (i + 1) / pieces));
        g.stroke();
      }
    }
    g.lineCap = "round";
    if (connected) {
      const appears = this.still.matches ? 1 : smooth(0, 180, now - this.connectedAt);
      const isChosen = connected.key === look.chosen;
      const lit = this.wires.flatMap((wire) => {
        const step = connected.lines.get(wire.id);
        if (step === undefined) return [];
        const come = this.reach(step, now);
        const whole = this.curve(wire);
        const colors = { from: ink[wire.a.mark.kind], to: ink[wire.b.mark.kind], step, whole };
        const at = (curve: Curve, strong: number) => {
          return { ...colors, curve, strong, like: `${colors.from}${colors.to}${step}/${strong}` };
        };
        return [
          // seen before it was chosen, it stays while the light is on its way
          ...(!isChosen || (come < 1 && this.spread.isSeen) ? [at(whole, 0.75)] : []),
          ...(isChosen && come > 0
            ? [at(come < 1 ? partOf(this.wayOf(wire), come) : whole, 1)]
            : []),
        ];
      });
      if (isCrowd) {
        // in pieces, too
        g.lineCap = "butt";
        const alike = new Map(lit.map((each) => [each.like, each]));
        for (const { from, to, step, strong, like } of alike.values())
          for (const [i, [start, end]] of CROWD_PIECES.entries()) {
            g.strokeStyle = mixed(from, to, i / 2);
            g.lineWidth = step === 1 ? 1.2 : 0.8;
            g.globalAlpha = appears * strong * (step === 1 ? 0.62 : 0.4);
            g.beginPath();
            for (const each of lit) if (each.like === like) follow(pieceOf(each.curve, start, end));
            g.stroke();
          }
      }
      // first what sets them apart: a glow in the dark, on paper a white edge as roads have
      else
        for (const [wider, share, isPaper] of isDark ? DARK_STROKES : PAPER_STROKES)
          for (const { curve, whole, step, strong, from, to } of lit) {
            const color = g.createLinearGradient(whole[0], whole[1], whole[6], whole[7]);
            color.addColorStop(0, from);
            color.addColorStop(0.5, to);
            g.strokeStyle = isPaper ? ink.paper : color;
            g.lineWidth = (step === 1 ? 2 : 1.3) + wider;
            g.globalAlpha = appears * strong * (step === 1 ? 0.95 : 0.6) * share;
            g.beginPath();
            follow(curve);
            g.stroke();
          }
    }
    g.globalCompositeOperation = "source-over";

    if (isDark) {
      g.globalCompositeOperation = "lighter";
      for (const dot of this.dots) {
        const { mark, shown } = dot;
        if (mark.isUnused) continue;
        const { x, y } = dotAt(dot, frame);
        const r = dotSize(dot, frame) * (isCommon(mark) ? 5 : 4.2) + 3;
        g.globalAlpha = shown * (mark.kind === "problem" ? 0.35 : 0.75);
        g.drawImage(ink.glows[mark.kind], x - r, y - r, 2 * r, 2 * r);
        // the light of what many use reaches far
        if (!isCommon(mark) && mark.key !== look.chosen) continue;
        const far = Math.min(260, r * 2.4);
        g.globalAlpha *= 0.7;
        g.drawImage(ink.glows[mark.kind], x - far, y - far, 2 * far, 2 * far);
      }
      g.globalCompositeOperation = "source-over";
    }
    for (const { kind, x, y, shown } of this.sparks) {
      g.globalAlpha = shown;
      for (const r of [9, 4]) g.drawImage(ink.glows[kind], x - r, y - r, 2 * r, 2 * r);
    }
    this.sparks = [];
    const first = this.first();
    for (const dot of this.dots) {
      const { mark, shown } = dot;
      const { x, y } = dotAt(dot, frame);
      if (shown < 0.01 || x < -60 || y < -60 || x > width + 60 || y > height + 60) continue;
      const r = dotSize(dot, frame) * (mark.isUnused ? 0.85 : 1);
      g.globalAlpha = shown * (mark.isUnused ? 0.6 : 1);
      drawMark(g, ink, mark.kind, x, y, r);
      const age = (now - dot.since) / ARRIVAL;
      if (age > 0 && age < 1 && dot.since > this.opened && !this.still.matches) {
        g.globalAlpha = (1 - age) ** 2 * 0.7;
        g.strokeStyle = ink[mark.kind];
        g.lineWidth = 1.5;
        g.beginPath();
        g.arc(x, y, r + 3 + 14 * (1 - (1 - age) ** 3), 0, 2 * Math.PI);
        g.stroke();
      }
      if (!first.has(mark.key)) continue;
      g.globalAlpha = mark.key === look.chosen ? 0.9 : 0.5;
      g.strokeStyle = ink[mark.kind];
      g.lineWidth = 1.5;
      g.beginPath();
      // around what is chosen it closes in, which leads the eye there
      const left = this.still.matches ? 0 : clamp(1 - (now - this.spread.at) / 420, 0, 1) ** 3;
      g.arc(x, y, r + 6 + (mark.key === look.chosen ? 46 * left : 0), 0, 2 * Math.PI);
      g.stroke();
    }

    g.textAlign = "center";
    g.lineJoin = "round";
    g.lineWidth = 3;
    g.strokeStyle = alpha(ink.bg, 0.5);
    for (const { name, x, y, letters, color, shown, cloud } of this.titles()) {
      g.globalAlpha = shown * fade;
      g.font = `${cloud ? 560 : 500} ${letters}px ${FONT}`;
      g.letterSpacing = cloud?.area.tone == null ? "0px" : "0.14em"; // wide, as lands on maps
      g.fillStyle = color;
      g.strokeText(name, x, y);
      g.fillText(name, x, y);
    }
    g.letterSpacing = "0px";
    // at rest, names are on whole pixels and crisp
    const snap = isMoving ? (value: number) => value : Math.round;
    for (const dot of this.dots) {
      if (dot.side) this.lastSides.set(dot, dot.side);
      const side = this.lastSides.get(dot);
      if (dot.named <= 0.01 || !side) continue;
      const name = this.nameOf(dot);
      const [left, top, right] = boxAt(dot, side, name, frame);
      const { image, w, h } = this.names.picture(name, side, ink);
      const x =
        side === "right" ? left - 4 : side === "left" ? right + 4 - w : (left + right - w) / 2;
      g.globalAlpha = dot.named * (dot.mark.isUnused ? 0.75 : 1) * mix(0.3, 1, dot.shown);
      g.drawImage(image, snap(x), snap(top - 4), w, h);
    }
    g.globalAlpha = 1;
  }

  /** An area: gas with a rim of light in the dark; on paper land with a coast, deeper in color where its
   * entries are dense. */
  private drawArea({ area, image, heights, shallows, ...at }: Cloud, shown: number) {
    const { g, ink } = this;
    const { isDark } = ink;
    const { x, y, z } = this.frame.camera;
    const color = toneOf(ink, area.tone);
    const isApart = area.tone === null;
    g.save();
    g.transform(z, 0, 0, z, x, y);
    g.strokeStyle = color;
    g.lineWidth = 1 / z;
    shallows.forEach((path, i) => {
      g.globalAlpha = (shown * 0.34) / (i + 1);
      g.stroke(path);
    });
    if (!isDark)
      heights.forEach((path, i) => {
        if (isApart && i > 0) return;
        if (i === 0) {
          g.globalAlpha = shown * (isApart ? 0.45 : 0.9);
          g.fillStyle = ink.paper;
          g.fill(path);
        }
        g.globalAlpha = shown * (isApart ? 0.05 : 0.12);
        g.fillStyle = color;
        g.fill(path);
      });
    g.globalAlpha = shown;
    g.drawImage(image, at.x, at.y, at.w, at.h);
    if (isApart) g.setLineDash([4 / z, 4 / z]);
    else if (isDark) {
      // the light comes from the upper left
      const light = g.createLinearGradient(at.x, at.y, at.x + at.w, at.y + at.h);
      light.addColorStop(0.2, alpha(mixed(color, "#ffffff", 0.55), 0.95));
      light.addColorStop(0.55, alpha(color, 0.5));
      light.addColorStop(0.85, alpha(color, 0.22));
      g.strokeStyle = light;
    }
    heights.forEach((path, i) => {
      if (isApart && i > 0) return;
      g.globalAlpha = shown * (isApart ? (isDark ? 0.3 : 0.5) : i > 0 ? 0.16 : isDark ? 1 : 0.8);
      g.lineWidth = (i === 0 ? 1.4 : 1) / z;
      g.stroke(path);
    });
    g.restore();
  }

  /** Where a name stood, while it fades. */
  private lastSides = new WeakMap<Dot, "below" | "right" | "left" | "above">();

  /** Lets light run from what is used to what uses it, for a while. Gives whether it goes on. */
  private run(now: number): boolean {
    const { over, frame, connected, ink } = this;
    const passed = now - Math.max(this.connectedAt, this.spread.at);
    const isOn = connected !== null && !this.still.matches && passed < LIGHT;
    if (!isOn && !this.isLit) return false;
    this.isLit = isOn;
    const { sharpness } = this;
    over.setTransform(sharpness, 0, 0, sharpness, 0, 0);
    over.clearRect(0, 0, frame.width, frame.height);
    if (!isOn) return false;
    const isCrowd = connected.steps.size > 40;
    const isChosen = connected.key === this.look.chosen;
    const begin = isChosen ? 500 : 100;
    const shown = smooth(begin, begin + 400, passed) * (1 - smooth(LIGHT - 1000, LIGHT, passed));
    for (const wire of this.wires) {
      const step = connected.lines.get(wire.id);
      if (step === undefined) continue;
      const glow = ([x, y]: readonly [number, number], r: number, strong: number) => {
        over.globalAlpha = strong * (isCrowd ? 0.7 : 1);
        for (const size of isCrowd ? [r * 0.55, r * 0.28] : [r, r / 2])
          over.drawImage(ink.glows[wire.kind], x - size, y - size, 2 * size, 2 * size);
      };
      const come = this.reach(step, now);
      const end = connected.steps.get(wire.from) === step ? wire.a : wire.b;
      // the light of the choice leads each line, and flares up around what it reaches
      if (come > 0 && come < 1.8)
        glow(
          pointOn(this.wayOf(wire), Math.min(1, come)),
          mix(16, 8 + 2.4 * dotSize(end, frame), smooth(0.7, 1.1, come)),
          1.8 - Math.max(1, come),
        );
      const u = 1 - ((now / 2400 + wire.phase) % 1);
      if (shown > 0) glow(pointOn(this.curve(wire), u), 9, shown * Math.sin(Math.PI * u));
    }
    return true;
  }

  /** The names of the areas, or of the columns. */
  private titles(): Title[] {
    const { frame, ink, hush } = this;
    if (frame.isColumns)
      return this.plan.titles.map(({ name, ...at }) => ({
        ...{ name, ...seenAt(at, frame), letters: 13, color: ink.muted, cloud: null },
        shown: mix(1, 0.5, hush),
      }));
    const isNear = 1 - 0.7 * smooth(2, 4.5, nearness(frame));
    return this.clouds.flatMap((cloud) => {
      if (cloud.isEmpty) return [];
      const { name, tone } = cloud.area;
      const isApart = tone === null;
      return {
        ...{ name, ...seenAt(cloud.title, frame), cloud },
        letters: isApart ? 12 : frame.size === "few" ? 15 : 17,
        // on paper darker than the coast, to be read well
        color: isApart ? ink.muted : mixed(toneOf(ink, tone), "#000000", ink.isDark ? 0 : 0.25),
        shown: isNear * mix(isApart ? 0.75 : 0.9, 0.35, hush),
      };
    });
  }

  // ----------------------------------------------------------------------------------------- pointer

  private dotUnder({ x, y }: Point): Dot | null {
    let best: Dot | null = null;
    let least = 9; // pixels beside a mark that still count
    for (const dot of this.dots) {
      const at = dotAt(dot, this.frame);
      if (!dot.isThere) continue;
      const far = Math.hypot(at.x - x, at.y - y) - dotSize(dot, this.frame);
      if (far < least) {
        least = far;
        best = dot;
      }
    }
    const named = (dot: Dot) => {
      if (!dot.side) return false;
      const [left, top, right, bottom] = boxAt(dot, dot.side, this.nameOf(dot), this.frame);
      return x > left && x < right && y > top && y < bottom;
    };
    return best ?? this.dots.find(named) ?? null;
  }

  private cloudUnder({ x, y }: Point): Cloud | null {
    const title = this.titles().find((title) => {
      const [left, top, right, bottom] = boxOfTitle(title);
      return title.shown > 0.3 && x > left && x < right && y > top - 4 && y < bottom + 4;
    });
    return title?.cloud ?? null;
  }

  private listen() {
    const { canvas } = this;
    const { signal } = this.stop;
    const spot = (event: MouseEvent): Point => {
      const { left, top } = canvas.getBoundingClientRect();
      return { x: event.clientX - left, y: event.clientY - top };
    };
    const on = <K extends keyof HTMLElementEventMap>(
      name: K,
      act: (event: HTMLElementEventMap[K]) => void,
      passive = true,
    ) => canvas.addEventListener(name, act, { signal, passive });

    on("pointerdown", (event) => {
      if (event.button !== 0) return;
      canvas.setPointerCapture(event.pointerId);
      const at = spot(event);
      this.touches.set(event.pointerId, at);
      const isCatch = this.flight !== null;
      if (isCatch) {
        // whatever moves is caught, and stays where it is
        this.flight = null;
        this.isFitted = false;
        this.events.onMoved();
      }
      this.trail = [];
      const isPinch = this.touches.size > 1;
      this.press = { at, camera: this.frame.camera, isMoved: isPinch, isPinch, isCatch };
    });
    on("pointermove", (event) => {
      const at = spot(event);
      const before = this.touches.get(event.pointerId);
      if (before && this.press) {
        this.touches.set(event.pointerId, at);
        this.drag(event.pointerId, before, at, event.timeStamp);
      } else if (event.pointerType !== "touch") this.hover(at);
    });
    const release = (event: PointerEvent) => {
      const { press } = this;
      this.touches.delete(event.pointerId);
      delete canvas.dataset.drag;
      if (this.touches.size === 0) this.press = null;
      if (event.type !== "pointerup" || !press) return;
      // who only stops the map does not mean to clear the choice
      if (!press.isMoved && !(press.isCatch && !this.dotUnder(spot(event))))
        this.choose(spot(event));
      else if (!press.isPinch) this.letGo(event.timeStamp);
    };
    on("pointerup", release);
    on("pointercancel", release);
    on("pointerleave", () => {
      clearTimeout(this.wait);
      this.lean = { x: 0, y: 0 };
      this.hinted = null;
      this.point(null);
    });
    on(
      "wheel",
      (event) => {
        event.preventDefault();
        const lines = event.deltaMode === 1 ? 16 : 1; // Firefox may count in lines
        const by = event.deltaY * lines * (event.ctrlKey ? 0.01 : 0.0016);
        const at = spot(event);
        // a touchpad leads the map itself, the wheel of a mouse jumps
        const isNotch = Math.abs(event.deltaY * lines) >= 50 && !this.press;
        if (!isNotch || (this.flight && !("slows" in this.flight))) this.flight = null;
        this.nearer(Math.exp(-by), at, isNotch);
        // a drag goes on from here
        if (this.press)
          this.press = { ...this.press, at, camera: this.frame.camera, isMoved: true };
      },
      false,
    );
    on("keydown", (event) => this.key(event), false);
    on("blur", () => this.leave());
  }

  private drag(id: number, before: Point, at: Point, now: number) {
    const { press } = this;
    if (!press) return;
    const other = [...this.touches].find(([each]) => each !== id)?.[1];
    if (other) {
      const far = (point: Point) => Math.hypot(point.x - other.x, point.y - other.y);
      const middle = (point: Point) => ({
        x: (point.x + other.x) / 2,
        y: (point.y + other.y) / 2,
      });
      this.nearer(far(at) / (far(before) || 1), middle(at), false, middle(before));
      return;
    }
    if (press.isPinch) return;
    const [dx, dy] = [at.x - press.at.x, at.y - press.at.y];
    if (!press.isMoved && Math.hypot(dx, dy) <= 4) return;
    press.isMoved = true;
    this.isFitted = false;
    this.canvas.dataset.drag = "true";
    this.see({ ...press.camera, x: press.camera.x + dx, y: press.camera.y + dy });
    this.trail = [...this.trail.filter((each) => now - each.at < 90), { ...at, at: now }];
  }

  /** The map goes on as it was dragged, but not away from what is on it. */
  private letGo(now: number) {
    const speed = thrown(this.trail, now);
    if (!speed || this.still.matches) return;
    const { camera, width, height } = this.frame;
    const to = pushed(camera, speed, PUSH, this.frame);
    const places = this.dots.map((dot) => dot.to);
    const held = (from: number, to: number, middle: number, at: number[]) => {
      const [low, high] = [
        middle - Math.max(...at) * camera.z,
        middle - Math.min(...at) * camera.z,
      ];
      return clamp(to, Math.min(low, from), Math.max(high, from));
    };
    to.x = held(
      camera.x,
      to.x,
      width / 2,
      places.map(({ x }) => x),
    );
    to.y = held(
      camera.y,
      to.y,
      height / 2,
      places.map(({ y }) => y),
    );
    if (Math.hypot(to.x - camera.x, to.y - camera.y) > 6) this.set({ to, slows: PUSH });
  }

  private hover(at: Point) {
    const { width, height } = this.frame;
    this.lean = { x: 1 - (at.x / width) * 2, y: 1 - (at.y / height) * 2 };
    const dot = this.dotUnder(at);
    this.canvas.dataset.pointing = String(dot !== null || this.cloudUnder(at) !== null);
    const key = dot && dot.mark.key !== this.look.chosen ? dot.mark.key : null;
    clearTimeout(this.wait);
    this.hinted = key; // at once; its connections, only where the pointer stays for a moment
    if (key !== this.pointed) this.wait = window.setTimeout(() => this.point(key), key ? 40 : 110);
    this.wake();
  }

  private choose(at: Point) {
    clearTimeout(this.wait);
    const dot = this.dotUnder(at);
    const cloud = dot ? null : this.cloudUnder(at);
    if (cloud) {
      if (this.look.chosen !== null) this.events.onChoose(null);
      const { keys } = cloud.area;
      this.isFitted = false;
      this.fly(
        this.fitted(
          this.dots.filter(({ mark }) => keys.includes(mark.key)),
          false,
        ),
      );
    } else if (dot || this.look.chosen !== null)
      this.events.onChoose(dot && dot.mark.key !== this.look.chosen ? dot.mark.key : null);
  }

  private key(event: KeyboardEvent) {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const { key } = event;
    const way = ARROWS[key];
    if (way) this.go(way);
    else if (key === "Enter" && this.pointed !== null) {
      if (this.pointed !== this.look.chosen) this.events.onChoose(this.pointed);
    } else if (key === "Escape" && this.pointed !== null) this.leave();
    else if (key === "+" || key === "=") this.zoom(1.6);
    else if (key === "-") this.zoom(1 / 1.6);
    else if (key === "0") this.all();
    else return;
    event.preventDefault();
  }

  /** To the nearest entry that way; at first to the most connected one. */
  private go([right, down]: [number, number]) {
    const now = this.byKey.get(this.pointed ?? this.look.chosen ?? "");
    let best: Dot | null = null;
    let least = Number.POSITIVE_INFINITY;
    for (const dot of this.dots) {
      if (dot === now || !dot.isThere) continue;
      const [dx, dy] = [dot.to.x - (now?.to.x ?? 0), dot.to.y - (now?.to.y ?? 0)];
      const along = dx * right + dy * down;
      if (now && along <= 1) continue;
      const far = now ? along + Math.abs(dx * down + dy * right) * 2.2 : -dot.degree;
      if (far < least) {
        least = far;
        best = dot;
      }
    }
    if (!best) return;
    this.hinted = null;
    this.point(best.mark.key);
    this.events.onReach(best.mark);
    // keep it in sight
    const room = this.room();
    const { x, y } = seenAt(best.to, this.frame);
    const by = {
      x: clamp(x, room.left + 60, Math.max(room.left + 60, room.right - 60)) - x,
      y: clamp(y, room.top + 40, Math.max(room.top + 40, room.bottom - 40)) - y,
    };
    if (by.x === 0 && by.y === 0) return;
    const { camera } = this.frame;
    this.isFitted = false;
    this.fly({ ...camera, x: camera.x + by.x, y: camera.y + by.y }, 260);
  }
}

const sharpnessNow = () => Math.min(2, window.devicePixelRatio || 1);

function boxOfTitle({ name, x, y, letters }: Title): Box {
  const half = name.length * letters * 0.38;
  return [x - half, y - letters, x + half, y + 4];
}
