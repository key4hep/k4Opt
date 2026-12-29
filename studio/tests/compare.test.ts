import { describe, expect, it } from "vitest";
import { type Change, compare } from "../src/hub/compare";
import { type Hub, readHub } from "../src/hub/read";
import written from "./hub.json";

// biome-ignore lint/suspicious/noExplicitAny: a test changes any part of a record
type Any = any;

const [CALO, GEO] = ["evaluators/calorimetry/", "evaluators/geometry/"];
const SCAN = "studies/allegro/o1_v03/ecal_plate_inclination/scan.yaml";
const PROBLEM = "problems/allegro/o1_v03/ecal_plate_inclination.yaml";
const GRID = "samples/photons/barrel_energy_grid.yaml";

/** The Hub with one study: the files it holds, by their path, and the strategy of each level. */
function hubOf(files: Record<string, string>, ...strategies: string[]): Hub {
  const hub = structuredClone(written) as Any;
  const [study] = hub.studies;
  const [configuration] = study.configurations;
  const [problem] = hub.problems;
  const levels = (strategies.length > 0 ? strategies : ["grid"]).map((strategy) => ({
    ...{ searches: [], strategy, trials: 4 },
  }));
  const own = Object.keys(files).filter((path) => path === SCAN || path.startsWith("strategies/"));
  const bind = (binding: string, implementation: string) => ({
    ...problem.bindings[0],
    ...{ binding, evaluator: null, implementation },
  });
  return readHub({
    ...hub,
    files: Object.fromEntries(Object.entries(files).map(([path, sha256]) => [path, { sha256 }])),
    studies: [
      {
        ...study,
        configurations: [{ ...configuration, file: SCAN, problem: PROBLEM, levels, files: own }],
      },
    ],
    problems: [
      {
        ...problem,
        key: PROBLEM,
        bindings: [
          bind("geometry.check", `${GEO}dd4hep_check.py:GeometryCheck`),
          bind("calo.energy_resolution", `${CALO}energy_resolution.py:EnergyResolution`),
        ],
        files: Object.keys(files).filter((path) => !own.includes(path)),
      },
    ],
  });
}

/** What the published ALLEGRO scan recorded (the first digits of each checksum). */
const run = (): Any => ({
  sources: [
    { role: "study", name: SCAN, sha256: "41db6fd7" },
    { role: "problem", name: PROBLEM, sha256: "ea992fd1" },
    { role: "problem", name: GRID, sha256: "5a899e84" },
  ],
  inputs: {},
  problem: { definition: { samples: {}, evaluators: {} } },
  implementations: {
    "geometry.check": {
      source: { sha256: "b0ff8b88", helpers: { "dd4hep_geometry.py": "7c012d5e" } },
    },
    "calo.layer_energies": { source: { sha256: "3f0c98cb", helpers: {} } },
    "calo.energy_resolution": {
      source: {
        sha256: "b8f5a3af",
        helpers: { "resolution_fit.py": "5bd995cf", "sampling_calibration.py": "f00320bc" },
      },
    },
  },
  optimization: { strategy: { name: "grid" } },
});
/** The files of k4OptHub at 74c5df08. */
const NOW = {
  [SCAN]: "94c155b2",
  [PROBLEM]: "48f2b3e3",
  [GRID]: "5a899e84",
  [`${GEO}dd4hep_check.py`]: "d5b309d3",
  [`${GEO}dd4hep_geometry.py`]: "7c012d5e",
  [`${CALO}energy_resolution.py`]: "3c0c4489",
  [`${CALO}resolution_fit.py`]: "5bd995cf",
  [`${CALO}sampling_calibration.py`]: "4cd45de4",
  [`${CALO}calo_layers.py`]: "ebd30109",
};
/** A Hub that holds just what the run recorded, and the run without the evaluator dropped since. */
const SAME = {
  ...NOW,
  [SCAN]: "41db6fd7",
  [PROBLEM]: "ea992fd1",
  [`${GEO}dd4hep_check.py`]: "b0ff8b88",
  [`${CALO}energy_resolution.py`]: "b8f5a3af",
  [`${CALO}sampling_calibration.py`]: "f00320bc",
};
delete SAME[`${CALO}calo_layers.py`];
function sameRun(): Any {
  const study = run();
  delete study.implementations["calo.layer_energies"];
  return study;
}

const changes = (hub: Hub, study: Any) => {
  const { verdict, files } = compare(hub, study);
  const of = (change: Change) => files.filter((f) => f.change === change).map(({ name }) => name);
  return { verdict, of };
};

describe("a published run compared with k4OptHub", () => {
  it("names what became of each file of the ALLEGRO scan", () => {
    const { verdict, of } = changes(hubOf(NOW), run());
    expect(verdict).toBe("different");
    expect(of("modified").sort()).toEqual(
      [
        ...[SCAN, PROBLEM, `${GEO}dd4hep_check.py`],
        ...[`${CALO}energy_resolution.py`, `${CALO}sampling_calibration.py`],
      ].sort(),
    );
    expect(of("added")).toEqual([`${CALO}calo_layers.py`]);
    expect(of("removed")).toEqual(["Code of calo.layer_energies"]);
    expect(of("same")).toHaveLength(3);
    expect(of("unknown")).toEqual([]);
  });

  it("says that all is the same only if it is", () => {
    expect(changes(hubOf(SAME), sameRun()).verdict).toBe("same");
    // a helper that is new, with all else the same
    const { verdict, of } = changes(hubOf({ ...SAME, [`${CALO}new.py`]: "11111111" }), sameRun());
    expect([verdict, of("added")]).toEqual(["different", [`${CALO}new.py`]]);
  });

  it("tells a file that moved from one that has several of its content", () => {
    const { [GRID]: sha256 = "", ...others } = SAME;
    const moved = changes(hubOf({ ...others, "samples/grid.yaml": sha256 }), sameRun());
    expect([moved.verdict, moved.of("moved")]).toEqual(["different", ["samples/grid.yaml"]]);
    const twice = { ...others, "samples/a.yaml": sha256, "samples/b.yaml": sha256 };
    const { verdict, of } = changes(hubOf(twice), sameRun());
    expect(verdict).toBe("different");
    expect(of("moved")).toEqual([]);
    expect(of("removed")).toEqual([GRID]);
    expect(of("added")).toEqual(["samples/a.yaml", "samples/b.yaml"]);
  });

  it("cannot tell without the checksums, or the study file", () => {
    const bare = sameRun();
    delete bare.sources[2].sha256;
    expect(changes(hubOf(SAME), bare).verdict).toBe("unknown");
    // code without its helpers: those of now are not called new
    const silent = sameRun();
    for (const helpers of [undefined, null]) {
      silent.implementations["calo.energy_resolution"].source.helpers = helpers;
      const { verdict, of } = changes(hubOf(SAME), silent);
      expect([verdict, of("added")]).toEqual(["unknown", []]);
    }
    const renamed = sameRun();
    renamed.sources[0].name = "studies/other.yaml";
    const lost = compare(hubOf(SAME), renamed);
    expect(lost.verdict).toBe("unknown");
    expect(lost.files).toEqual([{ change: "unknown", name: "studies/other.yaml", isThere: false }]);
    expect(changes(hubOf(SAME), {}).verdict).toBe("unknown");
  });

  it("compares each file at the path the problem gives it", () => {
    const template = (name: string) => `evaluators.calo.energy_resolution.settings.${name}`;
    const labels: [string, string][] = [
      ["samples.photons.simulation.physics.pdgfile", "samples/a.txt"],
      ["samples.photons.generation.file", "samples/b.txt"],
      ["samples.photons.reconstruction.options[1]", "samples/c.txt"],
      ["samples.photons.reconstruction.data.maps", "samples/d.txt"],
      [template("low"), "./samples/e.txt"],
      [template("high"), "samples/f.txt"],
    ];
    const paths = labels.map(([, path]) => path.replace("./", ""));
    const given = Object.fromEntries(labels);
    const study = sameRun();
    study.problem.definition = {
      samples: {
        photons: {
          generation: { file: given["samples.photons.generation.file"] },
          simulation: { executor: "ddsim", "physics.pdgfile": "samples/a.txt" },
          reconstruction: {
            executor: "k4run",
            options: ["$STACK/first.py", "samples/c.txt"],
            data: { maps: "samples/d.txt" },
          },
        },
      },
      evaluators: {
        "calo.energy_resolution": { settings: { low: "./samples/e.txt", high: "samples/f.txt" } },
      },
    };
    study.inputs = Object.fromEntries(labels.map(([label], i) => [label, { sha256: `${i}` }]));
    const holding = (checksums: string[]) =>
      changes(
        hubOf({
          ...SAME,
          ...Object.fromEntries(paths.map((path, i) => [path, `${checksums[i]}`])),
        }),
        study,
      );
    const all = ["0", "1", "2", "3", "4", "5"];
    expect(holding(all).verdict).toBe("same");
    // any two that changed places hold the same contents, and yet the run is another
    for (let i = 0; i < 6; i++)
      for (let j = 0; j < i; j++) {
        const swapped = all.with(i, `${j}`).with(j, `${i}`);
        const { verdict, of } = holding(swapped);
        expect([verdict, of("modified").sort()]).toEqual(["different", [paths[j], paths[i]]]);
      }
  });

  it("compares the files of a directory, too", () => {
    const study = sameRun();
    const at = "samples.photons.reconstruction.directory";
    const reconstruction = { executor: "k4run", directory: "samples/reco/" };
    study.problem.definition.samples = { photons: { reconstruction } };
    study.inputs = {
      [`${at}/a.py`]: { sha256: "2" },
      [`${at}/sub/b.py`]: { sha256: "2" },
      [`${at}/c.py`]: { sha256: "3" },
      [`${at}/__pycache__/c.pyc`]: { sha256: "5" },
    };
    const [a, b, c] = ["samples/reco/a.py", "samples/reco/sub/b.py", "samples/reco/c.py"];
    const held = (files: Record<string, string>) => changes(hubOf({ ...SAME, ...files }), study);
    expect(held({ [a]: "2", [b]: "2", [c]: "3" }).verdict).toBe("same");
    const swapped = held({ [a]: "3", [b]: "2", [c]: "2" });
    expect([swapped.verdict, swapped.of("modified")]).toEqual(["different", [a, c]]);
    const gone = held({ [a]: "2", [c]: "3" });
    expect([gone.verdict, gone.of("removed")]).toEqual(["different", [b]]);
    const more = held({ [a]: "2", [b]: "2", [c]: "3", "samples/reco/new.py": "4" });
    expect(more.of("added")).toEqual(["samples/reco/new.py"]);
    const renamed = held({ [a]: "2", [b]: "2", "samples/reco/z.py": "3" });
    expect(renamed.of("moved")).toEqual(["samples/reco/z.py"]);
  });

  it("knows a file that samples share, and one that is outside k4OptHub", () => {
    const study = sameRun();
    const sample = (pdgfile: string) => ({ simulation: { "physics.pdgfile": pdgfile } });
    const label = (name: string) => `samples.${name}.simulation.physics.pdgfile`;
    study.problem.definition.samples = { a: sample("samples/p.txt"), b: sample("samples/p.txt") };
    study.inputs = { [label("a")]: { sha256: "2" }, [label("b")]: { sha256: "2" } };
    const held = (files: Record<string, string>) => changes(hubOf({ ...SAME, ...files }), study);
    expect(held({ "samples/p.txt": "2" }).verdict).toBe("same");
    for (const path of ["/data/p.txt", "~/p.txt", "$DATA/p.txt"]) {
      study.problem.definition.samples.b = sample(path);
      // k4OptHub cannot tell, but it is none of its files
      const { verdict, of } = held({ "samples/p.txt": "2" });
      expect([verdict, of("unknown")]).toEqual(["unknown", [label("b")]]);
      expect(held({ "samples/p.txt": "2", "samples/q.txt": "2" }).of("added")).toEqual([
        "samples/q.txt",
      ]);
    }
  });

  it("knows the files events are read from, also those a pattern stands for", () => {
    const study = sameRun();
    const label = (i: number) => `samples.zbb.simulation.files[${i}]`;
    const held = (written: string | string[], files: Record<string, string> = {}) => {
      study.problem.definition.samples = { zbb: { simulation: { files: written } } };
      return changes(hubOf({ ...SAME, "samples/new.txt": "9", ...files }), study);
    };
    study.inputs = { [label(0)]: { sha256: "2" }, [label(1)]: { sha256: "3" } };
    for (const written of [
      "/eos/zbb_*.root",
      "root://there//eos/zbb_*.root",
      ["/eos/a_*.root"],
      ["/eos/a.root", "root://there//eos/b.root"],
    ]) {
      const { of } = held(written);
      expect([of("unknown"), of("added")]).toEqual([[label(0), label(1)], ["samples/new.txt"]]);
    }
    const two = { "events/a.root": "2", "events/b.root": "3" };
    expect(held(["events/a.root", "events/b.root"], two).of("same")).toEqual(
      expect.arrayContaining(["events/a.root", "events/b.root"]),
    );
    // named twice, it is one file; one the run did not need is not recorded, nor is it new
    const three = { ...two, "events/c.root": "4" };
    const { of } = held(
      ["events/a.root", "events/a.root", "events/b.root", "events/c.root"],
      three,
    );
    expect(of("same")).toEqual(expect.arrayContaining(["events/a.root", "events/b.root"]));
    expect([of("unknown"), of("added")]).toEqual([["events/c.root"], ["samples/new.txt"]]);
    study.inputs = { [label(0)]: { sha256: "2" } };
    const first = held("events/[ab].root", { ...two, "events/c.root": "4" });
    expect(first.of("added")).not.toContain("events/b.root");
    study.inputs = { [label(0)]: { sha256: "2" }, [label(1)]: { sha256: "3" } };
    // which text the second file comes from is not known: nothing is said to differ
    const mixed = held(["events/*.root", "/eos/b.root"], two);
    expect([mixed.verdict, mixed.of("removed")]).toEqual(["unknown", []]);
  });

  it("finds a file that only the evaluator names", () => {
    const study = sameRun();
    study.problem.definition.evaluators = { "calo.energy_resolution": { settings: {} } };
    study.inputs = { "evaluators.calo.energy_resolution.settings.table": { sha256: "2" } };
    const held = (sha256: string) => {
      const hub = hubOf({ ...SAME, "samples/table.txt": sha256 });
      const [evaluator] = hub.evaluators;
      const binding = hub.problems[0]?.bindings[1];
      if (!evaluator || !binding) throw new Error("no evaluator");
      const setting = {
        name: "table",
        type: "Path",
        unit: null,
        required: false,
        about: null,
        limits: "",
      };
      evaluator.settings = [{ ...setting, default: "samples/table.txt" }];
      binding.evaluator = evaluator.key;
      return changes(hub, study);
    };
    expect(held("2").verdict).toBe("same");
    expect(held("3").of("modified")).toEqual(["samples/table.txt"]);
  });

  it("does not go by the content where a run does not say the path", () => {
    const study = sameRun();
    study.inputs = { "samples.photons.simulation.physics.pdgfile": { sha256: "2" } };
    const { verdict, of } = changes(hubOf({ ...SAME, "samples/p.txt": "2" }), study);
    expect(verdict).toBe("unknown");
    expect(of("unknown")).toEqual([...Object.keys(study.inputs), "samples/p.txt"]);
  });

  it("does not take one empty file for another", () => {
    const empty = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";
    const { [GRID]: _, ...others } = SAME;
    const study = sameRun();
    study.sources[2].sha256 = empty;
    const { of } = changes(hubOf({ ...others, "samples/__init__.py": empty }), study);
    expect([of("moved"), of("removed"), of("added")]).toEqual([
      [],
      [GRID],
      ["samples/__init__.py"],
    ]);
  });

  it("knows a module from another directory by its name and content", () => {
    const study = sameRun();
    const { source } = study.implementations["calo.energy_resolution"];
    source.elsewhere = { "geometry.dd4hep_check": "sha256:b0ff8b88" };
    expect(changes(hubOf(SAME), study).verdict).toBe("same");
    source.elsewhere = { shared: "sha256:66666666" };
    const whole = { ...SAME, "evaluators/shared/__init__.py": "66666666" };
    expect(changes(hubOf(whole), study).verdict).toBe("same");
    for (const elsewhere of [
      { "geometry.other": "sha256:b0ff8b88" },
      { "geometry.dd4hep_check": "cvmfs:b0ff8b88" },
      { "geometry.dd4hep_check": null },
    ]) {
      source.elsewhere = elsewhere;
      expect(changes(hubOf(SAME), study).verdict).toBe("unknown");
    }
  });

  it("does not call a module of another directory added that its content does not tell", () => {
    const EMPTY = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";
    const now = { ...SAME, "evaluators/shared/__init__.py": EMPTY };
    for (const identity of [`sha256:${EMPTY}`, "cvmfs:1", "special", null]) {
      const study = sameRun();
      study.implementations["calo.energy_resolution"].source.elsewhere = { shared: identity };
      const { verdict, of } = changes(hubOf(now), study);
      expect([verdict, of("added")]).toEqual(["unknown", []]);
    }
  });

  it("takes no file from outside the workspace for one in it", () => {
    const study = sameRun();
    const { source } = study.implementations["calo.energy_resolution"];
    source.helpers["../../../fit.py"] = "77777777";
    const { verdict, of } = changes(hubOf({ ...SAME, "fit.py": "77777777" }), study);
    expect([verdict, of("same").includes("fit.py")]).toEqual(["different", false]);
  });

  it("calls a helper modified that one of two evaluators had with other content", () => {
    for (const [one, two] of [
      ["5bd995cf", "other"],
      ["other", "5bd995cf"],
    ]) {
      const study = sameRun();
      const { source } = study.implementations["calo.energy_resolution"];
      source.helpers["resolution_fit.py"] = one;
      study.implementations["geometry.check"].source.helpers["../calorimetry/resolution_fit.py"] =
        two;
      const { verdict, of } = changes(hubOf(SAME), study);
      expect([verdict, of("modified")]).toEqual(["different", [`${CALO}resolution_fit.py`]]);
    }
  });

  it("does not wonder about the helpers of an evaluator that is gone", () => {
    const study = sameRun();
    const helpers = { "resolution_fit.py": "5bd995cf" };
    study.implementations["calo.other"] = { source: { sha256: "44444444", helpers } };
    const { of } = changes(hubOf({ ...SAME, [`${CALO}new.py`]: "1" }), study);
    expect(of("unknown")).toEqual([]);
    expect(of("added")).toEqual([`${CALO}new.py`]);
    expect(of("same")).toContain(`${CALO}resolution_fit.py`);
  });

  it("compares a strategy of the study's own", () => {
    const MINE = "strategies/mine.py:Mine";
    const study = sameRun();
    study.optimization = {
      strategy: { name: "grid" },
      inner: {
        strategy: { class: "Mine", source: { sha256: "33333333", helpers: {} }, files: {} },
      },
    };
    const files = { ...SAME, "strategies/mine.py": "33333333" };
    expect(changes(hubOf(files, "grid", MINE, MINE), study).verdict).toBe("same");
    const other = { ...SAME, "strategies/mine.py": "44444444" };
    expect(changes(hubOf(other, "grid", MINE), study).verdict).toBe("different");
    // its helpers, which it may not say
    study.optimization.inner.strategy.source.helpers = null;
    const more = changes(hubOf({ ...files, "strategies/fit.py": "1" }, "grid", MINE), study);
    expect([more.verdict, more.of("added")]).toEqual(["unknown", []]);
    study.optimization.inner.strategy.source.helpers = {};
    // a file its settings name
    study.optimization.inner.strategy.files = { table: { sha256: "7" } };
    const table = (sha256: string, held?: Any) => {
      const hub = hubOf({ ...files, "strategies/table.csv": sha256 }, "grid", MINE);
      const level = hub.studies[0]?.configurations[0]?.levels[1];
      if (level && held !== undefined) level.strategyFiles = new Map(Object.entries(held));
      return changes(hub, study).verdict;
    };
    const held = { table: "strategies/table.csv" };
    expect([table("7", held), table("8", held)]).toEqual(["same", "different"]);
    // a k4OptHub that does not say which file it is, or that does not hold it
    expect([table("7"), table("7", { table: null })]).toEqual(["unknown", "different"]);
    // a strategy that is gone took its file with it: what is new is new
    const { of } = changes(hubOf({ ...SAME, "strategies/new.py": "1" }), study);
    expect([of("added"), of("removed").length]).toEqual([["strategies/new.py"], 2]);
    study.optimization.inner.strategy.files = {};
    // the level below takes it over
    study.optimization.inner.inner = {
      strategy: { ...study.optimization.inner.strategy, inherited: true },
    };
    expect(changes(hubOf(files, "grid", MINE, MINE), study).verdict).toBe("same");
    // one of an installed package, which k4OptHub cannot hold
    study.optimization = study.optimization.inner;
    expect(changes(hubOf(SAME, "package.search:Mine"), study).verdict).toBe("unknown");
    expect(changes(hubOf(SAME), study).verdict).toBe("different");
  });
});
