import { describe, expect, it } from "vitest";
import { type Entry, readEntry } from "../src/catalog/entry";
import { positions } from "../src/catalog/preview";
import {
  type Chosen,
  FACET_NAMES,
  find,
  indexed,
  isDescribed,
  isMeant,
  orderOf,
  readAsked,
  reasons,
  writeAsked,
} from "../src/catalog/search";
import { suggest, valuesOf } from "../src/catalog/suggest";
import {
  few,
  limitOf,
  listed,
  objectivesOf,
  optimized,
  spoken,
  strategiesOf,
  toneOf,
} from "../src/catalog/words";
import catalog from "./catalog.json";

const quickstart = readEntry(catalog.studies[0]);

/** A study like the quickstart, but for what `differs`. */
function made(title: string, differs: Partial<Entry> = {}): Entry {
  const n = title.length.toString(16).padStart(8, "0");
  return {
    ...quickstart,
    name: `s-${n}`,
    id: `${n}${ID_END}`,
    title,
    description: "",
    topics: [],
    ...differs,
  };
}
const ID_END = "-99ce-40cc-8321-865439728624";
const gun = (particle: string, title: string) => [{ name: `${particle}_10gev`, title, particle }];
const measured = (title: string, label = title) => ({
  label,
  title,
  direction: "minimize" as const,
  level: 0,
});

const RECONSTRUCTED = made("Photon pairs", {
  name: "cld-pi0-00000000",
  id: `00000000${ID_END}`,
  authors: ["Chloé Müller"],
  samples: gun("pi0", "50 GeV π⁰"),
  objectives: [measured("Pairs resolved", "pi0_50gev/pi0/pi0.resolved")],
  measurements: [{ binding: "pi0", class: "PfoPi0" }],
  parameters: [
    { name: "ecal_cell_size", title: "ECAL cell size", level: 0 },
    { name: "mip_threshold", title: "Hit threshold", level: 1 },
  ],
  levels: [
    { strategy: "grid", class: null },
    { strategy: "optuna", class: null },
  ],
  trials: 8,
});
const PLATES = made("Inclined plates", {
  description: "How does the photon energy resolution depend on them?",
  detector: { concept: "ALLEGRO", model: "ALLEGRO_o1_v04" },
  key4hep: { kind: "release", date: "2026-04-08", label: "key4hep 2026-04-08" },
  parameters: [{ name: "plate_inclination", title: "Plate inclination", level: 0 }],
  objectives: [measured("Energy resolution")],
  levels: [{ strategy: "optuna", class: null }],
  trials: 40,
});
const MUONS = made("Drift cells", {
  detector: { concept: "IDEA", model: "IDEA_o1_v04" },
  samples: gun("mu-", "10 GeV μ⁻"),
  levels: [{ strategy: "custom", class: "CompassSearch" }],
  problem: "drift",
  parameters: [{ name: "radius", title: "Tube radius", level: 0 }],
  objectives: [measured("Position resolution")],
  measurements: [{ binding: "hits", class: "HitCount" }],
  trials: 24,
});
const ELECTRONS = made("Two beams", { samples: gun("e-", "10 GeV e⁻"), trials: 3 });
const POSITRONS = made("Two beams again", { samples: gun("e+", "10 GeV e⁺"), trials: 5 });
const HIGGS = made("Recoil", {
  samples: [{ name: "zh", title: "ZH → μμ + X at 240 GeV", particle: null }],
  files: ["samples/zh.yaml"],
  trials: 6,
});
const ALL = [RECONSTRUCTED, PLATES, MUONS, ELECTRONS, POSITRONS, HIGGS].map(indexed);
const titles = (query: string, chosen: Chosen = {}) =>
  find(ALL, query, chosen, "newest").found.map(({ entry }) => entry.title);

describe("a search", () => {
  it.each([
    ["ALLEGRO", ["Inclined plates"]],
    ["photon resolution", ["Inclined plates"]],
    ["pi0 resolved", ["Photon pairs"]],
    ["ALLEGRO Bayesian", ["Inclined plates"]],
    ["o1_v04 idea", ["Drift cells"]],
    ["2026-04-08", ["Inclined plates"]],
    ["mip_threshold", ["Photon pairs"]], // of a level below
    ["muller", ["Photon pairs"]],
    ["PfoPi0", ["Photon pairs"]],
    ["hit count", ["Drift cells"]],
    ["compass", ["Drift cells"]],
    ["cld-pi0", ["Photon pairs"]],
    ["samples/zh.yaml", ["Recoil"]],
    ["ZH 240", ["Recoil"]],
    ["nothing at all", []],
  ])("for %s", (query, found) => expect(titles(query)).toEqual(found));

  it("keeps the charge of a particle, however it is written", () => {
    for (const query of ["e+", "e⁺", "positron"])
      expect(titles(query)).toEqual(["Two beams again"]);
    for (const query of ["e-", "e⁻", "electron"]) expect(titles(query)).toEqual(["Two beams"]);
    for (const query of ["mu-", "μ⁻", "µ-"]) expect(titles(query)).toEqual(["Drift cells"]);
    expect(titles("mu+")).toEqual([]);
    expect(titles("π0")).toEqual(["Photon pairs"]);
  });

  it("does not take a family of particles for each of them, nor a full stop for a part of one", () => {
    const pions = [
      made("Charged pions", { samples: gun("pi-", "10 GeV π⁻") }),
      made("Beams", { description: "Of e⁻ and e+." }),
    ].map(indexed);
    const named = (query: string) =>
      find(pions, query, {}, "name").found.map(({ entry }) => entry.title);
    for (const query of ["pion", "pions", "pi-"]) expect(named(query)).toEqual(["Charged pions"]);
    for (const query of ["pi+", "pi0"]) expect(named(query)).toEqual([]);
    for (const query of ["e+", "e-"]) expect(named(query)).toEqual(["Beams"]);
  });

  it("puts a match in the title or the detector first, unless an order is chosen", () => {
    const [text, title] = [
      made("Cells", { description: "Of any radius" }),
      made("Radius of a tube", { published: "2020-01-01T00:00:00+00:00" }),
    ].map(indexed) as [ReturnType<typeof indexed>, ReturnType<typeof indexed>];
    expect(find([text, title], "radius", {}, "best").found).toEqual([title, text]);
    expect(find([text, title], "radius", {}, "newest").found).toEqual([text, title]);
  });

  it("says whether it found a study by its description", () => {
    const plates = indexed(PLATES);
    expect(isDescribed(plates, "depend")).toBe(true);
    expect(isDescribed(plates, "plates")).toBe(false);
    expect(isDescribed(plates, "")).toBe(false);
    expect(isDescribed(plates, "e+")).toBe(false); // no word that begins with e
    expect(isDescribed(plates, "photon")).toBe(false); // it fires them, which the card says
    const beams = made("Beams", { description: "Of muons and e+.", samples: gun("pi0", "π⁰") });
    for (const query of ["muon", "e+", "positron"])
      expect(isDescribed(indexed(beams), query)).toBe(true);
    const fired = indexed({ ...beams, samples: gun("e+", "10 GeV e⁺") }); // the card says it
    for (const query of ["e+", "positron", "e-"]) expect(isDescribed(fired, query)).toBe(false);
  });

  it("says which building block it found, where the card does not", () => {
    const [pairs] = ALL;
    if (!pairs) throw new Error("no study");
    expect(reasons(pairs, "PfoPi0")).toEqual([{ kind: "Measurement", called: "PfoPi0" }]);
    expect(reasons(pairs, "threshold")).toEqual([]); // the card says it
    expect(reasons(pairs, "")).toEqual([]);
    const said = indexed(made("Cells", { topics: ["tracking"] }));
    expect(reasons(said, "tracking")).toEqual([{ kind: "Topic", called: "tracking" }]);
    const beams = indexed(made("Cells", { topics: ["e+ beams"], description: "Of photons." }));
    for (const query of ["e+", "positron"])
      expect(reasons(beams, query)).toEqual([{ kind: "Topic", called: "e+ beams" }]);
    for (const query of ["photon", "e-"]) expect(reasons(beams, query)).toEqual([]);
  });

  it("means the same particles among the choices of a filter", () => {
    const samples = ["e-", "e+", "pi-", "pi+", "pi0", "gamma", "ZH → μμ + X at 240 GeV"];
    const meant = (query: string) => samples.filter((value) => isMeant("sample", value, query));
    for (const query of ["e+", "e⁺", "positron"]) expect(meant(query)).toEqual(["e+"]);
    expect(meant("pi+")).toEqual(["pi+"]);
    expect(meant("pion")).toEqual(["pi-", "pi+", "pi0"]);
    for (const query of ["photon", "phot"]) expect(meant(query)).toEqual(["gamma"]);
    expect(meant("240 zh")).toEqual(["ZH → μμ + X at 240 GeV"]);
    expect(meant(" ")).toEqual(samples);
    expect(isMeant("parameter", "ECAL cell size", "cell si")).toBe(true);
  });
});

describe("the suggestions", () => {
  const offered = (query: string, chosen: Chosen = {}) =>
    suggest(ALL, valuesOf(ALL), query, chosen).offered.map(
      ({ facet, value, n, rest }) => `${facet} ${value} ${n}${rest && ` after ${rest}`}`,
    );

  it("start with the detectors, samples, measurements and parameters most studies have", () => {
    const all = offered("");
    expect(all[0]).toBe("detector CLD 4");
    expect(all).toContain("measurement HitCount 1");
    expect(new Set(all.map((each) => each.split(" ")[0]))).toEqual(
      new Set(["detector", "sample", "measurement", "parameter"]),
    );
    expect(all.join()).not.toContain("ALLEGRO_o1_v04"); // its concept stands for it
  });

  it("find a value by any of its words, a particle by its names", () => {
    expect(offered("incl")).toEqual(["parameter Plate inclination 1"]);
    expect(offered("count")).toEqual(["measurement HitCount 1"]);
    expect(offered("pion")).toEqual(["sample pi0 1"]);
    expect(offered("e+")).toEqual(["sample e+ 1"]);
    expect(offered("nothing like it")).toEqual([]);
  });

  it("offer every value of what is named itself", () => {
    expect(offered("measurement")).toContain("measurement PfoPi0 1");
    expect(offered("measurement pfo")).toEqual(["measurement PfoPi0 1"]);
    expect(offered("measurements")).toEqual(offered("measurement"));
    expect(offered("sample e+")).toEqual(["sample e+ 1"]);
    // whichever words name them, those of a facet stand together
    const facets = offered("cld pi").map((each) => each.split(" ")[0]);
    expect(facets.filter((facet, i) => facet !== facets[i - 1])).toEqual([...new Set(facets)]);
  });

  it("go on from the words before, and leave out what would find nothing or is chosen", () => {
    expect(offered("drift IDE")).toContain("detector IDEA 1 after drift");
    expect(offered("drift ALLEG")).toEqual([]);
    expect(offered("IDEA", { detector: ["IDEA"] })).toEqual(["detector IDEA_o1_v04 1"]);
    expect(offered("IDEA", { sample: ["pi0"] })).toEqual([]);
  });

  it("name the studies with these words in their titles", () => {
    const titled = (query: string) =>
      suggest(ALL, valuesOf(ALL), query, {}).titled.map(({ entry }) => entry.title);
    expect(titled("two bea")).toEqual(["Two beams again", "Two beams"].sort());
    expect(titled("IDEA")).toEqual([]);
  });
});

describe("the filters", () => {
  it("take any of the choices of one, and each of several", () => {
    expect(titles("", { detector: ["ALLEGRO", "IDEA_o1_v04"] })).toHaveLength(2);
    expect(titles("", { detector: ["ALLEGRO", "IDEA"], strategy: ["Optuna"] })).toEqual([
      "Inclined plates",
    ]);
    expect(titles("", { parameter: ["Hit threshold"], nested: ["Nested"] })).toEqual([
      "Photon pairs",
    ]);
    expect(titles("", { sample: ["pi0"] })).toEqual(["Photon pairs"]);
  });

  it("count the studies each choice would leave", () => {
    for (const query of ["", "beams"])
      for (const chosen of [{}, { detector: ["CLD"] }, { detector: ["CLD"], sample: ["e-"] }]) {
        const { counts } = find(ALL, query, chosen, "newest");
        for (const facet of FACET_NAMES)
          for (const [value, n] of counts(facet))
            expect([facet, value, n]).toEqual([
              facet,
              value,
              titles(query, { ...chosen, [facet]: [value] }).length,
            ]);
      }
  });

  it("keep a choice no study has, so that it can be let go of", () => {
    const { found, counts } = find(ALL, "", { topic: ["old"] }, "newest");
    expect(found).toEqual([]);
    expect(counts("topic").get("old")).toBe(0);
  });
});

it("sorts by name with numbers as numbers, and by trials", () => {
  const some = [made("Cell 10"), made("Cell 9", { trials: 1 })].map(indexed);
  const order = (sort: "name" | "trials") =>
    find(some, "", {}, sort).found.map(({ entry }) => entry.title);
  expect(order("name")).toEqual(["Cell 9", "Cell 10"]);
  expect(order("trials")).toEqual(["Cell 10", "Cell 9"]);
});

describe("the address of a list", () => {
  it("says what is asked, and reads back", () => {
    const asked = {
      query: "σ(E) & e+",
      chosen: { detector: ["CLD", "IDEA"], sample: ["Z → qq, at 91 GeV"] },
      sort: "trials" as const,
      as: "list" as const,
    };
    expect(readAsked(writeAsked(asked))).toEqual(asked);
    expect(writeAsked({ query: "", chosen: { detector: [] }, sort: null, as: "table" })).toBe("");
  });

  it("leaves out what Studio does not know", () => {
    expect(readAsked("?color=red&sort=size&as=pie&detector=CLD&detector=CLD")).toEqual({
      query: "",
      chosen: { detector: ["CLD"] },
      sort: null,
      as: "table",
    });
  });

  it("orders by the best match only while searching", () => {
    expect(orderOf({ query: "x", sort: null })).toBe("best");
    expect(orderOf({ query: " ", sort: null })).toBe("newest");
    expect(orderOf({ query: "x", sort: "name" })).toBe("name");
  });
});

describe("what a card says", () => {
  it("shortens a long list, but never to one more", () => {
    expect(few(["a", "b", "c"], 2)).toBe("a · b · c");
    expect(few(["a", "b", "c", "d"], 2)).toBe("a · b · 2\u00a0more");
    expect(listed(["a", "b", "c"])).toBe("a, b and c");
    expect(listed(["a", "b", "c", "d", "e"])).toBe("a, b, c and 2\u00a0more");
  });

  it("names an objective once, whatever the samples it is measured on", () => {
    const objective = (title: string, level = 0) => ({ ...measured(title), level });
    const entry = {
      ...quickstart,
      samples: [...gun("gamma", "1 GeV γ"), ...gun("pi0", "50 GeV π⁰")],
      objectives: [
        objective("Resolution · 1 GeV γ"),
        objective("Resolution · 50 GeV π⁰"),
        objective("Cells · in depth"),
        objective("Noise", 1),
      ],
    };
    expect(objectivesOf(entry)).toEqual(["Resolution", "Cells · in depth", "Noise"]);
    expect(optimized(entry)).toEqual(["Resolution\u00a0↓", "Cells · in depth\u00a0↓"]); // of the study itself
  });

  it("words a limit with its unit", () => {
    const limit = { label: "x", title: "Channels", min: null, max: 2e6, unit: null };
    expect(limitOf(limit)).toBe("Channels ≤ 2 M");
    expect(limitOf({ ...limit, min: 1, max: 2, unit: "mm" })).toBe("Channels ≥ 1 mm and ≤ 2 mm");
  });

  it("tells the plot to who does not see it", () => {
    expect(spoken(quickstart)).toBe(
      "Angular residual and Fired cells: 2 trials, 2 on the Pareto front",
    );
    expect(spoken({ ...quickstart, preview: null, trials: 0 })).toBe("No results yet: 0 trials");
    expect(spoken({ ...quickstart, preview: null, trials: 1 })).toBe("No plot: 1 trial");
    const scanned = quickstart.preview && {
      ...quickstart.preview,
      kind: "dots" as const,
      axes: [
        { title: "hits.count", unit: null, direction: null, ends: [1, 4] as const, choices: null },
      ],
      front: 0,
    };
    expect(spoken({ ...quickstart, preview: scanned })).toBe("hits.count: 2 trials");
  });

  it("names how each level proposes its trials", () => {
    const levels = ["scan", "evaluation", "grid", "optuna"].map((strategy) => ({
      strategy,
      class: null,
    }));
    expect(strategiesOf({ ...quickstart, levels })).toEqual([
      "Scan",
      "One evaluation",
      "Grid",
      "Optuna",
    ]);
    expect(strategiesOf({ ...quickstart, levels: [{ strategy: "own", class: "Mine" }] })).toEqual([
      "Mine",
    ]);
  });

  it("gives the detectors of k4geo tones that differ, and none without a concept", () => {
    const tones = ["CLD", "IDEA", "ALLEGRO", "ILD_FCCee"].map(toneOf);
    expect(new Set(tones).size).toBe(4);
    expect(toneOf(null)).toBeUndefined();
  });
});

it("reads the marks of a plot, each by two digits for an axis", () => {
  expect(positions("AA____AA", 2)).toEqual([
    [0, 1],
    [1, 0],
  ]);
  expect(positions("", 2)).toEqual([]);
});
