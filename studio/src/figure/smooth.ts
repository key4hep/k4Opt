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

/** What each value of `side` counts at `place`. */
function sharesAt({ places, cells, isSmooth }: Side, place: number): Shares {
  const last = places.length - 1;
  if (!isSmooth || last < 1) return [[Math.max(0, cellAt(cells, place)), 1]];
  const at = (index: number) => places[index] ?? 0;
  /** What they count in the slope at one of them: that of the parabola through it and those beside it. */
  const slope = (index: number, times: number): Shares => {
    const first = Math.min(Math.max(0, index - 1), Math.max(0, last - 2));
    const near = [first, first + 1, first + 2].filter((each) => each <= last);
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
  let to = 1;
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
    return [[end, 1 - bend], [next, bend], ...slope(end, beyond - bend * step)];
  }
  const rise = t * t * (3 - 2 * t);
  const all = new Map([
    [from, 1 - rise],
    [to, rise],
  ]);
  for (const [index, share] of [
    ...slope(from, wide * t * (1 - t) ** 2),
    ...slope(to, wide * t * t * (t - 1)),
  ])
    all.set(index, (all.get(index) ?? 0) + share);
  return [...all]; // each once: there are as many sums as pixels
}

const cellAt = (cells: Side["cells"], place: number) =>
  cells.findIndex(([from, to], i) => place >= from && (place < to || i === cells.length - 1));

/** `values` with one everywhere, so that those beside a gap have neighbors: straight on from the values
 * next to it, step by step. What is in a gap is never shown. */
function filled({ across, up, values }: Surface): number[] {
  const rows = up.places.length;
  const all = [...values];
  const ways = [
    ...(across.isSmooth ? [rows, -rows] : []),
    ...(up.isSmooth ? [1, -1] : []), // from one step to the next nothing goes on
  ];
  const near = (from: number, way: number) => {
    const to = from + way;
    const isWithin = Math.abs(way) !== 1 || Math.floor(from / rows) === Math.floor(to / rows);
    return isWithin && to >= 0 && to < all.length ? to : null;
  };
  for (;;) {
    const found = all.flatMap((value, index): [number, number][] => {
      if (value !== null) return [];
      const guesses = ways.flatMap((way) => {
        const one = near(index, way);
        const known = one === null ? null : all[one];
        if (one === null || known === null || known === undefined) return [];
        const two = near(one, way);
        const next = two === null ? null : all[two];
        return [next !== null && next !== undefined ? 2 * known - next : known];
      });
      const sum = guesses.reduce((total, each) => total + each, 0);
      return guesses.length > 0 ? [[index, sum / guesses.length]] : [];
    });
    if (found.length === 0) return all.map((value) => value ?? 0);
    for (const [index, value] of found) all[index] = value;
  }
}

/** The values at each of `acrosses` and `ups`, in the order of a surface; not a number in a gap. */
export function valuesAt(surface: Surface, acrosses: number[], ups: number[]): Float64Array {
  const { across, up, values } = surface;
  const known = filled(surface);
  const rows = up.places.length;
  const cells = ups.map((place) => cellAt(up.cells, place));
  const shares = ups.map((place) => sharesAt(up, place));
  const found = new Float64Array(acrosses.length * ups.length).fill(Number.NaN);
  const line = new Float64Array(rows);
  let index = 0;
  for (const place of acrosses) {
    const column = cellAt(across.cells, place) * rows;
    line.fill(0);
    for (const [from, share] of sharesAt(across, place))
      for (let row = 0; row < rows; row += 1)
        line[row] = (line[row] ?? 0) + share * (known[from * rows + row] ?? 0);
    for (let row = 0; row < ups.length; row += 1, index += 1) {
      if ((values[column + (cells[row] ?? 0)] ?? null) === null) continue;
      let sum = 0;
      for (const [from, share] of shares[row] ?? []) sum += share * (line[from] ?? 0);
      found[index] = sum;
    }
  }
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
