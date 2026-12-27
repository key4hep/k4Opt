import { describe, expect, it, vi } from "vitest";
import { addLine, cloudId, contoursOf, densityOf, EDGE } from "../src/hub/atlas/areas";
import { type Dot, dotAt, dotsOf, type Frame, fitTo } from "../src/hub/atlas/camera";
import { boxAt, placeNames, usedText } from "../src/hub/atlas/names";
import { connectedTo, type Mark, networkOf } from "../src/hub/atlas/network";
import { pictureOf } from "../src/hub/atlas/Picture";
import { planOf } from "../src/hub/atlas/places";
import { barsOf, dateText, hubAt, periodOf } from "../src/hub/atlas/time";
import { partsOf, problemsNamed, usesOf } from "../src/hub/connections";
import { ARRANGEMENTS } from "../src/hub/link";
import { type Evaluator, entriesOf, type Problem, readHub, type SampleFile } from "../src/hub/read";
import written from "./hub.json";
import { manyOf } from "./many";

const HUBS = {
  "of k4opt": written,
  "of 25": manyOf(written, { problems: 8, studies: 6, samples: 4, evaluators: 7 }),
  "of 299": manyOf(written),
};

describe.each(Object.entries(HUBS))("the map of a Hub %s", (_, data) => {
  const hub = readHub(data);
  const network = networkOf(hub);

  it("highlights what the pages say is connected, and nothing else", () => {
    for (const entry of entriesOf(hub)) {
      const { steps, lines } = connectedTo(network, entry.key);
      const { problems, samples, studies } = usesOf(hub, entry.key);
      const made =
        entry.kind === "study"
          ? problemsNamed(hub, entry).flatMap(({ key }) => [key, ...madeOf(key)])
          : entry.kind === "problem"
            ? [...madeOf(entry.key), ...(network.byKey.get(entry.key)?.usedBy ?? [])]
            : [...problems.map((use) => use.problem.key), ...studies.map(({ key }) => key)];
      // samples also lead to the samples they include, which a page lists apart
      const isOf = (key: string) =>
        entry.kind !== "samples" || network.byKey.get(key)?.kind !== "samples";
      expect(new Set([...steps.keys()].filter(isOf))).toEqual(new Set(made));
      for (const { key } of samples) expect(steps.get(key)).toBe(1);
      for (const [key, step] of steps) expect([...lines.values()].includes(step), key).toBe(true);
    }
    function madeOf(key: string) {
      const parts = partsOf(hub, key);
      return [...parts.samples, ...parts.evaluators].map((part) => part.key);
    }
  });

  it("fits the picture of the connections of any entry into its frame", () => {
    for (const { key } of network.marks) {
      const { spots, height } = pictureOf(network, key);
      const outside = spots.filter(
        ({ x, y, r }) => x < r || x > 304 - r || y < r || y > height - r,
      );
      expect(outside, key).toEqual([]);
    }
  });

  it.each(ARRANGEMENTS)("places every entry, always the same: %s", (view) => {
    const { places } = planOf(network, view);
    expect([...places.keys()].sort()).toEqual(
      entriesOf(hub)
        .map(({ key }) => key)
        .sort(),
    );
    expect([...places.values()].every(({ x, y }) => Number.isFinite(x + y))).toBe(true);
    const turned = {
      ...hub,
      problems: hub.problems.toReversed(),
      studies: hub.studies.toReversed(),
    };
    const again = planOf(networkOf(turned), view);
    for (const [key, { x, y }] of places) {
      expect(again.places.get(key)?.x).toBeCloseTo(x, 3);
      expect(again.places.get(key)?.y).toBeCloseTo(y, 3);
    }
  });

  it("draws the area of a detector around its own entries alone", () => {
    const plan = planOf(network, "map");
    for (const area of plan.areas) {
      const { x, y, cell, columns, rows, values } = densityOf(area, plan, network);
      for (const [key, at] of plan.places) {
        const [i, j] = [Math.round((at.x - x) / cell), Math.round((at.y - y) / cell)];
        const isThere = i >= 0 && j >= 0 && i < columns && j < rows;
        const density = isThere ? (values[j * columns + i] ?? 0) : 0;
        if (!area.keys.includes(key)) expect(density, `${key} in ${area.name}`).toBeLessThan(EDGE);
      }
    }
  });

  it("draws the border of an area as closed lines around its own entries", () => {
    const plan = planOf(network, "map");
    for (const area of plan.areas) {
      const { x, y, cell, columns, values } = densityOf(area, plan, network);
      const lines = contoursOf(values, columns, EDGE);
      for (const line of lines)
        for (const [i, a] of line.entries()) {
          const b = line[(i + 1) % line.length] ?? a;
          expect(Math.hypot(a.x - b.x, a.y - b.y)).toBeLessThan(1.5); // one cell on, also at its end
        }
      // within, a ray to the right crosses the lines an odd number of times
      const isWithin = (px: number, py: number) =>
        lines
          .flatMap((line) => line.map((a, i) => [a, line[(i + 1) % line.length] ?? a] as const))
          .filter(
            ([a, b]) =>
              a.y > py !== b.y > py && px < a.x + ((py - a.y) / (b.y - a.y)) * (b.x - a.x),
          ).length %
          2 ===
        1;
      for (const [key, at] of plan.places)
        if (values[Math.round((at.y - y) / cell) * columns + Math.round((at.x - x) / cell)] ?? 0)
          expect(isWithin((at.x - x) / cell, (at.y - y) / cell), key).toBe(area.keys.includes(key));
    }
  });

  it("draws the pieces of an area without a line from one to the next", () => {
    const steps: string[] = [];
    const path = {
      moveTo: (x: number, y: number) => steps.push(`move ${x},${y}`),
      lineTo: (x: number, y: number) => steps.push(`line ${x},${y}`),
      closePath: () => steps.push("close"),
    };
    for (const x of [0, 10])
      addLine(path, [
        { x, y: 0 },
        { x, y: 1 },
      ]);
    expect(steps).toEqual(["move 0,0", "line 0,1", "close", "move 10,0", "line 10,1", "close"]);
  });

  it("keeps the groups readable where most entries are not used yet", () => {
    const { evaluators, problems, ...rest } = hub;
    const [one] = evaluators as [Evaluator];
    const loose = Array.from({ length: 60 }, (_, i) => ({ ...one, key: `loose.${i}` }));
    const { places } = planOf(
      networkOf({ ...rest, problems, evaluators: [...evaluators, ...loose] }),
      "groups",
    );
    const xs = [...places.values()].map(({ x }) => x);
    const ys = [...places.values()].map(({ y }) => y);
    const [wide, high] = [xs, ys].map((of) => Math.max(...of) - Math.min(...of)) as [
      number,
      number,
    ];
    expect(wide / high).toBeLessThan(4);
  });

  it.each(ARRANGEMENTS)("writes no name over another one: %s", (view) => {
    const { places } = planOf(network, view);
    const dots = dotsOf(network);
    for (const dot of dots) Object.assign(dot, places.get(dot.mark.key), { to: dot });
    const [width, height] = [1440, 800];
    const frame: Frame = {
      ...{ width, height, whole: 1, camera: { x: 0, y: 0, z: 1 }, tilt: { x: 0, y: 0 } },
      ...{ size: network.size, isColumns: view === "columns" },
    };
    const all = fitTo(dots, { left: 20, top: 60, right: width - 20, bottom: height - 100 }, frame);
    frame.whole = all.z;
    const sizeOf = ({ mark }: Dot) => ({ w: Math.min(150, mark.title.length * 6), h: 32 });
    const busiest = network.marks.toSorted((a, b) => b.usedBy.length - a.usedBy.length)[0]?.key;
    const middle = { x: width / 2, y: height / 2 };
    for (const zoom of [1, 1.7, 2.5, 4]) {
      const z = all.z * zoom;
      const by = (at: number, from: number) => at - ((at - from) / all.z) * z;
      frame.camera = { z, x: by(middle.x, all.x), y: by(middle.y, all.y) };
      for (const key of [null, busiest ?? null]) {
        const sides = placeNames({
          ...{ dots, frame, kind: null, taken: [], sizeOf },
          connected: key === null ? null : connectedTo(network, key),
          first: new Set(key === null ? [] : [key]),
        });
        const boxes = [...sides].map(([dot, side]) => boxAt(dot, side, sizeOf(dot), frame));
        boxes.forEach((a, i) => {
          for (const b of boxes.slice(i + 1))
            expect(a[0] >= b[2] || a[2] <= b[0] || a[1] >= b[3] || a[3] <= b[1]).toBe(true);
        });
        // what the search points out is named, whatever is highlighted
        const other = dots.find(({ mark }) => mark.kind !== "study" && mark.key !== key);
        const asked = {
          ...{ dots, frame, taken: [], sizeOf },
          first: new Set([other?.mark.key ?? ""]),
        };
        const [study] = network.marks.filter(
          ({ kind, key }) =>
            kind === "study" && !connectedTo(network, key).steps.has(other?.mark.key ?? ""),
        );
        const isSeen = other && dotAt(other, frame).x > 0 && dotAt(other, frame).x < width;
        if (other && isSeen && dotAt(other, frame).y > 0 && dotAt(other, frame).y < height) {
          expect(placeNames({ ...asked, connected: null, kind: "study" }).has(other)).toBe(true);
          if (study) {
            const connected = connectedTo(network, study.key);
            expect(placeNames({ ...asked, connected, kind: null }).has(other)).toBe(true);
          }
        }
        // a large Hub is quiet from afar; nearer, and in a small one, there are names
        if (key === null) expect(boxes.length > 0).toBe(network.size !== "many" || zoom > 1);
      }
    }
  });
});

describe("the Hub over time", () => {
  const hub = readHub(HUBS["of 299"]);
  const today = networkOf(hub);
  const period = periodOf(hub);
  if (!period) throw new Error("no time has passed");
  const at = (day: number) => networkOf(hubAt(hub, period, day));

  it("ends with the Hub of today, and has nothing to show of a single day", () => {
    expect(at(period.days)).toEqual(today);
    expect(periodOf(readHub(written))).toBeNull();
    expect(dateText(period, 0)).toMatch(/^\d+ \w+ 202\d$/);
  });

  it("only grows, and connects two entries once both are there", () => {
    const warned = vi.spyOn(console, "warn").mockImplementation(() => {});
    let before = new Set<string>();
    for (const day of [0, 100, 400, 800, period.days]) {
      const { byKey, lines } = at(day);
      const isThere = (key: string) => (period.added.get(key) ?? 0) <= day;
      expect([...byKey.keys()].sort()).toEqual(
        today.marks.flatMap(({ key }) => (isThere(key) ? key : [])),
      );
      expect([...before].every((key) => byKey.has(key))).toBe(true);
      expect(new Set(lines.map(({ id }) => id))).toEqual(
        new Set(today.lines.filter((l) => isThere(l.from) && isThere(l.to)).map(({ id }) => id)),
      );
      before = new Set(byKey.keys());
    }
    expect(warned).not.toHaveBeenCalled(); // what came later is no missing entry
    warned.mockRestore();
  });

  it("draws an area anew only for an entry that shapes it", () => {
    const plan = planOf(today, "map");
    const seen = new Map<string, Float32Array>();
    let kept = 0;
    for (let day = period.days - 60; day <= period.days; day += 6) {
      const there = new Set(at(day).byKey.keys());
      for (const area of plan.areas) {
        const id = `${area.keys[0]} ${cloudId(area, plan, today, there)}`;
        const { values } = densityOf(area, plan, today, (key) => there.has(key));
        const known = seen.get(id);
        if (known) expect(values).toEqual(known);
        if (known) kept += 1;
        seen.set(id, values);
      }
    }
    expect(kept).toBeGreaterThan(0);
    expect(seen.size).toBeGreaterThan(plan.areas.length);
  });

  it("draws nothing anew for an area whose entries are all to come", () => {
    const plan = planOf(today, "map");
    for (const area of plan.areas) {
      const others = new Set([...plan.places.keys()].filter((key) => !area.keys.includes(key)));
      expect(cloudId(area, plan, today, others)).toBe(cloudId(area, plan, today, new Set()));
    }
  });

  it("knows no samples of a file that came later", () => {
    const catalog = structuredClone(written);
    const [file] = catalog.samples;
    if (!file) throw new Error("no samples");
    for (const each of [...catalog.studies, ...catalog.problems, ...catalog.evaluators])
      Object.assign(each, { added: "2026-01-01" });
    for (const each of catalog.samples) Object.assign(each, { added: "2026-01-02" });
    const hub = readHub(catalog);
    const period = periodOf(hub);
    if (!period) throw new Error("no time has passed");
    const samplesOn = (day: number) =>
      hubAt(hub, period, day)
        .problems.flatMap(({ samples }) => samples)
        .filter((each) => each.file === file.key);
    expect(samplesOn(0)).toEqual([]);
    expect(samplesOn(1).length).toBeGreaterThan(0);
  });

  it("knows no samples of a file that only a later one includes", () => {
    const [file] = hub.samples as [SampleFile];
    const [problem] = hub.problems as [Problem];
    const [sample] = hub.problems.flatMap(({ samples }) => samples);
    if (!sample) throw new Error("no samples");
    const small = {
      ...hub,
      samples: [
        { ...file, key: "outer", includes: ["inner"] },
        { ...file, key: "inner", includes: [] },
      ],
      problems: [{ ...problem, sampleFiles: ["outer"], samples: [{ ...sample, file: "inner" }] }],
    };
    const added = new Map([["outer", 2]]);
    const on = (day: number) =>
      hubAt(small, { first: 0, days: 2, added }, day).problems[0]?.samples.length;
    expect([on(0), on(2)]).toEqual([0, 1]);
  });

  it("reads no day that a calendar does not have", () => {
    const on = (added: string) => () =>
      readHub({ ...written, samples: written.samples.map((each) => ({ ...each, added })) });
    expect(on("2028-02-29")).not.toThrow();
    for (const day of ["2026-02-31", "2026-02-29", "2026-13-01", "2026-1-1"])
      expect(on(day), day).toThrow("is no date");
  });

  it("counts every entry in one bar", () => {
    const bars = barsOf(hub, period, 36);
    const sum = bars.reduce((sum, bar) => sum + Object.values(bar).reduce((a, b) => a + b), 0);
    expect(sum).toBe(299);
  });
});

it("keeps the columns of a picture apart, however many there are", () => {
  const n = { problems: 900, studies: 700, samples: 30, evaluators: 6 };
  const network = networkOf(readHub(manyOf(written, n)));
  const busiest = network.marks.toSorted((a, b) => b.usedBy.length - a.usedBy.length)[0];
  const { spots } = pictureOf(network, busiest?.key ?? "");
  expect(spots.length).toBeGreaterThan(1000);
  const [studies, problems] = ["study", "problem"].map((kind) =>
    spots.filter(({ mark }) => mark.kind === kind).map(({ x }) => x),
  ) as [number[], number[]];
  expect(Math.min(...studies)).toBeGreaterThan(0);
  expect(Math.max(...studies)).toBeLessThan(Math.min(...problems));
});

describe("the arrangements of a Hub that holds little", () => {
  const rest = readHub(written);
  const [problem] = rest.problems as [Problem];
  const [file] = rest.samples as [SampleFile];
  const samples = (key: string, includes: string[] = []): SampleFile => ({
    ...file,
    key,
    includes,
  });
  const uses = (key: string, sampleFiles: string[]): Problem => ({
    ...{ ...problem, key, sampleFiles, includes: [], bindings: [] },
  });
  const hubOf = (problems: Problem[], samples: SampleFile[]) =>
    networkOf({ ...rest, evaluators: [], studies: [], problems, samples });
  const least = (of: Map<string, { x: number; y: number }>, a: string, b: string) => {
    const [from, to] = [of.get(a), of.get(b)];
    return from && to ? Math.hypot(from.x - to.x, from.y - to.y) : Number.NaN;
  };

  it("puts samples beside the problems they lead to, whoever else includes them", () => {
    // used by the last problem, and included by a file that nobody uses
    const network = hubOf(
      [uses("p1", ["a"]), uses("p2", ["b"]), uses("p3", ["b", "z"])],
      [samples("a"), samples("b"), samples("z"), samples("loose", ["z"])],
    );
    const { places } = planOf(network, "columns");
    const heights = ["a", "b", "z"].map((key) => places.get(key)?.y ?? Number.NaN);
    expect(heights).toEqual(heights.toSorted((a, b) => a - b));
  });

  it("puts a group beside what its own parts include", () => {
    const keys = ["p1", "p2", "p3", "p4", "p5", "p6", "p7", "p8"];
    const sharedBy = (key: string) => (key < "p5" ? "low" : "high");
    const network = hubOf(
      keys.map((key) => uses(key, [`own/${key}`])),
      [
        ...keys.map((key) => samples(`own/${key}`, [sharedBy(key)])),
        samples("low"),
        samples("high"),
      ],
    );
    const { places } = planOf(network, "groups");
    for (const key of keys) {
      const other = sharedBy(key) === "low" ? "high" : "low";
      expect(least(places, key, sharedBy(key)), key).toBeLessThan(least(places, key, other));
    }
  });

  it("keeps a name at the usual side between columns, whatever side it had on the map", () => {
    const network = hubOf([uses("p1", ["a"])], [samples("a")]);
    const dots = dotsOf(network);
    const { places } = planOf(network, "columns");
    for (const dot of dots) Object.assign(dot, places.get(dot.mark.key), { side: "above" });
    const frame: Frame = {
      ...{ width: 1400, height: 800, whole: 1, camera: { x: 300, y: 400, z: 1 } },
      ...{ tilt: { x: 0, y: 0 }, size: network.size, isColumns: true },
    };
    const sides = placeNames({
      ...{ dots, frame, connected: null, kind: null, first: new Set<string>(), taken: [] },
      sizeOf: () => ({ w: 80, h: 30 }),
    });
    const sideOf = (key: string) => [...sides].find(([{ mark }]) => mark.key === key)?.[1];
    expect([sideOf("p1"), sideOf("a")]).toEqual(["below", "right"]);
  });

  it("says how much uses an entry, and nothing of what is not there", () => {
    const network = hubOf([{ ...uses("p1", ["a"]), parameters: [] }], [samples("a"), samples("b")]);
    const [p1, a, b] = ["p1", "a", "b"].map((key) => network.byKey.get(key)) as [Mark, Mark, Mark];
    expect(p1.line).toBe("");
    expect(usedText({ ...p1, studies: 41 })).toBe("Used by 41 studies");
    expect([usedText(a), usedText(b)]).toEqual(["Used by 1 problem", "Not used yet"]);
  });
});
