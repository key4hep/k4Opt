import { describe, expect, it } from "vitest";
import { contoursOf, type Side, type Surface, valuesAt } from "../src/figure/smooth";

/** `count` cells beside each other, each with its value in the middle. */
const side = (count: number, isSmooth = true): Side => ({
  places: Array.from({ length: count }, (_, i) => (i + 0.5) / count),
  cells: Array.from({ length: count }, (_, i) => [i / count, (i + 1) / count]),
  isSmooth,
});
/** The surface of `value` in 16 × 16 cells, with a gap where `isGap`. */
function surfaceOf(
  value: (across: number, up: number) => number,
  isGap: (across: number, up: number) => boolean = () => false,
): Surface {
  const [across, up] = [side(16), side(16)];
  const values = across.places.flatMap((x) =>
    up.places.map((y) => (isGap(x, y) ? null : value(x, y))),
  );
  return { across, up, values };
}
const at = (surface: Surface, across: number, up: number) => valuesAt(surface, [across], [up])[0];

describe("a surface", () => {
  it("has the values it was given, and a plane is a plane up to the edges", () => {
    const plane = surfaceOf((x, y) => 3 * x - y);
    plane.across.places.forEach((x, i) => {
      expect(at(plane, x, plane.up.places[3] ?? 0)).toBeCloseTo(plane.values[16 * i + 3] ?? 0, 12);
    });
    for (const [x, y] of [
      [0, 0],
      [1, 1],
      [0.37, 0.81],
      [0.01, 0.99],
    ] as const)
      expect(at(plane, x, y)).toBeCloseTo(3 * x - y, 12);
  });

  it("is close to a smooth function between its values", () => {
    const bump = (x: number, y: number) => Math.exp(-(((x - 0.4) / 0.2) ** 2) - (y - 0.5) ** 2);
    const surface = surfaceOf(bump);
    for (let i = 0; i <= 50; i += 1)
      expect(Math.abs((at(surface, i / 50, 0.52) ?? 0) - bump(i / 50, 0.52))).toBeLessThan(0.01);
  });

  it("shows nothing in a gap, and beside it goes on as before", () => {
    const surface = surfaceOf(
      (x, y) => x + y,
      (x, y) => x > 0.5 && y > 0.5,
    );
    expect(at(surface, 0.51, 0.51)).toBeNaN();
    expect(at(surface, 0.51, 0.49)).toBeCloseTo(1, 3);
    expect(at(surface, 0.99, 0.49)).toBeCloseTo(1.48, 3);
  });

  it("learns nothing from the other side of a gap", () => {
    // two flat regions, and nobody knows how it goes from one to the other
    const surface = surfaceOf(
      (x) => (x < 0.5 ? 0 : 1),
      (x) => x > 0.5 && x < 0.5625,
    );
    for (let i = 0; i <= 200; i += 1) {
      const x = i / 200;
      const value = at(surface, x, 0.3);
      if (x < 0.5) expect(value).toBeCloseTo(0, 12);
      else if (x < 0.5625) expect(value).toBeNaN();
      else expect(value).toBeCloseTo(1, 12);
    }
    expect(contoursOf(surface, [0.1, 0.2, 0.5, 0.8, 0.9])).toEqual([]);
    // and the same up
    const { across, up, values } = surface;
    const turned = { across, up, values: values.map((_, i) => values[(i % 16) * 16] ?? null) };
    expect(contoursOf(turned, [0.1, 0.5, 0.9])).toEqual([]);
  });

  it("is as good as whole beside a gap", () => {
    const smooth = (x: number, y: number) => Math.sin(3 * x) * Math.cos(2 * y);
    const surface = surfaceOf(smooth, (x, y) => Math.hypot(x - 0.5, y - 0.5) < 0.2);
    for (let i = 0; i <= 60; i += 1)
      for (let j = 0; j <= 60; j += 1) {
        const [x, y] = [i / 60, j / 60];
        const value = at(surface, x, y) ?? 0;
        if (!Number.isNaN(value)) expect(Math.abs(value - smooth(x, y))).toBeLessThan(0.004);
      }
  });

  describe("with gaps here and there", () => {
    const isGap = (x: number, y: number) => {
      const [i, j] = [Math.floor(16 * x), Math.floor(16 * y)];
      return (i === 8 && j === 8) || (7 * i + 5 * j) % 23 === 0 || (i > 11 && j < 3);
    };
    const wavy = (x: number, y: number) => Math.sin(6 * x + 2 * y) * Math.cos(5 * x * y);
    const some = Array.from({ length: 97 }, (_, i) => (i + 0.37) / 97);

    it("is the same whichever parameter is across", () => {
      const one = valuesAt(surfaceOf(wavy, isGap), some, some);
      const other = valuesAt(
        surfaceOf(
          (x, y) => wavy(y, x),
          (x, y) => isGap(y, x),
        ),
        some,
        some,
      );
      some.forEach((_, i) => {
        some.forEach((_, j) => {
          const [here, there] = [one[i * some.length + j] ?? 0, other[j * some.length + i] ?? 0];
          expect(Number.isNaN(there)).toBe(Number.isNaN(here));
          if (!Number.isNaN(here)) expect(there).toBeCloseTo(here, 12);
        });
      });
    });

    it("has no step from one cell to the next", () => {
      const surface = surfaceOf(wavy, isGap);
      let compared = 0;
      for (let border = 1; border < 32; border += 1) {
        const ends = [border / 32 - 1e-9, border / 32 + 1e-9]; // of the cells, and their middles
        const [across, up] = [valuesAt(surface, ends, some), valuesAt(surface, some, ends)];
        some.forEach((_, i) => {
          for (const [one, two] of [
            [across[i], across[some.length + i]],
            [up[2 * i], up[2 * i + 1]],
          ] as [number, number][]) {
            if (Number.isNaN(one) || Number.isNaN(two)) continue;
            compared += 1;
            expect(Math.abs(one - two)).toBeLessThan(1e-6);
          }
        });
      }
      expect(compared).toBeGreaterThan(4000);
    });

    it("does not change with a parameter that does nothing", () => {
      // a bump that a grid of 16 can just hold, around the one gap
      const bump = (y: number) => Math.exp(-((y - 0.49) ** 2) / 0.02);
      const isHole = (x: number, y: number) => x > 0.5 && x < 0.5625 && y > 0.5 && y < 0.5625;
      const surface = surfaceOf((_, y) => bump(y), isHole);
      const values = some.map((x) => at(surface, x, 0.49) ?? 0);
      expect(Math.max(...values) - Math.min(...values)).toBeLessThan(0.06);
      const [left = 0, right = 0] = valuesAt(surface, [0.49999, 0.50001], [0.49]);
      expect(right).toBeCloseTo(left, 3);
      const slope = surfaceOf((_, y) => 2 * y, isHole);
      for (const x of some)
        for (const y of some) if (!isHole(x, y)) expect(at(slope, x, y)).toBeCloseTo(2 * y, 9);
    });
  });

  it("keeps one value for the whole of a name", () => {
    const surface = { across: side(2), up: side(2, false), values: [0, 10, 1, 20] };
    expect(at(surface, 0.25, 0.01)).toBe(0);
    expect(at(surface, 0.25, 0.49)).toBe(0);
    expect(at(surface, 0.25, 0.51)).toBe(10);
    expect(at(surface, 0.5, 0.9)).toBeCloseTo(15, 12);
    // nor does a gap of one name learn from another
    const gap = { ...surface, values: [0, 10, 1, null] };
    expect(at(gap, 0.49, 0.9)).toBeCloseTo(10, 12);
    expect(at(gap, 0.51, 0.9)).toBeNaN();
  });
});

describe("a place in no cell", () => {
  // two of three names, without the one in the middle
  const up: Side = {
    places: [1 / 6, 5 / 6],
    cells: [
      [0, 1 / 3],
      [2 / 3, 1],
    ],
    isSmooth: false,
  };
  const surface = { across: side(2), up, values: [1, 2, 3, 4] };

  it("has no value, nor that of another cell", () => {
    expect(at(surface, 0.75, 0.5)).toBeNaN();
    expect(at(surface, 0.75, 0.2)).toBe(3);
    expect(at(surface, 0.75, 1)).toBe(4);
    const turned = { across: up, up: side(2), values: [1, 3, 2, 4] };
    expect(at(turned, 0.5, 0.75)).toBeNaN();
    expect(
      at(
        { ...surface, up: { ...up, places: [1 / 6], cells: [[0, 1 / 3]] }, values: [1, 3] },
        0.75,
        0.9,
      ),
    ).toBeNaN();
  });
});

describe("the lines of equal value", () => {
  it("are where the value is, each in one piece from edge to edge", () => {
    const found = contoursOf(
      surfaceOf((x, y) => x + 0.5 * y),
      [0.5, 0.9],
    );
    expect(found.map(({ level }) => level)).toEqual([0.5, 0.9]);
    for (const { level, line } of found) {
      for (const [x, y] of line) expect(x + 0.5 * y).toBeCloseTo(level, 9);
      const ends = [line[0]?.[1] ?? 0.5, line.at(-1)?.[1] ?? 0.5].sort();
      expect(ends).toEqual([0, 1]);
    }
  });

  it("are closed around a peak", () => {
    const [ring, ...others] = contoursOf(
      surfaceOf((x, y) => -Math.hypot(x - 0.5, y - 0.5)),
      [-0.3],
    );
    expect(others).toEqual([]);
    expect(ring?.line[0]).toEqual(ring?.line.at(-1));
    for (const [x, y] of ring?.line ?? []) expect(Math.hypot(x - 0.5, y - 0.5)).toBeCloseTo(0.3, 2);
  });

  it("do not cross at a saddle", () => {
    const lines = contoursOf(
      surfaceOf((x, y) => (x - 0.503) * (y - 0.503)),
      [0],
    );
    expect(lines).toHaveLength(2);
  });

  it("end at a gap, and are nowhere the value is not", () => {
    const surface = surfaceOf(
      (x) => x,
      (_, y) => y > 0.5,
    );
    const [line, ...others] = contoursOf(surface, [0.3]);
    expect(others).toEqual([]);
    for (const [, y] of line?.line ?? []) expect(y).toBeLessThanOrEqual(0.5);
    expect(contoursOf(surface, [2])).toEqual([]);
  });
});
