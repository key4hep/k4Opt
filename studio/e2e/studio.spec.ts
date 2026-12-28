import { readFileSync } from "node:fs";
import { expect, type Locator, type Page, test } from "@playwright/test";

const file = (path: string) => readFileSync(new URL(path, import.meta.url));
const read = (path: string) => JSON.parse(file(path).toString());
const expected = read("../tests/expected.json").studies;
const catalog = read("../tests/catalog.json");
const EXAMPLE = "quickstart";
// what the catalog calls the two studies
const [QUICKSTART, TRADE] = catalog.studies.map((entry: { title: string }) => entry.title);
const GONE = "A study that is not there";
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
    "hub.json": file("../tests/hub.json"),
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
  // a library may swallow what the policy of the page refuses it: neither of the two above tells then
  await page.addInitScript(() =>
    document.addEventListener("securitypolicyviolation", (event) =>
      console.error(`refused by the policy of the page: ${event.violatedDirective}`),
    ),
  );
  await publish(page);
  await page.goto(`${address(quickstart)}&view=results`);
  await expect(points(page).first()).toBeVisible();
});
test.afterEach(() => expect(problems).toEqual([]));

/** The trials drawn: the marks of the figure's own traces, not the outline of the selected one, nor
 * those unseen which keep the axes as they are. */
const points = (page: Page) =>
  page.locator(".plot .scatterlayer .trace:not(.traceselected, [class*='-room']) .point");
const row = (page: Page, trial: number) => page.locator(`tr[data-trial="${trial}"]`);
const inspector = (page: Page) => page.getByRole("complementary", { name: "Selected trial" });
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
/** Open a file on the page for the reader's own, and show its results. */
async function open(page: Page, chosen: Parameters<Locator["setInputFiles"]>[0]) {
  if (!page.url().includes("local.html")) await page.goto("./local.html");
  await page.locator("input[type=file]").setInputFiles(chosen);
  await toResults(page);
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
    const marks = [
      ...document.querySelectorAll(".plot .trace:not(.traceselected, [class*='-room']) .point"),
    ];
    return { outline: at(chosen), marks: marks.map(at) };
  });

/** Ask for a published study by its title. */
async function pick(page: Page, title: string) {
  await page.locator(".chooser").click();
  await page.locator(".menu").getByRole("link", { name: title }).click();
}
/** Choose a published study, and wait for it. */
async function choose(page: Page, title: string) {
  await pick(page, title);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(title);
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
  await page.locator("tbody tr").first().click();
  await shows(page, EXAMPLE, 1);
  await expect(async () => {
    // again if the figure was being drawn for the new selection, which ends a hover
    await points(page).first().hover({ force: true });
    await expect(row(page, 0)).toHaveAttribute("data-hovered", "true", { timeout: 500 });
  }).toPass({ timeout: 5000 });
  await points(page).first().click({ force: true });
  await shows(page, EXAMPLE, 0); // the point's own trial, not the first row
  await points(page).first().click({ force: true });
  await expect(page.locator("tr[aria-selected=true]")).toHaveCount(0);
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

test("the titles of the axes are beside them, in the middle", async ({ page }) => {
  const middle = async (what: Locator) => {
    const box = await what.boundingBox();
    if (!box) throw new Error("not drawn");
    return { ...box, up: box.y + box.height / 2 };
  };
  for (const size of [
    { width: 1440, height: 900 },
    { width: 420, height: 850 },
  ]) {
    await page.setViewportSize(size);
    const title = page.getByLabel("Vertical axis");
    await expect
      .poll(async () => {
        const [at, area] = [await middle(title), await middle(page.locator(".plot .nsewdrag"))];
        return at.x + at.width <= area.x && Math.abs(at.up - area.up) < 10;
      })
      .toBe(true);
    const upright = await middle(title);
    const below = await middle(page.getByLabel("Horizontal axis"));
    expect(upright.height).toBeGreaterThan(upright.width);
    expect(below.y).toBeGreaterThan(upright.y + upright.height);
  }
});

for (const size of [
  { width: 420, height: 850 },
  { width: 850, height: 420 },
])
  test(`the plot fits a narrow screen of ${size.width} by ${size.height}`, async ({ page }) => {
    await page.setViewportSize(size);
    await page.getByRole("button", { name: "Full screen" }).click();
    await expect.poll(() => page.evaluate(() => document.fullscreenElement !== null)).toBe(true);
    // the plot, what is under it, and nothing left over or on top of each other
    await expect
      .poll(() =>
        page.evaluate(() => {
          const of = (name: string) =>
            document.querySelector(`.figure ${name}`)?.getBoundingClientRect() ?? new DOMRect();
          const [view, plot, under] = [of(".view"), of(".plot"), of(".under")];
          const drawn = of(".plot .main-svg");
          return [
            Math.abs(plot.bottom - under.top) < 1,
            Math.abs(under.bottom - view.bottom) < 1,
            Math.abs(drawn.height - plot.height) < 1,
            view.bottom <= window.innerHeight,
          ];
        }),
      )
      .toEqual([true, true, true, true]);
  });

test("a title longer than its axis is cut, and still chooses what the axis shows", async ({
  page,
}) => {
  const title = page.getByLabel("Vertical axis");
  for (const size of [
    { width: 1440, height: 620 },
    { width: 420, height: 850 },
  ]) {
    await page.setViewportSize(size);
    const plot = page.locator(".plot");
    const before = await plot.boundingBox();
    await title.evaluate((select: HTMLSelectElement) => {
      const option = select.selectedOptions[0];
      if (option) option.textContent = "a very long name ".repeat(12);
    });
    await expect.poll(async () => (await title.boundingBox())?.height).toBeGreaterThan(150);
    const [at, now] = [await title.boundingBox(), await plot.boundingBox()];
    expect(now?.height).toBe(before?.height);
    expect(at?.height).toBeLessThan(now?.height ?? 0);
  }
  await title.selectOption("trial");
  await expect(title).toHaveValue("trial");
  await expect(title).toHaveAttribute("title", "Trial");
  await expect(page.locator(".plot")).toHaveAttribute("aria-label", /^Trial against /);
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
  // beside the title of its axis, up to the edge of the window
  await expect
    .poll(async () => {
      const box = await plot.boundingBox();
      return box && box.width > 350 && Math.round(box.x + box.width);
    })
    .toBe(400);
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

  await choose(page, TRADE);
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
  await choose(page, TRADE);
  await shows(page, "synthetic", 0);
  await expect(page.getByText("Published", { exact: true })).toBeVisible();
  for (const { number } of expected.synthetic.trials) {
    if (number !== 0) await row(page, number).click(); // a click on the selected one lets go of it
    await shows(page, "synthetic", number);
  }
  expect(page.url()).toContain(address(synthetic, 7).slice(1));
  await expect(page.locator("main")).not.toContainText("Angular residual");

  await row(page, 3).click(); // failed: says which evaluation, and why
  await expect(inspector(page).getByText("not measured").first()).toBeVisible();
  await expect(inspector(page)).toContainText("x = 120 is below failed_below");
  await page.goBack();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(QUICKSTART);
  await page.goForward();
  await shows(page, "synthetic", 3); // the trial, too
});

test("a link opens its own study, and one without a snapshot the latest", async ({ page }) => {
  await page.goto(`./?study=${synthetic.id}`);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(TRADE);
  await expect(page).toHaveTitle(new RegExp(`^${TRADE}`));
  expect(page.url()).not.toContain("snapshot="); // it stays the link to the latest
  await toResults(page);
  await row(page, 1).click();
  expect(page.url()).toContain(address(synthetic, 1).slice(1)); // a trial is one of a snapshot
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
    await expect(page.getByRole("link", { name: "All studies" })).toBeVisible();
  }
  await page.goto(address(quickstart, 99)); // the study is there, the trial is not
  await expect(alert).toContainText("the study has no trial 99");
  await expect(page.locator("tr[aria-selected=true]")).toHaveCount(0);
  problems.length = 0; // the browser's own words on the 404
});

test("a publication out of reach is said to be, and asked again", async ({ page }) => {
  await page.unroute("**/data/**");
  await page.route("**/data/**", (route) => route.fulfill({ status: 502 }));
  await page.goto(`./?study=${synthetic.id}`);
  await expect(page.getByText("The published studies are out of reach")).toBeVisible();
  await page.unroute("**/data/**");
  await publish(page);
  await page.getByRole("button", { name: "Try again" }).click();
  await toResults(page, false);
  await shows(page, "synthetic", 0);
  problems.length = 0; // the browser's own words on the 502
});

test("any two quantities are drawn, in any color", async ({ page }) => {
  await choose(page, TRADE);
  await expect(points(page)).toHaveCount(6);
  await page.getByLabel("Horizontal axis").selectOption("parameter:radius");
  await page.getByLabel("Vertical axis").selectOption("trial");
  await expect(points(page)).toHaveCount(8); // also those without a result have a place here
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
  await points(page).nth(4).click({ force: true }); // the front, on top: trials 0, 4 and 6
  await shows(page, "synthetic", 4);
  await page.getByRole("link", { name: "k4Opt Studio" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Detector studies");
});

test("a file that cannot be opened says why and leaves the open study alone", async ({ page }) => {
  const alert = page.getByRole("alert");
  await open(page, SYNTHETIC);
  await shows(page, "synthetic", 0); // the next one is chosen where this one is shown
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
  await expect
    .poll(() => problems.join())
    .toContain("refused by the policy of the page: connect-src");
  await page.waitForTimeout(200); // the browser says it in its own words, too, before or after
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
  await pick(page, TRADE);
  await expect(page.getByRole("status")).toContainText("Loading the study");
  // what is still there is not to be taken for what was asked for
  await expect(page.locator("main")).toHaveCSS("opacity", "0.45");
  await choose(page, QUICKSTART); // changed one's mind, while the other is on its way
  await expect(page.getByRole("status")).toHaveCount(0);
  await expect.poll(() => brokenOff.some((url) => url.includes(synthetic.id))).toBe(true);
  release();
  await page.waitForTimeout(300);
  await shows(page, EXAMPLE, 0);
  expect(page.url()).toContain(quickstart.id);
});

test("going back to a study that does not load leaves no other in its place", async ({ page }) => {
  await choose(page, TRADE);
  await shows(page, "synthetic", 0);
  await page.route(`**/${quickstart.id}/**`, (route) => route.fulfill({ status: 502 }));
  await page.goBack();
  await expect(page.getByRole("alert")).toContainText("cannot be reached just now");
  expect(page.url()).toContain(quickstart.id); // the address names it, and nothing else is shown
  await expect(page.locator(".plot")).toHaveCount(0);
  await expect(page.getByRole("link", { name: "All studies" })).toBeVisible();
  await page.goForward();
  await shows(page, "synthetic", 0);

  // chosen on the page, it is the address that stays
  await pick(page, QUICKSTART);
  await expect(page.getByRole("alert")).toBeVisible();
  await shows(page, "synthetic", 0);
  expect(page.url()).toContain(synthetic.id);
  problems.length = 0; // the browser's own words on the 502
});

test("the study shown while another comes back takes no selection, and one given up stays so", async ({
  page,
}) => {
  await choose(page, TRADE);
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

test("a trial lists what was measured beside its objectives, with the evaluator's words", async ({
  page,
}) => {
  const study = read("../tests/fixtures/synthetic.json");
  const measured = { metric: "response_10gev", value: 0.98, unit: "1", uncertainty: 0.01 };
  study.trials[0].tasks["test.trade_off"].measurements.push(measured);
  study.study.implementations["test.trade_off"].description = {
    diagnostics: { "response_*": "Mean reconstructed over true energy" },
  };
  const invalid = study.trials[4];
  Object.assign(invalid, { status: "invalid", outcome: "invalid", pareto: false });
  invalid.assessment.objectives = null;
  Object.assign(invalid.assessment.limits[0], { value: null, satisfied: null, margin: null });
  invalid.tasks["test.trade_off"].status = "invalid";
  await open(page, json("measured.json", study));
  const more = page.locator("details", { hasText: "Also measured" });
  await row(page, 1).click();
  await expect(more).toHaveCount(0); // only its objectives
  await row(page, 0).click();
  await expect(page.getByText("measured 300 ± 12 mm")).toBeVisible(); // by a constraint
  const words = more.getByText("Mean reconstructed over true energy");
  await expect(words).toBeHidden();
  await more.locator("summary").click();
  await expect(words).toBeVisible();
  await expect(more).toContainText("0.98");
  await row(page, 4).click(); // it keeps its values, but nothing was judged
  await expect(page.getByText("measured, not judged")).toHaveCount(3); // and the limit
  await expect(more).toContainText("the evaluation is marked invalid");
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
    title: GONE,
  };
  listed.studies.push(gone);
  await page.route("**/data/catalog.json", (route) => route.fulfill({ json: listed }));
  await page.goto(address(quickstart));
  await choose(page, TRADE);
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
  await pick(page, GONE);
  await expect(page.getByRole("alert")).toContainText("no such study");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(TRADE);
  expect(page.url()).toContain(synthetic.id);
  release(); // the answer for quickstart comes, after it was given up
  await page.waitForTimeout(400);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(TRADE);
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
    title: GONE,
  };
  listed.studies.push(gone);
  await page.route("**/data/catalog.json", (route) => route.fulfill({ json: listed }));
  await page.goto(address(quickstart, 0));
  await shows(page, EXAMPLE, 0);
  const asked: string[] = [];
  page.on("request", (request) => asked.push(request.url()));
  // an entry of the history for the same study, another trial: it is here already
  await page.evaluate(
    (link) => {
      history.pushState(null, "", link);
      window.dispatchEvent(new PopStateEvent("popstate"));
    },
    address(quickstart, 1),
  );
  await shows(page, EXAMPLE, 1);
  expect(asked).toEqual([]);
  await pick(page, GONE);
  await expect(page.getByRole("alert")).toContainText("no such study");
  await shows(page, EXAMPLE, 1);
  expect(page.url()).toContain(address(quickstart, 1).slice(1));
  problems.length = 0; // the browser's own words on the 404
});

/** The trials the table lists, those kept and those left out. */
const listed = (page: Page) =>
  page
    .locator("tbody tr")
    .evaluateAll((rows) =>
      ["false", "true"].map((excluded) =>
        rows.flatMap((row) =>
          row instanceof HTMLElement && row.dataset.excluded === excluded
            ? [Number(row.dataset.trial)]
            : [],
        ),
      ),
    );
const ticks = async (page: Page) => [
  await page.locator(".plot .xtick text").allTextContents(),
  await page.locator(".plot .ytick text").allTextContents(),
];
/** Keep the trials with a value of `quantity` between two ends, by keyboard alone. */
async function keep(page: Page, quantity: string, low: string, high: string) {
  await page.getByRole("button", { name: "Cut", exact: true }).press("Enter");
  const editor = page.getByRole("dialog", { name: "Cut" });
  await editor.getByLabel("Keep trials by").selectOption({ label: quantity });
  await editor.getByLabel(/^From/).fill(low);
  await editor.getByLabel(/^To/).fill(high);
  await page.keyboard.press("Enter");
}
const matches = (page: Page) => page.locator(".cuts > p");

test("a cut keeps the same trials in figure, table and count, on axes that stay", async ({
  page,
}) => {
  await choose(page, TRADE);
  await expect(points(page)).toHaveCount(6);
  await expect(matches(page)).toHaveText("All 8 trials");
  const before = await ticks(page);
  await keep(page, "a", "300", "400");
  await expect(matches(page)).toHaveText("3 of 8 trials match");
  expect(await listed(page)).toEqual([
    [0, 4, 7],
    [1, 2, 3, 5, 6],
  ]);
  const strong = () =>
    points(page).evaluateAll((marks) => marks.filter((m) => getComputedStyle(m).opacity === "1"));
  await expect.poll(async () => (await strong()).length).toBe(3);
  expect(await ticks(page)).toEqual(before);

  await page.getByLabel("Show excluded trials").uncheck();
  await expect(points(page)).toHaveCount(3);
  expect(await listed(page)).toEqual([[0, 4, 7], []]);
  expect(await ticks(page)).toEqual(before);

  await page.getByRole("button", { name: "Clear" }).click();
  await expect(points(page)).toHaveCount(6);
  await expect(matches(page)).toHaveText("All 8 trials");
});

test("an outcome is left out as by a cut, of figure, table and count alike", async ({ page }) => {
  await choose(page, TRADE);
  const infeasible = page.getByRole("button", { name: /^infeasible/ });
  await infeasible.click();
  await expect(infeasible).toHaveAttribute("aria-pressed", "false");
  await expect(matches(page)).toHaveText("6 of 8 trials match");
  expect((await listed(page))[1]).toEqual([1, 5]);
  await page.getByLabel("Show excluded trials").uncheck();
  await expect(points(page)).toHaveCount(4);
  await infeasible.click();
  await expect(points(page)).toHaveCount(6);
});

test("the selected trial stays so when a cut leaves it out, and says it", async ({ page }) => {
  await choose(page, TRADE);
  await row(page, 1).click();
  await keep(page, "a", "", "400");
  const note = inspector(page).getByText("Does not match the filter.");
  await expect(note).toBeVisible();
  await expect(
    inspector(page).getByRole("heading", { name: "Trial 1", exact: true }),
  ).toBeVisible();
  await page.getByLabel("Show excluded trials").uncheck();
  await expect(row(page, 1)).toHaveCount(0);
  await expect(page.locator(".plot .traceselected .point")).toHaveCount(1);
  expect(page.url()).toContain("trial=1");
  await page.getByRole("button", { name: /^Remove the cut a/ }).click();
  await expect(note).toHaveCount(0);
  await expect(row(page, 1)).toHaveAttribute("aria-selected", "true");
});

test("sorting keeps the cuts, and the trials kept above the others", async ({ page }) => {
  await choose(page, TRADE);
  await keep(page, "a", "300", "400");
  const heading = page.locator("th button", { hasText: /^a/ });
  await heading.click();
  await heading.click();
  expect((await listed(page))[0]).toEqual([7, 4, 0]);
  await expect(page.locator("tbody tr").first()).toHaveAttribute("data-trial", "7");
  await expect(matches(page)).toHaveText("3 of 8 trials match");
});

test("choices are kept one by one, and a cut is changed where it stands", async ({ page }) => {
  await choose(page, TRADE);
  await page.getByRole("button", { name: "Cut", exact: true }).click();
  const editor = page.getByRole("dialog", { name: "Cut" });
  await editor.getByLabel("Keep trials by").selectOption({ label: "radius" });
  for (const name of ["120", "170", "250", "300", "350"])
    await editor.getByRole("checkbox", { name, exact: true }).uncheck();
  await editor.getByRole("button", { name: "Apply" }).click();
  await expect(matches(page)).toHaveText("3 of 8 trials match");
  await page.getByRole("button", { name: "radius: 400, 450, 500", exact: true }).click();
  await expect(editor.getByRole("checkbox", { name: "400", exact: true })).toBeChecked();
  await editor.getByRole("checkbox", { name: "400", exact: true }).uncheck();
  await editor.getByRole("button", { name: "Apply" }).click();
  await expect(matches(page)).toHaveText("2 of 8 trials match");
});

test("what opened a panel closes it as well, and another opens its own", async ({ page }) => {
  await choose(page, TRADE);
  const cut = page.getByRole("button", { name: "Cut", exact: true });
  const editor = page.getByRole("dialog", { name: "Cut" });
  for (const _ of ["once", "and again"]) {
    await cut.click();
    await expect(editor).toBeVisible();
    await cut.click();
    await expect(editor).toBeHidden();
  }
  await cut.press("Enter");
  await expect(editor).toBeVisible();
  await cut.press("Enter");
  await expect(editor).toBeHidden();
  await keep(page, "a", "300", "400");
  await cut.click();
  await page.getByTitle("Change this cut").click(); // from one straight to another
  await expect(editor).toBeVisible();
  await expect(editor.getByLabel(/^From/)).toHaveValue("300");
  await page.keyboard.press("Escape");
  await expect(editor).toBeHidden();
  await cut.click();
  await expect(editor).toBeVisible();
});

test("what is no range is refused where it is written, and none matching is said", async ({
  page,
}) => {
  await choose(page, TRADE);
  await keep(page, "a", "0,5", "");
  const editor = page.getByRole("dialog", { name: "Cut" });
  await expect(editor.getByRole("alert")).toContainText("Write a number");
  await editor.getByLabel(/^From/).fill("500");
  await editor.getByLabel(/^To/).fill("300");
  await editor.getByRole("button", { name: "Apply" }).click();
  await expect(editor.getByRole("alert")).toContainText("above the upper one");
  await editor.getByLabel(/^To/).fill("");
  await editor.getByLabel(/^From/).fill("1e6");
  await editor.getByRole("button", { name: "Apply" }).click();
  await expect(matches(page)).toHaveText("0 of 8 trials match. Remove or relax a cut.");
  await expect(points(page)).toHaveCount(6); // faint
});

test("another study starts whole, also one whose trials have the same numbers", async ({
  page,
}) => {
  await choose(page, TRADE);
  await keep(page, "a", "300", "400");
  await expect(matches(page)).toHaveText("3 of 8 trials match");
  await choose(page, QUICKSTART);
  await expect(matches(page)).toHaveText("All 2 trials");
  await choose(page, TRADE);
  await expect(matches(page)).toHaveText("All 8 trials");
  expect((await listed(page))[1]).toEqual([]);
});

test("the cuts of a private file leave no trace", async ({ page }) => {
  await open(page, SYNTHETIC);
  await expect(points(page)).toHaveCount(6);
  const [url, asked] = [page.url(), [] as string[]];
  page.on("request", (request) => asked.push(request.url()));
  await keep(page, "a", "300", "400");
  await expect(matches(page)).toHaveText("3 of 8 trials match");
  expect(asked).toEqual([]);
  expect(page.url()).toBe(url);
  expect(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))).toBe("[{},{}]");
});

test("many cuts take one line of a laptop, and the plot keeps its height", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.reload();
  await choose(page, TRADE);
  await keep(page, "a", "123.456", "456.789");
  await keep(page, "b", "0.00012345", "0.98765");
  await keep(page, "Trial", "0", "1234567");
  const height = async () => (await page.locator(".plot").boundingBox())?.height ?? 0;
  expect(await height()).toBeGreaterThanOrEqual(280);
  await page.getByRole("button", { name: "Cut", exact: true }).click();
  const editor = page.getByRole("dialog", { name: "Cut" });
  await editor.getByLabel("Keep trials by").selectOption({ label: "radius" });
  await editor.getByRole("checkbox", { name: "120", exact: true }).uncheck();
  await editor.getByRole("button", { name: "Apply" }).click();
  const more = page.getByRole("button", { name: /^\+\d more$/ });
  await expect(more).toBeVisible();
  expect(await height()).toBeGreaterThanOrEqual(280);
  await more.click();
  await expect(page.getByRole("button", { name: /^Remove the cut/ }).last()).toBeInViewport();
  await page.getByRole("button", { name: "Clear" }).click();
  await expect(matches(page)).toHaveText("All 8 trials");
  await expect(page.getByRole("button", { name: /more$|^Fewer$/ })).toHaveCount(0);
});

test("of many trials a phone draws those it is scrolled to", async ({ page }) => {
  const study = read("../tests/fixtures/synthetic.json");
  study.trials = Array.from({ length: 1000 }, (_, number) => ({
    ...study.trials[number % 8],
    number,
  }));
  await page.setViewportSize({ width: 400, height: 800 });
  await open(page, json("many.json", study));
  await expect(row(page, 0)).toHaveCount(1);
  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
  await expect(row(page, 999)).toBeInViewport();
  await page.evaluate(() => window.scrollBy(0, -16000));
  await expect
    .poll(() =>
      page.locator("tr[data-trial]").evaluateAll(
        (rows) =>
          rows.filter((each) => {
            const { top, bottom } = each.getBoundingClientRect();
            return bottom > 0 && top < window.innerHeight;
          }).length,
      ),
    )
    .toBeGreaterThan(20);
});

test("of many trials the rows in sight are drawn, and every one is reached", async ({ page }) => {
  const study = read("../tests/fixtures/synthetic.json");
  study.trials = Array.from({ length: 1000 }, (_, number) => ({
    ...study.trials[number % 8],
    number,
  }));
  await open(page, json("many.json", study));
  await expect(matches(page)).toHaveText("All 1000 trials");
  expect(await page.locator("tr[data-trial]").count()).toBeLessThanOrEqual(100);
  const grid = page.getByRole("grid", { name: "Trials" });
  await expect(grid).toHaveAttribute("aria-rowcount", "1001");
  const width = async () => (await page.locator("th").nth(2).boundingBox())?.width;
  const before = await width();

  await row(page, 0).click();
  await page.keyboard.press("End");
  await expect(row(page, 999)).toBeFocused();
  await expect(row(page, 999)).toBeInViewport();
  await expect(row(page, 999)).toHaveAttribute("aria-rowindex", "1001");
  await page.keyboard.press("ArrowUp");
  await expect(row(page, 998)).toBeFocused();
  expect(await width()).toBe(before);

  // out of sight, the selected row still says where the arrow keys go on
  await page.getByRole("region", { name: "Trials" }).evaluate((view) => view.scrollTo(0, 0));
  await expect(row(page, 998)).toHaveCount(0);
  await page.keyboard.press("ArrowUp");
  await expect(row(page, 997)).toBeFocused();
  await expect(row(page, 997)).toBeInViewport();

  await keep(page, "a", "", "400");
  await page.getByLabel("Show excluded trials").uncheck();
  await expect(matches(page)).toHaveText("500 of 1000 trials match");
  await page.getByRole("button", { name: "Trial", exact: true }).click(); // the last first
  await page.getByRole("region", { name: "Trials" }).evaluate((view) => view.scrollTo(0, 0));
  await expect(page.locator("tr[data-trial]").first()).toHaveAttribute("data-trial", "999");
});

/** A study of `count` trials, those of the synthetic one over and over. */
function many(count: number) {
  const study = read("../tests/fixtures/synthetic.json");
  study.trials = Array.from({ length: count }, (_, number) => ({
    ...structuredClone(study.trials[number % 8]),
    number,
  }));
  return study;
}

test("a long table shows its rows when other cuts make it short and long again", async ({
  page,
}) => {
  await open(page, json("many.json", many(1000)));
  await row(page, 0).click();
  await page.keyboard.press("End"); // the selected trial is one no cut below keeps
  await expect(row(page, 999)).toBeInViewport();
  await keep(page, "Trial", "", "150"); // drawn whole
  await page.getByLabel("Show excluded trials").uncheck();
  await expect(page.locator("tr[data-trial]")).toHaveCount(151);
  const table = page.getByRole("region", { name: "Trials" });
  await table.evaluate((view) => view.scrollTo(0, 0));
  await keep(page, "Trial", "", "500"); // in part again
  await expect(matches(page)).toHaveText("501 of 1000 trials match");
  await expect(row(page, 0)).toBeInViewport();
  await table.evaluate((view) => view.scrollTo(0, view.scrollHeight));
  await expect(row(page, 500)).toBeInViewport();
  await keep(page, "Trial", "", "150");
  await expect(row(page, 150)).toBeInViewport();
});

test("a long table scrolled little by little shows its first and its last row", async ({
  page,
}) => {
  await open(page, json("many.json", many(1000)));
  const table = page.getByRole("region", { name: "Trials" });
  const to = async (trial: number) => {
    await table.evaluate((view, top) => view.scrollTo(0, top), trial * 32);
    await page.waitForTimeout(100);
  };
  for (const trial of [60, 35, 0]) await to(trial);
  await expect(row(page, 0)).toBeInViewport();
  for (const trial of [900, 915, 2000]) await to(trial);
  await expect(row(page, 999)).toBeInViewport();
});

test("an image has room for every cut it was made with", async ({ page }) => {
  const study = many(8);
  const [first, second] = study.study.optimization.objectives;
  first.title = "Energy resolution of 50 GeV photons in the barrel";
  second.title = "Number of readout channels of the electromagnetic calorimeter";
  await open(page, json("long.json", study));
  /** The height of the downloaded image, as its header says it. */
  const height = async () => {
    const [download] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("button", { name: "Download as PNG" }).click(),
    ]);
    return readFileSync(await download.path()).readUInt32BE(20) / 2;
  };
  const before = await height();
  await keep(page, "Trial", "0", "1234567");
  expect(await height()).toBe(before + 16);
  await keep(page, first.title, "123.456789", "456.789123");
  await keep(page, second.title, "0.000123456", "0.98765432");
  expect(await height()).toBeGreaterThanOrEqual(before + 32);
});

test("a cut is made, changed and removed without a mouse", async ({ page }) => {
  await choose(page, TRADE);
  const add = page.getByRole("button", { name: "Cut", exact: true });
  await add.focus();
  await page.keyboard.press("Enter");
  const editor = page.getByRole("dialog", { name: "Cut" });
  const quantity = editor.getByLabel("Keep trials by");
  await expect(quantity).toBeFocused();
  const [button, form] = [await add.boundingBox(), await editor.boundingBox()];
  expect(form?.y).toBeCloseTo((button?.y ?? 0) + (button?.height ?? 0) + 6, 0); // right below it
  expect(form?.x).toBeCloseTo(button?.x ?? 0, 0);
  // another quantity leaves the keyboard where it is
  await quantity.selectOption({ label: "b" });
  await expect(quantity).toBeFocused();
  await quantity.selectOption({ label: "a" });
  await page.keyboard.press("Tab");
  await page.keyboard.type("300");
  await page.keyboard.press("Tab");
  await page.keyboard.type("400");
  await page.keyboard.press("Enter");
  await expect(matches(page)).toHaveText("3 of 8 trials match");
  await expect(add).toBeFocused();
  await page.getByRole("button", { name: /^Remove the cut a/ }).focus();
  await page.keyboard.press("Enter");
  await expect(matches(page)).toHaveText("All 8 trials");
  await expect(add).toBeFocused();
});

test("without any outcome, it is an outcome that is asked for", async ({ page }) => {
  await choose(page, TRADE);
  for (const name of [/^Pareto front \d/, /^feasible/, /^infeasible/, /^no result/])
    await page.locator(".groups").getByRole("button", { name }).click();
  await expect(matches(page)).toHaveText("0 of 8 trials match. Keep an outcome again.");
});

for (const [where, viewport, count] of [
  ["a phone held sideways", { width: 844, height: 390 }, 8],
  ["a small laptop, of many choices", { width: 1280, height: 600 }, 150],
] as const)
  test(`the form of a cut stays in the window of ${where}`, async ({ page }) => {
    await page.setViewportSize(viewport);
    const study = many(count);
    if (count > 8)
      for (const [at, trial] of study.trials.entries()) trial.candidate.radius = 100 + at;
    await open(page, json("choices.json", study));
    await page.getByRole("button", { name: "Cut", exact: true }).click();
    const editor = page.getByRole("dialog", { name: "Cut" });
    await editor.getByLabel("Keep trials by").selectOption({ label: "radius" });
    await expect(editor).toBeInViewport({ ratio: 1 });
    await editor.getByRole("button", { name: "Apply" }).scrollIntoViewIfNeeded();
    await expect(editor.getByRole("button", { name: "Apply" })).toBeInViewport({ ratio: 1 });
  });

test("a cut says which is meant of an objective and a parameter of one title", async ({ page }) => {
  const study = many(8);
  study.study.optimization.objectives[0].title = "Radius";
  study.study.problem.definition.parameters.radius.title = "Radius";
  await open(page, json("alike.json", study));
  await keep(page, "Radius (objective)", "300", "400");
  await expect(
    page.getByRole("button", { name: /^Remove the cut Radius \(objective\) 300 to 400/ }),
  ).toBeVisible();
  await expect(matches(page)).toHaveText("3 of 8 trials match");
});

test("the arrow keys keep to the row they reach, however far down a long table", async ({
  page,
}) => {
  await open(page, json("many.json", many(300)));
  const table = page.getByRole("region", { name: "Trials" });
  await row(page, 0).click();
  const lost: number[] = [];
  for (let trial = 1; trial <= 50; trial += 1) {
    await page.keyboard.press("ArrowDown");
    // once the scrolling it caused has been seen to
    await page.evaluate(
      () => new Promise((done) => requestAnimationFrame(() => setTimeout(done, 20))),
    );
    if (!(await row(page, trial).evaluate((each) => each === document.activeElement)))
      lost.push(trial);
  }
  expect(lost).toEqual([]);

  // from the middle, after looking elsewhere
  await table.evaluate((view) => view.scrollTo(0, 150 * 32));
  await row(page, 155).click();
  await table.evaluate((view) => view.scrollTo(0, 0));
  await expect(row(page, 155)).toHaveCount(0);
  await page.keyboard.press("ArrowUp");
  await expect(row(page, 154)).toBeInViewport();
  await page.waitForTimeout(100);
  await expect(row(page, 154)).toBeFocused();
});

const GRID = new URL("../tests/fixtures/grid.json", import.meta.url).pathname;
const PARALLEL = "Parallel coordinates";
/** Open a file and look at its trials as lines. */
async function openLines(page: Page, chosen: Parameters<Locator["setInputFiles"]>[0]) {
  await open(page, chosen);
  await page.getByRole("tab", { name: PARALLEL }).click();
  await expect(page.locator(".parallel")).toBeVisible();
}
const axis = (page: Page, title: string) =>
  page.locator(".axis-of").filter({ has: page.getByText(title, { exact: true }) });
/** Drag along an axis, from one place to another: 0 is its lower end, 1 its upper. */
async function drag(page: Page, title: string, from: number, to: number) {
  const box = await axis(page, title).locator(".stem").boundingBox();
  if (!box) throw new Error("no axis");
  const x = box.x + box.width / 2;
  const y = (place: number) => box.y + box.height * (1 - place);
  await page.mouse.move(x, y(from));
  await page.mouse.down();
  await page.mouse.move(x, y((from + to) / 2), { steps: 3 });
  await page.mouse.move(x, y(to), { steps: 3 });
  await page.mouse.up();
}
const cutTexts = (page: Page) => page.getByRole("list", { name: "Cuts" }).getByRole("listitem");

test("the lines are a click away, and the way to keep a range is said until there is one", async ({
  page,
}) => {
  const lines = page.getByRole("tab", { name: PARALLEL });
  await expect(page.getByRole("tab", { name: "Scatter" })).toHaveAttribute("aria-selected", "true");
  await lines.click();
  await expect(lines).toHaveAttribute("aria-selected", "true");
  const cue = page.getByText("Each line is one trial. Drag along an axis to keep a range.");
  await expect(cue).toBeVisible();
  await expect(page.locator(".axis-of b")).toHaveText([
    "ECAL cell size",
    "Angular residual",
    "Fired cells",
  ]);
  await drag(page, "Fired cells", 1, 0.5);
  await expect(matches(page)).toContainText("of 2 trials match");
  await expect(cue).toHaveCount(0);
  // the arrow keys change the view, as they do for any tabs
  await lines.press("ArrowLeft");
  await expect(page.getByRole("tab", { name: "Scatter" })).toBeFocused();
  await expect(points(page)).toHaveCount(2);
});

test("a range drawn and one written keep the same trials, in lines, marks, table and count", async ({
  page,
}) => {
  await openLines(page, GRID);
  await drag(page, "Readout channels", 0.5, 0); // of 400 M
  await drag(page, "π⁰ photons resolved", 1 / 3, 1); // of 0.6
  await expect(cutTexts(page)).toHaveText([
    "π⁰ photons resolved ≥ 0.2",
    "Readout channels ≤ 200 M",
  ]);
  const drawn = [await matches(page).textContent(), await listed(page)];
  await page.getByRole("tab", { name: "Scatter" }).click();
  const strong = () =>
    points(page).evaluateAll(
      (marks) => marks.filter((mark) => getComputedStyle(mark).opacity === "1").length,
    );
  await expect.poll(strong).toBe((drawn[1] as number[][])[0]?.length);

  await page.getByRole("button", { name: "Clear" }).click();
  await keep(page, "π⁰ photons resolved", "0.2", "");
  await keep(page, "Readout channels", "", "200M");
  await expect
    .poll(async () => [await matches(page).textContent(), await listed(page)])
    .toEqual(drawn);
});

test("a range is moved, its ends as well, and a click beside it takes it away", async ({
  page,
}) => {
  await openLines(page, GRID);
  const title = "Pandora ECAL hit threshold"; // 0 to 1
  await drag(page, title, 0.4, 0.8);
  await expect(cutTexts(page)).toHaveText([`${title} 0.4 to 0.8`]);
  await drag(page, title, 0.6, 0.5); // as a whole
  await expect(cutTexts(page)).toHaveText([/ 0\.3\d* to 0\.[67]\d*$/]);
  await drag(page, title, 0.7, 0.9); // its upper end
  await expect(cutTexts(page)).toHaveText([/ 0\.3\d* to 0\.9\d*$/]);
  const box = await axis(page, title).locator(".strip").boundingBox();
  if (!box) throw new Error("no axis");
  await page.mouse.click(box.x + box.width / 2, box.y + box.height * 0.95);
  await expect(matches(page)).toHaveText("All 12 trials");
});

test("the names of a choice are kept one by one on their axis", async ({ page }) => {
  await openLines(page, SYNTHETIC);
  const choice = (name: string) =>
    axis(page, "radius").getByRole("button", { name: `radius: ${name}`, exact: true });
  await choice("300").click();
  await choice("450").click(); // not beside it
  await expect(cutTexts(page)).toHaveText(["radius: 300, 450"]);
  await expect(matches(page)).toHaveText("2 of 8 trials match");
  await expect(choice("350")).toHaveAttribute("aria-pressed", "false");
  await choice("300").click();
  await choice("450").click();
  await expect(matches(page)).toHaveText("All 8 trials");
});

/** Halfway between two axes, on the line of trial 3 of the grid. */
async function onLine(page: Page) {
  const { objectives } = read("../tests/fixtures/grid.json").trials[3].assessment;
  const middle = (objectives[0].value / 0.6 + objectives[1].value / 4e8) / 2;
  const [left, right] = [
    await axis(page, "π⁰ photons resolved").locator(".stem").boundingBox(),
    await axis(page, "Readout channels").locator(".stem").boundingBox(),
  ];
  if (!left || !right) throw new Error("no axes");
  return [(left.x + right.x) / 2, left.y + left.height * (1 - middle)] as const;
}
/** Point there. After a cut the table is shorter, and the figure higher, a moment later. */
const pointAtLine = (page: Page) =>
  expect(async () => {
    await page.mouse.move(700, 20);
    await page.mouse.move(...(await onLine(page)));
    await expect(page.getByRole("tooltip")).toContainText(
      "trial 3: feasible, on the Pareto front",
      { timeout: 300 },
    );
  }).toPass();

test("a line pointed at names its trial, and a click selects it", async ({ page }) => {
  await openLines(page, GRID);
  await row(page, 0).click();
  await keep(page, "Trial", "3", "3"); // one line is strong, and found first
  await page.getByLabel("Show excluded trials").uncheck();
  const place = () => onLine(page);
  await pointAtLine(page);
  await expect(row(page, 3)).toHaveAttribute("data-hovered", "true");
  await row(page, 3).hover();
  await expect(page.getByRole("tooltip")).toHaveCount(0);
  await expect(page.locator(".lines [data-kind=hovered]")).toHaveAttribute("data-trial", "3");
  await page.mouse.click(...(await place()));
  await expect(
    inspector(page).getByRole("heading", { name: "Trial 3", exact: true }),
  ).toBeVisible();
  await expect(page.locator(".lines [data-kind=selected]")).toHaveAttribute("data-trial", "3");
  await page.mouse.click(...(await place()));
  await expect(page.locator(".lines [data-kind=selected]")).toHaveCount(0);
});

test("of many axes the objectives are there at first, and a cut on one put away still counts", async ({
  page,
}) => {
  const study = read("../tests/fixtures/grid.json"); // made up: ten parameters, of which one is real
  const { definition } = study.study.problem;
  const [cell] = Object.values<Record<string, unknown>>(definition.parameters);
  const names = Array.from({ length: 10 }, (_, at) => `p${at}`);
  definition.parameters = Object.fromEntries(names.map((name) => [name, { ...cell, title: name }]));
  study.study.scope.searched = names;
  for (const trial of study.trials)
    trial.candidate = Object.fromEntries(
      names.map((name, at) => [name, (trial.number * (at + 3)) % 7]),
    );
  await openLines(page, json("wide.json", study));
  const titles = page.locator(".axis-of b");
  await expect(titles).toHaveText([
    ...["p0", "p1", "p2", "p3", "p4", "p5"],
    ...["π⁰ photons resolved", "Readout channels"],
  ]);
  await drag(page, "p0", 0.5, 0);
  const count = await matches(page).textContent();
  await page.getByRole("button", { name: /^Axes 8 of 12/ }).click();
  const chooser = page.getByRole("dialog", { name: "Axes" });
  await chooser.getByLabel("p0").uncheck();
  for (const name of ["p6", "p7", "p8", "p9"]) await chooser.getByLabel(name).check();
  await page.keyboard.press("Escape");
  await expect(titles).toHaveCount(11);
  await expect(titles.last()).toHaveText("Readout channels");
  await expect(matches(page)).toHaveText(count ?? "");
  await expect(cutTexts(page)).toHaveText([/^p0 ≤/]);
  // wider than its place, it scrolls, and the page does not
  const view = page.locator(".parallel");
  expect(await view.evaluate((each) => each.scrollWidth > each.clientWidth)).toBe(true);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(1440);
  await titles.last().scrollIntoViewIfNeeded();
  await drag(page, "Readout channels", 0.5, 0);
  await expect(cutTexts(page)).toHaveCount(2);
});

test("the view stays for another study, its cuts and axes do not, and one of two axes has no lines", async ({
  page,
}) => {
  await choose(page, TRADE);
  await page.getByRole("tab", { name: PARALLEL }).click();
  await drag(page, "a", 0.5, 0);
  await page.getByRole("button", { name: /^Axes/ }).click();
  await page.getByRole("dialog", { name: "Axes" }).getByLabel("radius").uncheck();
  await page.keyboard.press("Escape");
  await expect(page.locator(".axis-of")).toHaveCount(2);
  await choose(page, QUICKSTART);
  await expect(page.locator(".axis-of")).toHaveCount(3);
  await expect(matches(page)).toHaveText("All 2 trials");

  const study = read("../tests/fixtures/quickstart.json");
  study.study.optimization.objectives.length = 1;
  for (const trial of study.trials) trial.assessment.objectives.length = 1;
  await open(page, json("two.json", study));
  await expect(points(page)).toHaveCount(2);
  await expect(page.getByRole("tab")).toHaveCount(0);
});

test("the lines are downloaded with what is said beside them", async ({ page }) => {
  await openLines(page, GRID);
  await page.getByLabel("Color").selectOption({ label: "by Readout channels" });
  await expect(page.locator(".scale")).toContainText("Readout channels, minimize");
  const image = async () => {
    const [download] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("button", { name: "Download as PNG" }).click(),
    ]);
    expect(download.suggestedFilename()).toBe("Parallel-coordinates.png");
    const file = readFileSync(await download.path());
    return [file.readUInt32BE(16) / 2, file.readUInt32BE(20) / 2];
  };
  const [width, height] = await image();
  expect(width).toBe(Math.round((await page.locator(".parallel").boundingBox())?.width ?? 0));
  await drag(page, "Readout channels", 0.5, 0);
  const [, higher] = await image();
  expect(higher).toBe((height ?? 0) + 16);
});

test("no WebGL is needed, and nothing of a private file leaves", async ({ page }) => {
  await page.addInitScript(() => {
    const get = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (
      this: HTMLCanvasElement,
      ...asked: Parameters<typeof get>
    ) {
      return /webgl/.test(asked[0]) ? null : get.apply(this, asked);
    } as typeof get;
  });
  await page.goto("./local.html");
  await open(page, GRID);
  const [url, asked] = [page.url(), [] as string[]];
  page.on("request", (request) => asked.push(request.url()));
  await page.getByRole("tab", { name: PARALLEL }).click();
  await drag(page, "Readout channels", 0.5, 0);
  await expect(cutTexts(page)).toHaveCount(1);
  const isPainted = await page
    .locator(".lines canvas")
    .last()
    .evaluate((canvas) => {
      if (!(canvas instanceof HTMLCanvasElement)) return false;
      const pixels = canvas.getContext("2d")?.getImageData(0, 0, canvas.width, canvas.height).data;
      return pixels?.some((value) => value > 0);
    });
  expect(isPainted).toBe(true);
  expect(asked.filter((each) => !each.startsWith("blob:"))).toEqual([]);
  expect(page.url()).toBe(url);
});

test("the lines have room on a laptop, on a phone and on the whole screen", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await openLines(page, GRID);
  await drag(page, "Readout channels", 0.5, 0);
  const box = async () =>
    (await page.locator(".parallel").boundingBox()) ?? { width: 0, height: 0 };
  expect((await box()).height).toBeGreaterThanOrEqual(280);
  await page.getByRole("button", { name: "Full screen" }).click();
  await expect.poll(async () => (await box()).width).toBeGreaterThan(1300);
  await expect(page.getByRole("tab", { name: "Scatter" })).toBeVisible();
  await page.getByRole("button", { name: "Leave full screen" }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(async () => (await box()).width).toBe(390);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  const acts = await page.locator(".catch").evaluate((each) => getComputedStyle(each).touchAction);
  expect(acts).toBe("auto"); // beside the axes, a finger scrolls
});

test("the end of a range that is not moved keeps every digit it was written with", async ({
  page,
}) => {
  await openLines(page, GRID);
  const title = "Pandora ECAL hit threshold"; // 0.1, 0.5 and 1
  await keep(page, title, "0.5001", "0.8");
  await expect(matches(page)).toHaveText("0 of 12 trials match. Remove or relax a cut.");
  await drag(page, title, 0.8, 0.9);
  await expect(cutTexts(page)).toHaveText([/ 0\.5001 to 0\.9\d*$/]);
  await expect(matches(page)).toHaveText("0 of 12 trials match. Remove or relax a cut.");
  await keep(page, title, "0.2", "0.7999");
  await drag(page, title, 0.2, 0.3);
  await expect(cutTexts(page)).toHaveText([/ 0\.3\d* to 0\.7999$/]);
  // past the other end, they change places
  await drag(page, title, 0.3, 0.95);
  await expect(cutTexts(page)).toHaveText([/ 0\.7999 to 0\.9\d*$/]);
});

test("a trial of one value alone is pointed at and selected on its axis, cut or not", async ({
  page,
}) => {
  const study = read("../tests/fixtures/grid.json"); // made up: one parameter, and a trial that failed
  delete study.study.problem.definition.parameters.ecal_mip_threshold;
  study.study.scope.searched = ["ecal_cell_size"];
  for (const trial of study.trials) delete trial.candidate.ecal_mip_threshold;
  const failed = study.trials[11];
  Object.assign(failed, { outcome: "failed", status: "failed", pareto: false });
  failed.candidate.ecal_cell_size = 6; // of 2 to 10
  failed.assessment.objectives = null;
  await openLines(page, json("failed.json", study));
  const place = async () => {
    const box = await axis(page, "ECAL cell size").locator(".stem").boundingBox();
    if (!box) throw new Error("no axis");
    return [box.x, box.y + box.height / 2] as const;
  };
  await page.mouse.move(...(await place()));
  await expect(page.getByRole("tooltip")).toContainText("trial 11: failed");
  await page.mouse.click(...(await place()));
  const heading = inspector(page).getByRole("heading", { name: "Trial 11", exact: true });
  await expect(heading).toBeVisible();
  await row(page, 0).click();
  await expect(heading).toHaveCount(0);

  await keep(page, "ECAL cell size", "9", "");
  await page.mouse.click(...(await place())); // the mark, not the place beside the range
  await expect(heading).toBeVisible();
  await expect(cutTexts(page)).toHaveText(["ECAL cell size ≥ 9 mm"]);
  // what is said at the pointer is what a click there selects, and nothing where it takes the cut away
  const [x, y] = await place();
  const tip = page.getByRole("tooltip");
  await page.mouse.move(x, y - 5);
  await expect(tip).toContainText("trial 11: failed");
  await page.mouse.move(x, y - 15);
  await expect(tip).toHaveCount(0);
  await page.mouse.click(x, y - 15);
  await expect(matches(page)).toHaveText("All 12 trials");
});

test("the key of an image has the rows it needs, also from a phone", async ({ page }) => {
  await openLines(page, GRID);
  const height = async () => {
    const [download] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("button", { name: "Download as PNG" }).click(),
    ]);
    const shown = (await page.locator(".parallel").boundingBox())?.height ?? 0;
    return readFileSync(await download.path()).readUInt32BE(20) / 2 - Math.round(shown);
  };
  const wide = await height();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(async () => (await page.locator(".parallel").boundingBox())?.width).toBe(390);
  await expect.poll(height).toBe(wide + 22);
});

test("titles at the sides and what is said of a line are whole, also of a figure that scrolls", async ({
  page,
}) => {
  const study = read("../tests/fixtures/grid.json");
  const { parameters } = study.study.problem.definition;
  parameters.ecal_cell_size.title = "Size of the cells of the electromagnetic calorimeter";
  study.study.optimization.objectives[1].title = "Readout channels of the whole calorimeter";
  await openLines(page, json("long.json", study));
  const inside = (selector: string) =>
    page.evaluate((selector) => {
      const edge = document.querySelector(".lines")?.getBoundingClientRect();
      return [...document.querySelectorAll(selector)].every((each) => {
        const box = each.getBoundingClientRect();
        return edge && box.left >= edge.left - 1 && box.right <= edge.right + 1;
      });
    }, selector);
  expect(await inside(".axis-of .title, .axis-of .tick")).toBe(true);

  // wider than the window: pointed at near its right edge, though left in the figure
  await page.setViewportSize({ width: 600, height: 500 });
  await page.getByRole("button", { name: /^Axes/ }).click();
  await page.getByRole("dialog", { name: "Axes" }).getByLabel("Trial").check();
  await page.keyboard.press("Escape");
  await page.locator(".parallel").scrollIntoViewIfNeeded();
  const stem = page.locator(".axis-of .stem").nth(3);
  await expect(async () => {
    const box = await stem.boundingBox();
    if (!box) throw new Error("no axis");
    await page.mouse.move(box.x - 60, box.y + 20);
    for (let y = box.y; y < box.y + box.height; y += 6) {
      await page.mouse.move(box.x - 30, y);
      if ((await page.getByRole("tooltip").count()) > 0) break;
    }
    await expect(page.getByRole("tooltip")).toBeInViewport({ ratio: 1, timeout: 300 });
  }).toPass({ timeout: 8000 });
});

test("a long name beside an axis leaves the one before it free", async ({ page }) => {
  const study = read("../tests/fixtures/synthetic.json");
  for (const trial of study.trials)
    trial.candidate.radius = `a-very-long-name-of-a-choice-${trial.number}`;
  await page.setViewportSize({ width: 390, height: 844 });
  await openLines(page, json("names.json", study));
  await page.getByRole("button", { name: /^Axes/ }).click();
  await page.getByRole("dialog", { name: "Axes" }).getByLabel("Trial").check(); // left of it
  await page.keyboard.press("Escape");
  await expect(page.locator(".axis-of")).toHaveCount(4);
  const box = await page.locator(".axis-of .strip").first().boundingBox();
  const names = await page.locator(".axis-of button.tick").all();
  expect(names.length).toBeGreaterThan(4);
  for (const name of names)
    expect((await name.boundingBox())?.x).toBeGreaterThanOrEqual((box?.x ?? 0) + (box?.width ?? 0));
});

test("the selected trial is let go of by a click also where the filter hides it", async ({
  page,
}) => {
  const chosen = page.locator("tr[aria-selected=true]");
  await choose(page, TRADE);
  await row(page, 1).click();
  await keep(page, "Trial", "2", "");
  await page.getByLabel("Show excluded trials").uncheck();
  await expect(inspector(page)).toContainText("Does not match the filter.");
  const circle = page.locator(".plot .traceselected .point");
  await expect(circle).toHaveCount(1);
  // the table is shorter now, and Plotly fills the room it left a moment later
  await expect(async () => {
    const plot = await page.locator(".plot").boundingBox();
    const drawn = await page.locator(".plot .main-svg").first().boundingBox();
    expect(drawn?.height).toBeCloseTo(plot?.height ?? 0, 0);
  }).toPass();
  await expect(async () => {
    await page.mouse.move(700, 20);
    await circle.hover({ force: true });
    await expect(page.locator(".hoverlayer .hovertext")).toContainText("trial 1", { timeout: 300 });
  }).toPass();
  await circle.click({ force: true });
  await expect(circle).toHaveCount(0);
  await expect(inspector(page)).toContainText("Select a trial");
  expect(page.url()).not.toContain("trial=");

  await openLines(page, GRID);
  await row(page, 3).click();
  if ((await chosen.count()) === 0) await row(page, 3).click(); // it was the one selected at first
  await keep(page, "Trial", "100000", "");
  await page.getByLabel("Show excluded trials").uncheck();
  const line = page.locator(".lines [data-kind=selected]");
  await expect(line).toHaveAttribute("data-trial", "3");
  await pointAtLine(page);
  await page.mouse.click(...(await onLine(page)));
  await expect(line).toHaveCount(0);
  await expect(page.locator(".lines [data-kind=hovered]")).toHaveCount(0);
  await expect(page.getByRole("tooltip")).toHaveCount(0);
});

test("the selected one of several marks at one place answers, whatever their sizes", async ({
  page,
}) => {
  await open(page, GRID);
  for (const [axis, name] of [
    ["Horizontal axis", "ECAL cell size"],
    ["Vertical axis", "Readout channels"],
  ] as const) {
    const choice = page.getByLabel(axis);
    const option = choice.locator("option", { hasText: name });
    await choice.selectOption(await option.evaluate((each: HTMLOptionElement) => each.value));
  }
  const chosen = page.locator("tr[aria-selected=true]");
  const outline = page.locator(".plot .traceselected .point");
  const label = page.locator(".hoverlayer .hovertext");
  // on the front, with a larger mark, and not
  for (const number of [3, 6, 4, 7]) {
    if ((await row(page, number).getAttribute("aria-selected")) === "false")
      await row(page, number).click();
    await expect(row(page, number)).toHaveAttribute("aria-selected", "true");
    await expect(async () => {
      await page.mouse.move(700, 20);
      await outline.hover({ force: true });
      await expect(label).toContainText(`trial ${number}:`, { timeout: 300 });
    }).toPass();
    await expect(row(page, number)).toHaveAttribute("data-hovered", "true");
    await outline.click({ force: true });
    await expect(chosen).toHaveCount(0);
  }
  // with none selected, a click there selects one of them again
  const place = (await places(page)).marks[0];
  if (!place) throw new Error("no mark");
  await page.mouse.move(700, 20);
  await page.mouse.move(place[0] ?? 0, place[1] ?? 0);
  await expect(label).toContainText("trial");
  await page.mouse.click(place[0] ?? 0, place[1] ?? 0);
  await expect(chosen).toHaveCount(1);
});

test("the button beside the trial's name selects none, also in a narrow window", async ({
  page,
}) => {
  const chosen = page.locator("tr[aria-selected=true]");
  const deselect = inspector(page).getByRole("button", { name: "Deselect trial" });
  const details = page.getByRole("button", { name: "Trial details" });
  await deselect.focus();
  await page.keyboard.press("Enter");
  await expect(chosen).toHaveCount(0);
  await expect(page.locator(".plot .traceselected")).toHaveCount(0);
  await expect(deselect).toHaveCount(0);
  await expect(details).toBeFocused();
  await expect(inspector(page)).toContainText("Select a trial");
  expect(page.url()).not.toContain("trial=");

  await row(page, 1).click();
  await expect(deselect).toBeVisible();
  await details.click(); // closed, there is no name for it to be beside
  await expect(deselect).toBeHidden();
  await page.setViewportSize({ width: 390, height: 800 }); // where there is
  await expect(inspector(page).getByRole("heading", { name: "Trial 1" })).toBeVisible();
  await deselect.click();
  await expect(chosen).toHaveCount(0);
});
