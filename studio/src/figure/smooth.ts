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

/** How much the value at each place counts at another one. */
type Shares = [index: number, share: number][];

export type Point = [across: number, up: number];

/** Cells beside each other that all have a value: the first and the last of them. */
type Run = [first: number, last: number];

/** What each value of `side` counts at `place`, of those in `run` alone. */
function sharesAt({ places, isSmooth }: Side, place: number, cell: number, run: Run): Shares {
  const [first, last] = run;
  if (!isSmooth || first === last) return [[cell, 1]];
  const at = (index: number) => places[index] ?? 0;
  /** What they count in the slope at one of them: that of the parabola through it and those beside it. */
  const slope = (index: number, times: number): Shares => {
    const start = Math.max(first, Math.min(index - 1, last - 2));
    const near = [start, start + 1, start + 2].filter((each) => each <= last);
    return near.map((one) => {
      const others = near.filter((each) => each !== one);
      const above = others.reduce((sum, each) => {
        const rest = others.filter((other) => other !== each);
        return sum + rest.reduce((all, other) => all * (at(index) - at(other)), 1);
      }, 0);
      return [one, (times * above) / others.reduce((all, each) => all * (at(one) - at(each)), 1)];
    });
  };
  // the piece it is in, or the first or last one, half a cell beyond which the surface ends
  let to = first + 1;
  while (to < last && at(to) < place) to += 1;
  const from = to - 1;
  const wide = at(to) - at(from);
  const t = (place - at(from)) / wide;
  if (t < 0 || t > 1) {
    // on along the parabola there
    const [end, next] = t < 0 ? [from, to] : [to, from];
    const beyond = place - at(end);
    const step = at(next) - at(end);
    const bend = (beyond / step) ** 2;
    return together([[end, 1 - bend], [next, bend], ...slope(end, beyond - bend * step)]);
  }
  const rise = t * t * (3 - 2 * t);
  return together([
    [from, 1 - rise],
    [to, rise],
    ...slope(from, wide * t * (1 - t) ** 2),
    ...slope(to, wide * t * t * (t - 1)),
  ]);
}

/** `shares` with each value once, which are four at most. */
function together(shares: Shares): Shares {
  const all = new Map<number, number>();
  for (const [index, share] of shares) all.set(index, (all.get(index) ?? 0) + share);
  return [...all];
}

/** Which of `cells` is at `place`; -1 if none is. */
export const cellAt = (cells: Side["cells"], place: number) =>
  cells.findIndex(
    ([from, to], i) => place >= from && (place < to || (place === to && i === cells.length - 1)),
  );

/** The cells around the one at `index` up to the next gap to each side. */
function runOf(size: number, index: number, isKnown: (index: number) => boolean): Run {
  let [first, last] = [index, index];
  while (first > 0 && isKnown(first - 1)) first -= 1;
  while (last < size - 1 && isKnown(last + 1)) last += 1;
  return [first, last];
}

/** The values at each of `acrosses` and `ups`, in the order of a surface; not a number in a gap. What is
 * on the other side of a gap counts for nothing: nobody knows how the two sides go together. */
export function valuesAt(surface: Surface, acrosses: number[], ups: number[]): Float64Array {
  const { across, up, values } = surface;
  const [columns, rows] = [across.places.length, up.places.length];
  const isKnown = (column: number, row: number) => (values[column * rows + row] ?? null) !== null;
  const cells = ups.map((place) => cellAt(up.cells, place));
  const found = new Float64Array(acrosses.length * ups.length).fill(Number.NaN);
  const line = new Float64Array(rows);
  /** For each column, which values count at each of `ups`, up to four, and how much; and for each cell,
   * the run across it is in. */
  const held = new Map<number, { which: Int32Array; much: Float64Array; runs: (Run | null)[] }>();
  const heldOf = (column: number) => {
    const known = held.get(column);
    if (known) return known;
    const which = new Int32Array(4 * ups.length);
    const much = new Float64Array(4 * ups.length).fill(Number.NaN);
    ups.forEach((place, i) => {
      const cell = cells[i] ?? -1;
      if (cell < 0 || !isKnown(column, cell)) return;
      const run = runOf(rows, cell, (row) => isKnown(column, row));
      which.fill(cell, 4 * i, 4 * i + 4);
      much.fill(0, 4 * i, 4 * i + 4);
      sharesAt(up, place, cell, run).forEach(([from, share], j) => {
        which[4 * i + j] = from;
        much[4 * i + j] = share;
      });
    });
    const runs = up.places.map((_, row) =>
      isKnown(column, row) ? runOf(columns, column, (each) => isKnown(each, row)) : null,
    );
    const made = { which, much, runs };
    held.set(column, made);
    return made;
  };
  acrosses.forEach((place, i) => {
    const column = cellAt(across.cells, place);
    if (column < 0) return;
    const { which, much, runs } = heldOf(column);
    const same = new Map<number, Shares>(); // most rows have the same run
    runs.forEach((run, row) => {
      if (run === null) return;
      const key = run[0] * columns + run[1];
      const counted = same.get(key) ?? sharesAt(across, place, column, run);
      same.set(key, counted);
      let sum = 0;
      for (const [from, share] of counted) sum += share * (values[from * rows + row] ?? 0);
      line[row] = sum;
    });
    const start = i * ups.length;
    for (let row = 0; row < ups.length; row += 1) {
      let sum = 0;
      for (let at = 4 * row; at < 4 * row + 4; at += 1)
        sum += (much[at] ?? 0) * (line[which[at] ?? 0] ?? 0);
      found[start + row] = sum; // in a gap `much` is not a number, nor is this
    }
  });
  return found;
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
