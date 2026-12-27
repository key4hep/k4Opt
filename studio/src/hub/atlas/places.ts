// Where the entries of the Hub are on its map, in each of its arrangements. Nothing here looks at the
// screen, the time or chance: the same Hub always gives the same map.

import type { Arrangement } from "../link";
import { hash, lineId, type Mark, type Network, radiusOf } from "./network";

export interface Point {
  x: number;
  y: number;
}

export interface Area {
  name: string;
  /** Its color: a detector's, or that of what nobody uses yet. */
  tone: number | null;
  keys: string[];
}

export interface Plan {
  places: Map<string, Point>;
  /** Soft areas around the entries of a detector. */
  areas: Area[];
  /** Boxes around a problem with its own studies and parts. */
  boxes: { key: string; tone: number; x: number; y: number; w: number; h: number }[];
  /** The names of columns. */
  titles: { name: string; x: number; y: number }[];
}

const TONES = 5;
const toneOf = ({ detectors }: Network, detector: string | null) =>
  Math.max(0, detectors.indexOf(detector ?? "")) % TONES;

interface Body extends Point {
  key: string;
  w: number;
  h: number;
  /** The heavier, the less it gives way. */
  mass: number;
  /** Where it is held; others drift together. */
  middle?: Point;
}

/** Pushes boxes apart until none overlap: only those in the way of each other move. */
function separate(boxes: Body[], rounds: number) {
  for (let round = 0; round < rounds; round++) {
    let isDone = true;
    for (let i = 0; i < boxes.length; i++) {
      const a = boxes[i] as Body;
      for (let j = i + 1; j < boxes.length; j++) {
        const b = boxes[j] as Body;
        const dx = b.x - a.x;
        const overX = (a.w + b.w) / 2 - Math.abs(dx);
        if (overX <= 0.5) continue;
        const dy = b.y - a.y;
        const overY = (a.h + b.h) / 2 - Math.abs(dy);
        if (overY <= 0.5) continue;
        isDone = false;
        const share = b.mass / (a.mass + b.mass);
        if (overX < overY) {
          const by = (dx < 0 || (dx === 0 && a.key > b.key) ? -1 : 1) * overX * 0.55;
          a.x -= by * share;
          b.x += by * (1 - share);
        } else {
          const by = (dy < 0 || (dy === 0 && a.key > b.key) ? -1 : 1) * overY * 0.55;
          a.y -= by * share;
          b.y += by * (1 - share);
        }
      }
    }
    if (isDone) return;
  }
}

interface Forces {
  spread: number;
  rest: (a: Body, b: Body) => number;
  charge: number;
  pullX?: number;
  pullY?: number;
  /** How much more an entry without lines is drawn to the middle. */
  loose?: number;
  /** How much each is drawn back to where it began: calmer when an entry is added. */
  home?: number;
}

/** Lets linked bodies pull and all bodies push, to the end. Each begins where its key puts it, so its
 * place in the list plays no part. */
function settle(bodies: Body[], lines: { from: string; to: string }[], forces: Forces) {
  const { spread, rest, charge, pullX = 0.028, pullY = 0.07, loose = 1, home = 0 } = forces;
  bodies.sort((a, b) => (a.key < b.key ? -1 : 1));
  const at = new Map(bodies.map((body, i) => [body.key, i]));
  const n = bodies.length;
  const [homeX, homeY, vx, vy] = [0, 0, 0, 0].map(() => new Float64Array(n)) as [
    Float64Array,
    Float64Array,
    Float64Array,
    Float64Array,
  ];
  bodies.forEach((body, i) => {
    const angle = hash(body.key) * 2 * Math.PI;
    const far = Math.sqrt(hash(`${body.key}#`)) * spread;
    body.x = homeX[i] = Math.cos(angle) * far * 1.5;
    body.y = homeY[i] = Math.sin(angle) * far;
  });
  const degrees = new Float64Array(n);
  const ends = lines.flatMap(({ from, to }) => {
    const [a, b] = [at.get(from), at.get(to)];
    return a === undefined || b === undefined ? [] : [[a, b] as const];
  });
  for (const pair of ends) for (const i of pair) degrees[i] = (degrees[i] ?? 0) + 1;
  const springs = ends.map(([i, j]) => {
    const [a, b] = [bodies[i] as Body, bodies[j] as Body];
    const [da, db] = [degrees[i] ?? 1, degrees[j] ?? 1];
    // what nearly everything uses must not pull the whole map into one knot
    const tight = Math.max(da, db) > 20 ? 0.12 : 1;
    const held = a.middle && !b.middle ? 0.12 : 1;
    return {
      i,
      j,
      rest: rest(a, b),
      k: (0.8 * tight * held) / Math.min(da, db),
      bias: da / (da + db),
    };
  });
  const x = Float64Array.from(bodies, (body) => body.x);
  const y = Float64Array.from(bodies, (body) => body.y);
  // every index below is of one of the n bodies
  const get = (of: Float64Array, i: number) => of[i] as number;
  const add = (of: Float64Array, i: number, by: number) => {
    of[i] = (of[i] as number) + by;
  };
  for (let heat = 1; heat > 0.004; heat *= 0.985) {
    for (const { i, j, rest, k, bias } of springs) {
      const dx = get(x, j) + get(vx, j) - get(x, i) - get(vx, i);
      const dy = get(y, j) + get(vy, j) - get(y, i) - get(vy, i);
      const far = Math.hypot(dx, dy) || 1;
      const pull = ((far - rest) / far) * heat * k;
      add(vx, j, -dx * pull * bias);
      add(vy, j, -dy * pull * bias);
      add(vx, i, dx * pull * (1 - bias));
      add(vy, i, dy * pull * (1 - bias));
    }
    const push = charge * heat * 0.1;
    for (let i = 0; i < n; i++) {
      const [xi, yi] = [get(x, i), get(y, i)];
      let [sumX, sumY] = [0, 0];
      for (let j = i + 1; j < n; j++) {
        const dx = get(x, j) - xi;
        const dy = get(y, j) - yi;
        const by = push / Math.max(400, dx * dx + dy * dy);
        sumX += dx * by;
        sumY += dy * by;
        add(vx, j, dx * by);
        add(vy, j, dy * by);
      }
      add(vx, i, -sumX);
      add(vy, i, -sumY);
    }
    for (let i = 0; i < n; i++) {
      const { middle } = bodies[i] as Body;
      const [xi, yi] = [get(x, i), get(y, i)];
      if (middle) {
        add(vx, i, -(xi - middle.x) * 0.09 * heat);
        add(vy, i, -(yi - middle.y) * 0.12 * heat);
      } else {
        const pull = degrees[i] ? heat : heat * loose;
        add(vx, i, -(xi * pullX + (xi - get(homeX, i)) * home) * pull);
        add(vy, i, -(yi * pullY + (yi - get(homeY, i)) * home) * pull);
      }
      vx[i] = get(vx, i) * 0.6;
      vy[i] = get(vy, i) * 0.6;
      add(x, i, get(vx, i));
      add(y, i, get(vy, i));
    }
    if (heat >= 0.35) continue;
    write();
    separate(bodies, 1);
    bodies.forEach((body, i) => {
      x[i] = body.x;
      y[i] = body.y;
    });
  }
  write();
  separate(bodies, 600);

  function write() {
    bodies.forEach((body, i) => {
      body.x = get(x, i);
      body.y = get(y, i);
    });
  }
}

const placesOf = (bodies: Body[]) => new Map(bodies.map(({ key, x, y }) => [key, { x, y }]));
const byKind = (a: Mark, b: Mark) =>
  a.kind === b.kind ? (a.key < b.key ? -1 : 1) : a.kind === "samples" ? -1 : 1;

/** Detectors as territories: what several share lies between them, what nobody uses lies apart. */
function mapPlan(network: Network): Plan {
  const { marks, detectors, size } = network;
  const isSpread = detectors.length > 1;
  const far = size === "many" ? 590 : 330;
  const bodies = marks.map((mark): Body => {
    const around = 2 * radiusOf(network, mark) + 30;
    const [w, h] = size === "few" ? [230, 130] : size === "some" ? [176, 74] : [around, around];
    const body: Body = { key: mark.key, x: 0, y: 0, w, h, mass: 1 };
    if (!isSpread) return body;
    const i = detectors.indexOf(mark.detector ?? "");
    const angle = ((2 * i - 1) / detectors.length - 0.5) * Math.PI;
    if (i >= 0)
      body.middle = {
        x: Math.cos(angle) * far * (size === "many" ? 1.3 : 1.5),
        y: Math.sin(angle) * far * 0.72,
      };
    else if (mark.isUnused)
      body.middle = { x: -far * (size === "many" ? 1.5 : 1.7), y: far * 0.95 };
    else if (mark.usedBy.length > 20) body.middle = { x: 0, y: 0 };
    return body;
  });
  settle(
    bodies,
    network.lines,
    size === "few"
      ? { spread: 150, rest: () => 170, charge: 16000, loose: 5 }
      : {
          spread: 40 * Math.sqrt(marks.length),
          rest: () => (size === "some" ? 105 : 46),
          charge: size === "some" ? 3000 : 2600,
          loose: 2,
          pullX: 0.02,
          pullY: size === "some" ? 0.09 : 0.045,
        },
  );
  const keysOf = (is: (mark: Mark) => boolean) => marks.filter(is).map(({ key }) => key);
  const areas: Area[] = detectors.map((name) => ({
    name,
    tone: toneOf(network, name),
    keys: keysOf(({ detector }) => detector === name),
  }));
  if (isSpread)
    areas.push({ name: "Not used yet", tone: null, keys: keysOf(({ isUnused }) => isUnused) });
  return {
    places: placesOf(bodies),
    areas: areas.filter(({ keys }) => keys.length > 0),
    boxes: [],
    titles: [],
  };
}

/** Studies, problems, then their samples and evaluators, each near what it is connected to. */
function columnsPlan({ marks, byKey, size }: Network): Plan {
  const isFew = size === "few";
  const row = isFew ? 120 : size === "some" ? 62 : 46;
  const most = size === "many" ? 32 : 25;
  const step = size === "many" ? 84 : 230;
  const gap = isFew ? 420 : size === "some" ? 360 : 330;
  const places = new Map<string, Point>();
  const titles: Plan["titles"] = [];
  const nameOf = ({ detector, key }: Mark) => `${detector ?? ""}${key}`;
  const problems = marks
    .filter(({ kind }) => kind === "problem")
    .sort((a, b) => (nameOf(a) < nameOf(b) ? -1 : 1));
  const rank = new Map(problems.map(({ key }, i) => [key, i]));
  /** In the order of the problems they are connected to; samples through others count by those. One that
   * leads to no problem comes last. */
  const near = (list: Mark[], next: (mark: Mark) => string[]) => {
    const middle = (mark: Mark, seen: string[] = []): number | null => {
      const ranks = next(mark).flatMap((key) => {
        const other = byKey.get(key);
        if (seen.includes(key) || !other) return [];
        return rank.get(key) ?? middle(other, [...seen, mark.key]) ?? [];
      });
      if (ranks.length === 0) return null;
      return ranks.reduce((sum, each) => sum + each, 0) / ranks.length;
    };
    return list
      .map((mark) => [middle(mark) ?? problems.length, mark] as const)
      .sort(([a, one], [b, other]) => a - b || byKind(one, other))
      .map(([, mark]) => mark);
  };
  let x = 0;
  const put = (list: Mark[], name: string, gap: number) => {
    if (list.length === 0) return;
    const columns = Math.ceil(list.length / most);
    const per = Math.ceil(list.length / columns);
    list.forEach(({ key }, i) => {
      places.set(key, { x: x + Math.floor(i / per) * step, y: ((i % per) - (per - 1) / 2) * row });
    });
    const width = (columns - 1) * step;
    titles.push({ name, x: x + width / 2, y: (-(per - 1) / 2) * row - (isFew ? 74 : 52) });
    x += width + gap;
  };
  const used = (kind: Mark["kind"]) =>
    near(
      marks.filter((mark) => mark.kind === kind && !mark.isUnused),
      ({ usedBy }) => usedBy,
    );
  put(
    near(
      marks.filter(({ kind }) => kind === "study"),
      ({ uses }) => uses,
    ),
    "Studies",
    gap,
  );
  put(problems, "Problems", gap);
  put(
    [...used("samples"), ...used("evaluator")],
    "Samples and evaluators",
    isFew ? 420 : size === "some" ? 400 : 260,
  );
  put(marks.filter(({ isUnused }) => isUnused).sort(byKind), "Not used yet", 0);
  return { places, areas: [], boxes: [], titles };
}

/** Each problem with its studies above and its own parts below, and between them what several use. */
function groupsPlan(network: Network): Plan {
  const { marks, byKey, size } = network;
  const isFew = size === "few";
  const [w, h] = isFew ? [272, 100] : [236, 60];
  const [gapX, gapY, pad] = isFew ? [44, 62, 30] : [18, 32, 18];
  const problems = marks.filter(({ kind }) => kind === "problem");
  // a study of several problems and samples included by others belong to no single one
  const ownOf = (problem: Mark) =>
    problem.uses.flatMap((key) => {
      const mark = byKey.get(key);
      return mark && mark.usedBy.length === 1 ? mark : [];
    });
  const studiesOf = (problem: Mark) =>
    problem.usedBy.flatMap((key) => {
      const mark = byKey.get(key);
      return mark && mark.uses.length === 1 ? mark : [];
    });
  /** Rows of up to three on a shallow arc, on one side of the problem. */
  const arc = (list: Mark[], side: 1 | -1) =>
    list.map(({ key }, i) => {
      const row = Math.floor(i / 3);
      const inRow = Math.min(3, list.length - row * 3);
      const from = (i % 3) - (inRow - 1) / 2;
      const lift = inRow === 3 && from !== 0 ? gapY * 0.45 : 0;
      return { key, x: from * (w + gapX), y: side * ((row + 1) * (h + gapY) - lift) };
    });
  const groups = problems.map((problem) => {
    const members = [
      { key: problem.key, x: 0, y: 0 },
      ...arc(studiesOf(problem), -1),
      ...arc(ownOf(problem).sort(byKind), 1),
    ];
    const box = around(members.map(({ x, y }) => ({ x, y, w, h })));
    return { problem, members, ...box, w: box.w + 2 * pad, h: box.h + 2 * pad };
  });
  const placed = new Set(groups.flatMap(({ members }) => members.map(({ key }) => key)));
  const gap = isFew ? 40 : 30;
  const isMany = problems.length > 12;
  const bodies: Body[] = [
    ...groups.map(({ problem, w, h }) => ({
      ...{ key: problem.key, x: 0, y: 0, mass: 4 },
      ...{ w: w + gap, h: h + gap },
    })),
    ...marks
      .filter(({ key, isUnused }) => !placed.has(key) && !isUnused)
      .map(({ key }) => ({ key, x: 0, y: 0, w: w + 36, h: h + 36, mass: 1 })),
  ];
  // what leads into a group pulls the whole of it
  const groupOf = new Map(
    groups.flatMap(({ problem, members }) => members.map(({ key }) => [key, problem.key])),
  );
  const between = new Map(
    network.lines.flatMap(({ from, to }) => {
      const [a, b] = [groupOf.get(from) ?? from, groupOf.get(to) ?? to];
      return a === b ? [] : [[lineId(a, b), { from: a, to: b }] as const];
    }),
  );
  settle(bodies, [...between.values()], {
    spread: 210 * Math.sqrt(bodies.length),
    charge: isMany ? 9000 : 5000,
    rest: (a, b) => (a.w + b.w + a.h + b.h) / 4 + 20,
    pullX: isMany ? 0.014 : 0.02,
    pullY: 0.1,
    home: isMany ? 0 : 0.05,
  });
  const places = placesOf(bodies);
  const boxes = groups.flatMap(({ problem, members, x, y, w, h }) => {
    const at = places.get(problem.key) ?? { x: 0, y: 0 };
    for (const each of members)
      places.set(each.key, { x: at.x + each.x - x, y: at.y + each.y - y });
    const box = { key: problem.key, tone: toneOf(network, problem.detector), ...at, w, h };
    return members.length > 1 ? box : [];
  });
  // what no problem uses yet stands apart: below a few, at the side of a larger map
  const unused = marks.filter(({ isUnused }) => isUnused).sort(byKind);
  const all = around(bodies);
  const row = h + 18;
  const per = Math.max(3, Math.floor((all.h * 0.75) / row));
  const inRow = Math.max(4, Math.floor(all.w / (w + 24)));
  unused.forEach(({ key }, i) => {
    places.set(
      key,
      isMany
        ? {
            x: all.x + all.w / 2 + w / 2 + 70 + Math.floor(i / per) * (w + 24),
            y: all.y + ((i % per) - (Math.min(per, unused.length) - 1) / 2) * row,
          }
        : {
            x: all.x + ((i % inRow) - (Math.min(inRow, unused.length) - 1) / 2) * (w + 24),
            y: all.y + all.h / 2 + h / 2 + (isFew ? 26 : 50) + Math.floor(i / inRow) * row,
          },
    );
  });
  return { places, areas: [], boxes, titles: [] };
}

/** The box around `boxes`, by its middle. */
function around(boxes: { x: number; y: number; w: number; h: number }[]) {
  const left = Math.min(...boxes.map(({ x, w }) => x - w / 2));
  const right = Math.max(...boxes.map(({ x, w }) => x + w / 2));
  const top = Math.min(...boxes.map(({ y, h }) => y - h / 2));
  const bottom = Math.max(...boxes.map(({ y, h }) => y + h / 2));
  if (boxes.length === 0) return { x: 0, y: 0, w: 0, h: 0 };
  return { x: (left + right) / 2, y: (top + bottom) / 2, w: right - left, h: bottom - top };
}

const PLANS = { map: mapPlan, columns: columnsPlan, groups: groupsPlan };
const made = new WeakMap<Network, Partial<Record<Arrangement, Plan>>>();

/** Where the entries of `network` are in the arrangement `view`, worked out once. */
export function planOf(network: Network, view: Arrangement): Plan {
  const known = made.get(network) ?? {};
  made.set(network, known);
  known[view] ??= PLANS[view](network);
  return known[view];
}

/** Where the lines of an area leave it on a map of many: together, like cables, which keeps the middle
 * open. */
export function gatesOf({ areas, places }: Plan, { size }: Network): Map<string, Point> {
  if (size !== "many" || areas.length < 2) return new Map();
  return new Map(
    areas.map(({ name, keys }) => {
      const points = keys.flatMap((key) => places.get(key) ?? []);
      const middle = (of: (point: Point) => number) =>
        (points.reduce((sum, point) => sum + of(point), 0) / points.length) * 0.52;
      return [name, { x: middle(({ x }) => x), y: middle(({ y }) => y) }];
    }),
  );
}
