import { createHash } from "node:crypto";
import { afterEach, describe, expect, it, vi } from "vitest";
import { addressOfFile, fetchSoftware, readCatalog } from "../src/publication";
import { buildText, k4optText, ownFiles, readSoftware, sizeText } from "../src/results/software";
import catalog from "./catalog.json";
import sheet from "./software.json";

// biome-ignore lint/suspicious/noExplicitAny: a test changes any part of a sheet
type Any = any;
const { study, snapshot } = sheet;
const text = JSON.stringify(sheet);
const SHA256 = createHash("sha256").update(text).digest("hex");

afterEach(() => void vi.unstubAllGlobals());

describe("the software sheet k4opt writes", () => {
  it("says what the study ran on, and what a rerun needs", () => {
    const software = readSoftware(sheet, snapshot);
    expect(buildText(software.key4hep)).toBe(
      "nightly devkey-head of 2026-12-30 · x86_64-el9-gcc16-opt",
    );
    expect(software.system).toBe("el9 · x86_64 · glibc 2.34");
    expect(k4optText(software.k4opt)).toBe("0.1.0, commit feacb07fe907");
    expect(k4optText({ ...software.k4opt, isChanged: true })).toMatch(/with local changes$/);
    expect(software.local).toEqual([
      { name: "DD4hep", kind: "build", commit: "f2a7663b2c1d", isChanged: true },
    ]);
    expect(software.rerun).toEqual({
      isReady: false,
      missing: ["the local build of DD4hep"],
      notes: ["Key4hep replaces a nightly build after a week."],
    });
    expect(ownFiles(software).map(({ name, role }) => [name, role])).toEqual([
      ["one.yaml", "study"],
      ["m.py", "class"],
      ["compact/common/common_extra.xml", "detector"],
    ]);
    expect(software.files.at(-1)).toMatchObject({ trial: [1], measurement: "hits.plot" });
    expect(software.withheld).toEqual(["log.txt"]);
    expect([sizeText(207), sizeText(2249), sizeText(12_400_000)]).toEqual([
      "207 B",
      "2.2 kB",
      "12 MB",
    ]);
  });

  it("calls a build it does not know so", () => {
    expect(buildText({ kind: "unrecognized", release: null, date: null, platform: null })).toBe(
      "not recognized",
    );
    expect(
      buildText({ kind: "release", release: "2026-04-08", date: "2026-04-08", platform: null }),
    ).toBe("release 2026-04-08");
  });

  it.each([
    ["of another format", (s: Any) => Object.assign(s, { format: "k4opt.software/2" }), /format/],
    [
      "of another snapshot",
      (s: Any) => Object.assign(s, { snapshot: "0".repeat(64) }),
      /another version/,
    ],
    [
      "with a path for a file",
      (s: Any) => Object.assign(s.files[0], { sha256: "../x" }),
      /no checksum/,
    ],
    ["without packages", (s: Any) => Object.assign(s, { packages: null }), /not a list/],
  ])("is refused %s", (_, change, message) => {
    const changed = structuredClone(sheet);
    change(changed);
    expect(() => readSoftware(changed, snapshot)).toThrow(message);
  });

  it("is asked for by its checksum, and read once that holds", async () => {
    const asked = vi.fn(async () => new Response(text));
    vi.stubGlobal("fetch", asked);
    expect((await fetchSoftware(study, snapshot, SHA256)).k4opt.version).toBe("0.1.0");
    expect(asked).toHaveBeenCalledWith(
      `data/studies/${study}/software/${SHA256.slice(0, 16)}.json`,
      {
        credentials: "omit",
        redirect: "error",
      },
    );
    await expect(fetchSoftware(study, snapshot, "0".repeat(64))).rejects.toThrow(
      "checksum differs",
    );
    expect(addressOfFile(study, "ab".repeat(32))).toBe(
      `data/studies/${study}/files/${"ab".repeat(8)}`,
    );
  });

  it("is named in the catalog", () => {
    const changed: Any = structuredClone(catalog);
    changed.studies[0].software = { sha256: SHA256, bytes: text.length };
    const entry = readCatalog(changed).find(({ id }) => id === changed.studies[0].id);
    expect(entry?.software).toBe(SHA256);
    changed.studies[0].software = { sha256: "../../x", bytes: 1 };
    expect(() => readCatalog(changed)).toThrow(/digest/);
  });
});
