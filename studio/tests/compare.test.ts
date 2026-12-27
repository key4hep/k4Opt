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

/** The Hub with one study: the files it holds, by their path, and the strategy of the study. */
function hubOf(files: Record<string, string>, strategy = "grid"): Hub {
  const hub = structuredClone(written) as Any;
  const [study] = hub.studies;
  const [configuration] = study.configurations;
  const [problem] = hub.problems;
  const [level] = [{ searches: [], strategy, trials: 4 }];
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
        configurations: [
          { ...configuration, file: SCAN, problem: PROBLEM, levels: [level], files: own },
        ],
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
    delete silent.implementations["calo.energy_resolution"].source.helpers;
    expect(changes(hubOf(SAME), silent).verdict).toBe("unknown");
    const renamed = sameRun();
    renamed.sources[0].name = "studies/other.yaml";
    const lost = compare(hubOf(SAME), renamed);
    expect(lost.verdict).toBe("unknown");
    expect(lost.files).toEqual([{ change: "unknown", name: "studies/other.yaml", isThere: false }]);
    expect(changes(hubOf(SAME), {}).verdict).toBe("unknown");
  });

  it("leaves open what comes from outside k4OptHub, and finds other files by content", () => {
    const study = sameRun();
    study.inputs = { "steering.py": { sha256: "22222222" } };
    expect(changes(hubOf(SAME), study)).toMatchObject({ verdict: "unknown" });
    const hub = hubOf({ ...SAME, "samples/steering.py": "22222222" });
    expect(changes(hub, study).verdict).toBe("same");
    const copies = { ...SAME, "samples/a.py": "22222222", "samples/b.py": "22222222" };
    expect(changes(hubOf(copies), study).verdict).toBe("unknown");
  });

  it("gives each file of the run a counterpart of its own", () => {
    const study = sameRun();
    // two files, of which k4OptHub has one now
    study.inputs = { "a.py": { sha256: "22222222" }, "b.py": { sha256: "22222222" } };
    const one = hubOf({ ...SAME, "samples/steering.py": "22222222" });
    const { verdict, of } = changes(one, study);
    expect([verdict, of("unknown")]).toEqual(["unknown", ["a.py", "b.py", "samples/steering.py"]]);
    // a copy of a file that has its counterpart already
    study.inputs = { "copy.yaml": { sha256: SAME[GRID] } };
    const copied = changes(hubOf(SAME), study);
    expect([copied.verdict, copied.of("unknown")]).toEqual(["unknown", ["copy.yaml"]]);
    expect(copied.of("same")).toContain(GRID);
  });

  it("calls no file new that may be one of the run, changed since", () => {
    const study = sameRun();
    study.inputs = { "steering.py": { sha256: "22222222" } };
    const hub = hubOf({ ...SAME, "samples/steering.py": "33333333" });
    const { verdict, of } = changes(hub, study);
    expect([verdict, of("added")]).toEqual(["unknown", []]);
    expect(of("unknown")).toEqual(["steering.py", "samples/steering.py"]);
  });

  it("knows a module from another directory by its name and content", () => {
    const study = sameRun();
    const { source } = study.implementations["calo.energy_resolution"];
    source.elsewhere = { "geometry.dd4hep_check": "b0ff8b88" };
    expect(changes(hubOf(SAME), study).verdict).toBe("same");
    source.elsewhere = { shared: "66666666" };
    const whole = { ...SAME, "evaluators/shared/__init__.py": "66666666" };
    expect(changes(hubOf(whole), study).verdict).toBe("same");
    source.elsewhere = { "geometry.other": "b0ff8b88" };
    expect(changes(hubOf(SAME), study).verdict).toBe("unknown");
  });

  it("knows a file of a directory by its place in it, too", () => {
    const study = sameRun();
    const label = "samples.photons.reconstruction.directory";
    study.inputs = {
      [`${label}/a.py`]: { sha256: "22222222" },
      [`${label}/sub/b.py`]: { sha256: "22222222" },
      [`${label}/c.py`]: { sha256: "33333333" },
    };
    const verdict = (files: Record<string, string>) =>
      changes(hubOf({ ...SAME, ...files }), study).verdict;
    const [a, b, c] = ["samples/reco/a.py", "samples/reco/sub/b.py", "samples/reco/c.py"];
    expect(verdict({ [a]: "22222222", [b]: "22222222", [c]: "33333333" })).toBe("same");
    // one is gone, one has another name, two have changed places
    expect(verdict({ [a]: "22222222", [c]: "33333333" })).not.toBe("same");
    expect(verdict({ [a]: "22222222", [b]: "22222222", "samples/reco/z.py": "33333333" })).not.toBe(
      "same",
    );
    expect(verdict({ [a]: "33333333", [b]: "22222222", [c]: "22222222" })).toBe("different");
    // one is deeper than it was
    const deeper = { "samples/reco/new/a.py": "22222222", [b]: "22222222", [c]: "33333333" };
    expect(verdict(deeper)).not.toBe("same");
    // a second directory with the same names, but other content
    const second = {
      "samples/x/a.py": "1",
      "samples/x/sub/b.py": "22222222",
      "samples/x/c.py": "2",
    };
    const whole = { [a]: "22222222", [b]: "22222222", [c]: "33333333" };
    const { of } = changes(hubOf({ ...SAME, ...whole, ...second }), study);
    expect(of("same")).toEqual(expect.arrayContaining([a, b, c]));
    expect(of("added").sort()).toEqual(Object.keys(second).sort());
  });

  it("does not call files the same that two samples had with other content", () => {
    const now = { ...SAME, "samples/reco/steer.py": "a", "samples/reco/config.xml": "b" };
    const of = (sample: string, steer: string, config: string) => ({
      [`samples.${sample}.reconstruction.directory/steer.py`]: { sha256: steer },
      [`samples.${sample}.reconstruction.directory/config.xml`]: { sha256: config },
    });
    const verdict = (...inputs: object[]) =>
      changes(hubOf(now), { ...sameRun(), inputs: Object.assign({}, ...inputs) }).verdict;
    const [first, second] = [of("photons", "a", "b"), of("pions", "a", "c")];
    expect(verdict(first, second)).toBe("unknown");
    expect(verdict(second, first)).toBe("unknown");
    expect(verdict(first, of("pions", "a", "b"))).toBe("same");
    expect(verdict(of("photons", "a", "d"), second)).toBe("different");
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

  it("knows a file that several samples or evaluators share", () => {
    const file = { sha256: "22222222" };
    const one = { ...SAME, "samples/steering.py": "22222222" };
    for (const names of [
      ["samples.photons.simulation.steering", "samples.pions.simulation.steering"],
      ["evaluators.calo.a.data.template", "evaluators.calo.b.data.template"],
    ]) {
      const study = { ...sameRun(), inputs: Object.fromEntries(names.map((name) => [name, file])) };
      const verdict = (files: Record<string, string>) => changes(hubOf(files), study).verdict;
      expect(verdict(one)).toBe("same");
      // there were two, and one has changed
      expect(verdict({ ...one, "samples/other.py": "33333333" })).toBe("unknown");
      // another problem file may name other files
      const { verdict: other, of } = changes(hubOf({ ...one, [PROBLEM]: "new" }), study);
      expect([other, of("unknown")]).toEqual(["different", [...names, "samples/steering.py"]]);
    }
    const study = { ...sameRun() };
    study.inputs = { "samples.a.simulation.steering": file, "samples.a.simulation.other": file };
    expect(changes(hubOf(one), study).verdict).toBe("unknown");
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
    const study = sameRun();
    study.optimization = {
      strategy: { name: "grid" },
      inner: {
        strategy: { class: "Mine", source: { sha256: "33333333", helpers: {} }, files: {} },
      },
    };
    const files = { ...SAME, "strategies/mine.py": "33333333" };
    expect(changes(hubOf(files), study).verdict).toBe("same");
    const other = { ...SAME, "strategies/mine.py": "44444444" };
    expect(changes(hubOf(other), study).verdict).toBe("different");
    // one of an installed package, which k4OptHub cannot hold
    study.optimization = study.optimization.inner;
    expect(changes(hubOf(SAME, "package.search:Mine"), study).verdict).toBe("unknown");
    expect(changes(hubOf(SAME), study).verdict).toBe("different");
  });
});
