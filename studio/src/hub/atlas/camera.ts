// Where the entries of the Hub are on the screen, and how large.

import { degreeOf, type Mark, type Network, radiusOf } from "./network";
import type { Point } from "./places";

/** A place of the map is shown at `z` times it, moved by `x` and `y`. */
export interface Camera extends Point {
  z: number;
}

export type Side = "below" | "right" | "left" | "above";

/** An entry as it is drawn: where it is now on its way `to` its place, and how fast it moves; how
 * clearly it and its name are seen, and where its name stands. */
export interface Dot extends Point {
  mark: Mark;
  degree: number;
  radius: number;
  /** Whether it is there on the day that is shown, and since when it is seen to be. */
  isThere: boolean;
  since: number;
  /** How far in front of the map it floats, or behind it. */
  depth: number;
  to: Point;
  speed: Point;
  /** How much it is pointed at, and drawn to another one that is, in pixels. */
  lift: number;
  pull: Point;
  shown: number;
  named: number;
  side: Side | null;
}

const NOWHERE: Point = { x: 0, y: 0 };

/** The entries before they have a place, those behind first. */
export const dotsOf = (network: Network): Dot[] =>
  network.marks
    .map((mark) => ({
      ...{ mark, degree: degreeOf(mark), radius: radiusOf(network, mark), depth: depthOf(mark) },
      ...{
        ...NOWHERE,
        to: NOWHERE,
        speed: NOWHERE,
        lift: 0,
        pull: { ...NOWHERE },
        shown: 0,
        named: 0,
        side: null,
        isThere: true,
        since: Number.NEGATIVE_INFINITY,
      },
    }))
    .sort((a, b) => a.depth - b.depth);

/** What several share floats in front of the problems, studies are behind them. */
function depthOf({ kind, isUnused, usedBy }: Mark) {
  if (kind === "study") return -0.7;
  if (kind === "problem") return 0;
  return isUnused ? -1 : 0.5 + Math.min(1, usedBy.length / 20);
}

export interface Frame {
  width: number;
  height: number;
  camera: Camera;
  /** The zoom at which all is seen. */
  whole: number;
  /** How the map leans to the pointer. */
  tilt: Point;
  /** How much what floats in front of it moves apart while it comes nearer. */
  rush: number;
  size: Network["size"];
  isColumns: boolean;
  /** From 0 to 1 on the way to columns: lines leave and arrive level there, and marks are smaller. */
  bend: number;
}

export const clamp = (value: number, low: number, high: number) =>
  Math.min(high, Math.max(low, value));
export const mix = (from: number, to: number, share: number) => from + (to - from) * share;
/** From 0 at `low` to 1 at `high`, without a corner. */
export function smooth(low: number, high: number, value: number) {
  const t = clamp((value - low) / (high - low), 0, 1);
  return t * t * (3 - 2 * t);
}

export const seenAt = ({ x, y }: Point, { camera }: Frame): Point => ({
  x: x * camera.z + camera.x,
  y: y * camera.z + camera.y,
});

export function dotAt(dot: Dot, { camera, tilt, rush, width, height }: Frame): Point {
  const x = dot.x * camera.z + camera.x;
  const y = dot.y * camera.z + camera.y;
  return {
    x: x + dot.pull.x + (tilt.x * 9 + (x - width / 2) * rush) * dot.depth,
    y: y + dot.pull.y + (tilt.y * 9 + (y - height / 2) * rush) * dot.depth,
  };
}

/** How many times nearer than the whole map. */
export const nearness = ({ camera, whole }: Frame) => camera.z / whole;

/** The radius on the screen. It grows more slowly than the map: zooming in makes room for names. */
export const dotSize = ({ radius, lift }: Dot, frame: Frame) =>
  (1 + 0.18 * lift) *
  Math.max(
    2.2,
    // in a column of many, the next one is close
    mix(radius, frame.size === "many" ? Math.min(17, radius) : radius, frame.bend) *
      frame.whole *
      Math.sqrt(nearness(frame)) *
      mix(1, 0.85, frame.bend) *
      (frame.size === "many" ? 1.25 : 1),
  );

/** The part of the window that nothing covers. */
export interface Room {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

/** Shows all of `points`, with their names, in `room`. */
export function fitTo(points: Point[], room: Room, { size, isColumns }: Frame): Camera {
  const isFew = size === "few";
  const isMany = size === "many";
  const beside =
    (isFew ? 130 : isMany ? 60 : 96) + (isColumns && !isMany ? (isFew ? 150 : 110) : 0);
  const above = isColumns ? (isFew ? 110 : 80) : isFew ? 175 : isMany ? 110 : 120;
  const below = isFew ? 140 : isMany ? 60 : isColumns ? 60 : 110;
  const xs = points.map(({ x }) => x);
  const ys = points.map(({ y }) => y);
  const [left, right] = [Math.min(...xs) - beside, Math.max(...xs) + beside];
  const [top, bottom] = [Math.min(...ys) - above, Math.max(...ys) + below];
  const z = Math.min(
    Math.max(60, room.right - room.left) / (right - left),
    Math.max(60, room.bottom - room.top) / (bottom - top),
    isFew ? 1.25 : isMany ? 1.5 : 1.1,
  );
  return {
    z,
    x: (room.left + room.right) / 2 - ((left + right) / 2) * z,
    y: (room.top + room.bottom) / 2 - ((top + bottom) / 2) * z,
  };
}

/** On the way between two cameras, the middle keeps pace with the zoom. */
export function between(from: Camera, to: Camera, share: number, middle: Point): Camera {
  const z = from.z * (to.z / from.z) ** share;
  const isLevel = Math.abs(to.z / from.z - 1) < 1e-4;
  const way = isLevel ? share : (1 / z - 1 / from.z) / (1 / to.z - 1 / from.z);
  const x = mix((middle.x - from.x) / from.z, (middle.x - to.x) / to.z, way);
  const y = mix((middle.y - from.y) / from.z, (middle.y - to.y) / to.z, way);
  return { z, x: middle.x - x * z, y: middle.y - y * z };
}
