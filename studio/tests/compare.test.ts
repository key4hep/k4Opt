import { describe, expect, it } from "vitest";
import { type Change, compare, type Recipe } from "../src/hub/compare";
import { readHub } from "../src/hub/read";
import type { Fields } from "../src/results/read";
import written from "./hub.json";

// biome-ignore lint/suspicious/noExplicitAny: a test changes any part of a record
type Any = any;

const hub = readHub(written);
const SCAN = "studies/tracker/radius/scan.yaml";
const PROBLEM = "problems/tracker/radius.yaml";
const DETECTOR = "configurations/detector.yaml";
const TABLE = "configurations/particles.tbl";
const [HITS, COUNTING] = ["measurements/tracker/hits.py", "measurements/tracker/counting.py"];
const [LARGEST, CHANNELS] = [
  "measurements/tracker/largest.py",
  "measurements/detector/channels.py",
];

const sha256 = (path: string) => (written.files as Any)[path].sha256 as string;

/** What results.json says the scan of the Hub was made with, as the Hub has it now. */
const run = (): Recipe & { measurements: Fields } => ({
  file: SCAN,
  sources: [SCAN, PROBLEM, DETECTOR, TABLE].map((name) => ({ name, sha256: sha256(name) })),
  measurements: {
    hits: { class: "Hits", sha256: sha256(HITS), helpers: [sha256(COUNTING)] },
    largest: { class: "Largest", sha256: sha256(LARGEST), helpers: [] },
    readout: { class: "Channels", sha256: sha256(CHANNELS), helpers: [] },
  },
});

const changes = (recipe: Recipe, of = hub) => {
  const found = compare(of, recipe);
  return {
    verdict: found.verdict,
    files: Object.fromEntries(found.files.map(({ name, change }) => [name, change])) as Record<
      string,
      Change
    >,
  };
};

describe("a published run compared with k4OptHub", () => {
  it("says that all is the same only if it is", () => {
    const { verdict, files } = changes(run());
    expect(verdict).toBe("same");
    expect(Object.keys(files).toSorted()).toEqual(
      [SCAN, PROBLEM, DETECTOR, TABLE, HITS, COUNTING, LARGEST, CHANNELS].toSorted(),
    );
  });

  it("names a file that was modified, and one that is new", () => {
    const recipe = run();
    recipe.sources = recipe.sources
      .filter(({ name }) => name !== DETECTOR)
      .map((each) => (each.name === SCAN ? { ...each, sha256: "0".repeat(64) } : each));
    const { verdict, files } = changes(recipe);
    expect(verdict).toBe("different");
    expect(files[SCAN]).toBe("modified");
    expect(files[DETECTOR]).toBe("added");
    expect(files[PROBLEM]).toBe("same");
  });

  it("tells a file that moved by its content", () => {
    const recipe = run();
    recipe.sources = recipe.sources.map((each) =>
      each.name === DETECTOR ? { ...each, name: "old/detector.yaml" } : each,
    );
    const { files } = changes(recipe);
    expect(files[DETECTOR]).toBe("moved");
    expect(files["old/detector.yaml"]).toBeUndefined();
  });

  it("knows the code of each measurement, and what it imports", () => {
    const recipe = run();
    recipe.measurements.hits = { class: "Hits", sha256: sha256(HITS), helpers: ["a".repeat(64)] };
    const { verdict, files } = changes(recipe);
    expect(verdict).toBe("different");
    expect(files[HITS]).toBe("same");
    expect(files[COUNTING]).toBe("modified");
    expect(files["A file that hits imported"]).toBe("removed");
  });

  it("says that a measurement the Hub does not have is no longer used", () => {
    const recipe = run();
    recipe.measurements.gone = { class: "Gone", sha256: "b".repeat(64), helpers: [] };
    expect(changes(recipe).files["Code of gone"]).toBe("removed");
  });

  it("cannot tell code of the study's own apart from added or removed code", () => {
    const recipe = run();
    recipe.measurements.local = { class: "Local", sha256: "c".repeat(64), helpers: [] };
    const own = structuredClone(hub);
    const configuration = own.studies
      .flatMap((each) => each.configurations)
      .find((each) => each.file === recipe.file);
    configuration?.files.push("studies/x/local.py");
    const found = changes(recipe, own);
    expect(found.files["Code of local"]).toBe("unknown");
    expect(found.files["studies/x/local.py"]).toBe("unknown");
    expect(found.verdict).toBe("unknown");
  });

  it("compares a file the study names that is no study file", () => {
    const recipe = run();
    recipe.sources = recipe.sources.map((each) =>
      each.name === TABLE ? { ...each, sha256: "d".repeat(64) } : each,
    );
    const { verdict, files } = changes(recipe);
    expect(verdict).toBe("different");
    expect(files[TABLE]).toBe("modified");
    expect(files[SCAN]).toBe("same");
  });

  it("is the same for a study that names its files as ./problems/...", () => {
    const READ = "studies/tracker/pions/read.yaml";
    const names = [READ, "problems/tracker/files.yaml", DETECTOR, TABLE];
    const { verdict, files } = changes({
      file: READ,
      sources: names.map((name) => ({ name, sha256: sha256(name) })),
      measurements: { hits: { class: "Hits", sha256: sha256(HITS), helpers: [sha256(COUNTING)] } },
    });
    expect(verdict).toBe("same");
    expect(Object.keys(files).toSorted()).toEqual([...names, HITS, COUNTING].toSorted());
  });

  it("cannot tell the code of a run that recorded no measurements", () => {
    const { verdict, files } = changes({ ...run(), measurements: null });
    expect(verdict).toBe("unknown");
    for (const path of [HITS, COUNTING, LARGEST, CHANNELS]) expect(files[path]).toBe("unknown");
    expect(files[SCAN]).toBe("same");
  });

  it("cannot tell without the checksums, or the study file", () => {
    const recipe = run();
    recipe.sources = recipe.sources.map((each) => ({ ...each, sha256: null }));
    expect(changes(recipe).verdict).toBe("unknown");
    expect(changes({ ...run(), file: "studies/elsewhere.yaml" })).toEqual({
      verdict: "unknown",
      files: { "studies/elsewhere.yaml": "unknown" },
    });
  });
});
