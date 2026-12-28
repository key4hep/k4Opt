import { describe, expect, it, vi } from "vitest";
import { type Language, tokensOf, wordsOf } from "../src/code";
import { connectedText } from "../src/hub/Connected";
import { partsOf, problemsNamed, studiesOf, usesOf } from "../src/hub/connections";
import { scaleOf } from "../src/hub/Hub";
import { codeOf, type HubLink, linkToHub, readHubLink } from "../src/hub/link";
import {
  type Entry,
  type Evaluator,
  entriesOf,
  type Hub,
  readHub,
  type Study,
  sourceOf,
} from "../src/hub/read";
import { evaluatorsByCode, recipeOf } from "../src/hub/recipe";
import { indexHub, marked, search } from "../src/hub/search";
import { usageOf } from "../src/hub/usage";
import {
  chainOf,
  closingQuestion,
  detectorOf,
  energiesOf,
  metricName,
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

describe("the catalog k4Opt writes of a k4OptHub", () => {
  it("is read with all it lists", () => {
    expect(entriesOf(hub)).toHaveLength(
      written.studies.length +
        written.problems.length +
        written.samples.length +
        written.evaluators.length,
    );
    expect(new Set(entriesOf(hub).map(({ key }) => key)).size).toBe(entriesOf(hub).length);
    const [pi0] = problem("problems/cld-pi0.yaml").samples;
    expect(pi0).toMatchObject({ particle: "pi0", energy: { value: 50, unit: "GeV" } });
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
    ["no title", (c: Any) => delete c.evaluators[0].title],
    ["no list of problems", (c: Any) => delete c.problems],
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
  it("is the only study of its problem, or else the problem", () => {
    expect(recipeOf(hub, "cld-pi0")).toBe("studies/cld");
    expect(recipeOf(hub, "cld-ecal-pi0-rejection")).toBe("problems/cld-ecal-pi0-rejection.yaml");
    const [study] = hub.studies as [Study];
    const twice = { ...hub, studies: [study, { ...study, key: "studies/other" }] };
    expect(recipeOf(twice, "cld-pi0")).toBe("problems/cld-pi0.yaml");
  });

  it("is not guessed", () => {
    expect(recipeOf(hub, "trade")).toBeNull();
    const namesake = { ...problem("problems/cld-pi0.yaml"), key: "problems/other.yaml" };
    expect(recipeOf({ ...hub, problems: [...hub.problems, namesake] }, "cld-pi0")).toBeNull();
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
      const { problems, samples } = usesOf(hub, key);
      const direct = problems.filter(({ through }) => through.length === 0);
      expect(direct.map((use) => use.problem.key)).toEqual(
        keys(written.problems.filter((each) => (each.sampleFiles as string[]).includes(key))),
      );
      expect(keys(samples)).toEqual(
        keys(written.samples.filter((each) => (each.includes as string[]).includes(key))),
      );
    }
    for (const { key } of written.evaluators)
      expect(usesOf(hub, key).problems.map((use) => use.problem.key)).toEqual(
        keys(written.problems.filter((p) => p.bindings.some((bound) => bound.evaluator === key))),
      );
  });

  const [P, Q] = ["problems/cld-pi0.yaml", "problems/cld-ecal-granularity.yaml"];
  const [A, B, C] = ["samples/pi0.yaml", "samples/b.yaml", "samples/c.yaml"];
  /** The Hub with sample files that include others as `includes` says. */
  const including = (includes: Record<string, string[]>, used: Record<string, string[]>) =>
    readHub(
      changed((catalog) => {
        const [first] = catalog.samples;
        catalog.samples = Object.entries(includes).map(([key, held]) => ({
          ...first,
          key,
          includes: held,
        }));
        for (const each of catalog.problems) each.sampleFiles = used[each.key] ?? [];
      }),
    );
  const usedIn = (of: Hub, key: string) =>
    usesOf(of, key).problems.map((use) => [use.problem.key, use.through.map((by) => by.key)]);

  it("name a study once, and of its runs only those of the problem", () => {
    expect(studiesOf(hub, P).map(({ runs }) => runs)).toEqual([["cld-pi0-nested"]]);
    const { problems, studies } = usesOf(hub, "evaluators/calo_photon.py:CaloPhoton"); // in two problems of one study
    expect(problems.flatMap((use) => use.studies)).toHaveLength(2);
    expect(studies.map(({ key }) => key)).toEqual(["studies/cld"]);
  });

  it("tell what a problem uses itself from what it uses through another", () => {
    const nested = including({ [A]: [B], [B]: [C], [C]: [] }, { [P]: [A], [Q]: [B, A] });
    expect(partsOf(nested, P).samples.map(({ key, through }) => [key, through.length])).toEqual([
      [A, 0],
      [B, 1],
      [C, 1],
    ]);
    // Q uses B itself, too: that comes first, and C through both
    expect(usedIn(nested, B)).toEqual([
      [Q, []],
      [P, [A]],
    ]);
    expect(new Map(usedIn(nested, C) as [string, string[]][])).toEqual(
      new Map([
        [P, [A]],
        [Q, [B, A]],
      ]),
    );
    expect(usesOf(nested, B).samples.map(({ key }) => key)).toEqual([A]);
  });

  it("end where sample files include each other", () => {
    const round = including({ [A]: [B], [B]: [A], [C]: [] }, { [P]: [A] });
    expect(partsOf(round, P).samples.map(({ key }) => key)).toEqual([A, B]);
    expect(usesOf(round, C)).toEqual({ problems: [], samples: [], studies: [] });
  });

  it("say what an evaluator reads in one problem only, and count it once", () => {
    const [first, second, third] = hub.evaluators as [Evaluator, Evaluator, Evaluator];
    const bind = (binding: string, { key }: Evaluator, upstream: string[] = []) => ({
      ...problem(P).bindings[0],
      binding,
      evaluator: key,
      upstream,
    });
    const chained = readHub(
      changed((catalog) => {
        const at = (key: string) => catalog.problems.find((each: Any) => each.key === key);
        at(P).bindings = [
          bind("a", first, ["b"]),
          bind("b", second, ["a"]), // a circle
          bind("again", second),
        ];
        at(Q).bindings = [bind("a", second, ["b"]), bind("b", third)];
      }),
    );
    const read = (key: string) =>
      partsOf(chained, key).evaluators.map((each) => [each.key, each.bindings, each.reads]);
    expect(read(P)).toEqual([
      [first.key, ["a"], [`${second.title} (b)`]], // not the one called "again"
      [second.key, ["b", "again"], [first.title]],
    ]);
    expect(read(Q)).toEqual([
      [second.key, ["a"], [third.title]],
      [third.key, ["b"], []],
    ]);
    const uses = usesOf(chained, second.key).problems.map((use) => use.problem.key);
    expect(uses.filter((key) => key === P)).toHaveLength(1);
    // P uses the second, which reads the third in Q alone: that does not make P use the third
    expect(usedIn(chained, third.key).map(([key]) => key)).toContain(Q);
    expect(usedIn(chained, third.key).map(([key]) => key)).not.toContain(P);
  });

  it("tell which of two uses of an evaluator is read", () => {
    const [shape, separation] = hub.evaluators as [Evaluator, Evaluator];
    const reads = (upstream: string[]) => {
      const twice = readHub(
        changed((catalog) => {
          const { bindings } = catalog.problems[0];
          const bind = (binding: string, { key }: Evaluator, from: string[] = []) => ({
            ...bindings[0],
            binding,
            evaluator: key,
            upstream: from,
          });
          catalog.problems[0].bindings = [
            bind("barrel", shape),
            bind("endcap", shape, ["barrel"]),
            bind("rejection", separation, upstream),
          ];
        }),
      );
      return partsOf(twice, twice.problems[0]?.key ?? "").evaluators.map((each) => each.reads);
    };
    const [barrel, endcap] = [`${shape.title} (barrel)`, `${shape.title} (endcap)`];
    expect(reads(["barrel"])).toEqual([[barrel], [barrel]]);
    expect(reads(["endcap"])).toEqual([[barrel], [endcap]]);
    expect(reads(["barrel", "endcap"])).toEqual([[barrel], [barrel, endcap]]);
  });

  it("name what is not in the Hub, and take nothing from a list of files", () => {
    const warned = vi.spyOn(console, "warn").mockImplementation(() => {});
    const [gone] = hub.evaluators as [Evaluator];
    const without = readHub(
      changed((catalog) => {
        catalog.evaluators.shift();
        catalog.samples = [];
        catalog.studies[0].configurations[0].problem = "problems/gone.yaml";
        for (const each of catalog.problems) each.files.push("evaluators/ecal_channels.py");
        catalog.problems[0].bindings[0].evaluator = null;
        catalog.problems[0].bindings[0].implementation = "package.module:Mine";
      }),
    );
    const [study] = without.studies as [Study];
    expect(problemsNamed(without, study)).toContainEqual({
      key: "problems/gone.yaml",
      entry: null,
    });
    expect(partsOf(without, P).samples).toEqual([{ key: A, entry: null, through: [] }]);
    const named = without.problems.flatMap(({ key }) => partsOf(without, key).evaluators);
    expect(named.filter(({ key }) => key === gone.key).every(({ entry }) => entry === null)).toBe(
      true,
    );
    expect(partsOf(without, without.problems[0]?.key ?? "").others).toEqual([
      "package.module:Mine",
    ]);
    // being in a list of files is no use
    expect(
      usesOf(without, "evaluators/ecal_channels.py:EcalChannels").problems.map(
        (use) => use.problem.key,
      ),
    ).toEqual(["problems/cld-ecal-pi0-rejection.yaml", "problems/cld-pi0.yaml"]);
    expect(warned).toHaveBeenCalledOnce();
    warned.mockRestore();
  });
});

describe("what the section on the connections is called", () => {
  const said = (change: (hub: Any) => void, kind: "samples" | "evaluators" | "studies") => {
    const catalog = structuredClone(written) as Any;
    change(catalog);
    const hub = readHub(catalog);
    return connectedText(hub, hub[kind][0] as Entry);
  };
  it("counts what uses an entry", () => {
    expect(said(() => {}, "samples")).toMatch(/^Used in \d+ problems?(, \d+ (study|studies))?$/);
    expect(
      said((hub) => {
        for (const problem of hub.problems) problem.sampleFiles = [];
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
  const [file] = catalog.samples;
  file.includes = ["samples/b.yaml", file.key, "samples/b.yaml"];
  catalog.problems[0].sampleFiles = [file.key, file.key];
  const hub = readHub(catalog);
  expect(hub.samples[0]?.includes).toEqual(["samples/b.yaml"]);
  expect(hub.problems[0]?.sampleFiles).toEqual([file.key]);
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
    ["?hub=evaluators/calo_photon.py:CaloPhoton", { key: "evaluators/calo_photon.py:CaloPhoton" }],
    ["?hub=studies%2Fcld%2Fpi0", { key: "studies/cld/pi0" }],
    ["?hub&view=groups", { view: "groups", focus: null, kind: null }],
    ["?hub&view=map&focus=a.b", { view: "map", focus: "a.b", kind: null }],
    ["?hub&view=other", { view: "map", focus: null, kind: null }],
    ["?study=x&hub=evaluators/calo_photon.py:CaloPhoton", null], // links to results stay what they are
  ])("%s", (address, link) => {
    expect(readHubLink(address)).toEqual(link);
  });

  it("is written as it is read", () => {
    const links: HubLink[] = [
      { query: "", kind: "study" },
      { query: "", kind: "evaluator" },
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

  it("finds a sample file by the detector of a problem that uses it through others", () => {
    const nested = readHub(
      changed((catalog) => {
        const [direct] = catalog.samples;
        const file = (key: string, includes: string[]) => ({
          ...direct,
          key,
          title: key,
          note: null, // it names the detector itself
          includes,
        });
        catalog.samples = [
          { ...direct, includes: ["samples/b.yaml"] },
          file("samples/b.yaml", ["samples/c.yaml"]),
          file("samples/c.yaml", []),
          file("samples/unused.yaml", []),
        ];
      }),
    );
    const found = search(indexHub(nested), "CLD").map(({ entry }) => entry);
    expect(found.flatMap(({ kind, key }) => (kind === "samples" ? key : [])).sort()).toEqual([
      "samples/b.yaml",
      "samples/c.yaml",
      "samples/pi0.yaml",
    ]);
  });
  const keys = (query: string) => search(entries, query).map(({ entry }) => entry.key);

  it("shows everything in its order without a word", () => {
    expect(keys(" ")).toEqual(entriesOf(hub).map(({ key }) => key));
  });

  it("finds a problem by what its author says of the geometry", () => {
    const explained = indexHub(
      readHub(
        changed((catalog) => {
          const { definition } = catalog.problems[0].map.study.problem;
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
    expect(keys("evaluators/calo_photon.py:CaloPhoton")[0]).toBe(
      "evaluators/calo_photon.py:CaloPhoton",
    );
    const two = readHub(
      changed((catalog) => (catalog.evaluators[0].name = "calo_photon.CaloPhoton")),
    );
    const [first] = search(indexHub(two), "calo_photon.CaloPhoton");
    expect(first?.entry.key).toBe("evaluators/calo_photon.py:CaloPhoton");
    expect(keys("calo_photon")[0]).toBe("evaluators/calo_photon.py:CaloPhoton");
    expect(keys("problems/cld-pi0.yaml")[0]).toBe("problems/cld-pi0.yaml");
  });

  it("finds an evaluator by the particles it is used with, however they are written", () => {
    for (const query of ["pi0", "π⁰", "neutral pion", "Pio"])
      expect(keys(query)).toContain("evaluators/pfo_pi0.py:PfoPi0");
    expect(keys("photon")).toContain("evaluators/hottest_cell.py:HottestCell");
    expect(keys("e-")).toEqual([]);
    for (const query of ["γ", "pi0", "π⁰", "pion"]) expect(keys(query)).toContain("studies/cld");
  });

  it("says why it found an entry whose row does not show it", () => {
    const why = (query: string, key: string) =>
      search(entries, query).find(({ entry }) => entry.key === key)?.why;
    expect(why("angular residual", "evaluators/calo_photon.py:CaloPhoton")).toBeNull(); // among its metrics
    expect(why("photon", "evaluators/hottest_cell.py:HottestCell")).toBe("Used with samples of: γ");
    expect(why("photon", "problems/cld-ecal-granularity.yaml")).toBeNull();
    expect(why("EcalChannels", "problems/cld-pi0.yaml")).toBe(
      "Evaluator: evaluators/ecal_channels.py:EcalChannels",
    );
  });

  it("finds samples by their energy and name, and metrics by the name to write", () => {
    for (const query of ["50 GeV", "pi0_50gev", "pions, 50 GeV", "(pi0)"])
      expect(keys(query)).toContain("samples/pi0.yaml");
    expect(keys("20 GeV")).not.toContain("samples/pi0.yaml");
    expect(keys("ecal_barrel_angular_residual")).toContain("evaluators/calo_photon.py:CaloPhoton");
    // one that only the settings of a problem name
    const named = readHub(
      changed((catalog) => {
        const { bindings } = catalog.problems.find((p: Any) =>
          p.bindings.some((b: Any) => b.evaluator === "evaluators/calo_photon.py:CaloPhoton"),
        );
        bindings
          .find((b: Any) => b.evaluator === "evaluators/calo_photon.py:CaloPhoton")
          .metrics.push({ name: "resolution_at_10gev", unit: "%" });
      }),
    );
    for (const query of ["resolution_at_10gev", "resolution at 10 GeV"])
      expect(search(indexHub(named), query).map(({ entry }) => entry.key)).toContain(
        "evaluators/calo_photon.py:CaloPhoton",
      );
  });

  it("takes a number whole, with its unit", () => {
    const of = (value: number) =>
      indexHub(
        readHub(
          changed((catalog) => {
            for (const each of catalog.samples)
              for (const member of each.members) member.energy = { value, unit: "GeV" };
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
    expect(finds("5 GeV", 0.5)).toBe(false);
    expect(finds("6 GeV", 45.6)).toBe(false);
  });

  it("takes a range of energies as its two ends", () => {
    for (const query of ["50-50 GeV", "50 – 50 GeV"]) expect(keys(query)).toEqual(keys("50 GeV"));
    expect(keys("5-50 GeV")).toEqual(keys("5 GeV 50 GeV"));
  });

  it("finds an evaluator by its class and file, and by one of several particles", () => {
    const { key, class: name, file } = hub.evaluators[0] ?? { key: "", class: "", file: "" };
    for (const query of [name, file, file.split("/").at(-1) ?? ""])
      expect(keys(query)).toContain(key);
    for (const query of ["γ/π⁰", "gamma/pi0"])
      expect(keys(query)).toEqual(keys(query.replace("/", " ")));
    expect(keys("samples/pi0.yaml")).toContain("samples/pi0.yaml");
  });

  it("does not look for the small words of a sentence", () => {
    expect(keys("the photon in my CLD")).toEqual(keys("photon CLD"));
    expect(keys("of")).not.toEqual(keys("")); // a query of its own is still one
    for (const query of ["?", "---", "()"]) expect(keys(query)).toEqual([]);
  });

  it("wants every word", () => {
    expect(keys("CLD banana")).toEqual([]);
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

  it("follows an evaluator to those it reads from, and to their samples", () => {
    const rejection = problem("problems/cld-ecal-pi0-rejection.yaml");
    const binding = rejection.bindings.find((each) => each.binding === "pi0_rejection");
    if (!binding) throw new Error("no pi0_rejection");
    expect(chainOf(rejection, binding).map((each) => each.binding)).toEqual([
      "calo.shower_shape",
      "pi0_rejection",
    ]);
    const particles = samplesOf(rejection, binding).map(({ particle }) => particle);
    expect(new Set(particles)).toEqual(new Set(["gamma", "pi0"]));
  });

  it("knows every problem of a study whose configurations differ in it", () => {
    const [study] = hub.studies;
    if (!study) throw new Error("no study");
    expect(problemsOf(hub, study).map(({ key }) => key)).toEqual([
      "problems/cld-pi0.yaml",
      "problems/cld-ecal-hottest-cell.yaml",
      "problems/cld-ecal-granularity.yaml",
    ]);
  });

  it("ends for evaluators that read each other", () => {
    const rejection = structuredClone(problem("problems/cld-ecal-pi0-rejection.yaml"));
    for (const each of rejection.bindings)
      each.upstream = rejection.bindings.map(({ binding }) => binding);
    for (const each of rejection.bindings)
      expect(chainOf(rejection, each)).toHaveLength(rejection.bindings.length);
  });

  it("follows what several evaluators read only once", () => {
    const rejection = structuredClone(problem("problems/cld-ecal-pi0-rejection.yaml"));
    const [first] = rejection.bindings;
    if (!first) throw new Error("no bindings");
    let reads = 0;
    // each of a row of two reads both of the row before
    rejection.bindings = Array.from({ length: 60 }, (_, i) => {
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
    const last = rejection.bindings.at(-1);
    if (!last) throw new Error("no bindings");
    expect(chainOf(rejection, last)).toHaveLength(59);
    expect(reads).toBe(59);
  });

  it("shows energies on a scale that holds them all", () => {
    expect(scaleOf(hub)).toEqual([0.1, 1, 10, 100, 1000]);
    const wide = changed((catalog) => {
      const [first] = catalog.samples[0].members;
      catalog.samples[0].members = [0.05, 1500].map((value) => ({
        ...first,
        energy: { value, unit: "GeV" },
      }));
    });
    expect(scaleOf(readHub(wide))).toEqual([0.01, 0.1, 1, 10, 100, 1000, 10000]);
  });

  it("does not make up the energies of a spectrum", () => {
    const [pi0] = problem("problems/cld-pi0.yaml").samples;
    if (!pi0) throw new Error("no samples");
    expect(energiesOf([pi0])).toBe("50 GeV");
    expect(energiesOf([pi0, { ...pi0, energy: null }])).toBeNull();
  });

  it("takes the question from the end of its text", () => {
    expect(closingQuestion("The plates are at 50.18°. What about others?")).toBe(
      "What about others?",
    );
    expect(closingQuestion("No question.")).toBe("No question.");
  });

  it("writes how to use an evaluator, and what goes in the blanks", () => {
    const of = (name: string, in_ = hub) => {
      const found = in_.evaluators.find(({ key }) => key === name);
      if (!found) throw new Error(`no ${name}`);
      return usageOf(in_, found);
    };
    const usage = of("evaluators/separation.py:Separation");
    expect(usage.text).toContain("      signal:\n        sample: <your signal sample>\n");
    expect(usage.text).toContain("        evaluator: shower_shape\n");
    expect(usage.reads.map(({ key }) => key)).toEqual(["evaluators/shower_shape.py:ShowerShape"]);
    expect(usage.text).not.toMatch(/gamma|pi0_50gev/);

    const { text, blanks } = of("evaluators/shower_shape.py:ShowerShape");
    expect(blanks.find(({ name }) => name === "hits")).toMatchObject({
      type: "Collection of",
      holds: "edm4hep::SimCalorimeterHit",
    });
    expect(text).not.toContain("ECalBarrelCollection");
    expect(blanks).toHaveLength(text.match(/<[^>]+>/g)?.length ?? 0);

    // one that should decide whether a candidate is valid says so
    expect(text).not.toContain("required");
    const deciding = readHub(
      changed((catalog) => {
        catalog.evaluators.find(
          (e: Any) => e.key === "evaluators/shower_shape.py:ShowerShape",
        ).required = true;
      }),
    );
    expect(of("evaluators/shower_shape.py:ShowerShape", deciding).text).toMatch(
      /implementation: .*\n {4}required: true\n/,
    );

    // one that measures the whole candidate is read without a sample
    const whole = of(
      "evaluators/separation.py:Separation",
      readHub(
        changed((catalog) => {
          const separation = catalog.evaluators.find(
            (e: Any) => e.key === "evaluators/separation.py:Separation",
          );
          separation.roles[0].evaluator = "evaluators/ecal_channels.py:EcalChannels";
          separation.roles[1].evaluator = null;
        }),
      ),
    );
    expect(whole.text).toContain("      signal:\n        evaluator: ecal_channels\n");
    expect(whole.blanks.map(({ name }) => name)).not.toContain("signal: sample");
    // and where it is not known which is read, the blank says so
    expect(whole.text).toContain("        sample: <your background sample>\n");
    expect(whole.blanks.find(({ name }) => name === "background: sample")?.about).toContain(
      "Leave it out for an evaluator that measures no sample",
    );

    // each role that takes several samples has its own
    const changedRoles = readHub(
      changed((catalog) => {
        const separation = catalog.evaluators.find(
          (e: Any) => e.key === "evaluators/separation.py:Separation",
        );
        for (const role of separation.roles) role.many = true;
      }),
    );
    expect(of("evaluators/separation.py:Separation", changedRoles).text).toContain(
      "samples: [<your signal samples>]",
    );

    // two that need different evaluators say so of each
    const apart = readHub(
      changed((catalog) => {
        const { roles } = catalog.evaluators.find(
          (e: Any) => e.key === "evaluators/separation.py:Separation",
        );
        for (const [i, role] of roles.entries()) {
          role.evaluator = null;
          role.artifacts = [`file ${i}`];
        }
      }),
    );
    const needs = of("evaluators/separation.py:Separation", apart).blanks.filter(({ name }) =>
      /evaluator/.test(name),
    );
    expect(needs.map(({ name }) => name)).toEqual(["signal: evaluator", "background: evaluator"]);
    expect(needs.map(({ about }) => about).join()).toMatch(/file 0.*file 1/);

    // a name that YAML would not read as text is in quotes, wherever it is written
    for (const name of ["123", "1e3", "on", "null", "2026-01-01"]) {
      const named = readHub(
        changed((catalog) => {
          for (const each of catalog.evaluators) {
            if (each.key === "evaluators/shower_shape.py:ShowerShape") each.name = name;
          }
        }),
      );
      expect(of("evaluators/shower_shape.py:ShowerShape", named).text).toContain(`  "${name}":\n`);
      expect(of("evaluators/separation.py:Separation", named).text).toContain(
        `evaluator: "${name}"\n`,
      );
    }

    const words = readHub(
      changed((catalog) => {
        const { roles } = catalog.evaluators.find(
          (e: Any) => e.key === "evaluators/separation.py:Separation",
        );
        roles[0].name = "on";
      }),
    );
    expect(of("evaluators/separation.py:Separation", words).text).toContain('      "on":\n');

    // no evaluator writes what it reads: the blank says what to look for
    const without = readHub(
      changed((catalog) => {
        for (const each of catalog.evaluators)
          for (const role of each.roles) {
            role.evaluator = null;
            role.metrics = [{ name: "shower_width", unit: "mm" }];
          }
      }),
    );
    const alone = of("evaluators/separation.py:Separation", without);
    expect(alone.text).toContain("evaluator: <an evaluator>");
    expect(alone.blanks.map(({ about }) => about)).toContain(
      "An evaluator that writes “histogram” and measures “shower_width” in mm",
    );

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
      const catalog = readHub(changed((made) => (made.evaluators[0].settings = [setting])));
      return of(catalog.evaluators[0]?.key ?? "", catalog).text;
    };
    expect(wanted("int")).toContain("s: <whole number>\n");
    expect(wanted("Path")).toContain("s: <path of a file>\n");
    expect(wanted("float | None")).toContain("s: <number>\n");
    expect(wanted("Literal['fast', 'full']")).toContain("s: <one of 'fast', 'full'>\n");
  });
});

describe("labels", () => {
  const labeled = readHub(
    changed((catalog) => {
      catalog.labels = ["Part", "Made of"];
      catalog.evaluators[0].labels = [
        { group: "Part", labels: ["Muon system"] },
        { group: "Made of", labels: ["RPC"] },
      ];
    }),
  );

  it("are in the groups that k4OptHub gives", () => {
    expect(labeled.groups).toEqual(["Part", "Made of"]);
    expect(labeled.evaluators[1]?.labels).toEqual([]);
  });

  it("find the evaluators that have them", () => {
    for (const label of ["Muon system", "RPC"])
      expect(search(indexHub(labeled), label).map(({ entry }) => entry.key)).toEqual([
        labeled.evaluators[0]?.key,
      ]);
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

  it("draws every problem, configuration and evaluator", () => {
    const plans = [
      ...hub.problems.map(({ map }) => map),
      ...hub.evaluators.map(({ map }) => map),
      ...hub.studies.flatMap(({ configurations }) => configurations.map(({ map }) => map)),
    ];
    expect(plans.length).toBeGreaterThan(5);
    for (const plan of plans) expect(drawn(plan).model.passes.length).toBeGreaterThan(0);
  });

  it("decides nothing where nothing is searched", () => {
    const { model, heads } = drawn(problem("problems/cld-pi0.yaml").map);
    expect(model.isSearched).toBe(false);
    expect(heads).not.toContain("Decide");
    expect(model.params.map(({ held, fixed }) => [held, fixed])).toEqual([
      ["from the geometry", null],
      ["default", "0.5"],
    ]);
    const stages = model.passes.flatMap(({ strips }) => strips.flatMap(({ stages }) => stages));
    expect(stages.map(({ planned }) => planned).filter((says) => says === "once, for all")).toEqual(
      [],
    );
  });

  it("leaves out one it cannot read, and keeps the entry", () => {
    const broken = readHub(changed((c) => (c.problems[0].map.map = { format: "another" })));
    const [first] = broken.problems;
    expect(first?.map && mapOfPlan(first.map)).toBeNull();
  });
});

describe("what evaluators and metrics are said to be", () => {
  it("is read where the author says it, and may be missing", () => {
    const data = changed((catalog) => {
      catalog.evaluators[0].metrics[0].about = "Mean share of the energy in one cell";
      delete catalog.evaluators[1].metrics[0].about;
    });
    const [first, second] = readHub(data).evaluators;
    expect(first?.metrics[0]?.about).toBe("Mean share of the energy in one cell");
    expect(second?.metrics[0]?.about).toBeNull();
  });
});

describe("an evaluator that a study ran", () => {
  it("is found by its file and class, never by its name", () => {
    const [{ key, file, class: name }] = written.evaluators as [Any];
    const sha256 = (written.files as Any)[file].sha256;
    const found = evaluatorsByCode(hub);
    expect(found.get(codeOf(sha256, name))).toBe(key);
    expect(found.get(codeOf(sha256, "Another"))).toBeUndefined();
    expect(found.get(codeOf("0".repeat(64), name))).toBeUndefined();
  });

  it("is another where a file it imports is", () => {
    const [{ key, file, class: name }] = written.evaluators as [Any];
    const data = changed((catalog) => {
      catalog.evaluators[0].helpers = ["evaluators/far.py"];
      catalog.files["evaluators/far.py"] = { sha256: "a".repeat(64), text: "" };
    });
    const sha256 = data.files[file].sha256;
    const found = evaluatorsByCode(readHub(data));
    expect(found.get(codeOf(sha256, name, ["a".repeat(64)]))).toBe(key);
    expect(found.get(codeOf(sha256, name, ["b".repeat(64)]))).toBeUndefined();
    expect(found.get(codeOf(sha256, name))).toBeUndefined();
  });

  it("says what values its settings take", () => {
    const { settings } = written.evaluators[0] as Any;
    const read = (limits: Any) =>
      readHub(changed((catalog) => (catalog.evaluators[0].settings[0].limits = limits)))
        .evaluators[0]?.settings[0]?.limits;
    expect(settings[0].limits).toEqual({ min: 0 });
    expect(hub.evaluators[0]?.settings[0]?.limits).toBe("at least 0");
    expect(read({ max: 1, above: 0 })).toBe("at most 1, above 0");
    expect(read({})).toBe("");
  });

  it("is searched for by what it says of itself and its metrics", () => {
    const keys = (query: string) => search(indexHub(hub), query).map(({ entry }) => entry.key);
    expect(keys("resolved from neutral")).toContain("evaluators/pfo_pi0.py:PfoPi0"); // its title
    expect(keys("converted in the tracker")).toContain("evaluators/pfo_pi0.py:PfoPi0"); // how it measures
    expect(keys("divided by the cell area")).toContain("evaluators/ecal_channels.py:EcalChannels"); // a metric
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
