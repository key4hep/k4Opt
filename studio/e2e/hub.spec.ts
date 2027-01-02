import { readFileSync } from "node:fs";
import { expect, type Page, test } from "@playwright/test";

const json = (path: string) => JSON.parse(readFileSync(new URL(path, import.meta.url)).toString());
const catalog = json("../tests/catalog.json");
const hub = json("../tests/hub.json");
const PROBLEM = "problems/tracker/radius.yaml";
const HITS = "measurements/tracker/hits.py:Hits";
/** Used by one problem and one study. */
const CHANNELS = "measurements/detector/channels.py:Channels";
/** The key of the neutral pions. */
const SAMPLES = hub.samples.find(({ particles }: { particles: string[] }) =>
  particles.includes("pi0"),
).key;

const problems: string[] = [];
const asked: string[] = [];
test.beforeEach(async ({ page }) => {
  problems.length = 0;
  asked.length = 0;
  page.on("pageerror", (error) => problems.push(String(error)));
  page.on("console", (message) => message.type() === "error" && problems.push(message.text()));
  page.on("request", (request) => asked.push(request.url()));
  await page.addInitScript(() =>
    document.addEventListener("securitypolicyviolation", (event) =>
      console.error(`refused by the policy of the page: ${event.violatedDirective}`),
    ),
  );
  await publish(page, { "catalog.json": catalog, "hub.json": hub });
});
test.afterEach(() => expect(problems).toEqual([]));

async function publish(page: Page, files: Record<string, object | "quickstart">) {
  await page.unroute("**/data/**");
  await page.route("**/data/**", (route) => {
    const body = files[new URL(route.request().url()).pathname.replace(/^.*\/data\//, "")];
    if (body === "quickstart")
      return route.fulfill({
        body: readFileSync(new URL("../tests/fixtures/quickstart.json", import.meta.url)),
        contentType: "application/json",
      });
    return body ? route.fulfill({ json: body }) : route.fulfill({ status: 404 });
  });
}

/** The Hub with `n` more measurements, made up from its first. */
const many = (n: number) => ({
  ...hub,
  measurements: [
    ...hub.measurements,
    ...Array.from({ length: n }, (_, i) => ({
      ...hub.measurements[0],
      key: `made.up_${i}`,
      title: `Made up ${i}`,
    })),
  ],
});

const rows = (page: Page) => page.locator(".hub-row");
const map = (page: Page) => page.getByRole("application", { name: "Map of the Hub" });
const row = (page: Page, key: string) => page.locator(`.hub-row[data-key="${key}"]`);
const search = (page: Page) => page.getByRole("searchbox", { name: "Search the Hub" });
const tab = (page: Page, name: string) =>
  page.getByRole("navigation", { name: "Kinds" }).getByRole("link", { name });
const section = (page: Page, name: string) =>
  page.getByRole("navigation", { name: "Studio" }).getByRole("link", { name });
const heading = (page: Page) => page.getByRole("heading", { level: 1 });
const query = (page: Page) => new URL(page.url()).search;
const scrolled = (page: Page) => page.evaluate(() => Math.round(window.scrollY));

test("each part of Studio loads only what it shows", async ({ page }) => {
  await page.goto("./");
  await expect(page.locator("[data-study]")).toHaveCount(2);
  await expect(section(page, "Results")).toHaveAttribute("aria-current", "page");
  await page.waitForLoadState("networkidle");
  expect(asked.filter((url) => /hub/i.test(url))).toEqual([]);

  asked.length = 0;
  await page.goto("./?hub");
  await expect(map(page)).toBeVisible();
  await expect(section(page, "Hub")).toHaveAttribute("aria-current", "page");
  await page.waitForLoadState("networkidle");
  expect(asked.filter((url) => /catalog\.json|Study-|plotly/.test(url))).toEqual([]);
});

test("a tab for each kind, and one search for all", async ({ page }) => {
  await page.goto("./?hub&kind=study");
  await tab(page, "Measurements").click();
  await expect(rows(page)).toHaveCount(hub.measurements.length);
  expect(query(page)).toBe("?hub&kind=measurement");

  await page.keyboard.press("/");
  await expect(search(page)).toBeFocused();
  await search(page).fill("hits");
  await expect(row(page, HITS)).toBeVisible();
  await expect(tab(page, "All")).toHaveAttribute("aria-current", "page");
  await search(page).fill("π⁰");
  await expect(row(page, SAMPLES)).toBeVisible();
  await search(page).fill("no such thing");
  await expect(rows(page)).toHaveCount(0);
  await page.getByRole("button", { name: "Clear search" }).click();
  await expect(search(page)).toBeFocused();
  // back at the tab the search began at
  await expect(rows(page)).toHaveCount(hub.measurements.length);
  await expect(tab(page, "Measurements")).toHaveAttribute("aria-current", "page");
});

test("Back returns to the list as it was", async ({ page }) => {
  await publish(page, { "hub.json": many(100) });
  await page.goto("./?hub&kind=measurement");
  const opened = row(page, "made.up_60");
  await opened.evaluate((element) => element.scrollIntoView({ block: "center" }));
  const y = await scrolled(page);
  expect(y).toBeGreaterThan(500);
  await opened.click();
  await expect(heading(page)).toHaveText("Made up 60");
  await expect(heading(page)).toBeFocused();
  await expect(page).toHaveTitle("Made up 60 · k4Opt Studio");
  expect(await scrolled(page)).toBe(0);
  expect(query(page)).toBe("?hub=made.up_60");

  await page.goBack();
  await expect(opened).toBeFocused();
  await expect.poll(() => scrolled(page)).toBe(y);
  await page.waitForTimeout(200); // coming back to the place is no scrolling of the reader's
  await page.goForward();
  await expect(heading(page)).toHaveText("Made up 60");
  await page.getByRole("link", { name: "Hub", exact: true }).last().click();
  await expect(opened).toBeFocused();
  await expect.poll(() => scrolled(page)).toBe(y);
});

test("the tab a search began at is known after a look at an entry", async ({ page }) => {
  await page.goto("./?hub&kind=measurement");
  await search(page).fill("hits");
  await row(page, HITS).click();
  await page.goBack();
  await expect(row(page, HITS)).toBeFocused();
  await search(page).fill("");
  await expect(tab(page, "Measurements")).toHaveAttribute("aria-current", "page");
});

test("an entry is where the reader left it, after a reload and a look at Results", async ({
  page,
}) => {
  await page.goto(`./?hub=${HITS}`);
  await page.getByRole("heading", { name: "Metrics" }).scrollIntoViewIfNeeded();
  await page.mouse.wheel(0, 200);
  await page.waitForTimeout(300);
  const y = await scrolled(page);
  expect(y).toBeGreaterThan(100);
  await page.reload();
  await expect(heading(page)).toBeVisible();
  await expect.poll(() => scrolled(page)).toBe(y);
  await section(page, "Results").click();
  await section(page, "Hub").click();
  await expect.poll(() => scrolled(page)).toBe(y);
});

test("an entry keeps its open folds, and a scroll just before leaving it", async ({ page }) => {
  await page.goto(`./?hub=${HITS}`);
  const fold = page.locator("details.hub-fold", { hasText: "Source code" }).first();
  await fold.locator("summary").first().click();
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
  const y = await scrolled(page);
  await section(page, "Results").click(); // before the place is kept by itself
  await page.goBack();
  await expect(fold).toHaveAttribute("open", "");
  await expect.poll(() => scrolled(page)).toBe(y);
  await page.waitForTimeout(200);
  await page.reload();
  await expect(fold).toHaveAttribute("open", "");
  await expect.poll(() => scrolled(page)).toBe(y);
});

test("after Back, another search or tab starts at the top", async ({ page }) => {
  await publish(page, { "hub.json": many(100) });
  await page.goto("./?hub&kind=measurement");
  const opened = row(page, "made.up_60");
  await opened.evaluate((element) => element.scrollIntoView({ block: "center" }));
  await opened.click();
  await page.goBack();
  await expect.poll(() => scrolled(page)).toBeGreaterThan(500);
  await search(page).fill("made");
  await expect.poll(() => scrolled(page)).toBe(0);
  await tab(page, "Measurements").click();
  await search(page).fill("");
  await page.waitForTimeout(200);
  expect(await scrolled(page)).toBe(0);
});

test("a study keeps the run that was chosen", async ({ page }) => {
  const [study] = hub.studies;
  const [first] = study.configurations.filter(({ map }: { map: unknown }) => map !== null);
  const configurations = ["one", "two"].map((name) => ({ ...first, name }));
  await publish(page, {
    "catalog.json": catalog,
    "hub.json": { ...hub, studies: [{ ...study, configurations }] },
  });
  await page.goto(`./?hub=${study.key}`);
  const two = page.getByRole("button", { name: "two", exact: true });
  await two.click();
  await section(page, "Results").click();
  await page.goBack();
  await expect(two).toHaveAttribute("aria-pressed", "true");
});

test("a cleared search leads to the tab chosen last", async ({ page }) => {
  await page.goto("./?hub&kind=measurement");
  await row(page, HITS).click();
  await page.goBack();
  await tab(page, "Problems").click();
  await search(page).fill("tracker");
  await page.mouse.wheel(0, 300);
  await page.waitForTimeout(200);
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.waitForTimeout(200);
  await page.reload();
  await search(page).fill("");
  await expect(tab(page, "Problems")).toHaveAttribute("aria-current", "page");
});

test("the header stays above a map, and a small window shows the map as a list", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 500 }); // a page that scrolls past its map
  await page.goto(`./?hub=${PROBLEM}`);
  const tools = page.locator(".map .tools");
  await tools.evaluate((element) => window.scrollBy(0, element.getBoundingClientRect().top - 20));
  const link = section(page, "Results");
  await link.click({ trial: true });
  const isCovered = await page.evaluate(() => {
    const tools = document.querySelector(".map .tools")?.getBoundingClientRect();
    if (!tools) return true;
    const at = document.elementFromPoint(tools.x + 5, tools.y + 5);
    return at?.closest(".map") !== null;
  });
  expect(isCovered).toBe(false);
  await page.setViewportSize({ width: 820, height: 500 });
  await expect(page.locator(".map .stack")).toBeVisible();
  await page.locator(".map .stack button").first().click();
  const details = page.locator(".map .details");
  await expect(details).toBeInViewport({ ratio: 1 });
  // they leave with the map
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
  await expect(details).not.toBeInViewport();
});

for (const [width, height] of [
  [390, 844],
  [820, 800],
] as const)
  test(`the details of a map do not cover the card at ${width} px`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.setViewportSize({ width, height });
    for (const at of [PROBLEM, hub.studies[0].key])
      for (const which of ["first", "last"] as const) {
        await page.goto(`./?hub=${at}`);
        const card = page.locator(".map .stack [aria-pressed]")[which]();
        await card.click();
        const details = page.locator(".map .details");
        await expect(details).toBeVisible();
        await expect(async () => {
          const [above, below] = [
            await page.locator('.map .stack [aria-pressed="true"]').first().boundingBox(),
            await details.boundingBox(),
          ];
          if (!above || !below) throw new Error("not there");
          expect(above.y + above.height, `${at}, ${which}`).toBeLessThanOrEqual(below.y + 1);
        }).toPass({ timeout: 3000 });
      }
  });

for (const width of [820, 1440])
  test(`the details of a map lead on by keyboard at ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await page.goto(`./?hub=${PROBLEM}`);
    const details = page.locator(".map .details");
    const pressed = page.locator('.map .card[aria-pressed="true"]').first();
    await page.locator(".map .card.geometry").click();
    await expect(details).toBeVisible();
    await expect(pressed).toBeInViewport();
    const last = details.locator("li button").last();
    const name = (await last.textContent()) ?? "";
    await last.click();
    await expect(details.locator("h2")).toHaveText(name);
    await expect(details.locator("h2")).toBeFocused();
    expect(await details.evaluate((element) => element.scrollTop)).toBe(0);
    await page.keyboard.press("Escape");
    await expect(details).toBeHidden();
    await page.locator(".map .card.geometry").click();
    await details.getByRole("button", { name: "Close" }).click();
    await expect(page.locator(".map .card.geometry")).toBeFocused();
    // also when the keyboard is elsewhere on the page
    await page.locator(".map .card.geometry").click();
    await page.getByRole("heading", { level: 1 }).last().click();
    await page.keyboard.press("Escape");
    await expect(details).toBeHidden();
  });

test("the list is where it was also after the browser's Back", async ({ page }) => {
  await publish(page, { "catalog.json": catalog, "hub.json": many(100) });
  await page.goto("./?hub&kind=measurement");
  await section(page, "Results").click();
  await section(page, "Hub").click();
  await expect(rows(page).first()).toBeVisible();
  await page.evaluate(() => window.scrollTo(0, 2000));
  await page.waitForTimeout(200);
  await page.goBack();
  await section(page, "Hub").click();
  await expect.poll(() => scrolled(page)).toBe(2000);
  // where one is already is no step for Back
  await section(page, "Hub").click();
  const steps = await page.evaluate(() => history.length);
  await section(page, "Hub").click();
  expect(await page.evaluate(() => history.length)).toBe(steps);
});

test("a study keeps its trial when the browser's Back leaves it", async ({ page }) => {
  const [{ id, snapshot }] = catalog.studies;
  await publish(page, {
    "catalog.json": catalog,
    "hub.json": hub,
    [`studies/${id}/snapshots/${snapshot.sha256.slice(0, 16)}.json`]: "quickstart",
  });
  await page.goto("./?hub");
  await section(page, "Results").click();
  await page.locator(`[data-study="${id}"]`).click();
  await page.getByRole("button", { name: "Results", exact: true }).click();
  await expect.poll(() => query(page)).toContain("trial=");
  const before = query(page);
  await section(page, "Hub").click();
  await section(page, "Results").click();
  await page.getByRole("row", { selected: false }).last().click();
  await expect.poll(() => query(page)).not.toBe(before);
  expect(query(page)).toContain("trial=");
  const shown = query(page);
  await page.goBack();
  await expect(map(page)).toBeVisible();
  await section(page, "Results").click();
  expect(query(page)).toBe(shown);
});

test("a catalog Studio cannot read is not called out of reach", async ({ page }) => {
  await publish(page, { "hub.json": { ...hub, format: "another" } });
  await page.goto("./?hub");
  await expect(heading(page)).toHaveText("The Hub cannot be shown");
});

test("a kind without entries, and a link in a question", async ({ page }) => {
  const [study] = hub.studies;
  const question = "What of [the others](https://example.org/)?";
  await publish(page, {
    "hub.json": { ...hub, samples: [], studies: [{ ...study, question }] },
  });
  await page.goto("./?hub&kind=study");
  await expect(rows(page)).toContainText("What of the others?");
  await expect(rows(page).getByRole("link")).toHaveCount(0); // a link holds no other
  await tab(page, "Samples").click();
  await expect(page.getByRole("heading", { name: "None yet" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Clear search" })).toHaveCount(0);
});

test("Results and the Hub are each left as they were", async ({ page }) => {
  await page.goto("./?q=pi0");
  await section(page, "Hub").click();
  await page.getByRole("link", { name: "List", exact: true }).click();
  await tab(page, "Problems").click();
  await expect(rows(page)).toHaveCount(hub.problems.length);
  await section(page, "Results").click();
  expect(query(page)).toBe("?q=pi0");
  await section(page, "Hub").click();
  expect(query(page)).toBe("?hub&kind=problem");
  await expect(rows(page)).toHaveCount(hub.problems.length);
  await page.goBack();
  await expect(page.getByRole("combobox", { name: "Search the studies" })).toHaveValue("pi0");
});

test("a study and an entry are there again after a look at the other part", async ({ page }) => {
  await page.goto("./");
  const study = page.locator("[data-study]").first();
  const title = (await study.textContent()) ?? "";
  await study.click();
  await expect(heading(page)).toHaveText("This study cannot be shown"); // its file is not there
  const shown = query(page);
  await section(page, "Hub").click();
  await page.getByRole("link", { name: "List", exact: true }).click();
  await tab(page, "Measurements").click();
  await row(page, HITS).click();
  await section(page, "Results").click();
  expect(query(page)).toBe(shown);
  await section(page, "Hub").click();
  expect(query(page)).toBe(`?hub=${encodeURIComponent(HITS)}`);
  // and from there the same link leads to the list
  await section(page, "Hub").click();
  expect(query(page)).toBe("?hub&kind=measurement");
  await section(page, "Results").click();
  await section(page, "Results").click();
  await expect(page.locator("[data-study]").first()).toHaveText(title);
  problems.length = 0; // the browser's own words on the 404
});

test("where the browser does not copy, the text is marked to be copied by hand", async ({
  page,
}) => {
  await page.addInitScript(() => {
    navigator.clipboard.writeText = () => Promise.reject(new Error("no"));
  });
  const marked = () => page.evaluate(() => getSelection()?.toString().trim());
  await page.goto(`./?hub=${HITS}`);
  await page.getByRole("button", { name: "Copy the implementation" }).click();
  expect(await marked()).toBe(HITS);
  await expect(page.getByRole("button", { name: /^Press .+ to copy$/ })).toBeVisible();
  await page.getByText("Source code").click();
  await page.locator(".hub-folds .hub-code").first().getByRole("button", { name: "Copy" }).click();
  expect(await marked()).toBe(hub.files["measurements/tracker/hits.py"].text.trim());
  await page.goto(`./?hub=${SAMPLES}`);
  await page.getByRole("button", { name: "Copy", exact: true }).first().click();
  expect(await marked()).toBe(
    hub.samples.find(({ key }: { key: string }) => key === SAMPLES).yaml.trim(),
  );
});

test("an address names an entry, and one that is gone says so", async ({ page }) => {
  const { title } = hub.problems.find(({ key }: { key: string }) => key === PROBLEM);
  await page.goto(`./?hub=${PROBLEM}`);
  await expect(heading(page)).toHaveText(title);
  await page.reload();
  await expect(heading(page)).toHaveText(title);

  await page.goto("./?hub=calo.separation_old");
  await expect(heading(page)).toHaveText("Not in the Hub");
  await page.getByRole("button", { name: "Search for it" }).click();
  await expect(search(page)).toHaveValue("calo separation old");
});

test("a measurement is copied into a study, and leads to its results", async ({
  page,
  context,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.goto(`./?hub=${HITS}`);
  await page.getByRole("button", { name: "Copy", exact: true }).first().click();
  await expect(page.getByRole("button", { name: "Copied" })).toBeVisible();
  const copied = await page.evaluate(() => navigator.clipboard.readText());
  expect(copied).toContain(HITS);
  await page.getByRole("link", { name: "Published studies with this class" }).click();
  expect(query(page)).toBe("?measurement=Hits");
  await expect(page.getByRole("combobox", { name: "Search the studies" })).toBeVisible();
});

for (const width of [390, 1440])
  test(`an entry leads to what uses it, and Back to the link at ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto(`./?hub=${CHANNELS}`);
    await expect(heading(page)).toBeFocused();
    const jump = page.getByRole("button", { name: "Used in 1 problem, 1 study" });
    await expect(jump).toBeInViewport();
    await page.keyboard.press("Tab");
    await expect(jump).toBeFocused();
    await page.keyboard.press("Enter");
    const used = page.getByRole("heading", { name: "Used in" });
    await expect(used).toBeFocused();
    await expect(used).toBeInViewport();
    expect(query(page)).toBe(`?hub=${CHANNELS}`);

    const study = page.locator(".hub-links .hub-links a");
    await expect(study).toContainText("Study · scan");
    await study.focus();
    await page.waitForTimeout(150); // the page keeps where it is
    const y = await scrolled(page);
    await page.keyboard.press("Enter");
    await expect(heading(page)).toHaveText("Radius of a tracker layer");
    await expect(heading(page)).toBeFocused();
    await page.goBack();
    await expect(study).toBeFocused();
    expect(await scrolled(page)).toBe(y);
  });

test("an entry says what is not used, and what is not in the Hub", async ({ page }) => {
  const other = structuredClone(hub);
  const radius = other.problems.find(({ key }: { key: string }) => key === PROBLEM);
  const [photons] = radius.samples;
  radius.samples = [...radius.samples, { ...photons, key: "samples/gone" }];
  const study = other.studies.find(({ key }: { key: string }) => key === "studies/tracker/radius");
  const [run] = study.configurations;
  run.problem = "problems/gone.yaml";
  radius.measurements = radius.measurements.filter(
    ({ measurement }: { measurement: string }) => measurement !== CHANNELS,
  );
  await publish(page, { "catalog.json": catalog, "hub.json": other });

  await page.goto(`./?hub=${CHANNELS}`);
  await expect(page.getByRole("button", { name: "Not used in a problem yet" })).toBeVisible();
  await expect(page.getByText("No problem in the Hub uses it yet.")).toBeVisible();
  await expect(page.getByText("none in the Hub uses it now")).toBeVisible();

  await page.goto(`./?hub=${study.key}`);
  await expect(page.locator(".hub-unlinked", { hasText: "problems/gone.yaml" })).toContainText(
    `Not in the Hub · ${run.name}`,
  );

  await page.goto(`./?hub=${PROBLEM}`);
  await expect(page.locator(".hub-unlinked")).toHaveText("samples/goneNot in the Hub · FTFP_BERT");
  await page.locator(`.hub-links a[data-key="${photons.key}"]`).click();
  await expect(page.locator(`.hub-links a[data-key="${PROBLEM}"]`)).toContainText("FTFP_BERT");
});

test("the code of a measurement says which others import a part of it", async ({ page }) => {
  const shared = structuredClone(hub);
  const helper = "measurements/shared.py";
  shared.files[helper] = { sha256: "0".repeat(64), text: "import math\n" };
  const [one, other] = shared.measurements;
  for (const each of [one, other]) each.helpers = [helper];
  await publish(page, { "catalog.json": catalog, "hub.json": shared });
  await page.goto(`./?hub=${one.key}`);
  await page.getByText("Source code").click();
  const said = page.getByText("shared.py is also imported by");
  await expect(said).toHaveText(`shared.py is also imported by ${other.title}.`);
  await said.getByRole("link").click();
  await expect(heading(page)).toHaveText(other.title);
  await page.goBack(); // the fold is open again, and the link in it has the focus
  await expect(said.getByRole("link")).toBeFocused();
});

test("how a measurement measures is told in full on its page", async ({ page }) => {
  const long = structuredClone(hub);
  const summary = "Leaves out what converts in the tracker. ".repeat(12).trim();
  long.measurements.find(({ key }: { key: string }) => key === CHANNELS).summary = summary;
  await publish(page, { "catalog.json": catalog, "hub.json": long });
  await page.goto(`./?hub=${CHANNELS}`);
  const told = page.getByText(summary, { exact: true });
  await expect(told).toBeVisible();
  const hidden = await told.evaluate((p) => p.scrollHeight - p.clientHeight);
  expect(hidden).toBeLessThanOrEqual(1);
});

test("a measurement of a study leads to the same file in the Hub", async ({ page }) => {
  const [{ id, snapshot }] = catalog.studies;
  const study = readFileSync(new URL("../tests/fixtures/quickstart.json", import.meta.url), "utf8");
  const held = JSON.parse(study).map.measurements["calo.photon"];
  const same = structuredClone(hub);
  // the class of the run, with no helpers, in the file of the Hub's Hits
  const hits = same.measurements.find(({ key }: { key: string }) => key === HITS);
  Object.assign(hits, { class: held.class, helpers: [] });
  same.files[hits.file].sha256 = held.sha256;
  await publish(page, {
    "catalog.json": catalog,
    [`studies/${id}/snapshots/${snapshot.sha256.slice(0, 16)}.json`]: "quickstart" as const,
    "hub.json": same,
  });
  await page.goto(`./?study=${id}`);
  await page
    .getByRole("region", { name: "Map of the study" })
    .getByRole("button", { name: /calo\.photon/ })
    .first()
    .click();
  await page.getByRole("link", { name: "View in k4OptHub" }).click();
  expect(query(page)).toContain(`hub=${encodeURIComponent(HITS)}`);
  await expect(heading(page)).toHaveText(hits.title);
});

test("a study of the Hub and its results lead to each other", async ({ page }) => {
  // the Hub holds the file the study was run from, and its problem
  const held = structuredClone(hub);
  const [{ key, title, configurations }] = held.studies;
  const run = readFileSync(new URL("../tests/fixtures/quickstart.json", import.meta.url), "utf8");
  configurations[0].file = JSON.parse(run).study.file;
  const published = structuredClone(catalog);
  const [{ id, snapshot }] = published.studies;
  published.studies[0].problem = configurations[0].problem;
  const files = {
    "catalog.json": published,
    [`studies/${id}/snapshots/${snapshot.sha256.slice(0, 16)}.json`]: "quickstart" as const,
  };
  await publish(page, { ...files, "hub.json": held });
  await page.goto(`./?hub=${key}`);
  await expect(page.getByRole("link", { name: "Method and checks" })).toHaveAttribute(
    "href",
    `${hub.hub.repository}/blob/${hub.hub.revision}/${key}/README.md`,
  );
  await page.getByRole("link", { name: "Published studies", exact: true }).click();
  await expect(page.locator("[data-study]")).toHaveCount(1);
  await page.locator(`[data-study="${id}"]`).click();
  await page.getByRole("link", { name: "Recipe in k4OptHub" }).click();
  await expect(heading(page)).toHaveText(title);
  await page.goBack();
  await expect(page.getByRole("link", { name: "Recipe in k4OptHub" })).toBeVisible();
  // and says how the files of the run compare with those in the Hub
  await page.getByRole("button", { name: "Different from this run" }).click();
  const changes = page.getByRole("dialog", { name: "Different from this run" });
  await expect(changes).toContainText("No longer used");
  await expect(changes).toContainText(configurations[0].problem);
  await page.keyboard.press("Escape");

  // one whose problem is not in the Hub has no such link, nor has any while the Hub is out of reach
  await publish(page, { ...files, "hub.json": { ...hub, problems: [], studies: [] } });
  await page.goto(`./?study=${id}`);
  await expect(page.getByRole("button", { name: "Provenance" })).toBeVisible();
  await page.waitForLoadState("networkidle");
  await expect(page.getByRole("link", { name: "Recipe in k4OptHub" })).toHaveCount(0);
  await publish(page, files);
  await page.reload();
  await expect(page.getByRole("button", { name: "Provenance" })).toBeVisible();
  await page.waitForLoadState("networkidle");
  await expect(page.getByRole("link", { name: "Recipe in k4OptHub" })).toHaveCount(0);
  problems.length = 0; // the browser's own words on the 404
});

test("one part works while the other is out of reach", async ({ page }) => {
  await publish(page, { "catalog.json": catalog });
  await page.goto("./?hub");
  await expect(heading(page)).toHaveText("The Hub is out of reach");
  await section(page, "Results").click();
  await expect(page.locator("[data-study]")).toHaveCount(2);
  await section(page, "Hub").click();
  await publish(page, { "hub.json": hub });
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(map(page)).toBeVisible();
  await page.goto("./");
  await expect(heading(page)).toHaveText("The published studies are out of reach");
  await section(page, "Hub").click();
  await expect(map(page)).toBeVisible();
  problems.length = 0; // the browser's own words on the 404s
});

/** The Hub with problems of CLD without a map: such a page shows the detector itself. */
const unmapped = {
  ...hub,
  problems: hub.problems.map((problem: object) => ({
    ...problem,
    geometry: "FCCee/CLD/compact/CLD_o2_v09/CLD_o2_v09.xml",
    map: null,
  })),
};

test("the detector of a problem turns, and gives its place back", async ({ page }) => {
  await publish(page, { "hub.json": unmapped });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(`./?hub=${PROBLEM}`);
  const picture = page.locator(".hub-detector .picture");
  await expect(picture).toHaveAttribute("data-state", "shown", { timeout: 30_000 });
  const canvas = picture.locator("canvas");
  await expect(canvas).toHaveAttribute("data-yaw", /./);
  const yaw = await canvas.getAttribute("data-yaw");
  const box = await canvas.boundingBox();
  if (!box) throw new Error("no canvas");
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2 + 80, box.y + box.height / 2, { steps: 4 });
  await page.mouse.up();
  await expect(canvas).not.toHaveAttribute("data-yaw", yaw ?? "");

  // leaving frees the context at once, not whenever the browser gets to it
  const context = await canvas.evaluateHandle((node: HTMLCanvasElement) =>
    node.getContext("webgl2"),
  );
  await section(page, "Hub").click();
  await expect(map(page)).toBeVisible();
  expect(await context.evaluate((gl) => gl?.isContextLost())).toBe(true);
});

test("a detector whose context the browser takes away is named", async ({ page }) => {
  await publish(page, { "hub.json": unmapped });
  await page.goto(`./?hub=${PROBLEM}`);
  const picture = page.locator(".hub-detector .picture");
  await expect(picture).toHaveAttribute("data-state", "shown", { timeout: 30_000 });
  await picture
    .locator("canvas")
    .evaluate((node: HTMLCanvasElement) =>
      node.getContext("webgl2")?.getExtension("WEBGL_lose_context")?.loseContext(),
    );
  await expect(picture).toHaveText("CLD_o2_v09");
  problems.length = 0; // three.js says that the context is lost
});

test("without WebGL the detector is named", async ({ page }) => {
  await publish(page, { "hub.json": unmapped });
  await page.addInitScript(() => {
    HTMLCanvasElement.prototype.getContext = () => null;
  });
  await page.goto(`./?hub=${PROBLEM}`);
  await expect(page.locator(".hub-detector .picture")).toHaveText("CLD_o2_v09");
  await expect(page.locator(".hub-detector canvas")).toHaveCount(0);
});

for (const width of [390, 820, 1440])
  test(`nothing is wider than a window of ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const [study] = hub.studies;
    const configurations = Array.from({ length: 20 }, (_, i) => ({
      ...study.configurations[0],
      name: `one-of-many-${i}`,
    }));
    await publish(page, { "hub.json": { ...hub, studies: [{ ...study, configurations }] } });
    for (const at of [
      "?hub&kind=study",
      "?hub&kind=measurement",
      `?hub=${HITS}`,
      `?hub=${PROBLEM}`,
      `?hub=${SAMPLES}`,
      `?hub=${hub.studies[0].key}`,
    ]) {
      await page.goto(`./${at}`);
      await expect(page.locator("main.hub")).toBeVisible();
      const over = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      expect(over, at).toBeLessThanOrEqual(0);
    }
  });

test("the page for the reader's own results leads to both, and asks for neither", async ({
  page,
}) => {
  await page.goto("./local.html");
  await expect(section(page, "Hub")).toHaveAttribute("href", "./?hub");
  await expect(section(page, "Results")).toHaveAttribute("href", "./");
  await page.waitForLoadState("networkidle");
  expect(asked.filter((url) => /\/data\//.test(url))).toEqual([]);
  await section(page, "Hub").click();
  await expect(map(page)).toBeVisible();
});

test("a problem says what it changes in its detector, and opens to what DD4hep reads", async ({
  page,
}) => {
  const recipes = structuredClone(hub);
  const problem = recipes.problems.find(({ key }: { key: string }) => key === PROBLEM);
  const definition = problem.map.map;
  const { geometry } = definition;
  const target = "EM_barrel.layers.layer[11].thickness";
  definition.geometry = {
    file: typeof geometry === "string" ? geometry : geometry.file,
    set: { [target]: "planeLength*6.39910/57.39372" },
  };
  await publish(page, { "catalog.json": catalog, "hub.json": recipes });
  await page.setViewportSize({ width: 390, height: 800 });
  await page.goto(`./?hub=${encodeURIComponent(PROBLEM)}`);
  await expect(page.getByRole("heading", { name: "Detector geometry" })).toBeVisible();
  await expect(page.getByText("These settings are applied to every candidate.")).toBeVisible();
  const written = page.locator(".geometry-settings").getByText(target);
  await expect(written).toBeHidden();
  await page.getByText("DD4hep settings").focus();
  await page.keyboard.press("Enter");
  await expect(written).toBeVisible();
  const beyond = await page.evaluate(() => {
    const { scrollWidth, clientWidth } = document.documentElement;
    return scrollWidth - clientWidth;
  });
  expect(beyond).toBeLessThanOrEqual(0);

  // its card on the map holds every line
  const text = page.locator(".card.geometry .text");
  await expect(text).toContainText("With geometry modifications");
  const cut = await page.locator(".card.geometry").evaluate((card) => {
    const words = card.querySelector(".text > :last-child") as Element;
    return words.getBoundingClientRect().bottom - card.getBoundingClientRect().bottom;
  });
  expect(cut).toBeLessThanOrEqual(0);

  // what was opened is open after a look elsewhere
  await section(page, "Results").click();
  await page.goBack();
  await expect(written).toBeVisible();
});

test("each geometry change is told in words, and opens to what is written", async ({ page }) => {
  const recipes = structuredClone(hub);
  const problem = recipes.problems.find(({ key }: { key: string }) => key === PROBLEM);
  const definition = problem.map.map;
  const { geometry } = definition;
  definition.geometry = {
    file: typeof geometry === "string" ? geometry : geometry.file,
    description: "The outer radius stays.",
    changes: [
      { title: "Number of plates", description: "As many as fit.", set: { Planes: "2*Angle" } },
      { title: "Readout layers", set: { "layer[2].thickness": "Length*0.2" } },
    ],
  };
  await publish(page, { "catalog.json": catalog, "hub.json": recipes });
  await page.goto(`./?hub=${encodeURIComponent(PROBLEM)}`);
  const said = page.locator(".hub-section .geometry-said").first();
  await expect(said).toContainText("The outer radius stays.");
  await expect(said).toContainText("As many as fit.");
  const [plates, layers] = [said.getByText("Planes"), said.getByText("layer[2].thickness")];
  await expect(plates).toBeHidden();
  await said.getByText("Readout layers").click();
  await expect(layers).toBeVisible();

  // on a phone too, each title stands beside its triangle, and nothing is wider than the window
  const size = page.viewportSize();
  await page.setViewportSize({ width: 390, height: 800 });
  for (const title of ["Number of plates", "Readout layers"]) {
    const summary = await said.locator("summary", { hasText: title }).boundingBox();
    const words = await said.getByText(title).boundingBox();
    expect((words?.y ?? 99) - (summary?.y ?? 0)).toBeLessThan(16);
  }
  const beyond = await page.evaluate(() => {
    const { scrollWidth, clientWidth } = document.documentElement;
    return scrollWidth - clientWidth;
  });
  expect(beyond).toBeLessThanOrEqual(0);
  if (size) await page.setViewportSize(size);

  // the same in the details of the map, whose folds are not those of the page
  await expect(page.locator(".card.geometry")).toContainText("2 geometry modifications");
  await page.locator(".card.geometry").click();
  const details = page.locator("aside.details");
  await expect(details).toContainText("As many as fit.");
  await details.getByText("Number of plates").click();
  await expect(details.getByText("Planes")).toBeVisible();
  const source = page.locator("details.hub-fold", { hasText: "Source code" }).first();
  await source.locator("summary").first().click();
  await section(page, "Results").click();
  await page.goBack();
  await expect(layers).toBeVisible();
  await expect(plates).toBeHidden();
  await expect(source).toHaveAttribute("open", "");
});

test("a row says how much uses the entry, as its page does", async ({ page }) => {
  for (const kind of ["problem", "samples", "measurement"]) {
    await page.goto(`./?hub&kind=${kind}`);
    await expect(rows(page).first()).toBeVisible();
    const said = await rows(page).evaluateAll((all) =>
      all.map((row) => ({
        key: (row as HTMLElement).dataset.key ?? "",
        used: row.querySelector(".hub-used")?.textContent ?? "",
      })),
    );
    expect(said.length).toBeGreaterThan(0);
    const { key, used } = said[0] ?? { key: "", used: "" };
    // the same in a search, and on the page
    await search(page).fill(key.split("/").at(-1)?.replace(".yaml", "") ?? "");
    await expect(row(page, key).locator(".hub-used")).toHaveText(used);
    await row(page, key).click();
    await expect(page.locator(".hub-jump").first()).toHaveText(used);
  }
});

test("a long title does not hide how much uses an entry", async ({ page }) => {
  const [first, ...others] = hub.measurements;
  const long = { ...first, title: "A title that goes on and on ".repeat(12) };
  await publish(page, { "hub.json": { ...hub, measurements: [long, ...others] } });
  await page.setViewportSize({ width: 390, height: 800 });
  await page.goto("./?hub&kind=measurement");
  const used = row(page, first.key).locator(".hub-used");
  await expect(used).toBeInViewport();
  const box = await used.boundingBox();
  expect((box?.x ?? 0) + (box?.width ?? 999)).toBeLessThanOrEqual(390);
});
