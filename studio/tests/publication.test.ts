import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchCatalog, fetchStudy, linkTo, readCatalog, readLink } from "../src/publication";
import catalog from "./catalog.json";

// biome-ignore lint/suspicious/noExplicitAny: a test changes any part of a catalog
type Any = any;
const bytes = readFileSync(new URL("./fixtures/quickstart.json", import.meta.url));
const ID = "c0d5f75f-99ce-40cc-8321-865439728624";
const SHA256 = createHash("sha256").update(bytes).digest("hex");
const SNAPSHOT = SHA256.slice(0, 16);

afterEach(() => void vi.unstubAllGlobals());
const answer = (body: BodyInit | null, init?: ResponseInit) => {
  const asked = vi.fn(async (_path: string, _how: RequestInit) => new Response(body, init));
  vi.stubGlobal("fetch", asked);
  return asked;
};

describe("the catalog k4opt writes", () => {
  it("lists the studies, the last published first, with all that is said of them", () => {
    const entries = readCatalog(catalog);
    expect(entries.map((entry) => entry.title)).toEqual([
      "Barrel radius against its inverse",
      "Two ECAL cell sizes in a few minutes",
    ]);
    expect(entries[1]).toMatchObject({
      id: ID,
      name: "quickstart-c0d5f75f",
      topics: ["calorimetry"],
      detector: { concept: "CLD", model: "CLD_o2_v09" },
      key4hep: { kind: "nightly", date: "2026-12-08" },
      samples: [{ title: "10 GeV γ", particle: "gamma" }],
      parameters: [{ title: "ECAL cell size", level: 0 }],
      trials: 2,
      infeasible: 0,
      published: "2026-12-01T12:00:00+00:00",
      snapshot: SNAPSHOT,
      sha256: SHA256,
      effects: null,
    });
  });

  it.each([
    ["of another format", (c: Any) => Object.assign(c, { format: "k4opt.catalog/2" }), /format/],
    ["without studies", (c: Any) => Object.assign(c, { studies: null }), /not a list/],
    ["with a path for an id", (c: Any) => Object.assign(c.studies[0], { id: "../x" }), /by no id/],
    [
      "with another path for a digest",
      (c: Any) => Object.assign(c.studies[0].snapshot, { sha256: "../../x" }),
      /by no id or digest/,
    ],
    ["without a title", (c: Any) => Object.assign(c.studies[0], { title: null }), /title/],
    [
      "with a plot Studio does not draw",
      (c: Any) => Object.assign(c.studies[0].preview, { kind: "pie" }),
      /of a kind Studio does not draw/,
    ],
  ])("is refused %s", (_, change, message) => {
    const changed = structuredClone(catalog);
    change(changed);
    expect(() => readCatalog(changed)).toThrow(message);
  });

  it("says so when it cannot be reached", async () => {
    vi.stubGlobal("fetch", () => Promise.reject(new TypeError("offline")));
    await expect(fetchCatalog()).rejects.toThrow("cannot be reached just now");
    answer("gateway", { status: 502 });
    await expect(fetchCatalog()).rejects.toThrow("cannot be reached just now");
    answer("<html>");
    await expect(fetchCatalog()).rejects.toThrow("is not JSON");
  });
});

describe("a published study", () => {
  it("is asked for by its names alone, and opened once its checksum holds", async () => {
    const asked = answer(bytes);
    expect((await fetchStudy({ id: ID, snapshot: SNAPSHOT })).name).toBe("quickstart-c0d5f75f");
    expect(asked).toHaveBeenCalledWith(`data/studies/${ID}/snapshots/${SNAPSHOT}.json`, {
      credentials: "omit",
      redirect: "error",
    });
  });

  it("is refused when a byte of it changed, or it is another study's", async () => {
    answer(Buffer.from(bytes.toString().replace("5.1", "5.2")));
    await expect(fetchStudy({ id: ID, snapshot: SNAPSHOT })).rejects.toThrow("checksum differs");
    answer(bytes);
    const other = ID.replace("c0d5", "c0d6");
    await expect(fetchStudy({ id: other, snapshot: SNAPSHOT })).rejects.toThrow("another study");
    answer(bytes);
    const digest = `${SNAPSHOT}${"0".repeat(48)}`; // the catalog's, the same but after its name
    await expect(fetchStudy({ id: ID, snapshot: SNAPSHOT }, digest)).rejects.toThrow("checksum");
    expect((await fetchStudy({ id: ID, snapshot: SNAPSHOT }, SHA256)).id).toBe(ID);
    answer(null, { status: 404 });
    await expect(fetchStudy({ id: ID, snapshot: SNAPSHOT })).rejects.toThrow("no such study");
  });
});

describe("a study larger than Studio opens", () => {
  const MB = new Uint8Array(1024 ** 2);
  /** A body of `size` MB that is made as it is read, and how much of it was. */
  const endless = (size: number) => {
    const made = { MB: 0 };
    const body = new ReadableStream({
      pull(controller) {
        if (made.MB === size) return controller.close();
        made.MB += 1;
        controller.enqueue(MB);
      },
    });
    return { body, made };
  };

  it.each([
    ["says nothing of its size", undefined],
    ["tells that of its compressed form", { "Content-Length": "1000" }],
  ])("is given up as it comes, where the server %s", async (_, headers) => {
    const { body, made } = endless(500);
    answer(body, { headers });
    await expect(fetchStudy({ id: ID, snapshot: SNAPSHOT })).rejects.toThrow(
      "larger than the 50 MB",
    );
    expect(made.MB).toBeLessThan(60); // the rest was never asked for
  });

  it("is not even begun where the server says so", async () => {
    const { body, made } = endless(500);
    answer(body, { headers: { "Content-Length": String(51 * 1024 ** 2) } });
    await expect(fetchStudy({ id: ID, snapshot: SNAPSHOT })).rejects.toThrow(
      "larger than the 50 MB",
    );
    expect(made.MB).toBeLessThan(3);
  });

  it("is broken off when it is given up", async () => {
    const made = { MB: 0 };
    // as a browser does: the body of an answer stops with its request
    const asked = vi.fn(async (_path: string, how: RequestInit) => {
      const body = new ReadableStream({
        async pull(controller) {
          await new Promise((resolve) => setTimeout(resolve, 2)); // as a network brings it
          if (how.signal?.aborted) return controller.error(new DOMException("", "AbortError"));
          made.MB += 1;
          controller.enqueue(MB);
        },
      });
      return new Response(body);
    });
    vi.stubGlobal("fetch", asked);
    const given = new AbortController();
    const reading = fetchStudy({ id: ID, snapshot: SNAPSHOT }, SNAPSHOT, given.signal);
    await new Promise((resolve) => setTimeout(resolve, 20));
    given.abort();
    await expect(reading).rejects.toThrow();
    expect(asked.mock.calls[0]?.[1].signal).toBe(given.signal);
    expect(made.MB).toBeLessThan(20);
  });

  it("is told from one that breaks off", async () => {
    answer(
      new ReadableStream({
        pull: (controller) => controller.error(new TypeError("connection lost")),
      }),
    );
    await expect(fetchStudy({ id: ID, snapshot: SNAPSHOT })).rejects.toThrow("cannot be reached");
  });
});

describe("a link", () => {
  const INNER = "65603510-0625-5ae4-a3a2-83d74c9cef23"; // as k4opt makes it, from its parent's
  const NONE = { id: ID, snapshot: SNAPSHOT, inner: null, trial: null, effects: null } as const;
  it("names a study, its snapshot and a trial, and reads back", () => {
    const link = { ...NONE, inner: null, trial: 12, view: "results" } as const;
    expect(linkTo(link)).toBe(`?study=${ID}&snapshot=${SNAPSHOT}&trial=12`);
    expect(readLink(linkTo(link))).toEqual(link);
    const study = { ...link, trial: null, view: "study" } as const;
    expect(linkTo(study)).toBe(`?study=${ID}&snapshot=${SNAPSHOT}`);
    expect(readLink(linkTo(study))).toEqual(study);
    const latest = { ...study, snapshot: null } as const;
    expect(linkTo(latest)).toBe(`?study=${ID}`);
    expect(readLink(linkTo(latest))).toEqual(latest);
    expect(readLink("")).toBeNull();
    expect(readLink("?detector=CLD&q=pi0")).toBeNull();
  });

  it("names what is shown only where it is not what the link shows by itself", () => {
    const link = { ...NONE, inner: null, trial: 12, view: "study" } as const;
    expect(linkTo(link)).toBe(`?study=${ID}&snapshot=${SNAPSHOT}&trial=12&view=study`);
    expect(readLink(linkTo(link))).toEqual(link);
    const results = { ...link, trial: null, view: "results" } as const;
    expect(linkTo(results)).toBe(`?study=${ID}&snapshot=${SNAPSHOT}&view=results`);
    expect(readLink(linkTo(results))).toEqual(results);
  });

  it("names the averages shown, which are part of the results", () => {
    const effects = "0123456789abcdef";
    const link = { ...NONE, effects, view: "results" } as const;
    expect(linkTo(link)).toBe(`?study=${ID}&snapshot=${SNAPSHOT}&effects=${effects}`);
    expect(readLink(linkTo(link))).toEqual(link);
    expect(readLink(`?study=${ID}&snapshot=${SNAPSHOT}&effects=../x`)).toBeUndefined();
  });

  it("names an inner study by its id, beside the study it is in", () => {
    const link = { ...NONE, inner: INNER, trial: 0, view: "results" } as const;
    expect(linkTo(link)).toBe(`?study=${ID}&snapshot=${SNAPSHOT}&inner=${INNER}&trial=0`);
    expect(readLink(linkTo(link))).toEqual(link);
    expect(readLink(linkTo({ ...link, trial: null }))).toEqual({ ...link, trial: null });
    expect(readLink(linkTo({ ...link, inner: ID, trial: 3 }))).toEqual({
      ...link,
      inner: null,
      trial: 3,
    });
  });

  it.each([
    `?study=${ID}&effects=0123456789abcdef`,
    `?study=https://x.y/z&snapshot=${SNAPSHOT}`,
    `?study=../../x&snapshot=${SNAPSHOT}`,
    `?study=${ID}&snapshot=../x`,
    `?study=${ID}&snapshot=${SNAPSHOT}&trial=-1`,
    `?study=${ID}&snapshot=${SNAPSHOT}&trial=1e3`,
    `?study=${ID}&snapshot=${SNAPSHOT}&inner=`,
    `?study=${ID}&snapshot=${SNAPSHOT}&inner=../../x&trial=0`,
    `?study=${ID}&snapshot=${SNAPSHOT}&inner=${INNER}&inner=${ID}`,
    `?study=${ID}&snapshot=${SNAPSHOT}&trial=0&trial=1`,
    `?study=${ID}&snapshot=${SNAPSHOT}&view=map`,
    `?study=${ID}&snapshot=${SNAPSHOT}&view=study&view=results`,
  ])("is none of Studio's: %s", (search) => expect(readLink(search)).toBeUndefined());
});
