// How the map moves. Every movement can be caught and led elsewhere at any time: a new one takes over
// the speed of the one before.

import { between, type Camera, clamp, type Dot, type Frame, mix, smooth } from "./camera";
import type { Point } from "./places";

/** How fast the camera moves, in pixels per ms, and its zoom, as the logarithm per ms. */
export interface Speed extends Point {
  z: number;
}
export const STILL: Speed = { x: 0, y: 0, z: 0 };

/** On its way to `to`: along a path of `ms`, or ever slower, as what is pushed. */
export type Flight = { to: Camera } & (
  | { from: Camera; at: number; ms: number; speed: Speed }
  | { slows: number }
);

/** How long a push lasts, and a notch of the wheel, in ms. */
export const PUSH = 280;
export const NOTCH = 60;
/** How long the speed of one flight is felt in the next. */
const HANDOVER = 110;

const middleOf = ({ width, height }: Frame) => ({ x: width / 2, y: height / 2 });

/** `camera` after `ms` at this speed. */
export function pushed(camera: Camera, speed: Speed, ms: number, frame: Frame): Camera {
  const { x, y } = middleOf(frame);
  const k = Math.exp(speed.z * ms);
  return {
    z: camera.z * k,
    x: x - (x - camera.x) * k + speed.x * ms,
    y: y - (y - camera.y) * k + speed.y * ms,
  };
}

export function speedOf(from: Camera, to: Camera, ms: number, frame: Frame): Speed {
  const { x, y } = middleOf(frame);
  const k = to.z / from.z;
  return {
    z: Math.log(k) / ms,
    x: (to.x - x + (x - from.x) * k) / ms,
    y: (to.y - y + (y - from.y) * k) / ms,
  };
}

/** Where the pointer was in a drag, and when. */
export type Trace = Point & { at: number };

/** The speed with which a drag lets go at `now`; `null` if it stood still before. */
export function thrown(trail: Trace[], now: number): Speed | null {
  const [first, last] = [trail[0], trail.at(-1)];
  if (!first || !last || now - last.at > 50 || last.at - first.at < 8) return null;
  const ms = last.at - first.at;
  return { x: (last.x - first.x) / ms, y: (last.y - first.y) / ms, z: 0 };
}

/** The way from one camera to another that is the shortest to the eye: far ones are flown to in an
 * arc, out and in again (van Wijk and Nuij, 2003). */
export function pathOf(from: Camera, to: Camera, frame: Frame) {
  const bend = 1.3; // the higher, the more it zooms out on the way
  const middle = middleOf(frame);
  const window = Math.max(frame.width, frame.height);
  const [x0, y0] = [(middle.x - from.x) / from.z, (middle.y - from.y) / from.z];
  const [dx, dy] = [(middle.x - to.x) / to.z - x0, (middle.y - to.y) / to.z - y0];
  const [w0, w1] = [window / from.z, window / to.z];
  const far = Math.hypot(dx, dy) * bend ** 2;
  if (far < w0 * 1e-3)
    return {
      length: Math.abs(Math.log(w1 / w0)) / bend,
      at: (share: number) => between(from, to, share, middle),
    };
  const r0 = -Math.asinh((w1 ** 2 - w0 ** 2 + far ** 2) / (2 * w0 * far));
  const r1 = -Math.asinh((w1 ** 2 - w0 ** 2 - far ** 2) / (2 * w1 * far));
  return {
    length: (r1 - r0) / bend,
    at: (share: number): Camera => {
      const r = mix(r0, r1, share);
      const way = (w0 / far) * (Math.cosh(r0) * Math.tanh(r) - Math.sinh(r0));
      const z = (window * Math.cosh(r)) / (w0 * Math.cosh(r0));
      return { z, x: middle.x - (x0 + dx * way) * z, y: middle.y - (y0 + dy * way) * z };
    },
  };
}

/** How long a flight takes: the farther, the longer, but never long. */
export const timeFor = (from: Camera, to: Camera, frame: Frame) =>
  clamp(320 + 260 * pathOf(from, to, frame).length, 380, 950);

/** Leaves softly but soon, and takes its time to arrive. */
const leave = (t: number) => smooth(0, 1, 1 - (1 - t) ** 1.9);

/** Where a flight is at `now`, `passed` ms after `camera`; `null` once it has arrived. */
export function flown(
  flight: Flight,
  camera: Camera,
  now: number,
  passed: number,
  frame: Frame,
): Camera | null {
  const { to } = flight;
  if ("slows" in flight) {
    const next = between(camera, to, 1 - Math.exp(-passed / flight.slows), middleOf(frame));
    const left = Math.hypot(next.x - to.x, next.y - to.y);
    return left < 0.4 && Math.abs(next.z / to.z - 1) < 1e-3 ? null : next;
  }
  const t = clamp((now - flight.at) / flight.ms, 0, 1);
  if (t === 1) return null;
  const since = HANDOVER * (1 - Math.exp(-Math.max(0, now - flight.at) / HANDOVER));
  return pathOf(pushed(flight.from, flight.speed, since, frame), to, frame).at(leave(t));
}

/** Draws an entry to its place, the more connected ones more slowly, and without swinging past it.
 * Gives how far it still is. */
export function spring(dot: Dot, ms: number): number {
  const { to, speed, radius } = dot;
  const pull = 0.0155 - 0.0055 * clamp((radius - 8) / 24, 0, 1);
  const left = Math.exp(-pull * ms);
  const [dx, dy] = [dot.x - to.x, dot.y - to.y];
  const [ax, ay] = [(speed.x + pull * dx) * ms, (speed.y + pull * dy) * ms];
  dot.x = to.x + (dx + ax) * left;
  dot.y = to.y + (dy + ay) * left;
  dot.speed = { x: (speed.x - pull * ax) * left, y: (speed.y - pull * ay) * left };
  return Math.max(Math.abs(dot.x - to.x), Math.abs(dot.y - to.y));
}

/** A line on the screen: its start, two points that bend it, and its end. */
export type Curve = [number, number, number, number, number, number, number, number];

/** The piece of a line between two shares of its way. */
export function pieceOf(curve: Curve, from: number, to: number): Curve {
  const [ax, ay, bx, by, cx, cy, dx, dy] = curve;
  const on = (a: number, b: number, c: number, d: number, s: number, t: number, u: number) => {
    const [ab, bc, cd] = [mix(a, b, s), mix(b, c, s), mix(c, d, s)];
    return mix(mix(ab, bc, t), mix(bc, cd, t), u);
  };
  const at = (s: number, t: number, u: number) =>
    [on(ax, bx, cx, dx, s, t, u), on(ay, by, cy, dy, s, t, u)] as const;
  return [...at(from, from, from), ...at(from, from, to), ...at(from, to, to), ...at(to, to, to)];
}

/** The first `share` of a line. */
export const partOf = (curve: Curve, share: number) => pieceOf(curve, 0, share);

export function pointOn(curve: Curve, share: number): readonly [number, number] {
  const part = partOf(curve, share);
  return [part[6], part[7]];
}

export const backOf = ([x0, y0, x1, y1, x2, y2, x3, y3]: Curve): Curve => [
  ...([x3, y3, x2, y2] as const),
  ...([x1, y1, x0, y0] as const),
];
