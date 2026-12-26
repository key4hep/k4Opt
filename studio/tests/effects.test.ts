import { afterEach, describe, expect, it, vi } from "vitest";
import { quantitiesOf } from "../src/figure/draw";
import {
  cellAt,
  cellsOf,
  chosenOf,
  dot,
  FIRST,
  flatOf,
  inputsOf,
  labelOf,
  type Matrix,
  MOST,
  markAt,
  matrixOf,
  moved,
  NEARBY,
  paint,
  placeOn,
  placesOf,
  pointOf,
  readingOf,
  xOf,
  yOf,
} from "../src/figure/effects";
import { keyOf, rampEnds } from "../src/figure/effectsImage";
import { explained, notesOf, reasonOf, statusOf } from "../src/figure/effectsText";
import { contoursOf, valuesAt } from "../src/figure/smooth";
import { fetchEffects } from "../src/publication";
import { type Averages, averagesIn, type Effect, readEffects } from "../src/results/effects";
import { levelsOf } from "../src/results/levels";
import { readResults } from "../src/results/read";
import exact from "./effects.json";
import grid from "./fixtures/grid.json";
import nested from "./fixtures/nested.json";
import { averages, LABEL, made } from "./made";

// biome-ignore lint/suspicious/noExplicitAny: a test changes any part of an export
type Any = any;

/** All there is of one objective of `data`. */
function of(data: Any, names: string[] | null = null) {
  const results = readResults(data);
  const levels = levelsOf(results);
  const held = averagesIn(results, levels);
  const effect =
    (held.state === "there" && held.effects.studies.get(results.id)?.get(LABEL)) || null;
  const inputs = inputsOf(results, effect);
  const [objective] = quantitiesOf(results);
  if (!objective) throw new Error("no objective");
  const matrix = matrixOf(results, objective, chosenOf(inputs, names), effect);
  return { results, levels, averages: held, effect, inputs, matrix };
}
const panelOf = (matrix: Matrix, across: number, up: number) => {
  const panel = matrix.panels.find((p) => p.across === across && p.up === up);
  if (!panel) throw new Error("no panel");
  return panel;
};

describe("the averages k4opt makes of a complete grid", () => {
  const { matrix, effect, results } = of({ ...grid, effects: exact });

  it("are read, and are the means of the trials", () => {
    expect(effect?.status).toBe("exact");
    const curve = panelOf(matrix, 0, 0).average;
    const values = (size: number) =>
      results.trials
        .filter((t) => t.candidate.get("ecal_cell_size") === size)
        .map((t) => t.objectives.get(LABEL)?.value ?? Number.NaN);
    curve?.grids[0]?.forEach((size, i) => {
      const all = values(Number(size));
      expect(curve.mean[i]).toBeCloseTo(all.reduce((a, b) => a + b) / all.length, 12);
    });
  });

  it("say a surface of two parameters by the trial measured there", () => {
    const { average, key } = panelOf(matrix, 0, 1);
    const [sizes = [], thresholds = []] = average?.grids ?? [];
    for (const trial of results.trials) {
      const across = sizes.indexOf(trial.candidate.get("ecal_cell_size") ?? "");
      const up = thresholds.indexOf(trial.candidate.get("ecal_mip_threshold") ?? "");
      const reading = readingOf(matrix, { panel: key, across, up });
      expect(reading?.nearby.map((mark) => mark.trial.number)).toEqual([trial.number]);
      expect(average?.mean[across * thresholds.length + up]).toBe(
        trial.objectives.get(LABEL)?.value,
      );
    }
  });

  it("take a trial as near as k4opt does", () => {
    expect(exact.settings.nearby).toBe(NEARBY);
  });
});

describe("averages that are not of the study they are with", () => {
  const change = (how: (objective: Any, all: Any) => void) => {
    const all: Any = averages(grid.study.id);
    how(all.studies[0].objectives[0], all);
    return all;
  };
  it.each<[string, (objective: Any, all: Any) => void, RegExp]>([
    ["of another study", (_, all) => Object.assign(all.studies[0], { id: "x" }), /no study here/],
    ["of a study twice", (_, all) => all.studies.push(all.studies[0]), /there twice/],
    ["of another objective", (o) => Object.assign(o, { label: "x" }), /no objective here/],
    ["by another parameter", (o) => Object.assign(o.one[0], { parameter: "x" }), /not search/],
    ["by one parameter twice", (o) => o.one.push(o.one[0]), /twice for the same/],
    ["by a parameter and itself", (o) => (o.two[0].parameters[1] = "size"), /by which parameters/],
    ["beyond the range", (o) => (o.one[0].grid[3] = 21), /does not search/],
    ["out of order", (o) => o.one[0].grid.reverse(), /does not search/],
    ["at a value not listed", (o) => (o.one[2].grid[0] = 1.5), /does not search/],
    ["with a value too few", (o) => o.two[0].mean.pop(), /a value for each/],
    ["of an unknown support", (o) => (o.one[0].support = "ssw?"), /which of them/],
    ["with a value nothing supports", (o) => (o.one[0].support = "sswn"), /which of them/],
    ["of an unknown status", (o) => Object.assign(o, { status: "sure" }), /status/],
    [
      "by a parameter that never varied",
      (o) => (o.held = { size: 2.5 }),
      /which parameters varied/,
    ],
    ["without a parameter not searched", (o) => (o.held = { angle: 1 }), /which parameters varied/],
    ["measured, but there", (o) => Object.assign(o, { status: "measured" }), /without a reason/],
    ["with text for a number", (o) => (o.one[0].mean[0] = "0.4"), /is not a number/],
  ])("are refused: %s", (_, how, message) => {
    const levels = levelsOf(readResults(made(null)));
    expect(() => readEffects(change(how), levels)).toThrow(message);
  });

  it("leave the study whole, and say why", () => {
    const { averages: held, effect, matrix, results, inputs } = of(made({ studies: 1 }));
    expect(held.state).toBe("none");
    expect(matrix.hasSurfaces).toBe(false);
    expect(reasonOf({ averages: held, effect, results, inputs })).toMatch(
      /not shown: .*not a list/,
    );
  });
});

describe("the panels", () => {
  const { matrix, inputs } = of(made());

  it("are a curve for each parameter, and a surface for each two", () => {
    expect(matrix.panels.map(({ across, up }) => `${across}${up}`).join(" ")).toBe(
      "00 01 11 02 12 22 03 13 23 33",
    );
    expect(matrix.panels.every(({ average }) => average !== null)).toBe(true);
    expect(matrix.shades).toMatchObject({ low: 0.2, wanted: "high" });
  });

  it("are of the parameters chosen, in their order, the surfaces turned as needed", () => {
    const turned = of(made(), ["layers", "size"]).matrix;
    const [there, here] = [panelOf(matrix, 0, 1).average, panelOf(turned, 0, 1).average];
    expect(here?.grids).toEqual([...(there?.grids ?? [])].reverse());
    const n = 4;
    for (let i = 0; i < n; i += 1)
      for (let j = 0; j < n; j += 1) {
        expect(here?.mean[i * n + j]).toBe(there?.mean[j * n + i]);
        expect(here?.support[i * n + j]).toBe(there?.support[j * n + i]);
      }
    expect(chosenOf(inputs, null)).toHaveLength(FIRST);
    expect(chosenOf([...inputs, ...inputs], ["gone"])).toHaveLength(FIRST);
    expect(MOST).toBeGreaterThanOrEqual(FIRST);
  });

  it("cover the whole of an axis with their cells, without a gap", () => {
    for (const [at, axis] of matrix.axes.entries()) {
      const surface = matrix.panels.find((p) => p.across === at && p.up !== at);
      const average = surface?.average ?? panelOf(matrix, at, at).average;
      const cells = cellsOf(axis, average?.grids[0] ?? []);
      expect(cells[0]?.[0]).toBeCloseTo(0);
      expect(cells.at(-1)?.[1]).toBeCloseTo(1);
      cells.slice(1).forEach(([from], i) => {
        expect(from).toBeCloseTo(cells[i]?.[1] ?? Number.NaN);
      });
    }
  });

  it("have their ends where the search has them, also where no trial is", () => {
    const [size, , thickness] = matrix.axes;
    if (!size || !thickness) throw new Error("no axes");
    expect([size.low, size.high]).toEqual([0, 20]);
    expect([0, 10, 20].map((v) => placeOn(size, v))).toEqual([0, 0.5, 1]);
    expect([1.4, 1.9, 2.6].map((v) => placeOn(thickness, v))).toEqual([1 / 6, 0.5, 5 / 6]);
    expect(placeOn(thickness, 2)).toBeNull();
  });

  it.each([
    [1200, 700],
    [390, 340],
  ])("fit a figure of %d × %d, or make it larger, and find what is in them", (width, height) => {
    const at = placesOf(matrix, width, height);
    for (const place of at.boxes) {
      const { x, y, width: wide, height: high } = place.box;
      expect(x + wide).toBeLessThanOrEqual(at.width);
      expect(y + high).toBeLessThanOrEqual(at.height);
      const mark = matrix.marks[5];
      const point = mark && pointOf(matrix, place.panel, place.box, mark);
      expect(point && markAt(matrix, place, point, null)).not.toBeNull();
      expect(cellAt(matrix, place, [x + 1, y + high - 1])).toMatchObject({
        panel: place.panel.key,
        across: 0,
        up: 0,
      });
    }
    for (const corner of at.corners)
      for (const { box } of at.boxes)
        expect(
          corner.x >= box.x + box.width ||
            corner.x + corner.width <= box.x ||
            corner.y + corner.height <= box.y,
        ).toBe(true);
  });

  it("take one of them for the whole figure", () => {
    const { key } = panelOf(matrix, 0, 1);
    const at = placesOf(matrix, 1000, 600, key);
    expect(at.boxes.map(({ panel }) => panel.key)).toEqual([key]);
    expect(at.boxes[0]?.box.width).toBeGreaterThan(850);
    expect(placesOf(matrix, 1000, 600, "gone").boxes).toHaveLength(10);
  });

  it("find a trial that is kept before one that is not, and none that is not to be seen", () => {
    const place = placesOf(matrix, 1200, 700).boxes[1];
    const mark = matrix.marks[5];
    if (!place || !mark) throw new Error("no panel");
    const point = pointOf(matrix, place.panel, place.box, mark) ?? [0, 0];
    const others = new Set(matrix.marks.filter((m) => m !== mark).map((m) => m.trial.number));
    const find = (showsExcluded: boolean) =>
      markAt(matrix, place, point, { matching: others, showsExcluded });
    expect(find(true)).toBe(mark);
    expect(find(false)).not.toBe(mark);
    // at the same place, the one that is kept
    const kept = { ...mark, trial: { ...mark.trial, number: 999 } };
    for (const marks of [
      [mark, kept],
      [kept, mark],
    ])
      expect(
        markAt({ ...matrix, marks }, place, point, {
          matching: new Set([999]),
          showsExcluded: true,
        }),
      ).toBe(kept);
    // the selected one, also hidden, and otherwise the nearer
    const only = { matching: new Set([999]), showsExcluded: false };
    const { number } = mark.trial;
    for (const marks of [
      [mark, kept],
      [kept, mark],
    ]) {
      expect(markAt({ ...matrix, marks }, place, point, only, number)).toBe(mark);
      expect(markAt({ ...matrix, marks }, place, point, only, 999)).toBe(kept);
    }
    const places = mark.places.map((at) => at !== null && at + 6 / place.box.width);
    const near = { ...kept, places } as typeof kept;
    const beside = { ...matrix, marks: [mark, near] };
    const there = pointOf(matrix, place.panel, place.box, near) ?? [0, 0];
    expect(markAt(beside, place, point, only, number)).toBe(mark);
    expect(markAt(beside, place, there, only, number)).toBe(near);
  });

  it("go from average to average, and stop at the last", () => {
    const panel = panelOf(matrix, 0, 1);
    const cell = { panel: panel.key, across: 0, up: 0 };
    expect(moved(panel, cell, 1, 2)).toEqual({ ...cell, across: 1, up: 2 });
    expect(moved(panel, cell, -1, 9)).toEqual({ ...cell, across: 0, up: 3 });
  });

  it("say what an average is, or why there is none", () => {
    const { key } = panelOf(matrix, 0, 1);
    const said = (across: number, up: number) => readingOf(matrix, { panel: key, across, up });
    expect(said(0, 0)).toMatchObject({ at: ["The size 2.5 mm", "The layers 10"], mean: "0.2" });
    expect(said(0, 2)?.state).toMatch(/may be wrong/);
    expect(said(1, 2)).toMatchObject({
      mean: null,
      state: expect.stringMatching(/No valid trials nearby/),
    });
    expect(said(1, 3)).toMatchObject({ mean: null, state: expect.stringMatching(/were invalid/) });
  });
});

describe("a range of whole numbers", () => {
  const numbers = Array.from({ length: 11 }, (_, n) => n);
  /** The matrix of one parameter from 0 to 10, measured at each number, with `support`. */
  function ranged(support: string): Matrix {
    const parameter = { name: "n", called: "n", unit: null, isCategorical: false };
    const mean = [...support].map((state, n) => ("nx".includes(state) ? null : n));
    const average = { parameters: ["n"], grids: [numbers], mean, support: [...support] };
    const marks = numbers.map((n) => ({
      trial: { number: n, outcome: "feasible", candidate: new Map([["n", n]]) },
      group: "feasible",
      value: n,
      uncertainty: null,
      places: [n / 10],
    }));
    const matrix: Any = {
      axes: [{ parameter, title: "n", listed: null, low: 0, high: 10, ticks: [] }],
      panels: [{ key: "n", across: 0, up: 0, average }],
      marks,
      scale: { title: "", low: 0, high: 10, ticks: [] },
      shades: null,
      hasSurfaces: true,
      isExact: false,
      unit: null,
    };
    return matrix;
  }

  it("has the trials of an exact average alone, not those beside them", () => {
    const at = (isExact: boolean) =>
      readingOf({ ...ranged("s".repeat(11)), isExact }, { panel: "n", across: 5, up: 0 })?.nearby;
    expect(at(true)?.map((mark) => mark.trial.number)).toEqual([5]);
    expect(at(false)?.map((mark) => mark.trial.number)).toEqual([5, 4, 6]);
  });

  it("takes listed numbers as equally far apart", () => {
    const listed = numbers.map((n) => 2 ** n);
    const matrix: Any = ranged("s".repeat(11));
    matrix.axes[0].listed = listed;
    matrix.panels[0].average.grids = [listed];
    for (const mark of matrix.marks) {
      mark.trial.candidate = new Map([["n", listed[mark.trial.number]]]);
      mark.places = [placeOn(matrix.axes[0], 2 ** mark.trial.number)];
    }
    const at = readingOf(matrix, { panel: "n", across: 5, up: 0 })?.nearby;
    expect(at?.map((mark) => mark.trial.number)).toEqual([5, 4, 6]);
  });

  it("has no trial without a value behind an exact average", () => {
    const matrix = ranged("s".repeat(11));
    const [mark] = matrix.marks.slice(5);
    if (!mark) throw new Error("no mark");
    const invalid: Any = { ...mark, group: "none", value: null };
    invalid.trial = { ...mark.trial, number: 99, outcome: "invalid" };
    matrix.marks.push(invalid);
    const at = (isExact: boolean) =>
      readingOf({ ...matrix, isExact }, { panel: "n", across: 5, up: 0 })?.nearby;
    expect(at(true)?.map(({ trial }) => trial.number)).toEqual([5]);
    expect(at(false)?.map(({ trial }) => trial.number)).toEqual([5, 99, 4, 6]);
  });

  it("has a size also without a parameter to show", () => {
    const { width, height, boxes } = placesOf({ ...ranged("s"), axes: [], panels: [] }, 600, 400);
    expect([Number.isFinite(width), Number.isFinite(height), boxes]).toEqual([true, true, []]);
  });

  it("has nothing to say of a value another objective had and this one has not", () => {
    const matrix = ranged("s".repeat(11));
    expect(readingOf(matrix, { panel: "n", across: 11, up: 0 })).toBeNull();
    expect(readingOf(matrix, { panel: "n", across: 2, up: 1 })).toBeNull();
  });

  /** What is drawn of `matrix`: how many lines, from how many starts, and the texts. */
  function drawn(matrix: Matrix, width: number) {
    const said = { lines: 0, starts: 0, texts: [] as string[], from: [] as number[] };
    const context: Any = new Proxy(
      {
        measureText: (text: string) => ({ width: 6 * text.length }),
        lineTo: () => said.lines++,
        moveTo: () => said.starts++,
        fillText: (text: string, x: number) => {
          said.texts.push(text);
          said.from.push(x - 3 * text.length);
        },
      },
      { get: (held: Any, name) => held[name] ?? (() => {}), set: () => true },
    );
    paint(context, matrix, placesOf(matrix, width, 400), () => "black", null);
    return said;
  }

  it.each([
    ["ssssssssssn", 9, 1], // one line, whose dashes would begin anew at every start
    ["snnsnnwnnns", 4, 4], // a bar for each: nothing is beside any
    ["ssnnsnnnnnn", 2, 2],
    ["sssswwwwsss", 10, 3],
  ])("draws every average there is: %s", (support, lines, starts) => {
    expect(drawn({ ...ranged(support), marks: [] }, 600)).toMatchObject({ lines, starts });
  });

  it("has its values below the panel, some of them where there are many", () => {
    const listed = Array.from({ length: 24 }, (_, n) => n + 10);
    const ticks = listed.map((n, i) => ({ at: (i + 0.5) / 24, text: String(n) }));
    const matrix = { ...ranged("s".repeat(11)), marks: [] };
    const [axis] = matrix.axes;
    Object.assign(axis ?? {}, { listed, low: 0, high: 24, ticks });
    const { texts } = drawn(matrix, 230);
    expect(texts).toContain("10");
    expect(texts.filter((text) => text.includes("…"))).toEqual([]);
  });

  /** The values below a panel `width` wide, `names` to choose from or the ends of a range. */
  function below(names: string[], width: number, isListed: boolean) {
    const matrix = { ...ranged("s".repeat(11)), marks: [] };
    const [axis] = matrix.axes;
    const n = names.length;
    const at = (i: number) => (isListed ? (i + 0.5) / n : i / (n - 1));
    const ticks = names.map((text, i) => ({ at: at(i), text }));
    Object.assign(axis ?? {}, {
      listed: isListed ? names : null,
      title: "",
      low: 0,
      high: n,
      ticks,
    });
    const { texts, from } = drawn(matrix, width);
    const [first] = placesOf(matrix, width, 400).boxes;
    if (!first) throw new Error("no panel");
    const { box } = first;
    return {
      box,
      values: texts.map((text, i) => ({ text, from: from[i] ?? 0 })).filter((v) => v.text),
    };
  }

  it.each([[["polystyrene", "lead"]], [["polystyrene", "tungsten", "lead"]]])(
    "cuts the names of %s before it leaves any out",
    (names) => {
      const { values } = below(names, 128 + 84 + 58, true);
      expect(values.map(({ text }) => text.slice(0, 3))).toEqual(names.map((n) => n.slice(0, 3)));
    },
  );

  it("keeps long values clear of the panels beside it", () => {
    const { box, values } = below(["10 000", "20 000"], 128 + 84 + 58, false);
    expect(values).toHaveLength(2);
    for (const { text, from } of values) {
      expect(from).toBeGreaterThan(box.x - 5);
      expect(from + 6 * text.length).toBeLessThan(box.x + box.width + 5);
    }
  });

  it("explains only what is drawn: a curve is dashed, and has nothing blank", () => {
    const key = (matrix: Matrix, filling: string | null) =>
      keyOf(matrix, placesOf(matrix, 900, 700, filling), null);
    expect(key(ranged("sswwnnsssss"), null)).toMatchObject({
      weak: "curve",
      isBlank: false,
      colors: null,
    });
    const { matrix } = of(made());
    const surface = matrix.panels.find((panel) => panel.across !== panel.up)?.key ?? null;
    expect(key(matrix, null)).toMatchObject({ weak: "surface", isBlank: true, colors: "average" });
    expect(key(matrix, surface).colors).toBe("average");
    const measured = of(made(null)).matrix;
    expect(key(measured, null)).toMatchObject({ weak: null, colors: "measured", isColored: false });
    expect(key(measured, surface).isColored).toBe(true);
    expect(key(matrix, surface).isColored).toBe(false);
  });

  it("crosses out what is invalid also where no average of two parameters is left", () => {
    const { matrix } = of(made());
    /** How many lines are drawn if every average of two parameters is in `state`. */
    const lines = (state: string) => {
      const panels = matrix.panels.flatMap((panel) => {
        const { average } = panel;
        if (!average || panel.across === panel.up) return [];
        const mean = average.mean.map(() => null);
        return [{ ...panel, average: { ...average, mean, support: mean.map(() => state) } }];
      });
      const left: Any = { ...matrix, panels, marks: [], shades: null };
      return drawn(left, 900).starts;
    };
    expect(lines("x")).toBeGreaterThan(lines("n"));
  });
});

describe("the surfaces of a model", () => {
  /** How each surface of `matrix` is drawn: `[across, up]`, whether each goes on between its values. */
  const smooth = (matrix: Matrix) =>
    Object.fromEntries(
      matrix.panels.flatMap(({ key, surface }) =>
        surface ? [[key, [surface.across.isSmooth, surface.up.isSmooth]]] : [],
      ),
    );

  it("have steps between names, listed values and whole numbers that are all there", () => {
    const names = ["size", "layers", "material"];
    const { matrix } = of(made(), names);
    expect(smooth(matrix)).toEqual({
      "size × layers": [true, true], // four of 31 numbers of layers
      "size × material": [true, false],
      "layers × material": [true, false],
    });
    const few = made();
    const { optimization } = few.study;
    optimization.parameters = { ...optimization.parameters, layers: { range: [10, 13] } };
    for (const each of few.trials) each.candidate.layers = 10 + (each.number % 4);
    for (const { one, two } of few.effects.studies[0].objectives) {
      for (const each of one) if (each.parameter === "layers") each.grid = [10, 11, 12, 13];
      for (const each of two)
        each.parameters.forEach((name: string, i: number) => {
          if (name === "layers") each.grids[i] = [10, 11, 12, 13];
        });
    }
    expect(smooth(of(few, names).matrix)["size × layers"]).toEqual([true, false]);
    expect(of(few, ["layers", "material"]).matrix.contours).toBeNull();
  });

  it("have none of that where every combination was measured", () => {
    const { matrix } = of({ ...grid, effects: exact });
    expect(Object.values(smooth(matrix))).toEqual([[false, false]]);
    expect(matrix.contours).toBeNull();
    expect(keyOf(matrix, placesOf(matrix, 900, 700), null).lines).toBeNull();
  });

  it("have lines at round values, the same ones on all, and none at the very ends", () => {
    const { matrix } = of(made());
    const { levels = [], step } = matrix.contours ?? {};
    expect(step).toBe(0.05);
    expect(levels[0]).toBe(0.25); // the lowest average is 0.2
    expect(levels.at(-1)).toBe(0.55);
    expect(keyOf(matrix, placesOf(matrix, 900, 700), null).lines).toBe("a line every 0.05");
  });

  it("are read where the pointer is, so that a line has the value written on it", () => {
    const data = made();
    data.study.problem.definition.parameters.layers.type = "continuous";
    const { matrix } = of(data, ["size", "layers"]);
    const { boxes } = placesOf(matrix, 900, 700);
    const place = boxes.find(({ panel }) => panel.surface);
    const surface = place?.panel.surface;
    if (!place || !surface) throw new Error("no surface");
    const { box } = place;
    const lines = contoursOf(surface, matrix.contours?.levels ?? []);
    expect(lines.length).toBeGreaterThan(2);
    for (const { level, line } of lines) {
      const [across, up] = line[Math.floor(line.length / 2)] ?? [0, 0];
      const cell = cellAt(matrix, place, [xOf(box, across), yOf(box, up)]);
      const reading = cell && readingOf(matrix, cell);
      expect(Number(reading?.mean)).toBeCloseTo(level, 2);
      expect(reading?.at[0]).toBe(`The size ${Number((20 * across).toPrecision(4))} mm`);
      // an arrow key goes on to the averages k4opt gave
      const next = cell && moved(place.panel, cell, 0, 0);
      expect(next).toEqual({ panel: cell?.panel, across: cell?.across, up: cell?.up });
    }
  });

  it("are read at a whole number, and at a name or listed value itself", () => {
    const { matrix } = of(made(), ["size", "layers", "material"]);
    const { boxes } = placesOf(matrix, 900, 700);
    const read = (key: string, across: number, up: number) => {
      const place = boxes.find(({ panel }) => panel.key === key);
      if (!place) throw new Error("no panel");
      const cell = cellAt(matrix, place, [xOf(place.box, across), yOf(place.box, up)]);
      return { cell, reading: cell && readingOf(matrix, cell), panel: place.panel };
    };
    const { cell, reading, panel } = read("size × layers", 0.2, 0.11); // 13.3 layers
    expect(reading?.at).toEqual(["The size 4 mm", "The layers 13"]);
    expect(cell?.at?.[1]).toBeCloseTo(0.1, 12);
    const drawn = panel.surface && valuesAt(panel.surface, [0.2], [0.1])[0];
    expect(Number(reading?.mean)).toBeCloseTo(drawn ?? Number.NaN, 3);
    const named = read("size × material", 0.2, 0.05);
    expect(named.reading?.at).toEqual(["The size 4 mm", "The material W"]);
    expect(named.cell?.at?.[1]).toBeCloseTo(1 / 6, 12);
  });

  it("have no seam between names or listed values, however many there are", () => {
    for (let n = 2; n <= 24; n += 1) {
      const values = Array.from({ length: n }, (_, i) => `v${i}`);
      const axis: Any = { listed: values, low: 0, high: n };
      const cells = cellsOf(axis, values);
      expect([cells[0]?.[0], cells.at(-1)?.[1]]).toEqual([0, 1]);
      cells.slice(1).forEach(([from], i) => {
        expect(from).toBe(cells[i]?.[1]);
      });
    }
  });

  it("have a value on a line only where there is room for it", () => {
    const box = { x: 0, y: 0, width: 400, height: 200 };
    const way = [
      [0, 100],
      [400, 100],
    ] as [number, number][];
    expect(labelOf(way, box, [])?.at).toEqual([200, 100]);
    expect(labelOf(way, box, [[200, 100]])?.at).not.toEqual([200, 100]);
    // trials all along it, more of them than a function takes arguments
    const taken = Array.from({ length: 200_000 }, (_, i): [number, number] => [i % 400, 104]);
    expect(labelOf(way, box, taken)).toBeNull();
  });

  it("have a key no more precise than its colors", () => {
    expect(rampEnds({ low: -0.0005225, high: 0.6951 })).toEqual(["0", "0.7"]);
    expect(rampEnds({ low: 0.2464, high: 0.6533 })).toEqual(["0.246", "0.653"]);
    expect(rampEnds({ low: 0.5, high: 0.5 })).toEqual(["0.5", "0.5"]);
  });
});

describe("the band of the other parameters", () => {
  const curveOf = (data: Any) => data.effects.studies[0].objectives[0].one[0];
  /** A band at a value of `curve` that is made one of the support `state`. */
  const addTo = (curve: Any, state: string) => {
    curve.support = curve.support.slice(0, -1) + state;
    curve.mean[curve.mean.length - 1] = state === "w" ? 0.5 : null;
    curve.low[curve.low.length - 1] = 0.4;
    curve.high[curve.high.length - 1] = 0.6;
  };

  it("holds what was measured with the other settings, where all were", () => {
    const { matrix, results } = of({ ...grid, effects: exact });
    const [curve] = matrix.panels;
    const [sizes = []] = curve?.average?.grids ?? [];
    sizes.forEach((size, i) => {
      const values = results.trials
        .filter((trial) => trial.candidate.get("ecal_cell_size") === size)
        .map((trial) => trial.objectives.get(LABEL)?.value ?? 0);
      expect(curve?.average?.band?.[i]).toEqual([Math.min(...values), Math.max(...values)]);
    });
    const reading = readingOf(matrix, { panel: "ecal_cell_size", across: 0, up: 0 });
    expect(reading?.band).toBe("at least 68% of combinations: 0.1062 to 0.4875");
    expect(keyOf(matrix, placesOf(matrix, 900, 700), null).band).toBe(
      "at least 68% of combinations",
    );
  });

  it("is on the scale, and only where trials support the curve well", () => {
    const { matrix } = of(made());
    const { average } = panelOf(matrix, 0, 0);
    expect(average?.band?.map((ends) => ends !== null)).toEqual(
      average?.support.map((state) => state === "s"),
    );
    for (const ends of average?.band ?? [])
      if (ends) {
        expect(ends[0]).toBeGreaterThan(matrix.scale.low);
        expect(ends[1]).toBeLessThan(matrix.scale.high);
      }
  });

  it("is called an estimate where a model made it", () => {
    const { matrix } = of(made());
    const reading = readingOf(matrix, { panel: "size", across: 0, up: 0 });
    expect(reading?.band).toBe("about 68% of predictions: 0.35 to 0.5");
    expect(keyOf(matrix, placesOf(matrix, 900, 700), null).band).toBe("about 68% of predictions");
    // both ends in the same way: in a unit there are no prefixes
    const average = { ...panelOf(matrix, 0, 0).average, band: [[25_000, 50_000]] };
    const panels = matrix.panels.map((p, i) => (i === 0 ? { ...p, average } : p));
    const said = (unit: string | null) =>
      readingOf({ ...matrix, panels, unit } as Any, { panel: "size", across: 0, up: 0 })?.band;
    expect(said("MeV")).toBe("about 68% of predictions: 25000 MeV to 50000 MeV");
    expect(said(null)).toBe("about 68% of predictions: 25 k to 50 k");
  });

  it("is missing with limited evidence, and in a file made before there was one", () => {
    const limited = of(made(averages(grid.study.id, "limited")));
    expect(keyOf(limited.matrix, placesOf(limited.matrix, 900, 700), null).band).toBeNull();
    expect(notesOf(limited, [], false).join()).toMatch(/No band/);
    const old = made();
    delete curveOf(old).low;
    delete curveOf(old).high;
    const read = of(old);
    expect(read.averages.state).toBe("there");
    expect(panelOf(read.matrix, 0, 0).average?.band).toBeUndefined();
  });

  it.each([
    ["has one end", (curve: Any) => Object.assign(curve.low, [null])],
    ["is upside down", (curve: Any) => Object.assign(curve.low, [9])],
    ["is too short", (curve: Any) => curve.high.pop()],
    ["has no upper ends", (curve: Any) => delete curve.high],
    ["has no lower ends", (curve: Any) => delete curve.low],
    ["is where the trials support little", (curve: Any) => addTo(curve, "w")],
    ["is where no trial is", (curve: Any) => addTo(curve, "n")],
    ["is where designs were invalid", (curve: Any) => addTo(curve, "x")],
    ["is missing where trials support it", (curve: Any) => (curve.low[0] = curve.high[0] = null)],
    ["is of limited evidence", (_: Any, effect: Any) => (effect.status = "limited")],
    [
      "is of two parameters",
      (_: Any, { two }: Any) => Object.assign(two[0], { low: [], high: [] }),
    ],
  ])("is refused if it %s", (_, change) => {
    const data = made();
    change(curveOf(data), data.effects.studies[0].objectives[0]);
    expect(of(data).averages).toMatchObject({ state: "none" });
  });
});

describe("a study without averages", () => {
  it("shows its trials in the same panels, in the colors of what they measured", () => {
    const { matrix, results } = of(made(null));
    expect(matrix.panels).toHaveLength(10);
    expect(matrix.hasSurfaces).toBe(false);
    expect(matrix.marks).toHaveLength(results.trials.length);
    expect(matrix.shades?.low).toBeCloseTo(0.2);
  });

  it("tells the Pareto front by its shape where the colors say what was measured", () => {
    const shapeOf = (group: "front" | "feasible", filled: string | null) => {
      const drawn = { circles: 0, corners: 0 };
      const context: Any = new Proxy(
        { arc: () => drawn.circles++, lineTo: () => drawn.corners++ },
        { get: (held: Any, name) => held[name] ?? (() => {}), set: () => true },
      );
      const [mark] = of(made(null)).matrix.marks;
      if (!mark) throw new Error("no mark");
      dot(context, { ...mark, group }, [0, 0], 5, () => "black", filled);
      return drawn.corners > 0 ? "diamond" : "circle";
    };
    expect(shapeOf("front", "blue")).toBe("diamond");
    expect(shapeOf("feasible", "blue")).toBe("circle");
    expect(shapeOf("front", null)).toBe("circle");
  });

  it("has no panel of a parameter with a single value to take", () => {
    const data = made();
    const { optimization } = data.study;
    optimization.parameters = { ...optimization.parameters, thickness: { values: [1.4] } };
    const results = readResults(data);
    const { effect } = of(made());
    expect(inputsOf(results, effect).map((p) => p.name)).toEqual(["size", "layers", "material"]);
  });

  it("of one parameter shows it, as does each level of a nested one", () => {
    const top = readResults(nested);
    for (const { results } of levelsOf(top).values()) {
      const inputs = inputsOf(results, null);
      expect(inputs.every((p) => p.role === "searched")).toBe(true);
      const [objective] = quantitiesOf(results);
      if (objective && inputs.length > 0)
        expect(matrixOf(results, objective, inputs, null).panels.length).toBeGreaterThan(0);
    }
  });
});

describe("what is said of the averages", () => {
  const asked = of(made());
  const said = (part: Partial<Effect>, averages: Averages = asked.averages) => {
    const effect = asked.effect && { ...asked.effect, ...part };
    return { ...asked, averages, effect };
  };

  it("names how they were made, and never claims an interaction", () => {
    expect(statusOf(asked)).toBe("predicted");
    const notes = notesOf(asked, flatOf(asked.matrix), true).join("\n");
    expect(notes).toMatch(/averaged over the full ranges of the other parameters/);
    expect(notes).toMatch(/4 of 40 trials invalid/);
    expect(notes).toMatch(
      /Nearly flat for The layers, The thickness and The material: check the two-parameter plots for interactions/,
    );
    expect(notes).toMatch(/Cuts fade trials/);
    const { summary, facts, caution } = explained(asked);
    expect(summary).toMatch(/averaged over the full ranges/);
    expect(facts.map(({ name, value }) => [name, value])).toEqual([
      ["Measured", "36 combinations"],
      ["Prediction quality", "0.81"],
      ["Well supported", "50% of two-parameter averages"],
    ]);
    expect(caution).toMatch(/not to rule out/);
  });

  it("warns of little evidence, of either kind", () => {
    expect(notesOf(said({ status: "limited", skill: 0.3 }), [], false)).toContain(
      "Weak prediction: use it only to choose what to measure next.",
    );
    expect(notesOf(said({ status: "limited", skill: 0.9 }), [], false).join()).toMatch(
      /Few trials support this/,
    );
    const held = new Map([["thickness", 1.9]]);
    const never = notesOf(said({ status: "limited", skill: 0.9, supported: 0.8, held }), [], false);
    expect(never.join()).toMatch(
      /of the other parameters that varied,A parameter never varied: use/,
    );
  });

  it.each(["few", "constant", "skill", "unavailable", "failed", "size"])(
    "says why there are measurements only: %s",
    (reason) => {
      const only = said({ status: "measured", reason, averages: [] });
      expect(statusOf(only)).toBe("measured");
      expect(notesOf(only, [], true)).toHaveLength(1);
      expect(reasonOf(only)).not.toMatch(/for this study/);
    },
  );

  it("shows the parameters of a study of which one configuration was measured", () => {
    const data = averages(grid.study.id, "measured");
    const [effect] = data.studies[0]?.objectives ?? [];
    const held = { size: 0, layers: 10, thickness: 1.4, material: "W" };
    Object.assign(effect ?? {}, { reason: "few", held, one: [], two: [] });
    const { inputs, matrix } = of(made(data));
    expect(inputs).toHaveLength(4);
    expect(placesOf(matrix, 800, 600).width).toBeGreaterThan(0);
  });

  it("shows a parameter that varied in invalid trials alone, where there are no averages", () => {
    const data = averages(grid.study.id, "measured");
    const [effect] = data.studies[0]?.objectives ?? [];
    Object.assign(effect ?? {}, { reason: "one", held: { size: 0 }, one: [], two: [] });
    const { inputs, averages: held, effect: read, results } = of(made(data));
    expect(inputs.map((p) => p.name)).toContain("size");
    const asked = { averages: held, effect: read, inputs, results };
    expect(notesOf(asked, [], false)).toEqual([
      "No averages: only one parameter varied in the trials with a result.",
    ]);
  });

  it("knows no reason but those k4opt gives", () => {
    const only = said({ status: "measured", reason: "toString", averages: [] });
    expect(reasonOf(only)).toBe("No averages for this study.");
  });

  it("says that a study of many parameters has curves alone", () => {
    const { effect } = of(made());
    const curves = effect?.averages.filter((a) => a.parameters.length === 1) ?? [];
    const notes = notesOf(said({ averages: curves }), ["size"], false).join();
    expect(notes).toMatch(/Too many parameters or values for averages by two/);
    expect(notes).not.toMatch(/two-parameter plots/);
  });

  it("names a parameter that never changed, and a part of the trials that was used", () => {
    const notes = notesOf(
      said({ held: new Map([["thickness", 1.9]]), configurations: 12400, used: 5000 }),
      [],
      false,
    ).join("\n");
    expect(notes).toMatch(/The thickness was always 1\.9: effect unknown/);
    expect(notes).toMatch(/5000 of 12\.4 k combinations/);
  });

  it("tells a file without averages how to get them", () => {
    const none = of(made(null));
    expect(reasonOf(none)).toMatch(/Export the study again/);
    expect(statusOf({ ...none, averages: { state: "loading" } })).toBeNull();
  });
});

describe("published averages", () => {
  afterEach(() => void vi.unstubAllGlobals());
  const levels = levelsOf(readResults(made(null)));
  const { id } = grid.study;
  const snapshot = "ab".repeat(8);
  const file = (part: object = {}) =>
    JSON.stringify({
      format: "k4opt.effects/1",
      snapshot: "ab".repeat(32),
      ...averages(id),
      ...part,
    });
  const digest = async (text: string) =>
    Buffer.from(await crypto.subtle.digest("SHA-256", Buffer.from(text))).toString("hex");
  const ask = async (text: string, name?: string) => {
    const asked = vi.fn(async () => new Response(text));
    vi.stubGlobal("fetch", asked);
    const effects = name ?? (await digest(text));
    return { asked, found: fetchEffects({ id, snapshot }, effects, levels) };
  };

  it("are asked for by their names alone, and read once their checksum holds", async () => {
    const text = file();
    const { asked, found } = await ask(text);
    expect((await found).studies.get(id)?.get(LABEL)?.averages).toHaveLength(10);
    const name = (await digest(text)).slice(0, 16);
    expect(asked).toHaveBeenCalledWith(
      `data/studies/${id}/effects/${name}.json`,
      expect.anything(),
    );
  });

  it("are refused if they are others", async () => {
    const other = await ask(file(), "00".repeat(8));
    await expect(other.found).rejects.toThrow("checksum differs");
    const snapshots = await ask(file({ snapshot: "cd".repeat(32) }));
    await expect(snapshots.found).rejects.toThrow("another version of the study");
    const format = await ask(file({ format: "k4opt.effects/2" }));
    await expect(format.found).rejects.toThrow("format");
    await expect((await ask("<html>")).found).rejects.toThrow("not JSON");
  });
});
