import { useMemo } from "react";
import { CORES, POINTS } from "./ink";
import { connectedTo, type Mark, type Network } from "./network";

const WIDTH = 304;
/** What it is high at most. */
const HEIGHT = 124;
/** What a column is wide at most: more of them stand closer together. */
const WIDE = 72;
/** From left to right: what uses it, and what it is made of. Samples stand above measurements. */
const COLUMNS = [["study"], ["problem"], ["samples", "measurement"]];

interface Spot {
  mark: Mark;
  x: number;
  y: number;
  r: number;
}

/** The connections of an entry, in columns: a picture of what is listed below it. */
export function Picture({ network, chosen }: { network: Network; chosen: string }) {
  const { spots, paths, isCrowd, height } = useMemo(
    () => pictureOf(network, chosen),
    [network, chosen],
  );
  if (spots.length < 2) return null;
  return (
    <svg
      className="atlas-picture"
      viewBox={`0 0 ${WIDTH} ${height}`}
      data-crowd={isCrowd}
      aria-hidden="true"
    >
      {paths.map(([kind, d]) => (
        <path key={kind} data-kind={kind} d={d} />
      ))}
      {spots.map(({ mark, x, y, r }) => (
        <g
          key={mark.key}
          data-kind={mark.kind}
          data-key={mark.key === chosen ? undefined : mark.key}
          transform={`translate(${x} ${y})`}
        >
          {mark.key === chosen && <circle className="halo" r={r + 5} />}
          <circle r={r} />
          {mark.kind !== "study" && <circle className="core" r={r * CORES[mark.kind]} />}
          {POINTS[mark.kind] > 0 && <circle r={r * POINTS[mark.kind]} />}
        </g>
      ))}
    </svg>
  );
}

export function pictureOf(network: Network, chosen: string) {
  const { steps, lines } = connectedTo(network, chosen);
  const marks = network.marks.filter(({ key }) => key === chosen || steps.has(key));
  const kept = network.lines.filter(({ id }) => lines.has(id));
  const columns = COLUMNS.map((kinds) =>
    kinds.map((kind) => marks.filter((mark) => mark.kind === kind)).filter((of) => of.length > 0),
  ).filter((blocks) => blocks.length > 0);
  // as large as the longest column leaves room for
  const most = Math.max(...columns.map((blocks) => blocks.reduce((sum, of) => sum + of.length, 0)));
  const isWithin = (gap: number) => {
    const inRows = Math.floor((HEIGHT - 8) / gap);
    return columns.every((blocks) =>
      blocks.every((of) => Math.ceil(of.length / Math.floor(inRows / blocks.length)) * gap <= WIDE),
    );
  };
  const usual = most <= 5 ? 22 : most <= 10 ? 12 : most <= 40 ? 9.5 : 7;
  const gap = [usual, 5.5, 4.5, 3.5, 2.7, 2].find(isWithin) ?? 1.5;
  const height = Math.min(HEIGHT, Math.max(3, most) * gap + 14);
  const room = Math.floor((height - 8) / gap);
  const spots = new Map<string, Spot>();
  // from the right, so that studies stand beside their problems
  for (const [i, blocks] of [...columns.entries()].reverse()) {
    const middle =
      columns.length === 1 ? WIDTH / 2 : 38 + (i / (columns.length - 1)) * (WIDTH - 76);
    const isOne = blocks.reduce((sum, of) => sum + of.length, 0) <= room;
    const inRows = isOne ? room : Math.max(1, Math.floor(room / blocks.length));
    const heights = blocks.map((of) => Math.min(of.length, inRows) * gap);
    let top = (height - heights.reduce((sum, each) => sum + each, 0)) / 2;
    for (const [j, of] of blocks.entries()) {
      const beside = ({ uses }: Mark) => {
        const at = uses.flatMap((key) => spots.get(key)?.y ?? []);
        return at.reduce((sum, y) => sum + y, 0) / (at.length || 1);
      };
      const sorted = i === 0 ? of.toSorted((a, b) => beside(a) - beside(b)) : of;
      const wide = Math.ceil(of.length / inRows);
      // row by row, so that what is alike in height stays so
      for (const [n, mark] of sorted.entries())
        spots.set(mark.key, {
          mark,
          x: middle + ((n % wide) - (wide - 1) / 2) * gap,
          y: top + (Math.floor(n / wide) + 0.5) * gap,
          r: mark.key === chosen ? Math.max(8, gap * 0.34) : Math.min(6, gap * 0.34),
        });
      top += heights[j] ?? 0;
    }
  }
  const paths = new Map<string, string>();
  for (const { from, to } of kept) {
    const [a, b] = [spots.get(from), spots.get(to)];
    if (!a || !b) continue;
    const kind = a.mark.kind === "study" ? "study" : b.mark.kind;
    // samples that include others are in one column
    const by = a.x === b.x ? 26 : (b.x - a.x) / 2;
    const end = a.x === b.x ? b.x + by : b.x - by;
    const d = `M${a.x} ${a.y}C${a.x + by} ${a.y} ${end} ${b.y} ${b.x} ${b.y}`;
    paths.set(kind, (paths.get(kind) ?? "") + d);
  }
  return { spots: [...spots.values()], paths: [...paths], isCrowd: kept.length > 30, height };
}
