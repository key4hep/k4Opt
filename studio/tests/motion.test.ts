import { describe, expect, it } from "vitest";
import type { Camera, Frame } from "../src/hub/atlas/camera";
import {
  backOf,
  type Curve,
  type Flight,
  flown,
  NOTCH,
  partOf,
  pathOf,
  pointOn,
  pushed,
  STILL,
  speedOf,
  thrown,
} from "../src/hub/atlas/motion";

const frame = { width: 1000, height: 600 } as Frame;
const FAR: Camera = { x: 120, y: 40, z: 0.5 };
const NEAR: Camera = { x: -2400, y: -900, z: 2 };
const expectNear = (a: Camera, b: Camera, digits = 4) => {
  for (const of of ["x", "y", "z"] as const) expect(a[of]).toBeCloseTo(b[of], digits);
};

describe("a flight", () => {
  it.each([
    [FAR, NEAR],
    [NEAR, FAR],
    [NEAR, { ...NEAR, x: 9000 }],
    [FAR, { ...FAR, z: 1 }],
    [FAR, FAR],
  ])("begins and ends where it should", (from, to) => {
    const path = pathOf(from, to, frame);
    expect(path.length).toBeGreaterThanOrEqual(0);
    expectNear(path.at(0), from);
    expectNear(path.at(1), to);
  });

  it("ends where it should from far out, too", () => {
    // a map that shows all, and one entry of it: here large numbers would cancel each other
    const wide: Camera = { x: 500, y: 300, z: 1e-5 };
    for (const z of [1, 50, 900]) {
      const close: Camera = { x: 500 - 1300 * z, y: 300 + 700 * z, z };
      for (const [from, to] of [
        [wide, close],
        [close, wide],
      ] as const) {
        const path = pathOf(from, to, frame);
        for (const [share, end] of [
          [0, from],
          [1, to],
        ] as const) {
          const { x, y, z } = path.at(share);
          expect(z / end.z).toBeCloseTo(1, 6);
          expect(Math.hypot(x - end.x, y - end.y)).toBeLessThan(0.01);
        }
      }
    }
  });

  it("does not run away with a speed that no flight has", () => {
    const speed = speedOf({ ...FAR, z: 0.01 }, { ...FAR, z: 4 }, 1, frame);
    const { x, y, z } = pushed(FAR, speed, 110, frame);
    expect(z / FAR.z).toBeLessThan(10.1);
    expect(Number.isFinite(x + y)).toBe(true);
  });

  it("goes out and in again to what is far, and not to what is close", () => {
    const zoom = (x: number) => pathOf(NEAR, { ...NEAR, x: NEAR.x + x }, frame).at(0.5).z;
    expect(zoom(4000)).toBeLessThan(NEAR.z * 0.6);
    expect(zoom(60)).toBeGreaterThan(NEAR.z * 0.99);
  });

  it("goes on with the speed of the one before when it is led elsewhere", () => {
    const first: Flight = { from: FAR, to: NEAR, at: 0, ms: 600, speed: STILL };
    const [a, b] = [200, 201].map((now) => flown(first, FAR, now, 1, frame)) as [Camera, Camera];
    const speed = speedOf(a, b, 1, frame);
    const second: Flight = { from: b, to: FAR, at: 201, ms: 600, speed };
    const next = flown(second, b, 202, 1, frame) as Camera;
    const now = speedOf(b, next, 1, frame);
    expect(now.x / speed.x).toBeCloseTo(1, 1);
    expect(now.z / speed.z).toBeCloseTo(1, 1);
    expect(flown(second, next, 801, 1, frame)).toBeNull();
  });

  it("keeps what is under the wheel in its place", () => {
    const at = { x: 700, y: 100 };
    const place = ({ x, y, z }: Camera) => [(at.x - x) / z, (at.y - y) / z];
    const to = { z: 1, x: at.x - (at.x - FAR.x) * 2, y: at.y - (at.y - FAR.y) * 2 };
    const next = flown({ to, slows: NOTCH }, FAR, 0, 16, frame) as Camera;
    expect(next.z).toBeGreaterThan(FAR.z);
    for (const i of [0, 1]) expect(place(next)[i]).toBeCloseTo(place(FAR)[i] as number, 6);
  });
});

it("a speed leads from one camera to the other", () => {
  expectNear(pushed(FAR, speedOf(FAR, NEAR, 40, frame), 40, frame), NEAR);
});

it("a part of a line lies on the line", () => {
  const line: Curve = [0, 0, 40, 90, 120, -30, 200, 60];
  expect(partOf(line, 1)).toEqual(line);
  expect(pointOn(partOf(line, 0.6), 0.5)).toEqual(
    pointOn(line, 0.3).map((value) => expect.closeTo(value, 6)),
  );
  expect(pointOn(backOf(line), 0.25)).toEqual(
    pointOn(line, 0.75).map((value) => expect.closeTo(value, 6)),
  );
});

it("a drag lets go with its speed, unless it was held", () => {
  const trail = [0, 16, 32, 48].map((at) => ({ x: at * 2, y: -at, at }));
  expect(thrown(trail, 60)).toEqual({ x: 2, y: -1, z: 0 });
  expect(thrown(trail, 200)).toBeNull();
  expect(thrown([], 60)).toBeNull();
});
