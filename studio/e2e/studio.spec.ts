import { readFileSync } from "node:fs";
import { expect, type Locator, type Page, test } from "@playwright/test";

const read = (path: string) => JSON.parse(readFileSync(new URL(path, import.meta.url), "utf8"));
const expected = read("../tests/expected.json").studies;
const EXAMPLE = "quickstart";
const SYNTHETIC = new URL("../tests/fixtures/synthetic.json", import.meta.url).pathname;

const problems: string[] = [];
test.beforeEach(async ({ page }) => {
  problems.length = 0;
  page.on("pageerror", (error) => problems.push(String(error)));
  page.on("console", (message) => message.type() === "error" && problems.push(message.text()));
  await page.goto("./");
  await expect(points(page).first()).toBeVisible();
});
test.afterEach(() => expect(problems).toEqual([]));

/** The trials drawn: the marks of the figure's own traces, not the outline of the selected one. */
const points = (page: Page) => page.locator(".plot .scatterlayer .trace:not(:last-child) .point");
const row = (page: Page, trial: number) => page.locator(`tr[data-trial="${trial}"]`);
const inspector = (page: Page) => page.getByRole("complementary", { name: "Selected trial" });
const open = (page: Page, file: Parameters<Locator["setInputFiles"]>[0]) =>
  page.locator("input[type=file]").setInputFiles(file);
const json = (name: string, content: unknown) => ({
  name,
  mimeType: "application/json",
  buffer: Buffer.from(typeof content === "string" ? content : JSON.stringify(content)),
});
/** Where the outline of the selected trial is, and where each trial is, in the plot. */
const places = (page: Page) =>
  page.evaluate(() => {
    const at = (element: Element | undefined) => {
      const box = element?.getBoundingClientRect();
      return box ? [Math.round(box.x + box.width / 2), Math.round(box.y + box.height / 2)] : null;
    };
    const traces = [...document.querySelectorAll(".plot .scatterlayer .trace")];
    const marks = traces.slice(0, -1).flatMap((trace) => [...trace.querySelectorAll(".point")]);
    return {
      outline: at(traces.at(-1)?.querySelector(".point") ?? undefined),
      marks: marks.map(at),
    };
  });

/** Figure, table and inspector show `trial` selected, with every value as k4opt words it. */
async function shows(page: Page, study: string, number: number) {
  const trial = expected[study].trials.find((t: { number: number }) => t.number === number);
  await expect(page.locator("tr[aria-selected=true]")).toHaveCount(1);
  await expect(row(page, number)).toHaveAttribute("aria-selected", "true");
  const panel = inspector(page);
  const exact = panel.getByRole("button", { name: "Exact values" });
  if ((await exact.getAttribute("aria-pressed")) === "false") await exact.click();
  await expect(panel.getByRole("heading", { name: `Trial ${number}`, exact: true })).toBeVisible();
  for (const [name, value] of Object.entries<string>(trial.parameters))
    await expect(
      panel.locator(".row", { hasText: name }).getByText(value, { exact: true }),
    ).not.toHaveCount(0);
  for (const { text, value, uncertainty } of Object.values<{
    text: string;
    value: number;
    uncertainty: number | null;
  }>(trial.objectives)) {
    await expect(panel.locator("output").getByText(text, { exact: true })).toBeVisible();
    const recorded =
      uncertainty === null ? `${value}, no uncertainty recorded` : `${value} ± ${uncertainty}`;
    await expect(panel.getByText(recorded, { exact: true })).toBeVisible();
  }
}

test("a click on a point, a row and the arrow keys select the same trials", async ({ page }) => {
  await shows(page, EXAMPLE, 0); // the first on the front, from the start
  await points(page).nth(1).click({ force: true });
  await shows(page, EXAMPLE, 1);
  const { outline, marks } = await places(page);
  expect(outline).toEqual(marks[1]);
  await row(page, 0).click();
  await shows(page, EXAMPLE, 0);
  await page.keyboard.press("ArrowDown");
  await shows(page, EXAMPLE, 1);
  await expect(row(page, 1)).toBeFocused();
});

test("sorting moves the rows and never the selection", async ({ page }) => {
  await page.getByRole("button", { name: "Fired cells" }).click();
  await expect(page.locator("tbody tr").first()).toHaveAttribute("data-trial", "1");
  await shows(page, EXAMPLE, 0);
  await points(page).first().click({ force: true });
  await shows(page, EXAMPLE, 0); // the point's own trial, not the first row
  await page.locator("tbody tr").first().click();
  await shows(page, EXAMPLE, 1);
  const { outline, marks } = await places(page);
  expect(outline).toEqual(marks[1]);
});

test("pointing at a point marks its row, and the other way round", async ({ page }) => {
  await points(page).nth(1).hover({ force: true });
  await expect(row(page, 1)).toHaveAttribute("data-hovered", "true");
  await row(page, 0).hover();
  await expect(page.locator(".plot .hovertext")).toContainText("trial 0");
});

test("the zoom outlives a selection, a sort and the theme, not another view", async ({ page }) => {
  const ticks = async () => (await page.locator(".plot .xtick text").allTextContents()).sort();
  const whole = await ticks();
  const box = await page.locator(".plot .nsewdrag").boundingBox();
  if (!box) throw new Error("no plot");
  await page.mouse.move(box.x + box.width * 0.2, box.y + 20);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.6, { steps: 4 });
  await page.mouse.up();
  await expect.poll(ticks).not.toEqual(whole);
  const zoomed = await ticks();
  await row(page, 1).click();
  await page.getByRole("button", { name: "Angular residual" }).click();
  await page.getByRole("button", { name: /Use the dark theme/ }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.waitForTimeout(200);
  expect(await ticks()).toEqual(zoomed);
  await page.getByRole("button", { name: "Reset the axes" }).click();
  await expect.poll(ticks).toEqual(whole);

  await page.mouse.wheel(0, -300);
  await page.locator(".views label").nth(2).click();
  await expect(page.locator(".plot .annotation").last()).toContainText("Fired cells");
  await page.locator(".views label").nth(0).click();
  await expect.poll(ticks).toEqual(whole);
});

test("a file of the user's shows every trial, without the figure of another study", async ({
  page,
}) => {
  await open(page, SYNTHETIC);
  await expect(page.getByText("This file holds no figure.")).toBeVisible();
  await expect(page.locator(".plot")).toHaveCount(0);
  await expect(page.getByText("Your file, not checked by k4Opt")).toBeVisible();
  for (const { number } of expected.synthetic.trials) {
    await row(page, number).click();
    await shows(page, "synthetic", number);
  }
  await expect(page.locator("body")).not.toContainText("Angular residual");

  await row(page, 3).click(); // failed: says which evaluation, and why
  await expect(inspector(page).getByText("not measured").first()).toBeVisible();
  await expect(inspector(page)).toContainText("x = 120 is below failed_below");
  await row(page, 1).click();
  await expect(inspector(page)).toContainText("violated");
  await expect(inspector(page)).toContainText("500 ± 0");

  await page.getByRole("button", { name: "Show the example" }).click();
  await expect(points(page)).toHaveCount(2);
  await shows(page, EXAMPLE, 0);
});

test("a file that cannot be opened says why and leaves the open study alone", async ({ page }) => {
  const alert = page.getByRole("alert");
  await open(page, json("cut.json", '{"format": "k4opt.study'));
  await expect(alert).toContainText("not JSON, or is cut short");
  await open(page, json("other.json", { format: "k4opt.study-results/2" }));
  await expect(alert).toContainText("this version of Studio reads k4opt.study-results/1");
  await shows(page, EXAMPLE, 0);
  await page.getByRole("button", { name: "Dismiss" }).click();
  await expect(alert).toHaveCount(0);
});

test("a file too large is refused before it is read", async ({ page }) => {
  await page.evaluate(() => {
    const file = new File(["{}"], "large.json");
    Object.defineProperty(file, "size", { value: 51 * 1024 ** 2 });
    file.text = () => Promise.reject(new Error("it was read"));
    const dropped = new Event("drop", { cancelable: true });
    Object.defineProperty(dropped, "dataTransfer", { value: { files: [file], types: ["Files"] } });
    window.dispatchEvent(dropped);
  });
  await expect(page.getByRole("alert")).toContainText("has 51 MB; Studio opens files up to 50 MB");
});

test("nothing of a private file leaves the page or stays in the browser", async ({
  page,
  context,
}) => {
  const secret = "wombat";
  const study = read("../tests/fixtures/synthetic.json");
  study.study.name = `γ-π⁰-ж-${secret}`; // letters no bundled font has been asked for yet
  const requests: string[] = [];
  await page.waitForLoadState("networkidle");
  context.on("request", (request) => requests.push(request.url()));
  await open(page, json(`${secret}.json`, study));
  await expect(page.getByRole("heading", { name: new RegExp(secret) })).toBeVisible();
  await row(page, 5).click();
  await page.getByRole("button", { name: "Outcome" }).click();
  await page.getByRole("button", { name: "Provenance" }).click();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: /Use the dark theme/ }).click();
  await page.waitForTimeout(500);
  expect(requests).toEqual([]); // none at all, not to the server of the page either

  const kept = await page.evaluate(async () => ({
    storage: { ...localStorage, ...sessionStorage },
    databases: (await indexedDB.databases()).length,
    caches: (await caches.keys()).length,
    cookies: document.cookie,
    title: document.title,
    state: history.state,
    entries: history.length,
  }));
  expect(kept).toMatchObject({ databases: 0, caches: 0, cookies: "", title: "k4Opt Studio" });
  expect(kept.storage).toEqual({ "k4opt-studio-theme": "dark" });
  expect(JSON.stringify(kept) + page.url()).not.toContain(secret);

  // and the page could not send it if it tried
  problems.length = 0;
  const sent = await page.evaluate(() =>
    fetch("./?probe").then(
      () => true,
      () => false,
    ),
  );
  expect([sent, requests]).toEqual([false, []]);
  expect(problems.join()).toContain("Content Security Policy");
  problems.length = 0;

  await page.getByRole("button", { name: "Show the example" }).click();
  await expect(points(page).first()).toBeVisible();
  expect(await page.content()).not.toContain(secret); // nothing of it stays on the page
});

test("the figure fills the screen, and is downloaded as an image", async ({ page }) => {
  const width = async () => (await page.locator(".plot").boundingBox())?.width ?? 0;
  const before = await width();
  await page.getByRole("button", { name: "Full screen" }).click();
  await expect.poll(width).toBeGreaterThan(before + 200);
  const drawn = page.locator(".plot .main-svg").first(); // redrawn a moment after
  await expect.poll(async () => (await drawn.boundingBox())?.width).toBe(await width());
  await points(page).nth(1).click({ force: true });
  await page.getByRole("button", { name: "Leave full screen" }).click();
  await expect.poll(width).toBe(before);
  await shows(page, EXAMPLE, 1);
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: "Download as PNG" }).click(),
  ]);
  expect(download.suggestedFilename()).toBe("k4opt-Trade-off.png");
});

test("a narrow window shows everything without scrolling sideways", async ({ page }) => {
  await page.setViewportSize({ width: 400, height: 800 });
  await page.reload(); // as it opens on a phone: the table right below the figure
  await expect(points(page).first()).toBeVisible();
  await expect(inspector(page)).toContainText("Trial 0");
  await expect(inspector(page)).not.toContainText("Objectives");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(400);
  const plot = page.locator(".plot .main-svg").first();
  await expect.poll(async () => (await plot.boundingBox())?.width).toBe(400);
  await row(page, 1).click();
  await page.getByRole("button", { name: "Trial details" }).click();
  await shows(page, EXAMPLE, 1);
});

test("the panels are resized by dragging and by keyboard, and stay so for another study", async ({
  page,
}) => {
  const width = async () => Math.round((await inspector(page).boundingBox())?.width ?? 0);
  const table = page.getByRole("region", { name: "Trials" });
  const height = async () => Math.round((await table.boundingBox())?.height ?? 0);
  const [initialWidth, initialHeight] = [await width(), await height()];
  const side = page.getByRole("separator", { name: "Width of the selected trial" });
  const box = await side.boundingBox();
  if (!box) throw new Error("no edge");
  await page.mouse.move(box.x + 4, 500);
  await page.mouse.down();
  await page.mouse.move(box.x - 96, 500, { steps: 4 });
  await page.mouse.up();
  expect(Math.abs((await width()) - initialWidth - 100)).toBeLessThan(8);
  const dragged = await width();
  // the plot takes what is left
  const plot = page.locator(".plot");
  const drawn = page.locator(".plot .main-svg").first();
  const widthOf = async (part: Locator) => Math.round((await part.boundingBox())?.width ?? 0);
  await expect.poll(async () => (await widthOf(drawn)) - (await widthOf(plot))).toBe(0);

  await page.getByRole("separator", { name: "Height of the table" }).focus();
  for (let i = 0; i < 4; i += 1) await page.keyboard.press("ArrowUp");
  expect(await height()).toBe(initialHeight + 4 * 24);

  await open(page, SYNTHETIC);
  await expect(page.locator(".no-figure")).toBeVisible();
  expect(await width()).toBe(dragged);
  await side.dblclick();
  expect(await width()).toBe(initialWidth);
});

test("the study's and the trial's details make room, and come back", async ({ page }) => {
  const plot = page.locator(".plot");
  const before = await plot.boundingBox();
  await page.getByRole("button", { name: "Study details" }).click();
  await expect(page.getByText("Detector", { exact: true })).toHaveCount(0);
  await expect(page.getByText("2 trials: 2 feasible")).toBeVisible();
  await page.getByRole("button", { name: "Trial details" }).click();
  const after = await plot.boundingBox();
  expect(after?.width).toBeGreaterThan((before?.width ?? 0) + 250);
  expect(after?.height).toBeGreaterThan((before?.height ?? 0) + 60);
  await page.getByRole("button", { name: "Trial details" }).click();
  await shows(page, EXAMPLE, 0);
});

test("a record is named in short and copied whole", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const { id } = read("../src/examples/quickstart.json").trials[0].record;
  await expect(inspector(page).getByText(`${id.slice(0, 8)}…`)).toBeVisible();
  await page.getByRole("button", { name: "Copy the record's id" }).click();
  await expect(page.getByRole("button", { name: "record's id copied" })).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(id);
});

test("the logo leads back to the start of Studio", async ({ page }) => {
  await open(page, SYNTHETIC);
  await expect(page.locator(".plot")).toHaveCount(0);
  await page.getByRole("button", { name: "k4Opt Studio" }).click();
  await shows(page, EXAMPLE, 0);
});

test("a small laptop leaves the figure room, with the study's details a click away", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.reload();
  await expect(points(page).first()).toBeVisible();
  const height = async () => (await page.locator(".plot .nsewdrag").boundingBox())?.height ?? 0;
  await expect.poll(height).toBeGreaterThan(250);
  await page.getByRole("button", { name: "Study details" }).click();
  await expect(page.getByText("CLD_o2_v09")).toBeVisible();
  await expect.poll(height).toBeGreaterThan(150);
});

test("a phone opens at the top, and choosing a point does not move the page", async ({ page }) => {
  await page.setViewportSize({ width: 400, height: 800 });
  await page.reload();
  await expect(points(page).first()).toBeVisible();
  await page.waitForTimeout(200);
  expect(await page.evaluate(() => window.scrollY)).toBe(0);
  await page.evaluate(() => window.scrollTo(0, 150));
  await points(page).nth(1).click({ force: true });
  await expect(row(page, 1)).toHaveAttribute("aria-selected", "true");
  expect(await page.evaluate(() => window.scrollY)).toBe(150);
});

test("the selected row stays in view in a long table, clear of its heading", async ({ page }) => {
  const study = read("../tests/fixtures/synthetic.json");
  study.trials = Array.from({ length: 80 }, (_, number) => ({
    ...study.trials[number % 8],
    number,
  }));
  await open(page, json("long.json", study));
  await expect(row(page, 79)).toHaveCount(1);
  const inView = (trial: number) =>
    row(page, trial).evaluate((element) => {
      const { top, bottom } = element.getBoundingClientRect();
      const heading = element.closest("table")?.tHead?.getBoundingClientRect().bottom ?? 0;
      const end = element.closest("section")?.getBoundingClientRect().bottom ?? 0;
      return top >= heading - 1 && bottom <= end + 1;
    });
  await row(page, 0).click();
  await page.keyboard.press("End");
  await expect(row(page, 79)).toHaveAttribute("aria-selected", "true");
  expect(await inView(79)).toBe(true);
  for (let trial = 78; trial >= 40; trial -= 1) await page.keyboard.press("ArrowUp");
  await expect(row(page, 40)).toHaveAttribute("aria-selected", "true");
  expect(await inView(40)).toBe(true);
});
