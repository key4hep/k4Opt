import { readFileSync } from "node:fs";
import { expect, type Locator, type Page, test } from "@playwright/test";

const file = (path: string) => readFileSync(new URL(path, import.meta.url));
const read = (path: string) => JSON.parse(file(path).toString());
const expected = read("../tests/expected.json").studies;
const catalog = read("../tests/catalog.json");
const EXAMPLE = "quickstart";
const SYNTHETIC = new URL("../tests/fixtures/synthetic.json", import.meta.url).pathname;
const [quickstart, synthetic] = catalog.studies.map(
  (entry: { id: string; snapshot: { sha256: string } }) => ({
    id: entry.id,
    snapshot: entry.snapshot.sha256.slice(0, 16),
  }),
);
const address = ({ id, snapshot }: { id: string; snapshot: string }, trial?: number) =>
  `./?study=${id}&snapshot=${snapshot}${trial === undefined ? "" : `&trial=${trial}`}`;

/** Answer for the server that passes on the publication: the one of tests/catalog.json. */
async function publish(page: Page) {
  const files: Record<string, Buffer> = {
    "catalog.json": file("../tests/catalog.json"),
    [`studies/${quickstart.id}/snapshots/${quickstart.snapshot}.json`]: file(
      "../tests/fixtures/quickstart.json",
    ),
    [`studies/${synthetic.id}/snapshots/${synthetic.snapshot}.json`]: file(SYNTHETIC),
  };
  await page.route("**/data/**", (route) => {
    const body = files[new URL(route.request().url()).pathname.replace(/^.*\/data\//, "")];
    return body
      ? route.fulfill({ body, contentType: "application/json" })
      : route.fulfill({ status: 404 });
  });
}

const problems: string[] = [];
test.beforeEach(async ({ page }) => {
  problems.length = 0;
  page.on("pageerror", (error) => problems.push(String(error)));
  page.on("console", (message) => message.type() === "error" && problems.push(message.text()));
  await publish(page);
  await page.goto(address(quickstart));
  await expect(points(page).first()).toBeVisible();
});
test.afterEach(() => expect(problems).toEqual([]));

/** The trials drawn: the marks of the figure's own traces, not the outline of the selected one. */
const points = (page: Page) =>
  page.locator(".plot .scatterlayer .trace:not(.traceselected) .point");
const row = (page: Page, trial: number) => page.locator(`tr[data-trial="${trial}"]`);
const inspector = (page: Page) => page.getByRole("complementary", { name: "Selected trial" });
/** Open a file on the page for the reader's own. */
async function open(page: Page, chosen: Parameters<Locator["setInputFiles"]>[0]) {
  if (!page.url().includes("local.html")) await page.goto("./local.html");
  await page.locator("input[type=file]").setInputFiles(chosen);
}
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
    const chosen = document.querySelector(".plot .traceselected .point") ?? undefined;
    const marks = [...document.querySelectorAll(".plot .trace:not(.traceselected) .point")];
    return { outline: at(chosen), marks: marks.map(at) };
  });

/** Choose a published study by its name. */
async function choose(page: Page, name: string) {
  await page.locator(".chooser").click();
  await page.locator(".menu").getByRole("button", { name }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(name);
}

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
    await expect(panel.locator(".row strong").getByText(text, { exact: true })).toBeVisible();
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
  const across = page.getByLabel("Horizontal axis");
  const first = await across.inputValue();
  await across.selectOption("parameter:ecal_cell_size");
  await expect(page.getByLabel("Vertical axis")).toHaveValue(/fired_cells/);
  await across.selectOption(first);
  await expect.poll(ticks).toEqual(whole);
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
  expect(download.suggestedFilename()).toBe("Fired-cells-Angular-residual.png");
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

  await choose(page, "trade");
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
  expect(after?.height).toBeGreaterThan((before?.height ?? 0) + 40);
  await page.getByRole("button", { name: "Trial details" }).click();
  await shows(page, EXAMPLE, 0);
});

test("a record is named in short and copied whole", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const { id } = read("../tests/fixtures/quickstart.json").trials[0].record;
  await expect(inspector(page).getByText(`${id.slice(0, 8)}…`)).toBeVisible();
  await page.getByRole("button", { name: "Copy the record's id" }).click();
  await expect(page.getByRole("button", { name: "record's id copied" })).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(id);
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
  await expect(page.locator(".facts").getByText("CLD_o2_v09")).toBeVisible();
  await expect.poll(height).toBeGreaterThan(150);
});

test("a phone opens at the top, and choosing a point does not move the page", async ({ page }) => {
  await page.setViewportSize({ width: 400, height: 800 });
  await page.reload();
  await expect(points(page).first()).toBeVisible();
  await page.waitForTimeout(200);
  expect(await page.evaluate(() => window.scrollY)).toBe(0);
  await page.evaluate(() => window.scrollTo(0, 100));
  await points(page).nth(1).click({ force: true });
  await expect(row(page, 1)).toHaveAttribute("aria-selected", "true");
  expect(await page.evaluate(() => window.scrollY)).toBe(100);
});

/** Where the footer begins, which the panels scroll behind. */
const footer = async (page: Page) =>
  (await page.getByRole("contentinfo").boundingBox())?.y ?? Number.NaN;

test("the selected row stays in view in a long table, clear of its heading and the footer", async ({
  page,
}) => {
  const study = read("../tests/fixtures/synthetic.json");
  study.trials = Array.from({ length: 80 }, (_, number) => ({
    ...study.trials[number % 8],
    number,
  }));
  await open(page, json("long.json", study));
  await expect(row(page, 79)).toHaveCount(1);
  const end = await footer(page);
  const inView = (trial: number) =>
    row(page, trial).evaluate((element, end) => {
      const { top, bottom } = element.getBoundingClientRect();
      const heading = element.closest("table")?.tHead?.getBoundingClientRect().bottom ?? 0;
      return top >= heading - 1 && bottom <= end + 1;
    }, end);
  await row(page, 0).click();
  await page.keyboard.press("End");
  await expect(row(page, 79)).toHaveAttribute("aria-selected", "true");
  expect(await inView(79)).toBe(true);
  for (let trial = 78; trial >= 40; trial -= 1) await page.keyboard.press("ArrowUp");
  await expect(row(page, 40)).toHaveAttribute("aria-selected", "true");
  expect(await inView(40)).toBe(true);
});

test("a published study is chosen by name, and the address names what is shown", async ({
  page,
}) => {
  await choose(page, "trade");
  await shows(page, "synthetic", 0);
  await expect(page.getByText("Published", { exact: true })).toBeVisible();
  for (const { number } of expected.synthetic.trials) {
    await row(page, number).click();
    await shows(page, "synthetic", number);
  }
  expect(page.url()).toContain(address(synthetic, 7).slice(1));
  await expect(page.locator("main")).not.toContainText("Angular residual");

  await row(page, 3).click(); // failed: says which evaluation, and why
  await expect(inspector(page).getByText("not measured").first()).toBeVisible();
  await expect(inspector(page)).toContainText("x = 120 is below failed_below");
  await page.goBack();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("quickstart");
  await page.goForward();
  await shows(page, "synthetic", 3); // the trial, too
});

test("the page starts with the study published last, and a link opens its own", async ({
  page,
}) => {
  await page.goto("./");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("trade");
  expect(page.url()).toContain(address(synthetic).slice(1));
  await page.goto(address(quickstart, 1));
  await shows(page, EXAMPLE, 1);
  await page.reload();
  await shows(page, EXAMPLE, 1);
});

test("a link that names nothing says so, and shows no other study instead", async ({ page }) => {
  const alert = page.getByRole("alert");
  const unknown = { id: quickstart.id.replace("c0d5", "c0d6"), snapshot: quickstart.snapshot };
  for (const [link, said] of [
    [address(unknown), "the publication holds no such study"],
    ["./?study=https://example.org/x&snapshot=0", "the address names no study"],
  ] as const) {
    await page.goto(link);
    await expect(alert).toContainText(said);
    await expect(page.locator(".plot")).toHaveCount(0);
    await expect(page.locator(".start .studies button")).toHaveCount(2);
  }
  await page.goto(address(quickstart, 99)); // the study is there, the trial is not
  await expect(alert).toContainText("the study has no trial 99");
  await expect(page.locator("tr[aria-selected=true]")).toHaveCount(0);
  problems.length = 0; // the browser's own words on the 404
});

test("a publication out of reach is said to be, and asked again", async ({ page }) => {
  await page.unroute("**/data/**");
  await page.route("**/data/**", (route) => route.fulfill({ status: 502 }));
  await page.goto("./");
  await expect(page.getByText("The published studies are out of reach")).toBeVisible();
  await page.unroute("**/data/**");
  await publish(page);
  await page.getByRole("button", { name: "Try again" }).click();
  await shows(page, "synthetic", 0);
  problems.length = 0; // the browser's own words on the 502
});

test("any two quantities are drawn, in any color, and groups are shown or hidden", async ({
  page,
}) => {
  await choose(page, "trade");
  await expect(points(page)).toHaveCount(6);
  await page.getByRole("button", { name: /^infeasible/ }).click();
  await expect(points(page)).toHaveCount(4);
  await page.getByLabel("Horizontal axis").selectOption("parameter:radius");
  await page.getByLabel("Vertical axis").selectOption("trial");
  await expect(points(page)).toHaveCount(6); // also those without a result have a place here
  await page.getByLabel("Color").selectOption({ label: "by a" });
  await expect(page.locator(".plot .colorbar")).toBeVisible();
  await points(page).nth(1).click({ force: true });
  const { outline, marks } = await places(page);
  expect(outline).toEqual(marks[1]);
  await page.getByRole("button", { name: "Reset the axes" }).click();
});

test("a file of one's own is drawn and shown like any other", async ({ page }) => {
  await page.getByRole("link", { name: "Open your results…" }).click();
  await expect(page.getByRole("heading", { name: "Open your own results" })).toBeVisible();
  await open(page, SYNTHETIC);
  await expect(points(page)).toHaveCount(6);
  await shows(page, "synthetic", 0);
  await expect(page.getByText("Your file, not checked by k4Opt")).toBeVisible();
  await points(page).nth(1).click({ force: true });
  await shows(page, "synthetic", 4);
  await page.getByRole("link", { name: "k4Opt Studio" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("trade");
});

test("a file that cannot be opened says why and leaves the open study alone", async ({ page }) => {
  const alert = page.getByRole("alert");
  await open(page, SYNTHETIC);
  await open(page, json("cut.json", '{"format": "k4opt.study'));
  await expect(alert).toContainText("not JSON, or is cut short");
  await open(page, json("other.json", { format: "k4opt.study-results/2" }));
  await expect(alert).toContainText("this version of Studio reads k4opt.study-results/1");
  await shows(page, "synthetic", 0);
  await page.getByRole("button", { name: "Dismiss" }).click();
  await expect(alert).toHaveCount(0);
});

/** Drop a file on the page; reading it, or asking its size if it is too large, is told. */
const drop = (page: Page, size: number) =>
  page.evaluate((bytes) => {
    const file = new File(["{}"], "dropped.json");
    Object.defineProperty(file, "size", { value: bytes });
    file.text = () => Promise.reject(new Error("it was read"));
    const dropped = new Event("drop", { cancelable: true });
    Object.defineProperty(dropped, "dataTransfer", { value: { files: [file], types: ["Files"] } });
    window.dispatchEvent(dropped);
  }, size);

test("a file too large is refused before it is read", async ({ page }) => {
  await page.goto("./local.html");
  await drop(page, 51 * 1024 ** 2);
  await expect(page.getByRole("alert")).toContainText("has 51 MB; Studio opens files up to 50 MB");
});

test("a file dropped on the published studies is not read, but leads to its own page", async ({
  page,
}) => {
  await drop(page, 2);
  await page.waitForURL("**/local.html");
  await expect(page.getByRole("heading", { name: "Open your own results" })).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
});

test("nothing of a private file leaves the page or stays in the browser", async ({
  page,
  context,
}) => {
  const secret = "wombat";
  const study = read("../tests/fixtures/synthetic.json");
  study.study.name = `γ-π⁰-ж-${secret}`; // letters no bundled font has been asked for yet
  await page.goto("./local.html");
  await page.waitForLoadState("networkidle");
  const requests: string[] = [];
  context.on("request", (request) => requests.push(request.url()));
  await open(page, json(`${secret}.json`, study));
  await expect(page.getByRole("heading", { name: new RegExp(secret) })).toBeVisible();
  await points(page).nth(1).click({ force: true });
  await row(page, 5).click();
  await page.getByLabel("Horizontal axis").selectOption("trial");
  await page.getByLabel("Color").selectOption("trial");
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
  }));
  expect(kept).toMatchObject({ databases: 0, caches: 0, cookies: "", state: null });
  expect(kept.storage).toEqual({ "k4opt-studio-theme": "dark" });
  expect(JSON.stringify(kept) + page.url()).not.toContain(secret);

  // and the page could not send it if it tried
  problems.length = 0;
  const sent = await page.evaluate(() =>
    fetch("./data/catalog.json").then(
      () => true,
      () => false,
    ),
  );
  expect([sent, requests]).toEqual([false, []]);
  expect(problems.join()).toContain("Content Security Policy");
  problems.length = 0;

  await open(page, SYNTHETIC);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("trade");
  expect(await page.content()).not.toContain(secret); // nothing of it stays on the page
});

test("a study that takes its time is seen to, and the last one asked for is shown", async ({
  page,
}) => {
  let release = () => {};
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route(`**/${synthetic.id}/**`, async (route) => {
    await held;
    await route.fallback().catch(() => {}); // broken off by then
  });
  const brokenOff: string[] = [];
  page.on("requestfailed", (request) => brokenOff.push(request.url()));
  await page.locator(".chooser").click();
  await page.locator(".menu").getByRole("button", { name: "trade" }).click();
  await expect(page.getByRole("status")).toContainText("Loading the study");
  // what is still there is not to be taken for what was asked for
  await expect(page.locator("main")).toHaveCSS("opacity", "0.45");
  await choose(page, "quickstart"); // changed one's mind, while the other is on its way
  await expect(page.getByRole("status")).toHaveCount(0);
  await expect.poll(() => brokenOff.some((url) => url.includes(synthetic.id))).toBe(true);
  release();
  await page.waitForTimeout(300);
  await shows(page, EXAMPLE, 0);
  expect(page.url()).toContain(quickstart.id);
});

test("going back to a study that does not load leaves no other in its place", async ({ page }) => {
  await choose(page, "trade");
  await shows(page, "synthetic", 0);
  await page.route(`**/${quickstart.id}/**`, (route) => route.fulfill({ status: 502 }));
  await page.goBack();
  await expect(page.getByRole("alert")).toContainText("cannot be reached just now");
  expect(page.url()).toContain(quickstart.id); // the address names it, and nothing else is shown
  await expect(page.locator(".plot")).toHaveCount(0);
  await expect(page.locator(".start .studies button")).toHaveCount(2);
  await page.goForward();
  await shows(page, "synthetic", 0);

  // chosen on the page, it is the address that stays
  await page.locator(".chooser").click();
  await page.locator(".menu").getByRole("button", { name: "quickstart" }).click();
  await expect(page.getByRole("alert")).toBeVisible();
  await shows(page, "synthetic", 0);
  expect(page.url()).toContain(synthetic.id);
  problems.length = 0; // the browser's own words on the 502
});

test("the study shown while another comes back takes no selection, and one given up stays so", async ({
  page,
}) => {
  await choose(page, "trade");
  let release = () => {};
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route(`**/${quickstart.id}/**`, async (route) => {
    await held;
    await route.fallback().catch(() => {}); // broken off by then
  });
  await page.goBack(); // the address names quickstart, while trade is still shown
  await expect(page.getByRole("status")).toContainText("Loading the study");
  await row(page, 3).dispatchEvent("click"); // a click, or a key, that comes through
  await expect(row(page, 3)).toHaveAttribute("aria-selected", "false");
  expect(page.url()).toContain(quickstart.id);
  release();
  await shows(page, EXAMPLE, 0);
  expect(page.url()).toContain(quickstart.id);
  expect(page.url()).not.toContain("trial=3");

  // asked for, then given up for an address that names nothing: it does not come back
  let late = () => {};
  const later = new Promise<void>((resolve) => {
    late = resolve;
  });
  await page.route(`**/${synthetic.id}/**`, async (route) => {
    await later;
    await route.fallback().catch(() => {}); // broken off by then
  });
  await page.goForward();
  await expect(page.getByRole("status")).toContainText("Loading the study");
  await page.evaluate(() => {
    history.pushState(null, "", "?study=nothing&snapshot=0");
    window.dispatchEvent(new PopStateEvent("popstate"));
  });
  await expect(page.getByRole("alert")).toContainText("the address names no study");
  late();
  await page.waitForTimeout(400);
  await expect(page.locator(".plot")).toHaveCount(0);
  await expect(page.getByRole("status")).toHaveCount(0);
});

test("the controls of a figure that cannot be drawn are off", async ({ page }) => {
  const study = read("../tests/fixtures/synthetic.json");
  study.trials[0].assessment.objectives[0].unit = "cm"; // a in two units: never on one scale
  await open(page, json("units.json", study));
  const reset = page.getByRole("button", { name: "Reset the axes" });
  const download = page.getByRole("button", { name: "Download as PNG" });
  const across = page.getByLabel("Horizontal axis");
  const first = await across.inputValue();
  await across.selectOption("parameter:radius");
  await expect(points(page).first()).toBeVisible();
  await expect(download).toBeEnabled();
  await across.selectOption(first); // a again
  await expect(page.locator(".plot.notice")).toContainText("recorded in several units");
  await expect(reset).toBeDisabled();
  await expect(download).toBeDisabled();
  await across.selectOption("parameter:radius");
  await expect(download).toBeEnabled();
});

test("a study that fails after a Back leaves the address naming the one on screen", async ({
  page,
}) => {
  // a third study in the catalog, whose snapshot is not there
  const listed = structuredClone(catalog);
  const gone = {
    ...listed.studies[0],
    id: quickstart.id.replace("c0d5f75f", "0000aaaa"),
    name: "gone-0000aaaa",
  };
  listed.studies.push(gone);
  await page.route("**/data/catalog.json", (route) => route.fulfill({ json: listed }));
  await page.goto(address(quickstart));
  await choose(page, "trade");
  let release = () => {};
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route(`**/${quickstart.id}/**`, async (route) => {
    await held;
    await route.fallback().catch(() => {}); // broken off by then
  });
  await page.goBack(); // the address names quickstart, while trade is still shown
  await expect(page.getByRole("status")).toContainText("Loading the study");
  await page.locator(".chooser").click();
  await page.locator(".menu").getByRole("button", { name: "gone" }).click();
  await expect(page.getByRole("alert")).toContainText("no such study");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("trade");
  expect(page.url()).toContain(synthetic.id);
  release(); // the answer for quickstart comes, after it was given up
  await page.waitForTimeout(400);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("trade");
  expect(page.url()).toContain(synthetic.id);
  problems.length = 0; // the browser's own words on the 404
});

test("the selected row stays in view when the table is sorted", async ({ page }) => {
  const study = read("../tests/fixtures/synthetic.json");
  study.trials = Array.from({ length: 80 }, (_, number) => ({
    ...study.trials[number % 8],
    number,
  }));
  await open(page, json("long.json", study));
  await row(page, 2).click();
  await page.getByRole("button", { name: "Trial", exact: true }).click(); // descending: 79 first
  const inView = await row(page, 2).evaluate(
    (element, end) => {
      const { top, bottom } = element.getBoundingClientRect();
      const heading = element.closest("table")?.tHead?.getBoundingClientRect().bottom ?? 0;
      return top >= heading - 1 && bottom <= end + 1;
    },
    await footer(page),
  );
  expect(inView).toBe(true);
});

test("the panels scroll behind the footer to their end, and a wide table keeps its scrollbar clear", async ({
  page,
}) => {
  const table = page.getByRole("region", { name: "Trials" });
  /** The lower edge of what the table shows, above a scrollbar. */
  const shown = () =>
    table.evaluate((element) => element.getBoundingClientRect().top + element.clientHeight);
  const end = await footer(page);
  expect(await shown()).toBeGreaterThan(end);
  await inspector(page).evaluate((element) => element.scrollTo(0, element.scrollHeight));
  const last = await inspector(page).locator(".row").last().boundingBox();
  expect((last?.y ?? 0) + (last?.height ?? 0)).toBeLessThanOrEqual(end);

  await page.setViewportSize({ width: 1010, height: 900 });
  await page.getByRole("separator", { name: "Width of the selected trial" }).focus();
  for (let i = 0; i < 12; i += 1) await page.keyboard.press("ArrowLeft");
  await expect(table).toHaveAttribute("data-wide", "true");
  expect(await shown()).toBeLessThanOrEqual(end + 1);
});

test("a study that fails leaves the address naming the trial on screen, too", async ({ page }) => {
  const listed = structuredClone(catalog);
  const gone = {
    ...listed.studies[0],
    id: quickstart.id.replace("c0d5f75f", "0000aaaa"),
    name: "gone-0000aaaa",
  };
  listed.studies.push(gone);
  await page.route("**/data/catalog.json", (route) => route.fulfill({ json: listed }));
  await page.goto(address(quickstart, 0));
  await shows(page, EXAMPLE, 0);
  let release = () => {};
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route(`**/${quickstart.id}/**`, async (route) => {
    await held;
    await route.fallback().catch(() => {}); // broken off by then
  });
  // an entry of the history for the same study, another trial: the address names trial 1, while
  // trial 0 is still shown
  await page.evaluate(
    (link) => {
      history.pushState(null, "", link);
      window.dispatchEvent(new PopStateEvent("popstate"));
    },
    address(quickstart, 1),
  );
  await expect(page.getByRole("status")).toContainText("Loading the study");
  await page.locator(".chooser").click();
  await page.locator(".menu").getByRole("button", { name: "gone" }).click();
  await expect(page.getByRole("alert")).toContainText("no such study");
  await shows(page, EXAMPLE, 0);
  expect(page.url()).toContain(address(quickstart, 0).slice(1));
  release();
  problems.length = 0; // the browser's own words on the 404
});
