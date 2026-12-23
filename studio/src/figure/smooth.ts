// A surface without steps between the values it is given at: a model has one everywhere, and k4opt keeps
// those in the middle of each cell. Between them is a smooth curve through them, and through them all go
// the lines of equal value.

/** The values at some places across and up, from 0 to 1: `null` where there is nothing to show. */
export interface Surface {
  across: Side;
  up: Side;
  /** Row by row, `up` counting within each. */
  values: (number | null)[];
}

export interface Side {
  places: number[];
  /** The part of the side each of them stands for. */
  cells: [from: number, to: number][];
  /** Whether there is something between two of them; else each holds for the whole of its cell. */
  isSmooth: boolean;
}

export type Point = [across: number, up: number];

/** Which of `cells` is at `place`; -1 if none is. */
export const cellAt = (cells: Side["cells"], place: number) =>
  cells.findIndex(
    ([from, to], i) => place >= from && (place < to || (place === to && i === cells.length - 1)),
  );

/** The one at `index` and those beside it up to the next gap: three if there are as many. */
function besides(size: number, index: number, isKnown: (index: number) => boolean): number[] {
  const near = [index];
  for (const way of [-1, 1])
    for (let at = index + way; Math.abs(at - index) <= 2 && at >= 0 && at < size; at += way) {
      if (!isKnown(at)) break;
      near.push(at);
    }
  near.sort((a, b) => a - b);
  const from = Math.max(0, Math.min(near.indexOf(index) - 1, near.length - 3));
  return near.slice(from, from + 3);
}

/** What the value at each of `near` counts in the parabola through them, as the factors of 1, d and d²
 * at the distance d from the place `index`: a line through two, a constant of one. */
function parabola(places: number[], index: number, near: number[]): [number, number, number][] {
  const far = near.map((each) => (places[each] ?? 0) - (places[index] ?? 0));
  return far.map((own, i) => {
    const others = far.filter((_, j) => j !== i);
    const under = others.reduce((all, other) => all * (own - other), 1);
    const [one = 0, two = 0] = others;
    if (others.length === 0) return [1, 0, 0];
    if (others.length === 1) return [-one / under, 1 / under, 0];
    return [(one * two) / under, -(one + two) / under, 1 / under];
  });
}

const FACTORS = 9; // of 1, d and d² across times 1, d and d² up

/** How the surface goes on around each of its values: the factors of a parabola across times one up,
 * through the values beside it. What is on the other side of a gap counts for nothing: nobody knows how
 * the two sides go together. Where a corner is missing, only how the slopes change with each other is
 * left of the product. It is the same whichever parameter is across. */
function shapesOf({ across, up, values }: Surface): Float64Array {
  const [columns, rows] = [across.places.length, up.places.length];
  const shapes = new Float64Array(FACTORS * values.length);
  const valueAt = (column: number, row: number) => values[column * rows + row] ?? null;
  for (let column = 0; column < columns; column += 1)
    for (let row = 0; row < rows; row += 1) {
      const own = valueAt(column, row);
      if (own === null) continue;
      const start = FACTORS * (column * rows + row);
      shapes[start] = own;
      const add = (i: number, j: number, much: number) => {
        shapes[start + 3 * i + j] = (shapes[start + 3 * i + j] ?? 0) + much;
      };
      const [beside, above] = [
        across.isSmooth ? besides(columns, column, (at) => valueAt(at, row) !== null) : [column],
        up.isSmooth ? besides(rows, row, (at) => valueAt(column, at) !== null) : [row],
      ];
      const ways = [parabola(across.places, column, beside), parabola(up.places, row, above)];
      const [over = [], high = []] = ways;
      over.forEach((factors, k) => {
        for (const i of [1, 2]) add(i, 0, (factors[i] ?? 0) * (valueAt(beside[k] ?? 0, row) ?? 0));
      });
      high.forEach((factors, l) => {
        for (const j of [1, 2])
          add(0, j, (factors[j] ?? 0) * (valueAt(column, above[l] ?? 0) ?? 0));
      });
      if (beside.length < 2 || above.length < 2) continue;
      if (beside.every((x) => above.every((y) => valueAt(x, y) !== null))) {
        over.forEach((one, k) => {
          high.forEach((two, l) => {
            const value = valueAt(beside[k] ?? 0, above[l] ?? 0) ?? 0;
            for (const i of [1, 2])
              for (const j of [1, 2]) add(i, j, (one[i] ?? 0) * (two[j] ?? 0) * value);
          });
        });
        continue;
      }
      const twists = [column - 1, column + 1].flatMap((x) =>
        [row - 1, row + 1].flatMap((y) => {
          if (x < 0 || x >= columns || y < 0 || y >= rows) return [];
          const [one, two, both] = [valueAt(x, row), valueAt(column, y), valueAt(x, y)];
          if (one === null || two === null || both === null) return [];
          const wide = (across.places[x] ?? 0) - (across.places[column] ?? 0);
          return [
            (both - one - two + own) / (wide * ((up.places[y] ?? 0) - (up.places[row] ?? 0))),
          ];
        }),
      );
      if (twists.length > 0) add(1, 1, twists.reduce((sum, each) => sum + each, 0) / twists.length);
    }
  return shapes;
}

const known = new WeakMap<Surface, Float64Array>(); // read at every move of the pointer

/** The cell of `side` a place is in, the next one to it, and what that one counts there. */
function nextTo({ places, cells, isSmooth }: Side, place: number) {
  const cell = cellAt(cells, place);
  const at = places[cell] ?? 0;
  const next = place < at ? cell - 1 : cell + 1;
  if (!isSmooth || cell < 0 || next < 0 || next >= places.length)
    return { cell, next: -1, share: 0 };
  return { cell, next, share: (place - at) / ((places[next] ?? 0) - at) };
}

/** The values at each of `acrosses` and `ups`, in the order of a surface; not a number in a gap. Between
 * values each counts the more the nearer it is, with the shape of the surface around it: a cubic curve
 * where there is no gap. */
export function valuesAt(surface: Surface, acrosses: number[], ups: number[]): Float64Array {
  const { across, up, values } = surface;
  const rows = up.places.length;
  const shapes = known.get(surface) ?? shapesOf(surface);
  known.set(surface, shapes);
  const all = new Float64Array(acrosses.length * ups.length).fill(Number.NaN);
  const places = ups.map((place) => nextTo(up, place));
  const cells = Int32Array.from(places, ({ cell }) => cell);
  const nexts = Int32Array.from(places, ({ next }) => next);
  const shares = Float64Array.from(places, ({ share }) => share);
  const far = (row: number, i: number) => (ups[i] ?? 0) - (up.places[row] ?? 0);
  const fars = Float64Array.from(cells, far); // from the place of the cell, and of the next one
  const nextFars = Float64Array.from(nexts, far);
  /** The parabolas up of a column, at a place across: not a number where there is no value. */
  const cut = (into: Float64Array, column: number, place: number) => {
    into.fill(Number.NaN);
    if (column < 0) return;
    const d = place - (across.places[column] ?? 0);
    for (let row = 0; row < rows; row += 1) {
      if ((values[column * rows + row] ?? null) === null) continue;
      const start = FACTORS * (column * rows + row);
      for (let j = 0; j < 3; j += 1)
        into[3 * row + j] =
          (shapes[start + j] ?? 0) +
          d * ((shapes[start + 3 + j] ?? 0) + d * (shapes[start + 6 + j] ?? 0));
    }
  };
  const [own, beside] = [new Float64Array(3 * rows), new Float64Array(3 * rows)];
  const on = (cuts: Float64Array, row: number, d: number) =>
    row < 0
      ? Number.NaN
      : (cuts[3 * row] ?? 0) + d * ((cuts[3 * row + 1] ?? 0) + d * (cuts[3 * row + 2] ?? 0));
  acrosses.forEach((place, column) => {
    const { cell, next, share } = nextTo(across, place);
    if (cell < 0) return;
    cut(own, cell, place);
    cut(beside, next, place);
    for (let i = 0; i < ups.length; i += 1) {
      const [row, nextRow] = [cells[i] ?? -1, nexts[i] ?? -1];
      const here = on(own, row, fars[i] ?? 0);
      if (Number.isNaN(here)) continue;
      const high = shares[i] ?? 0;
      let much = (1 - share) * (1 - high);
      let sum = much * here;
      const count = (value: number, counts: number) => {
        if (Number.isNaN(value)) return false;
        much += counts;
        sum += counts * value;
        return true;
      };
      const isBeside = count(on(beside, row, fars[i] ?? 0), share * (1 - high));
      const isAbove = count(on(own, nextRow, nextFars[i] ?? 0), (1 - share) * high);
      // the one across the corner only if there is a way to it
      if (isBeside || isAbove) count(on(beside, nextRow, nextFars[i] ?? 0), share * high);
      all[column * ups.length + i] = sum / much;
    }
  });
  return all;
}

const FINE = 96; // squares across and up in which a line is straight

/** The lines along which `surface` has the value `level`, for each of `levels`. They end at a gap. */
export function contoursOf(surface: Surface, levels: number[]): { level: number; line: Point[] }[] {
  const ends = Array.from({ length: FINE + 1 }, (_, i) => i / FINE);
  const values = valuesAt(surface, ends, ends);
  return levels.flatMap((level) => linesAt(values, level).map((line) => ({ level, line })));
}

function linesAt(values: Float64Array, level: number): Point[][] {
  const size = FINE + 1;
  const points = new Map<number, Point>();
  const joined = new Map<number, number[]>();
  /** The place on the side from one corner to the next at which the level is, by a number of its own. */
  const crossing = (column: number, row: number, isUp: boolean) => {
    const from = column * size + row;
    const side = 2 * from + Number(isUp);
    if (!points.has(side)) {
      const [one, two] = [values[from] ?? 0, values[from + (isUp ? 1 : size)] ?? 0];
      const along = (level - one) / (two - one);
      points.set(side, [(column + (isUp ? 0 : along)) / FINE, (row + (isUp ? along : 0)) / FINE]);
    }
    return side;
  };
  const join = (one: number, two: number) => {
    for (const [from, to] of [
      [one, two],
      [two, one],
    ] as const)
      joined.set(from, [...(joined.get(from) ?? []), to]);
  };
  for (let column = 0; column < FINE; column += 1)
    for (let row = 0; row < FINE; row += 1) {
      const from = column * size + row;
      const corners = [from, from + size, from + size + 1, from + 1].map((at) => values[at] ?? 0);
      if (corners.some(Number.isNaN)) continue;
      const [a, b, c, d] = corners.map((value) => value >= level);
      const sides = [
        ...(a !== b ? [crossing(column, row, false)] : []),
        ...(b !== c ? [crossing(column + 1, row, true)] : []),
        ...(c !== d ? [crossing(column, row + 1, false)] : []),
        ...(d !== a ? [crossing(column, row, true)] : []),
      ];
      const [one, two, three, four] = sides;
      if (one === undefined || two === undefined) continue;
      if (three === undefined || four === undefined) {
        join(one, two);
        continue;
      }
      // two lines: the middle tells which corners are on one side with each other
      const middle = corners.reduce((sum, value) => sum + value / 4, 0) >= level;
      if (middle === a) {
        join(one, two);
        join(three, four);
      } else {
        join(four, one);
        join(two, three);
      }
    }
  const left = new Set(joined.keys());
  const walked = (start: number) => {
    const line: Point[] = [];
    let at: number | undefined = start;
    while (at !== undefined) {
      left.delete(at);
      line.push(points.get(at) as Point);
      at = joined.get(at)?.find((next) => left.has(next));
    }
    return line;
  };
  // those with an end first, from there; what is left are rings
  const open = [...joined].filter(([, next]) => next.length === 1).map(([side]) => side);
  const lines = open.flatMap((side) => (left.has(side) ? [walked(side)] : []));
  for (const side of joined.keys())
    if (left.has(side)) {
      const ring = walked(side);
      lines.push([...ring, ring[0] as Point]);
    }
  return lines;
}
