import { describe, expect, it, vi } from "vitest";
import { type Language, tokensOf, wordsOf } from "../src/code";
import { connectedText } from "../src/hub/Connected";
import { partsOf, problemsNamed, studiesOf, usesOf } from "../src/hub/connections";
import { codeOf, type HubLink, linkToHub, readHubLink } from "../src/hub/link";
import {
  type Entry,
  entriesOf,
  type Measurement,
  readHub,
  type Study,
  sourceOf,
} from "../src/hub/read";
import { measurementsByCode, recipeOf } from "../src/hub/recipe";
import { indexHub, marked, search } from "../src/hub/search";
import { usageOf } from "../src/hub/usage";
import {
  chainOf,
  closingQuestion,
  detectorOf,
  eventsText,
  metricName,
  particleText,
  problemsOf,
  samplesOf,
} from "../src/hub/words";
import { layDeck, NO_FOLDS } from "../src/map/layout";
import { mapOfPlan } from "../src/map/model";
import written from "./hub.json";

// biome-ignore lint/suspicious/noExplicitAny: a test changes any part of a catalog
type Any = any;
const changed = (change: (catalog: Any) => void) => {
  const catalog: Any = structuredClone(written);
  change(catalog);
  return catalog;
};
const hub = readHub(written);
const problem = (key: string) => {
  const found = hub.problems.find((each) => each.key === key);
  if (!found) throw new Error(`no ${key}`);
  return found;
};

const [P, Q] = ["problems/tracker/radius.yaml", "problems/tracker/pions.yaml"];
const [RADIUS, PIONS] = ["studies/tracker/radius", "studies/tracker/pions"];
const HITS = "measurements/tracker/hits.py:Hits";
const LARGEST = "measurements/tracker/largest.py:Largest";
const CHANNELS = "measurements/detector/channels.py:Channels";
/** The keys of the neutral pions and of the photons. */
const sample = (particle: string) =>
  written.samples.find(({ particles }) => particles.includes(particle))?.key ?? "";
const [PI0, PHOTONS] = [sample("pi0"), sample("gamma")];
const measurement = (key: string, in_ = hub) => {
  const found = in_.measurements.find((each) => each.key === key);
  if (!found) throw new Error(`no ${key}`);
  return found;
};

describe("the catalog k4Opt writes of a k4OptHub", () => {
  it("is read with all it lists", () => {
    expect(entriesOf(hub)).toHaveLength(
      written.studies.length +
        written.problems.length +
        written.samples.length +
        written.measurements.length,
    );
    expect(new Set(entriesOf(hub).map(({ key }) => key)).size).toBe(entriesOf(hub).length);
    const [pions] = problem(Q).samples;
    const entry = hub.samples.find(({ key }) => key === pions?.key);
    expect(entry).toMatchObject({ title: "Neutral pions, 5 GeV", particles: ["pi0"] });
    expect(entry?.settings).toContainEqual({ name: "momentum", unit: "GeV", values: [5] });
    expect(measurement(LARGEST).inputs).toEqual([
      { name: "values", reads: "results", along: "energy", collections: [] },
    ]);
    expect(problem(P).bindings.map(({ binding, upstream }) => [binding, upstream])).toEqual([
      ["hits", []],
      ["largest", ["hits"]],
      ["readout", []],
    ]);
  });

  it("shows a particle by its symbol and name, or by its name alone", () => {
    expect(["pi0", "kaon0L", "anti_proton", "nu_e"].map(particleText)).toEqual([
      "π⁰ (pi0)",
      "K⁰ (kaon0L)",
      "anti_proton",
      "nu_e",
    ]);
  });

  it("reads a sample of files without a count as all of their events", () => {
    const read = hub.studies
      .find(({ key }) => key === PIONS)
      ?.configurations.find(({ name }) => name === "read");
    expect(read?.events).toEqual(new Map([["pions", null]]));
    expect(read?.problem).toBe("problems/tracker/files.yaml");
    const said = (...events: [string, number | null][]) => eventsText(new Map(events));
    expect(said(["pions", null])).toBe("all events of its files");
    expect(said(["photons", 2000], ["pions", null])).toBe(
      "photons: 2,000, pions: all events of its files",
    );
    expect(said(["photons", 10], ["pions", 10])).toBe("10 per sample");
  });

  it("may say more than Studio knows", () => {
    const more = changed((catalog) => {
      catalog.later = true;
      catalog.problems[0].later = { of: 1 };
    });
    expect(readHub(more)).toEqual(hub);
  });

  it.each([
    ["another format", (c: Any) => (c.format = "k4opt.hub/2")],
    ["no title", (c: Any) => delete c.measurements[0].title],
    ["no list of problems", (c: Any) => delete c.problems],
    [
      "a range of angles that is none",
      (c: Any) => (c.samples[0].settings[0] = { name: "theta", unit: "deg", values: [[null, 90]] }),
    ],
    ["a revision that is none", (c: Any) => (c.hub.revision = "../../x")],
    ["a repository elsewhere", (c: Any) => (c.hub.repository = "javascript:alert(1)")],
  ])("is refused with %s", (_, change) => {
    expect(() => readHub(changed(change))).toThrow();
  });

  it("leads to the files as they were read", () => {
    expect(sourceOf(hub, "samples/a b.yaml")).toBe(
      `https://github.com/key4hep/k4OptHub/blob/${"0".repeat(40)}/samples/a%20b.yaml`,
    );
  });
});

describe("the recipe of a published study", () => {
  it("is the study of its file, or else the only study of its problem, or the problem", () => {
    expect(recipeOf(hub, "studies/tracker/radius/scan.yaml", Q)).toBe(RADIUS);
    expect(recipeOf(hub, "elsewhere.yaml", Q)).toBe(PIONS);
    expect(recipeOf(hub, null, P)).toBe(RADIUS);
    const [study] = hub.studies as [Study];
    const twice = { ...hub, studies: [...hub.studies, { ...study, key: "studies/other" }] };
    expect(recipeOf(twice, null, Q)).toBe(Q);
  });

  it("is not guessed", () => {
    expect(recipeOf(hub, "elsewhere.yaml", null)).toBeNull();
    expect(recipeOf(hub, null, "problems/other.yaml")).toBeNull();
  });
});

describe("the connections of the Hub", () => {
  it("lead back to what names an entry", () => {
    const keys = (all: { key: string }[]) => all.map(({ key }) => key);
    for (const { key } of written.problems)
      expect(studiesOf(hub, key).map(({ study }) => study.key)).toEqual(
        keys(written.studies.filter((s) => s.configurations.some((run) => run.problem === key))),
      );
    for (const { key } of written.samples) {
      const { problems } = usesOf(hub, key);
      expect(problems.map((use) => use.problem.key)).toEqual(
        keys(written.problems.filter(({ samples }) => samples.some((use) => use.key === key))),
      );
      for (const { physics } of problems) expect(physics).toEqual(["FTFP_BERT"]);
    }
    for (const { key } of written.measurements)
      expect(usesOf(hub, key).problems.map((use) => use.problem.key)).toEqual(
        keys(
          written.problems.filter((p: Any) =>
            p.measurements.some((bound: Any) => bound.measurement === key),
          ),
        ),
      );
  });

  it("name a study once, and of its runs only those of the problem", () => {
    expect(studiesOf(hub, P).map(({ runs }) => runs)).toEqual([["scan", "tuned"]]);
    const { problems, studies } = usesOf(hub, HITS); // in three problems of two studies
    expect(problems.flatMap((use) => use.studies)).toHaveLength(3);
    expect(studies.map(({ key }) => key).toSorted()).toEqual([PIONS, RADIUS]);
  });

  it("say what a measurement reads in one problem only, and count it once", () => {
    const [first, second, third] = hub.measurements as [Measurement, Measurement, Measurement];
    const bind = (name: string, { key }: Measurement, reads: string[] = []) => ({
      ...written.problems[0]?.measurements[0],
      name,
      measurement: key,
      reads,
    });
    const chained = readHub(
      changed((catalog) => {
        const at = (key: string) => catalog.problems.find((each: Any) => each.key === key);
        at(P).measurements = [
          bind("a", first, ["b"]),
          bind("b", second, ["a"]), // a circle
          bind("again", second),
        ];
        at(Q).measurements = [bind("a", second, ["b"]), bind("b", third)];
      }),
    );
    const read = (key: string) =>
      partsOf(chained, key).measurements.map((each) => [each.key, each.bindings, each.reads]);
    expect(read(P)).toEqual([
      [first.key, ["a"], [`${second.title} (b)`]], // not the one called "again"
      [second.key, ["b", "again"], [first.title]],
    ]);
    expect(read(Q)).toEqual([
      [second.key, ["a"], [third.title]],
      [third.key, ["b"], []],
    ]);
    const usedIn = (key: string) => usesOf(chained, key).problems.map((use) => use.problem.key);
    expect(usedIn(second.key).filter((key) => key === P)).toHaveLength(1);
    // P uses the second, which reads the third in Q alone: that does not make P use the third
    expect(usedIn(third.key)).toContain(Q);
    expect(usedIn(third.key)).not.toContain(P);
  });

  it("tell which of two uses of a measurement is read", () => {
    const [shape, separation] = [measurement(HITS), measurement(LARGEST)];
    const reads = (upstream: string[]) => {
      const twice = readHub(
        changed((catalog) => {
          const { measurements } = catalog.problems[0];
          const bind = (name: string, { key }: Measurement, from: string[] = []) => ({
            ...measurements[0],
            name,
            measurement: key,
            reads: from,
          });
          catalog.problems[0].measurements = [
            bind("barrel", shape),
            bind("endcap", shape, ["barrel"]),
            bind("rejection", separation, upstream),
          ];
        }),
      );
      return partsOf(twice, twice.problems[0]?.key ?? "").measurements.map((each) => each.reads);
    };
    const [barrel, endcap] = [`${shape.title} (barrel)`, `${shape.title} (endcap)`];
    expect(reads(["barrel"])).toEqual([[barrel], [barrel]]);
    expect(reads(["endcap"])).toEqual([[barrel], [endcap]]);
    expect(reads(["barrel", "endcap"])).toEqual([[barrel], [barrel, endcap]]);
  });

  it("name what is not in the Hub, and take nothing from a list of files", () => {
    const warned = vi.spyOn(console, "warn").mockImplementation(() => {});
    const without = readHub(
      changed((catalog) => {
        catalog.measurements = catalog.measurements.filter((each: Any) => each.key !== CHANNELS);
        catalog.samples = [];
        catalog.studies[0].configurations[0].problem = "problems/gone.yaml";
        for (const each of catalog.problems) each.files.push("measurements/detector/channels.py");
        const pions = catalog.problems.find((each: Any) => each.key === Q);
        pions.measurements[0].measurement = null;
        pions.measurements[0].use = "package.module:Mine";
      }),
    );
    const [study] = without.studies as [Study];
    expect(problemsNamed(without, study)).toContainEqual({
      key: "problems/gone.yaml",
      entry: null,
    });
    expect(partsOf(without, P).samples).toEqual([
      { key: PHOTONS, entry: null, physics: ["FTFP_BERT"] },
    ]);
    const named = without.problems.flatMap(({ key }) => partsOf(without, key).measurements);
    expect(named.filter(({ key }) => key === CHANNELS).every(({ entry }) => entry === null)).toBe(
      true,
    );
    expect(partsOf(without, Q).others).toEqual(["package.module:Mine"]);
    // being in a list of files is no use
    expect(usesOf(without, CHANNELS).problems.map((use) => use.problem.key)).toEqual([P]);
    expect(warned).toHaveBeenCalledOnce();
    warned.mockRestore();
  });
});

describe("what the section on the connections is called", () => {
  const said = (change: (hub: Any) => void, kind: "samples" | "measurements" | "studies") => {
    const catalog = structuredClone(written) as Any;
    change(catalog);
    const hub = readHub(catalog);
    return connectedText(hub, hub[kind][0] as Entry);
  };
  it("counts what uses an entry", () => {
    expect(said(() => {}, "samples")).toMatch(/^Used in \d+ problems?(, \d+ (study|studies))?$/);
    expect(
      said((hub) => {
        for (const problem of hub.problems) problem.samples = [];
      }, "samples"),
    ).toBe("Not used in a problem yet");
    expect(
      said((hub) => {
        for (const { configurations } of hub.studies)
          for (const each of configurations) each.problem = null;
      }, "studies"),
    ).toBe("Made of 0 problems");
  });
});

it("reads each file that an entry names once, and never the entry itself", () => {
  const catalog = structuredClone(written) as Any;
  const [problem] = catalog.problems;
  problem.includes = ["parts/b.yaml", problem.key, "parts/b.yaml"];
  expect(readHub(catalog).problems[0]?.includes).toEqual(["parts/b.yaml"]);
});

describe("an address of the Hub", () => {
  it.each([
    ["", null],
    ["?q=photon", null],
    ["?hub", { view: "map", focus: null, kind: null }],
    ["?hub=", { view: "map", focus: null, kind: null }],
    ["?hub&kind=study", { query: "", kind: "study" }],
    ["?hub&kind=samples", { query: "", kind: "samples" }],
    ["?hub&kind=other", { query: "", kind: "study" }],
    ["?hub&q=photon+energy", { query: "photon energy", kind: null }],
    ["?hub&q=photon&kind=study", { query: "photon", kind: "study" }],
    [
      "?hub=measurements/calo_photon.py:CaloPhoton",
      { key: "measurements/calo_photon.py:CaloPhoton" },
    ],
    ["?hub=studies%2Fcld%2Fpi0", { key: "studies/cld/pi0" }],
    ["?hub&view=groups", { view: "groups", focus: null, kind: null }],
    ["?hub&view=map&focus=a.b", { view: "map", focus: "a.b", kind: null }],
    ["?hub&view=other", { view: "map", focus: null, kind: null }],
    ["?study=x&hub=measurements/calo_photon.py:CaloPhoton", null], // links to results stay what they are
  ])("%s", (address, link) => {
    expect(readHubLink(address)).toEqual(link);
  });

  it("is written as it is read", () => {
    const links: HubLink[] = [
      { query: "", kind: "study" },
      { query: "", kind: "measurement" },
      { query: "γ & π⁰ 50%", kind: null },
      { query: "photon", kind: "study" },
      { key: "problems/a+b.yaml" },
      { view: "map", focus: null, kind: null },
      { view: "map", focus: null, kind: "samples" },
      { view: "map", focus: "problems/a+b.yaml", kind: null },
      { view: "columns", focus: null, kind: "samples" },
    ];
    for (const link of links) expect(readHubLink(linkToHub(link))).toEqual(link);
  });
});

describe("the search", () => {
  const entries = indexHub(hub);

  const keys = (query: string) => search(entries, query).map(({ entry }) => entry.key);

  it("shows everything in its order without a word", () => {
    expect(keys(" ")).toEqual(entriesOf(hub).map(({ key }) => key));
  });

  it("finds a problem by what its author says of the geometry", () => {
    const explained = indexHub(
      readHub(
        changed((catalog) => {
          const definition = catalog.problems[0].map.map;
          const { geometry } = definition;
          definition.geometry = {
            file: typeof geometry === "string" ? geometry : geometry.file,
            description: "The cryostat stays.",
            changes: [{ title: "Trapezoids", description: "Filled with xenon.", set: { a: "1" } }],
          };
        }),
      ),
    );
    for (const word of ["cryostat", "trapezoids", "xenon"])
      expect(search(explained, word).map(({ entry }) => entry.key)).toContain(
        written.problems[0]?.key,
      );
  });

  it("puts an exact name first", () => {
    expect(keys(HITS)[0]).toBe(HITS);
    const two = readHub(
      changed((catalog) => {
        for (const each of catalog.measurements) if (each.key === HITS) each.name = "hits.Hits";
      }),
    );
    const [first] = search(indexHub(two), "hits.Hits");
    expect(first?.entry.key).toBe(HITS);
    expect(keys("largest")[0]).toBe(LARGEST);
    expect(keys(P)[0]).toBe(P);
  });

  it("finds a measurement by the particles it is used with, however they are written", () => {
    for (const query of ["pi0", "π⁰", "Pio"]) expect(keys(query)).toContain(HITS);
    expect(keys("photon")).toContain(LARGEST); // through what it reads
    expect(keys("e-")).toEqual([]);
    for (const query of ["pi0", "π⁰", "pion"]) expect(keys(query)).toContain(PIONS);
    expect(keys("γ")).toContain(RADIUS);
  });

  it("says why it found an entry whose row does not show it", () => {
    const why = (query: string, key: string) =>
      search(entries, query).find(({ entry }) => entry.key === key)?.why;
    expect(why("count", HITS)).toBeNull(); // among its metrics
    expect(why("photon", LARGEST)).toBe("Used with samples of: γ");
    expect(why("photon", P)).toBeNull();
    expect(why("largest.py", P)).toBe(`Measurement: ${LARGEST}`);
  });

  it("finds samples by their energy and name, and metrics by the name to write", () => {
    for (const query of ["5 GeV", "pions", "pions, 5 GeV", "(pi0)"])
      expect(keys(query)).toContain(PI0);
    expect(keys("20 GeV")).not.toContain(PI0);
    expect(keys("count")).toContain(HITS);
    // one that only a problem names
    const named = readHub(
      changed((catalog) => {
        catalog.problems[0].measurements[0].metrics.push({
          name: "resolution_at_10gev",
          unit: "%",
        });
      }),
    );
    for (const query of ["resolution_at_10gev", "resolution at 10 GeV"])
      expect(search(indexHub(named), query).map(({ entry }) => entry.key)).toContain(HITS);
  });

  it("takes a number whole, with its unit", () => {
    const of = (value: number) =>
      indexHub(
        readHub(
          changed((catalog) => {
            for (const each of catalog.samples) {
              each.title = "Particles";
              for (const setting of each.settings)
                if (setting.name === "energy" || setting.name === "momentum")
                  setting.values = [777, value];
            }
          }),
        ),
      );
    const finds = (query: string, value: number) =>
      search(of(value), query).some(({ entry }) => entry.kind === "samples");
    for (const query of ["45.6 GeV", "45.6GeV", "45.6 gev"]) expect(finds(query, 45.6)).toBe(true);
    for (const query of ["5 GeV", "15 GeV", "5"]) expect(finds(query, 50)).toBe(false);
    for (const [query, value] of [
      ["5.0 GeV", 5],
      [".5 GeV", 0.5],
      ["500 MeV", 0.5],
      ["1 TeV", 1000],
    ] as const)
      expect(finds(query, value)).toBe(true);
    expect(finds(".5 GeV", 5)).toBe(false);
    expect(finds("1 GeV", 10)).toBe(false);
    expect(finds("0.5 GeV", 5)).toBe(false);
    expect(finds("6 GeV", 45.6)).toBe(false);
  });

  it("takes a range of energies as its two ends", () => {
    for (const query of ["5-5 GeV", "5 – 5 GeV"]) expect(keys(query)).toEqual(keys("5 GeV"));
    expect(keys("1-5 GeV")).toEqual(keys("1 GeV 5 GeV"));
  });

  it("finds a measurement by its class and file, and by one of several particles", () => {
    const { key, class: name, file } = hub.measurements[0] ?? { key: "", class: "", file: "" };
    for (const query of [name, file, file.split("/").at(-1) ?? ""])
      expect(keys(query)).toContain(key);
    for (const query of ["γ/π⁰", "gamma/pi0"])
      expect(keys(query)).toEqual(keys(query.replace("/", " ")));
    expect(keys(PI0)).toContain(PI0);
  });

  it("does not look for the small words of a sentence", () => {
    expect(keys("the photon in my tracker")).toEqual(keys("photon tracker"));
    expect(keys("of")).not.toEqual(keys("")); // a query of its own is still one
    for (const query of ["?", "---", "()"]) expect(keys(query)).toEqual([]);
  });

  it("wants every word", () => {
    expect(keys("tracker banana")).toEqual([]);
  });
});

describe("what is said of an entry", () => {
  it("names the detector by its folder", () => {
    expect(detectorOf("$K4GEO/FCCee/CLD/compact/CLD_o2_v09/CLD_o2_v09.xml")).toEqual({
      concept: "CLD",
      model: "CLD_o2_v09",
    });
    expect(detectorOf("my/own.xml")).toEqual({ concept: null, model: "own.xml" });
    expect(detectorOf(null)).toBeNull();
  });

  it("follows a measurement to those it reads from, and to their samples", () => {
    const radius = problem(P);
    const binding = radius.bindings.find((each) => each.binding === "largest");
    if (!binding) throw new Error("no largest");
    expect(chainOf(radius, binding).map((each) => each.binding)).toEqual(["hits", "largest"]);
    const particles = samplesOf(hub, radius, binding).flatMap(({ particles }) => particles);
    expect(particles).toEqual(["gamma"]);
  });

  it("knows every problem of a study whose configurations differ in it", () => {
    const mixed = readHub(changed((catalog) => (catalog.studies[1].configurations[1].problem = Q)));
    const study = mixed.studies.find(({ key }) => key === RADIUS);
    if (!study) throw new Error("no study");
    expect(problemsOf(mixed, study).map(({ key }) => key)).toEqual([P, Q]);
  });

  it("ends for measurements that read each other", () => {
    const radius = structuredClone(problem(P));
    for (const each of radius.bindings)
      each.upstream = radius.bindings.map(({ binding }) => binding);
    for (const each of radius.bindings) expect(chainOf(radius, each)).toHaveLength(3);
  });

  it("follows what several measurements read only once", () => {
    const radius = structuredClone(problem(P));
    const [first] = radius.bindings;
    if (!first) throw new Error("no bindings");
    let reads = 0;
    // each of a row of two reads both of the row before
    radius.bindings = Array.from({ length: 60 }, (_, i) => {
      const row = Math.floor(i / 2);
      return {
        ...first,
        binding: `e${i}`,
        get upstream() {
          reads++;
          return row === 0 ? [] : [`e${2 * row - 2}`, `e${2 * row - 1}`];
        },
      };
    });
    const last = radius.bindings.at(-1);
    if (!last) throw new Error("no bindings");
    expect(chainOf(radius, last)).toHaveLength(59);
    expect(reads).toBe(59);
  });

  it("takes the question from the end of its text", () => {
    expect(closingQuestion("The plates are at 50.18°. What about others?")).toBe(
      "What about others?",
    );
    expect(closingQuestion("No question.")).toBe("No question.");
  });

  it("writes how to use a measurement, and what goes in the blanks", () => {
    const of = (key: string, in_ = hub) => usageOf(measurement(key, in_));
    const { text, blanks } = of(HITS);
    expect(text).toBe(
      "  hits:\n    use: measurements/tracker/hits.py:Hits\n    with:\n" +
        "      events: <your sample>\n      hits: <your collection>\n",
    );
    expect(blanks.find(({ name }) => name === "hits")).toMatchObject({
      type: "Collection of",
      holds: "edm4hep::SimTrackerHit",
    });
    expect(blanks).toHaveLength(text.match(/<[^>]+>/g)?.length ?? 0);
    expect(of(LARGEST).text).toContain("      values: <measurement.metric>\n");
    expect(of(LARGEST).blanks[0]?.about).toBe("What another measurement found, along energy");
    // a setting with a default is left out
    expect(of(CHANNELS).text).toContain("      radius: <number mm>\n");
    expect(of(CHANNELS).text).not.toContain("cell");

    // a name that YAML would not read as text is in quotes, wherever it is written
    for (const name of ["123", "1e3", "on", "null", "2026-01-01"]) {
      const named = readHub(
        changed((catalog) => {
          for (const each of catalog.measurements) {
            if (each.key === HITS) {
              each.name = name;
              each.inputs[0].name = name;
            }
          }
        }),
      );
      expect(of(HITS, named).text).toContain(`  "${name}":\n`);
      expect(of(HITS, named).text).toContain(`      "${name}": <your sample>\n`);
    }

    // a setting says what to write for its type
    const wanted = (type: string) => {
      const setting = {
        name: "s",
        type,
        unit: null,
        default: null,
        about: null,
        required: true,
        limits: {},
      };
      const catalog = readHub(changed((made) => (made.measurements[0].settings = [setting])));
      return of(catalog.measurements[0]?.key ?? "", catalog).text;
    };
    expect(wanted("int")).toContain("s: <whole number>\n");
    expect(wanted("list of float")).toContain("s: <list>\n");
    expect(wanted("interval")).toContain("s: <range, {min: ..., max: ...}>\n");
  });
});

describe("code in colors", () => {
  const parts = (text: string, language: Language) =>
    tokensOf(text, language)
      .filter(({ part }) => part !== null)
      .map(({ part, text }) => `${part} ${text}`);

  it("tells the parts of Python apart", () => {
    const text = `@classmethod\ndef read(self, n=0.5):  # "half"\n    """One\n    def two."""\n    return rf"a#{n}"`;
    expect(parts(text, "python")).toEqual([
      "name @classmethod",
      "word def",
      "name read",
      "word self",
      "number 0.5",
      `comment # "half"`,
      `comment """One\n    def two."""`,
      "word return",
      `text rf"a#{n}"`,
    ]);
  });

  it("tells the parts of a command apart", () => {
    const text = `(cd "\${K4GEO:?is not set}" && cp -rL a-b/c "$OLDPWD"/x/) &&\nddsim \\\n  --gun.energy='50*GeV' \\\n  --n=-1 --all`;
    expect(parts(text, "shell")).toEqual([
      "name cd",
      `word "\${K4GEO:?is not set}"`,
      "comment &&",
      "name cp",
      "key -rL",
      `word "$OLDPWD"`,
      "comment &&",
      "name ddsim",
      "comment \\",
      "key --gun.energy",
      "text '50*GeV'",
      "comment \\",
      "key --n",
      "number -1",
      "key --all",
    ]);
    const fetch = `(set -o pipefail; curl -fsS https://a.org/x.json |\n  python3 -c 'if "a":\n  b' \\\n  x/y.xml ${"0a".repeat(32)})`;
    expect(parts(fetch, "shell")).toEqual([
      "name set",
      "key -o",
      "name curl",
      "key -fsS",
      "comment |",
      "name python3",
      "key -c",
      `text 'if "a":\n  b'`,
      "comment \\",
      `comment ${"0a".repeat(32)}`,
    ]);
    const check = `sha256sum --check <<'END'\n${"0a".repeat(32)}  x/y.xml\nEND`;
    expect(parts(check, "shell")).toEqual([
      "name sha256sum",
      "key --check",
      "comment <<'END'",
      `comment ${"0a".repeat(32)}`,
      "comment END",
    ]);
  });

  it("breaks a command only between its words", () => {
    const words = (text: string) =>
      wordsOf(text).map((word) => word.map(({ text }) => text).join(""));
    const text = "k4opt run study.yaml --output <your directory> --name='a b' -n 5";
    expect(words(text)).toEqual([
      "k4opt",
      "run",
      "study.yaml",
      "--output",
      "<your directory>",
      "--name='a b'",
      "-n",
      "5",
    ]);
    expect(words(text).join(" ")).toBe(text);
  });

  it("tells the parts of YAML apart", () => {
    const text = `# why\nhits: <your collection>\nset: {a.b[1]: 2*pi, n: -3, on: true, unit: "%"}  # all\nsamples: !include x/y.yaml`;
    expect(parts(text, "yaml")).toEqual([
      "comment # why",
      "key hits",
      "blank <your collection>",
      "key set",
      "key a.b[1]",
      "key n",
      "number -3",
      "key on",
      "word true",
      "key unit",
      `text "%"`,
      "comment # all",
      "key samples",
      "word !include",
    ]);
  });

  it("loses nothing of a file", () => {
    for (const [file, text] of hub.texts) {
      const tokens = tokensOf(text, file.endsWith(".py") ? "python" : "yaml");
      expect(tokens.map(({ text }) => text).join("")).toBe(text);
    }
  });
});

describe("the name of a metric", () => {
  it("is in words, an energy with its unit", () => {
    expect(metricName("stochastic_term")).toBe("stochastic term");
    expect(metricName("resolution_at_45p6gev")).toBe("resolution at 45.6 GeV");
    expect(metricName("resolution_at_10gev")).toBe("resolution at 10 GeV");
  });
});

describe("the maps", () => {
  const drawn = (plan: Parameters<typeof mapOfPlan>[0] | null) => {
    const model = plan && mapOfPlan(plan);
    if (!model) throw new Error("no map");
    return { model, heads: layDeck(model, NO_FOLDS).heads.map(({ text }) => text) };
  };

  it("draws every problem and configuration", () => {
    const plans = [
      ...hub.problems.map(({ map }) => map),
      ...hub.studies.flatMap(({ configurations }) => configurations.map(({ map }) => map)),
    ];
    expect(plans).toHaveLength(7);
    for (const plan of plans) expect(drawn(plan).model.passes.length).toBeGreaterThan(0);
  });

  it("decides nothing where nothing is searched", () => {
    const { model, heads } = drawn(problem(Q).map);
    expect(model.isSearched).toBe(false);
    expect(heads).not.toContain("Decide");
    expect(model.params).toEqual([]);
  });

  it("leaves out one it cannot read, and keeps the entry", () => {
    const broken = readHub(changed((c) => (c.problems[0].map.map = { format: "another" })));
    const [first] = broken.problems;
    expect(first?.map && mapOfPlan(first.map)).toBeNull();
  });
});

describe("what measurements and metrics are said to be", () => {
  it("is read where the author says it, and may be missing", () => {
    const data = changed((catalog) => {
      catalog.measurements[0].metrics[0].about = "Mean share of the energy in one cell";
      delete catalog.measurements[1].metrics[0].about;
    });
    const [first, second] = readHub(data).measurements;
    expect(first?.metrics[0]?.about).toBe("Mean share of the energy in one cell");
    expect(second?.metrics[0]?.about).toBeNull();
  });
});

describe("a measurement that a study ran", () => {
  it("is found by its file and class, never by its name", () => {
    const {
      key,
      file,
      class: name,
    } = written.measurements.find((each) => each.key === CHANNELS) as Any;
    const sha256 = (written.files as Any)[file].sha256;
    const found = measurementsByCode(hub);
    expect(found.get(codeOf(sha256, name))).toBe(key);
    expect(found.get(codeOf(sha256, "Another"))).toBeUndefined();
    expect(found.get(codeOf("0".repeat(64), name))).toBeUndefined();
  });

  it("is another where a file it imports is", () => {
    const {
      key,
      file,
      class: name,
      helpers,
    } = written.measurements.find((each) => each.key === HITS) as Any;
    const sha256 = (written.files as Any)[file].sha256;
    const helper = (written.files as Any)[helpers[0]].sha256;
    expect(measurementsByCode(hub).get(codeOf(sha256, name, [helper]))).toBe(key);
    const data = changed((catalog) => {
      for (const each of catalog.measurements) if (each.key === HITS) each.helpers.push("far.py");
      catalog.files["far.py"] = { sha256: "a".repeat(64), text: "" };
    });
    const found = measurementsByCode(readHub(data));
    expect(found.get(codeOf(sha256, name, [helper, "a".repeat(64)]))).toBe(key);
    expect(found.get(codeOf(sha256, name, [helper]))).toBeUndefined();
  });

  it("says what values its settings take", () => {
    const at = written.measurements.findIndex((each) => each.key === CHANNELS);
    const read = (limits: Any) =>
      readHub(changed((catalog) => (catalog.measurements[at].settings[0].limits = limits)))
        .measurements[at]?.settings[0]?.limits;
    expect(measurement(CHANNELS).settings[0]?.limits).toBe("at least 0");
    expect(read({ max: 1, min: 0.5 })).toBe("at most 1, at least 0.5");
    expect(read({})).toBe("");
  });

  it("is searched for by what it says of itself and its metrics", () => {
    const keys = (query: string) => search(indexHub(hub), query).map(({ entry }) => entry.key);
    expect(keys("square cells around")).toContain(CHANNELS); // its page
    expect(keys("Readout channels")).toContain(CHANNELS); // its title
    expect(keys("cells to read out")).toContain(CHANNELS); // a metric
  });
});

it("marks what a search found in a title, at the start of its words", () => {
  const found = (text: string, query: string) =>
    marked(text, query).flatMap(({ text, isFound }) => (isFound ? text : []));
  expect(found("Photons of set 1, 1–10 GeV", "set 1")).toEqual(["set", "1", "1"]);
  expect(found("Energy resolution (barrel)", "ener reso (")).toEqual(["Ener", "reso"]);
  expect(found("Resolution", "solution")).toEqual([]);
  expect(found("10g of iron", "1 10g")).toEqual(["10g"]); // the longest word there is
  expect(marked("a+b", "").map(({ text }) => text)).toEqual(["a+b"]);
});
