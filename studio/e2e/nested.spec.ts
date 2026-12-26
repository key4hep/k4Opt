import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { expect, type Page, test } from "@playwright/test";

// A nested study of three levels (tests/fixtures/nested.json): a radius, for each of which a threshold
// is tuned, for each of which a size is.

const file = (path: string) => readFileSync(new URL(path, import.meta.url));
const read = (path: string) => JSON.parse(file(path).toString());
const study = read("../tests/fixtures/nested.json");
const { nested: expected } = read("../tests/expected.json").studies;
const quickstart = read("../tests/catalog.json").studies.find((entry: { name: string }) =>
  entry.name.startsWith("quickstart"),
);
const snapshotOf = (bytes: Buffer) => createHash("sha256").update(bytes).digest("hex");
const SNAPSHOT = snapshotOf(file("../tests/fixtures/nested.json"));
const TOP: string = study.study.id;
/** What k4opt says `trial` of the study the trials `path` lead to measured. */
const cellsHit = (path: number[], trial: number): string =>
  path.reduce((at, number) => at.trials[number].inner, expected).trials[trial].objectives[
    "Cells hit"
  ].text;
/** The id of the study the trials `path` lead to. */
const idOf = (...path: number[]): string =>
  path.reduce((at, number) => at.trials[number].inner, study).study.id;
const address = (path: number[], trial?: number, snapshot = SNAPSHOT) =>
  `./?study=${TOP}&snapshot=${snapshot.slice(0, 16)}${path.length > 0 ? `&inner=${idOf(...path)}` : ""}${
    trial === undefined ? "" : `&trial=${trial}`
  }`;

/** Publish the nested study, or `bytes` as another snapshot of it, beside the quickstart. Says what is
 * asked for. */
async function publish(page: Page, bytes = file("../tests/fixtures/nested.json")) {
  const sha256 = snapshotOf(bytes);
  const { title } = study.study.about;
  const entry = { ...quickstart, id: TOP, name: study.study.name, title, snapshot: { sha256 } };
  const published = { ...quickstart, published: "2026-12-01T12:00:00+00:00" };
  const catalog = {
    ...read("../tests/catalog.json"),
    studies: [{ ...entry, published: "2026-12-05T12:00:00+00:00" }, published],
  };
  const files: Record<string, Buffer> = {
    "catalog.json": Buffer.from(JSON.stringify(catalog)),
    "hub.json": file("../tests/hub.json"),
    [`studies/${TOP}/snapshots/${sha256.slice(0, 16)}.json`]: bytes,
    [`studies/${quickstart.id}/snapshots/${quickstart.snapshot.sha256.slice(0, 16)}.json`]: file(
      "../tests/fixtures/quickstart.json",
    ),
  };
  const asked: string[] = [];
  await page.route("**/data/**", (route) => {
    const path = new URL(route.request().url()).pathname.replace(/^.*\/data\//, "");
    asked.push(path);
    const body = files[path];
    return body
      ? route.fulfill({ body, contentType: "application/json" })
      : route.fulfill({ status: 404 });
  });
  return asked;
}

const problems: string[] = [];
test.beforeEach(({ page }) => {
  problems.length = 0;
  page.on("pageerror", (error) => problems.push(String(error)));
  page.on("console", (message) => message.type() === "error" && problems.push(message.text()));
});
test.afterEach(() => expect(problems).toEqual([]));

const row = (page: Page, trial: number) => page.locator(`tr[data-trial="${trial}"]`);
const inspector = (page: Page) => page.getByRole("complementary", { name: "Selected trial" });
const explore = (page: Page) =>
  page.getByRole("complementary").getByRole("button", { name: /^See the \d+ settings? tried$/ });
const crumbs = (page: Page) => page.getByRole("navigation", { name: "Levels of the study" });
const up = (page: Page) => crumbs(page).getByRole("button", { name: /^Back to trial/ });
const matches = (page: Page) => page.locator(".cuts > p");
const points = (page: Page) =>
  page.locator(".plot .scatterlayer .trace:not(.traceselected, [class*='-room']) .point");
const measured = (page: Page, name: string) =>
  inspector(page)
    .locator(".row", { has: page.getByText(name, { exact: true }) })
    .locator("strong");
const order = (page: Page) =>
  page
    .locator("tr[data-trial]")
    .evaluateAll((rows) => rows.map((each) => Number(each.getAttribute("data-trial"))));

/** The page is in the study that `path` leads to, with `trial` selected in every part of it. */
async function shows(page: Page, path: number[], trial: number) {
  await expect(page.locator("tr[aria-selected=true]")).toHaveCount(1);
  await expect(row(page, trial)).toHaveAttribute("aria-selected", "true");
  await expect(inspector(page).getByRole("heading", { level: 2 })).toHaveText(`Trial ${trial}`);
  await expect(crumbs(page)).toHaveCount(path.length > 0 ? 1 : 0);
  if (path.length > 0)
    await expect(crumbs(page).getByRole("listitem")).toHaveText([
      "nested",
      ...path.flatMap((number) => [`Trial ${number}`, "Settings tried"]),
    ]);
}
/** The address names the same. */
const isAt = (page: Page, path: number[], trial?: number) =>
  expect.poll(() => page.url().replace(/^.*\?/, "./?")).toBe(address(path, trial));

/** Show the results of the study opened last, as a click on Results does: a study opens on its map,
 * and one whose map is refused on its results. Unless `orAlert` is false, a file that is not opened
 * (said in an alert) leaves what is shown as it is. */
async function toResults(page: Page, orAlert = true) {
  const views = page.getByRole("group", { name: "What is shown of the study" });
  const opened = views.getByRole("button", { name: "Study", pressed: true });
  const done = orAlert ? opened.or(page.getByRole("alert")) : opened;
  await expect(done.or(page.locator(".refused")).first()).toBeVisible();
  if (await opened.isVisible()) await views.getByRole("button", { name: "Results" }).click();
}
async function openFile(page: Page, content: unknown, name = "nested.json") {
  if (!page.url().includes("local.html")) await page.goto("./local.html");
  await page.locator("input[type=file]").setInputFiles({
    name,
    mimeType: "application/json",
    buffer: Buffer.from(JSON.stringify(content)),
  });
  await toResults(page);
}
/** Keep the trials with a value of `quantity` between two ends. */
async function keep(page: Page, quantity: string, low: string, high: string) {
  await page.getByRole("button", { name: "Cut", exact: true }).click();
  const editor = page.getByRole("dialog", { name: "Cut" });
  await editor.getByLabel("Keep trials by").selectOption({ label: quantity });
  await editor.getByLabel(/^From/).fill(low);
  await editor.getByLabel(/^To/).fill(high);
  await editor.getByRole("button", { name: "Apply" }).click();
}

test("the trials 0 of two inner studies are two trials, each with its own values and link", async ({
  page,
}) => {
  await publish(page);
  await page.goto(address([], 0));
  await explore(page).click();
  await shows(page, [0], 1); // the one the optimization selected
  await isAt(page, [0], 1);
  await expect(crumbs(page)).toContainText("Barrel radius 200 mm");
  await row(page, 0).click();
  await isAt(page, [0], 0);
  await expect(measured(page, "Cells hit")).toHaveText(cellsHit([0], 0));
  await row(page, 1).click();
  const mark = points(page).first(); // the marks: trial 0, then the front, on top
  // Plotly's click is on what it last found under the pointer, which it looks for as that moves
  await expect(async () => {
    await page.mouse.move(700, 20);
    await mark.hover({ force: true });
    await expect(row(page, 0)).toHaveAttribute("data-hovered", "true", { timeout: 300 });
  }).toPass();
  await mark.click({ force: true });
  await shows(page, [0], 0);

  await up(page).click();
  await row(page, 1).click();
  await explore(page).click();
  await shows(page, [1], 0);
  await isAt(page, [1], 0);
  await expect(crumbs(page)).toContainText("Barrel radius 300 mm");
  await expect(measured(page, "Cells hit")).toHaveText(cellsHit([1], 0));
  await page.reload();
  await shows(page, [1], 0);
  await expect(measured(page, "Cells hit")).toHaveText(cellsHit([1], 0));
});

test("a plot left while the pointer is on the selected trial looks for no mark any more", async ({
  page,
}) => {
  await page.clock.install({ time: new Date("2026-12-05T12:00:00Z") });
  await publish(page);
  await page.goto(address([0], 0));
  await shows(page, [0], 0);
  const outline = page.locator(".plot .traceselected .point");
  await expect(outline).toHaveCount(1);
  await page.clock.pauseAt(new Date("2026-12-05T13:00:00Z"));
  const { x, y, width, height } = (await outline.boundingBox()) as DOMRect;
  // Plotly looks at once for the first move, and 50 ms later for one that follows within them
  await page.mouse.move(x + 40, y + height / 2);
  await page.mouse.move(x + width / 2, y + height / 2);
  await page.clock.runFor(50);
  await up(page).click();
  await expect(row(page, 1)).toBeVisible();
  await page.clock.runFor(1000);
});

test("a plot left as it is first drawn is not finished any more", async ({ page }) => {
  await publish(page);
  // before Plotly is told that its drawing is done, as a key pressed at that moment can be
  await page.addInitScript(() => {
    const left = new MutationObserver(() => {
      if (!document.querySelector(".plot .main-svg")) return;
      left.disconnect();
      for (const button of document.querySelectorAll("button"))
        if (/^See the \d+ settings? tried$/.test(button.textContent ?? "")) button.click();
    });
    left.observe(document, { childList: true, subtree: true });
  });
  await page.goto(address([], 1));
  await shows(page, [1], 0);
  await expect(page.locator(".plot .main-svg").first()).toBeVisible();
});

test("what the optimization selected stays so, and its two measurements apart", async ({
  page,
}) => {
  await publish(page);
  await page.goto(address([], 0));
  await expect(measured(page, "Cells hit")).toHaveText(cellsHit([], 0));
  await expect(measured(page, "Cells hit, when chosen")).toHaveText(cellsHit([0], 1));
  await explore(page).click();
  const role = inspector(page).locator(".role");
  await expect(role).toContainText("Chosen as the best settings for trial 0");
  await expect(measured(page, "Cells hit")).toHaveText(cellsHit([0], 1));
  await expect(measured(page, "Cells hit, on independent events")).toHaveText(cellsHit([], 0));
  await expect(row(page, 1)).toContainText("used for trial 0");

  await row(page, 0).click(); // looked at, not selected by the optimization
  await expect(role).toContainText("not used: trial 1 here was chosen as the best");
  await expect(row(page, 1)).toContainText("used for trial 0");
  await expect(row(page, 0)).not.toContainText("used for");
  await up(page).click();
  await shows(page, [], 0);
  await expect(inspector(page)).toContainText("The best (trial 1 of them) is used here");
  await expect(measured(page, "Cells hit")).toHaveText(cellsHit([], 0));

  await explore(page).click(); // back to the one looked at last
  await shows(page, [0], 0);
  await role.getByRole("button", { name: "Show trial 1" }).click();
  await shows(page, [0], 1);
  await isAt(page, [0], 1);
});

test("each level is found as it was left, also with its trial filtered out", async ({ page }) => {
  await publish(page);
  await page.goto(address([], 1));
  await page.getByLabel("Horizontal axis").selectOption({ label: "Barrel radius [mm]" });
  await page.getByLabel("Color").selectOption({ label: "by Cells hit" });
  await page.getByRole("button", { name: /^no result/ }).click();
  await keep(page, "Barrel radius", "", "250");
  await page.getByLabel("Show excluded trials").uncheck();
  await page.locator("th button", { hasText: "Barrel radius" }).click();
  await page.locator("th button", { hasText: "Barrel radius" }).click();
  const asLeft = async () => {
    await expect(matches(page)).toHaveText("1 of 3 trials match");
    expect(await order(page)).toEqual([0]);
    await expect(inspector(page)).toContainText("Does not match the filter.");
    await expect(inspector(page).getByRole("heading", { level: 2 })).toHaveText("Trial 1");
    await expect(page.locator(".plot .traceselected .point")).toHaveCount(1);
    await expect(page.getByRole("list", { name: "Cuts" })).toContainText("Barrel radius ≤ 250 mm");
    await expect(page.getByRole("button", { name: /^no result/ })).toHaveAttribute(
      "aria-pressed",
      "false",
    );
    await expect(page.getByLabel("Horizontal axis")).toHaveValue("parameter:radius");
    await expect(page.getByLabel("Color")).toHaveValue(/ecal_barrel.mean_hit_cells$/);
    await expect(page.getByLabel("Show excluded trials")).not.toBeChecked();
    await expect(page.locator("th", { hasText: "Barrel radius" })).toHaveAttribute(
      "aria-sort",
      "descending",
    );
  };
  await asLeft();

  await explore(page).click();
  await expect(matches(page)).toHaveText("All 2 trials"); // no cut of the level above
  await expect(page.getByLabel("Color")).toHaveValue("");
  await page.getByRole("tab", { name: "Parallel coordinates" }).click();
  await keep(page, "Cells hit", "25", "");
  await expect(matches(page)).toHaveText("1 of 2 trials match");
  await expect(inspector(page)).toContainText("Does not match the filter.");
  await up(page).click();
  await asLeft();
  await expect(page.getByRole("tab", { name: "Scatter" })).toHaveAttribute("aria-selected", "true");

  for (const way of ["explore", "forward"]) {
    if (way === "explore") await explore(page).click();
    else {
      await page.goBack();
      await asLeft();
      await page.goForward();
    }
    await expect(matches(page)).toHaveText("1 of 2 trials match");
    await expect(page.locator(".parallel")).toBeVisible();
    await expect(page.locator(".lines [data-kind=selected]")).toHaveAttribute("data-trial", "0");
  }

  // another geometry, whose trials and quantities are called the same, starts whole
  await up(page).click();
  await page.getByRole("button", { name: "Clear" }).click();
  await row(page, 0).click();
  await explore(page).click();
  await expect(matches(page)).toHaveText("All 2 trials");
});

test("every level below is reached and left, by one step or by several", async ({ page }) => {
  await publish(page);
  await page.goto(address([], 1));
  await explore(page).click();
  await shows(page, [1], 0);
  await keep(page, "Hit threshold", "1", "");
  await explore(page).click();
  await shows(page, [1, 0], 1);
  await isAt(page, [1, 0], 1);
  await expect(crumbs(page)).toContainText("Barrel radius 300 mm, Hit threshold 0.5");
  await expect(explore(page)).toHaveCount(0); // nothing is tuned for it
  await expect(page.getByRole("tab")).toHaveCount(0); // two quantities: the marks alone
  await expect(points(page)).toHaveCount(2);
  await up(page).click();
  await shows(page, [1], 0);
  await expect(matches(page)).toHaveText("1 of 2 trials match");
  await explore(page).click();
  await crumbs(page).getByRole("button", { name: "Trial 1" }).click();
  await shows(page, [], 1);
  await isAt(page, [], 1);
  await page.goBack();
  await shows(page, [1, 0], 1);
  await crumbs(page).getByRole("button", { name: "nested" }).click();
  await shows(page, [], 1);
});

test("a link to an inner trial opens it, below any path, and Back and Forward ask for nothing", async ({
  page,
}) => {
  const asked = await publish(page);
  const below = "/k4Opt/studio/"; // as a server has it that serves Studio there
  await page.route(`**${below}**`, async (route) => {
    const url = route.request().url();
    if (url.includes("/data/")) return route.fallback();
    return route.fulfill({ response: await route.fetch({ url: url.replace(below, "/") }) });
  });
  await page.goto(`.${below}${address([1, 0], 0).slice(2)}`);
  await shows(page, [1, 0], 0);
  await page.reload();
  await shows(page, [1, 0], 0);
  const snapshot = `studies/${TOP}/snapshots/${SNAPSHOT.slice(0, 16)}.json`;
  const ofResults = asked.filter((path) => path !== "hub.json");
  expect(ofResults).toEqual(["catalog.json", snapshot, "catalog.json", snapshot]);
  asked.length = 0;

  const before = await page.evaluate(() => history.length);
  await up(page).click(); // with nothing of Studio before it in the history
  await shows(page, [1], 0);
  await isAt(page, [1], 0);
  await row(page, 1).click(); // replaces the entry
  await up(page).click();
  await shows(page, [], 1);
  await isAt(page, [], 1);
  expect(await page.evaluate(() => history.length)).toBe(before + 2);
  await page.goBack();
  await shows(page, [1], 1);
  await page.goBack();
  await shows(page, [1, 0], 0);
  await page.goForward();
  await page.goForward();
  await shows(page, [], 1);
  await isAt(page, [], 1);
  expect(asked).toEqual([]);
  expect(page.url()).toContain(below);
});

test("a link without a trial starts at the one selected, and Back finds the trial left", async ({
  page,
}) => {
  await publish(page);
  await page.goto(address([0]));
  await shows(page, [0], 1);
  await page.goto(`./?study=${TOP}`); // on its map
  await toResults(page);
  await shows(page, [], 1); // on the front
  await isAt(page, [], 1); // its results name the trial they show
  await explore(page).click();
  await up(page).click();
  await row(page, 2).click();
  await page.goBack();
  await page.goBack();
  await shows(page, [], 1);
});

test("a link to what is not there shows nothing in its place", async ({ page }) => {
  await publish(page);
  const alert = page.getByRole("alert");
  await page.goto(address([1], 9));
  await expect(alert).toContainText("the tuning of trial 1 has no trial 9");
  await expect(page.locator("tr[aria-selected=true]")).toHaveCount(0);
  await expect(crumbs(page)).toContainText("Trial 1");
  await row(page, 0).click();
  await isAt(page, [1], 0);

  const foreign = address([], 0).replace(
    "&trial",
    "&inner=c0d5f75f-99ce-40cc-8321-865439728624&trial",
  );
  for (const [link, said] of [
    [foreign, "the study holds no inner study c0d5f75f-99ce-40cc-8321-865439728624"],
    [address([1], 0).replace(/inner=[^&]+/, "inner=../../x"), "the address names no study"],
    [`${address([1], 0)}&inner=${idOf(0)}`, "the address names no study"],
    [address([1], 0, "0".repeat(64)), "the publication holds no such study"],
  ] as const) {
    await page.goto(link);
    await expect(alert).toContainText(said);
    await expect(page.locator("main.study")).toHaveCount(0);
    await expect(page.locator(".start")).toBeVisible();
  }
  await page.getByRole("link", { name: "All studies" }).click();
  await page.getByRole("link", { name: study.study.about.title }).click();
  await toResults(page);
  await shows(page, [], 1);
  await expect(alert).toHaveCount(0);
  problems.length = 0; // the browser's own words on the 404
});

test("a file of two studies with one id is refused, not guessed at", async ({ page }) => {
  const twice = structuredClone(study);
  const [first, second] = twice.trials[0].inner.trials;
  second.inner.study.id = first.inner.study.id;
  second.selected.study = first.inner.study.id;
  const bytes = Buffer.from(JSON.stringify(twice));
  await publish(page, bytes);
  await page.goto(address([0, 0], 0, snapshotOf(bytes)));
  await expect(page.getByRole("alert")).toContainText("two of its studies have the id");
  await expect(page.locator("main.study")).toHaveCount(0);
});

test("Back and Forward while another study is on its way show what the address names", async ({
  page,
}) => {
  await publish(page);
  await page.goto(address([], 1));
  await explore(page).click();
  await shows(page, [1], 0);
  await page.locator(".chooser").click();
  await page.locator(".menu").getByRole("link", { name: quickstart.title }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(quickstart.title);
  let release = () => {};
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route(`**/${TOP}/**`, async (route) => {
    await held;
    await route.fallback().catch(() => {}); // broken off by then
  });
  await page.goBack(); // to the inner study, whose file is asked for again
  await expect(page.getByRole("status")).toContainText("Loading the study");
  const asked: string[] = [];
  page.on("request", (request) => asked.push(request.url()));
  await page.goForward(); // this one is still here
  await expect(page.getByRole("status")).toHaveCount(0);
  release();
  await page.waitForTimeout(300);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(quickstart.title);
  expect(page.url()).toContain(quickstart.id);
  expect(asked).toEqual([]);

  await page.evaluate(() => {
    history.back(); // twice at once
    history.back();
  });
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(study.study.about.title);
  await expect.poll(() => new URL(page.url()).searchParams.get("inner")).toBeNull();
  await shows(page, [], 1);
});

test("a private file is gone through without a trace, and the next one starts whole", async ({
  page,
}) => {
  await page.goto("./local.html");
  await page.waitForLoadState("networkidle");
  const state = () =>
    page.evaluate(() => [
      location.href,
      history.length,
      history.state,
      JSON.stringify([localStorage, sessionStorage]),
      document.cookie,
    ]);
  await openFile(page, study);
  await shows(page, [], 1);
  const [before, asked] = [await state(), [] as string[]];
  page.on("request", (request) => asked.push(request.url()));
  await keep(page, "Barrel radius", "", "250");
  await explore(page).click();
  await shows(page, [1], 0);
  await keep(page, "Cells hit", "25", "");
  await row(page, 1).click();
  await explore(page).click();
  await shows(page, [1, 1], 0);
  await up(page).click();
  await expect(matches(page)).toHaveText("1 of 2 trials match");
  await up(page).click();
  await shows(page, [], 1);
  await expect(matches(page)).toHaveText("1 of 3 trials match");
  expect(await state()).toEqual(before);
  expect(asked).toEqual([]);

  const again = structuredClone(study); // the same ids, another measurement
  again.trials[1].inner.trials[0].assessment.objectives[0].value = 12;
  await explore(page).click();
  await page.getByRole("tab", { name: "Parallel coordinates" }).click();
  await openFile(page, again);
  await shows(page, [], 1);
  await expect(page.locator(".parallel")).toBeVisible(); // the view alone stays, as between studies
  await expect(matches(page)).toHaveText("All 3 trials");
  await explore(page).click();
  await shows(page, [1], 0); // not trial 1, looked at last in the file before
  await expect(matches(page)).toHaveText("All 2 trials");
  await expect(measured(page, "Cells hit")).toHaveText(/^12 ± /);
  expect(asked).toEqual([]);
});

test("the way in and out needs no mouse, no open details and no wide window", async ({ page }) => {
  await publish(page);
  await page.goto(address([], 1));
  await explore(page).focus();
  await page.keyboard.press("Enter");
  await shows(page, [1], 0);
  await expect(crumbs(page).locator("[aria-current=page]")).toBeFocused();
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.press("Shift+Tab");
  await expect(up(page)).toBeFocused();
  await page.keyboard.press("Enter");
  await shows(page, [], 1);
  await expect(explore(page)).toBeFocused();

  const width = async () => (await inspector(page).boundingBox())?.width;
  await page.getByRole("button", { name: "Trial details" }).click();
  expect(await width()).toBe(44);
  await expect(explore(page)).toBeInViewport({ ratio: 1 });
  await explore(page).click();
  await expect(crumbs(page)).toBeVisible();
  expect(await width()).toBe(44); // as it was

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(address([], 1));
  await expect(explore(page)).toHaveText("See the 2 settings tried");
  await explore(page).click();
  await expect(crumbs(page)).toBeInViewport();
  await expect(crumbs(page)).toContainText("Barrel radius 300 mm");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  await up(page).click();
  await expect(explore(page)).toBeFocused();
  await expect(explore(page)).toBeInViewport();
});

test("settings chosen by what the trial has no objective of are compared with nothing", async ({
  page,
}) => {
  const apart = structuredClone(study);
  apart.study.optimization.objectives.shift(); // Cells hit, by which the settings are chosen
  for (const { assessment } of apart.trials) assessment?.objectives.shift();
  await openFile(page, apart);
  await row(page, 0).click();
  await expect(measured(page, "Cells hit")).toHaveCount(0);
  await expect(measured(page, "Cells hit, when chosen")).toHaveText(cellsHit([0], 1));
  await expect(inspector(page)).toContainText("Cells hit, which is not an objective of this trial");
  await expect(inspector(page)).not.toContainText("can differ");
  await explore(page).click();
  await shows(page, [0], 1);
  const role = inspector(page).locator(".role"); // its own settings, below, are comparable
  await expect(role).toContainText("not an objective of trial 0");
  await expect(role).not.toContainText("independent events");
  await expect(role).not.toContainText("can differ");
});

test("a search that was interrupted or found nothing says so", async ({ page }) => {
  const stopped = structuredClone(study);
  const running = {
    ...{ status: "running", outcome: "running", pareto: false, assessment: null, record: null },
    ...{ elapsed_seconds: null, message: null, tasks: {}, selected: null },
  };
  const [first, second] = stopped.trials;
  Object.assign(first, running, { inner: null });
  Object.assign(second, running);
  second.inner.trials = [];
  second.inner.outcomes = {};
  await openFile(page, stopped);
  await expect(inspector(page)).toContainText("No settings are recorded as tried for this trial.");
  await expect(explore(page)).toHaveCount(0);

  await row(page, 1).click();
  await expect(inspector(page)).toContainText("0 settings tried so far.");
  await explore(page).click();
  await expect(inspector(page)).toContainText("No trial of this study is recorded yet.");
  await expect(matches(page)).toHaveText("All 0 trials");
  await expect(page.getByText("No trial has values on these axes yet")).toBeVisible();
  await up(page).click();

  await row(page, 2).click(); // unscored
  await expect(inspector(page)).toContainText("none of them feasible");
  await explore(page).click();
  await expect(inspector(page).locator(".role")).toContainText("None of its settings is feasible");
  await explore(page).click();
  await shows(page, [2, 0], 0);
  await expect(inspector(page)).toContainText("violated");
});

test("the settings tried are a click away in the table, for any trial", async ({ page }) => {
  await publish(page);
  await page.goto(address([], 1));
  await expect(
    page.getByText(/^For each trial, several settings of Cluster size and Hit threshold/),
  ).toBeVisible();
  await page.getByRole("button", { name: "See the 2 settings tried for trial 0" }).click();
  await shows(page, [0], 1);
  await expect(page.getByText(/^For each trial, several settings/)).toHaveCount(0);
  await page.goBack(); // to the trial they were tried for, not the one selected before
  await shows(page, [], 0);
  await isAt(page, [], 0);

  await page.locator(".chooser").click(); // of a study that tunes nothing, none of it is said
  await page.locator(".menu").getByRole("link", { name: quickstart.title }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(quickstart.title);
  await expect(page.locator("tr[data-trial]")).toHaveCount(2);
  await expect(page.getByText(/settings/i)).toHaveCount(0);
});

test("the settings opened while another study is on its way are those of the trial gone back to", async ({
  page,
}) => {
  await publish(page);
  await page.goto(address([], 1));
  await page.route(`**/${quickstart.id}/**`, () => {}); // never answered
  await page.locator(".chooser").click();
  await page.locator(".menu").getByRole("link", { name: quickstart.title }).click();
  await expect(page.getByRole("status")).toContainText("Loading the study");
  await page.getByRole("button", { name: /tried for trial 0$/ }).press("Enter");
  await shows(page, [0], 1);
  await isAt(page, [0], 1);
  await expect(page.getByRole("status")).toHaveCount(0);
  await page.goBack();
  await shows(page, [], 0);
  await isAt(page, [], 0);
});

test("a long table that scrolls leaves the keyboard on the settings of a trial still drawn", async ({
  page,
}) => {
  const long = structuredClone(study);
  const [plain, nested] = long.trials;
  long.trials = Array.from({ length: 300 }, (_, number) =>
    number === 40 ? nested : { ...plain, number, inner: null, selected: null },
  );
  nested.number = 40;
  const { inner } = nested;
  Object.assign(inner.study.scope, { parent: { study: TOP, trial: 40 }, path: [40] });
  for (const each of inner.trials) each.inner.study.scope.path = [40, each.number];
  await openFile(page, long);
  const table = page.getByRole("region", { name: "Trials" });
  await table.evaluate((view) => view.scrollTo(0, 30 * 32));
  const tried = page.getByRole("button", { name: /tried for trial 40$/ });
  await tried.focus();
  await table.evaluate((view) => view.scrollTo(0, 60 * 32));
  await expect(row(page, 0)).toHaveCount(0); // other rows are drawn
  await expect(tried).toBeFocused();
  await table.evaluate((view) => view.scrollTo(0, 250 * 32));
  await expect(tried).toHaveCount(0);
  await expect(table).toBeFocused();
});

test("an image of an inner study says which one it is", async ({ page }) => {
  await openFile(page, study);
  /** How much higher the image is than the plot. */
  const beyond = async () => {
    const [download] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("button", { name: "Download as PNG" }).click(),
    ]);
    const height = readFileSync(await download.path()).readUInt32BE(20) / 2;
    return Math.round(height - ((await page.locator(".plot").boundingBox())?.height ?? 0));
  };
  await explore(page).click();
  await expect(points(page)).toHaveCount(2);
  const within = await beyond();
  await openFile(page, study.trials[1].inner); // the same one, as a file of its own
  await expect(crumbs(page)).toHaveCount(0);
  await expect(points(page)).toHaveCount(2);
  expect(within - (await beyond())).toBe(16); // a line more below the plot
});

test("the map and its heading are of the whole study, also from within the settings of a trial", async ({
  page,
}) => {
  await publish(page);
  await page.goto(address([1], 0));
  await expect(crumbs(page)).toContainText("Trial 1");
  const views = page.getByRole("group", { name: "What is shown of the study" });
  await views.getByRole("button", { name: "Study" }).click();
  await expect(page.locator(".overview .summary")).toHaveText("3 trials: 2 feasible, 1 unscored");
  await expect(page.locator(".map [data-key='geometry']")).toBeVisible();
  await views.getByRole("button", { name: "Results" }).click();
  await expect(crumbs(page)).toContainText("Trial 1"); // where the reader was
  await isAt(page, [1], 0);
});

test("a study left with no trial selected has none on the way back", async ({ page }) => {
  await publish(page);
  await page.goto(`${address([], 1)}&view=results`);
  await explore(page).click();
  const chosen = page.locator("tr[aria-selected=true]");
  await expect(chosen).toHaveCount(1);
  const number = Number(await chosen.getAttribute("data-trial"));
  await row(page, number).click();
  await expect(chosen).toHaveCount(0);
  expect(page.url()).not.toContain("trial=");
  await up(page).click();
  await expect(row(page, 1)).toHaveAttribute("aria-selected", "true");
  await explore(page).click();
  await expect(up(page)).toBeVisible();
  await expect(chosen).toHaveCount(0);
  // the arrow keys go on from the row that was left
  await row(page, 0).click();
  await page.keyboard.press("Enter");
  await expect(chosen).toHaveCount(0);
  await page.keyboard.press("ArrowDown");
  await expect(row(page, 1)).toHaveAttribute("aria-selected", "true");
});

test("Back, Forward and a reload find an entry with no trial selected as it was", async ({
  page,
}) => {
  await publish(page);
  const chosen = page.locator("tr[aria-selected=true]");
  await page.goto(address([0]));
  await shows(page, [0], 1);
  await row(page, 1).click(); // the address, which names no trial, stays as it is
  await expect(chosen).toHaveCount(0);
  await up(page).click();
  await shows(page, [], 0);
  await explore(page).click();
  await expect(up(page)).toBeVisible();
  await expect(chosen).toHaveCount(0);
  await row(page, 1).click();
  await shows(page, [0], 1);
  await page.goBack();
  await shows(page, [], 0);
  await page.goBack();
  await expect(up(page)).toBeVisible();
  await expect(chosen).toHaveCount(0);
  await isAt(page, [0]);
  await page.reload();
  await expect(up(page)).toBeVisible();
  await expect(page.locator("tr[data-trial]")).toHaveCount(2);
  await expect(chosen).toHaveCount(0);
  await page.goForward();
  await page.goForward();
  await shows(page, [0], 1);
});

test("the settings tried for each trial are drawn behind the trials when asked for", async ({
  page,
}) => {
  await openFile(page, study);
  const figure = page.getByRole("region", { name: "Figure" });
  const button = figure.getByRole("button", { name: "Settings tried" });
  const before = await points(page).count();
  await expect(button).toHaveAttribute("aria-pressed", "false");
  await button.click();
  await expect(button).toHaveAttribute("aria-pressed", "true");
  // the axes they have values on: what they were chosen by, against what the study searches
  await expect(figure.getByLabel("Vertical axis")).toHaveValue(/^objective:.*mean_hit_cells$/);
  await expect(figure.getByLabel("Horizontal axis")).toHaveValue("parameter:radius");
  await expect.poll(() => points(page).count()).toBeGreaterThan(before);
  await expect(figure.getByText(/^Small marks: the settings tried/)).toBeVisible();
  await button.click();
  await expect(figure.getByText(/^Small marks/)).toHaveCount(0);
  // a study that tunes nothing for its trials has no such button
  await explore(page).click();
  await explore(page).click();
  await expect(crumbs(page)).toBeVisible();
  await expect(button).toHaveCount(0);
});
