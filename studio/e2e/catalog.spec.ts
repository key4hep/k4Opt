import { readFileSync } from "node:fs";
import { expect, type Page, test } from "@playwright/test";

const file = (path: string) => readFileSync(new URL(path, import.meta.url));
const catalog = JSON.parse(file("../tests/catalog.json").toString());
const [quickstart, synthetic] = catalog.studies;

/** A catalog of the two studies and of `n` made up from the first: every third of another detector, with
 * another sample, and each published a minute before the one ahead of it. */
function many(n: number) {
  const more = Array.from({ length: n }, (_, i) => ({
    ...quickstart,
    id: quickstart.id.replace("c0d5f75f", (i + 1).toString(16).padStart(8, "0")),
    title: `Study ${i + 1}`,
    description: "Made up.",
    trials: i + 1,
    published: new Date(Date.UTC(2026, 0, 1) - i * 60_000).toISOString(),
    ...(i % 3 === 0 && {
      detector: { concept: "IDEA", model: "IDEA_o1_v04" },
      samples: [{ name: "pi0", title: "50 GeV π⁰", particle: "pi0" }],
    }),
  }));
  return { ...catalog, studies: [...catalog.studies, ...more] };
}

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
  await publish(page);
});
test.afterEach(() => expect(problems).toEqual([]));

async function publish(page: Page, listed: object = catalog) {
  await page.unroute("**/data/**");
  const files: Record<string, Buffer> = {
    "catalog.json": Buffer.from(JSON.stringify(listed)),
    "hub.json": file("../tests/hub.json"),
    ...Object.fromEntries(
      [
        [quickstart, "quickstart"],
        [synthetic, "synthetic"],
      ].map(([{ id, snapshot }, name]) => [
        `studies/${id}/snapshots/${snapshot.sha256.slice(0, 16)}.json`,
        file(`../tests/fixtures/${name}.json`),
      ]),
    ),
  };
  await page.route("**/data/**", (route) => {
    const body = files[new URL(route.request().url()).pathname.replace(/^.*\/data\//, "")];
    return body
      ? route.fulfill({ body, contentType: "application/json" })
      : route.fulfill({ status: 404 });
  });
}

const listed = (page: Page) => page.locator("[data-study]");
const rowOf = (page: Page, title: string) =>
  listed(page).and(page.getByRole("link", { name: title, exact: true }));
const search = (page: Page) => page.getByRole("combobox", { name: "Search the studies" });
const count = (page: Page) => page.getByRole("status");
const heading = (page: Page) => page.getByRole("heading", { level: 1 });
const filter = (page: Page, name: string) => page.locator(".filter", { hasText: name });
const offer = (page: Page, name: string) =>
  page.locator(".offer").filter({ has: page.getByText(name, { exact: true }) });
const scrolled = (page: Page) => page.evaluate(() => Math.round(window.scrollY));

test("the homepage lists the studies, the last published first, and loads no figures", async ({
  page,
}) => {
  await page.goto("./");
  await expect(listed(page)).toHaveText([synthetic.title, quickstart.title]);
  await expect(count(page)).toHaveText("2 studies");
  const row = page.getByRole("row").filter({ has: rowOf(page, quickstart.title) });
  await expect(row).toContainText("ECAL cell size");
  await expect(row).toContainText("CLD_o2_v09");
  await expect(row.getByRole("img")).toHaveAccessibleName(
    "Angular residual and Fired cells: 2 trials, 2 on the Pareto front",
  );
  await expect(row.locator("circle.front")).toHaveCount(3); // two trials, and the key
  await expect(page.getByRole("link", { name: quickstart.title, exact: true })).toHaveCount(1);
  await page.waitForLoadState("networkidle");
  // only the page itself, a font and the catalog: what draws a study comes with a study
  expect(asked.filter((url) => /Study|plotly|useOpening|snapshots/.test(url))).toEqual([]);
});

test("a study is opened, and Back returns to the list as it was", async ({ page }) => {
  await publish(page, many(100));
  await page.goto("./?detector=CLD&sort=trials");
  await expect(listed(page).first()).toContainText("Study 99");
  await expect(listed(page)).toHaveCount(24);
  await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
  await expect.poll(() => listed(page).count()).toBeGreaterThan(24);
  const row = rowOf(page, "Study 71");
  await row.evaluate((element) => element.scrollIntoView({ block: "center" }));
  const y = await scrolled(page);
  // of the made-up ones no snapshot is there: the address names it all the same
  await row.click();
  await expect(heading(page)).toHaveText("This study cannot be shown");
  expect(new URL(page.url()).search).toBe(`?study=${idOf(71)}`);
  problems.length = 0; // the browser's own words on the 404

  await page.goBack();
  await expect(count(page)).toHaveText("67 of 102 studies");
  await expect.poll(() => scrolled(page)).toBe(y);
  await expect(rowOf(page, "Study 71")).toBeFocused();
  expect(new URL(page.url()).search).toBe("?detector=CLD&sort=trials");
  await page.waitForTimeout(150); // it is noted once the page stands still
  await page.reload();
  await expect(rowOf(page, "Study 71")).toBeInViewport();
  await expect.poll(() => scrolled(page)).toBe(y);

  // the link above a study leads there, too
  await rowOf(page, "Study 71").click();
  await page.getByRole("link", { name: "All studies" }).click();
  await expect(count(page)).toHaveText("67 of 102 studies");
  await expect.poll(() => scrolled(page)).toBe(y);
  problems.length = 0;
});
const idOf = (n: number) => quickstart.id.replace("c0d5f75f", n.toString(16).padStart(8, "0"));

test("the way back from a study of a direct link leads to all studies", async ({ page }) => {
  await page.goto(`./?study=${quickstart.id}`);
  await expect(heading(page)).toHaveText(quickstart.title);
  await page.getByRole("link", { name: "Studies", exact: true }).click();
  await expect(count(page)).toHaveText("2 studies");
  await expect(page).toHaveTitle("k4Opt Studio");
  await page.goBack();
  await expect(heading(page)).toHaveText(quickstart.title);
  await page.goForward();
  await expect(listed(page)).toHaveCount(2);
});

test("a click with a key held opens the study elsewhere", async ({ page, context }) => {
  await page.goto("./");
  const [other] = await Promise.all([
    context.waitForEvent("page"),
    listed(page)
      .first()
      .click({ modifiers: ["ControlOrMeta"] }),
  ]);
  await expect(count(page)).toHaveText("2 studies");
  expect(other.url()).toContain(`?study=${synthetic.id}`);
  await other.close();
});

test("search and filters narrow the list, and the address says how", async ({ page }) => {
  await publish(page, many(30));
  await page.goto("./");
  await expect(count(page)).toHaveText("32 studies");
  const steps = await page.evaluate(() => history.length);
  await filter(page, "Detector").click();
  await expect(offer(page, "IDEA").locator(".n")).toHaveText("10");
  await offer(page, "IDEA").click();
  await expect(count(page)).toHaveText("10 of 32 studies");
  await page.keyboard.press("Escape");
  await search(page).fill("π0 study 13");
  await expect(count(page)).toHaveText("1 of 32 studies");
  await expect(page.getByLabel("Order")).toHaveValue("best");
  const { search: said } = new URL(page.url());
  expect(new URLSearchParams(said).get("q")).toBe("π0 study 13");
  expect(new URLSearchParams(said).get("detector")).toBe("IDEA");
  expect(await page.evaluate(() => history.length)).toBe(steps); // no step for Back

  await page.goto(`./${said}`); // as passed on
  await expect(count(page)).toHaveText("1 of 32 studies");
  await page.getByRole("button", { name: "Remove Detector: IDEA" }).click();
  await search(page).fill("no such thing");
  await expect(page.getByRole("heading", { name: "No study matches" })).toBeVisible();
  await page.getByRole("button", { name: "Show all studies" }).click();
  await expect(count(page)).toHaveText("32 studies");
  await expect(page.getByLabel("Order")).toHaveValue("newest");
  expect(new URL(page.url()).search).toBe("");
});

test("the same studies are shown as a table, cards and a list", async ({ page }) => {
  await publish(page, many(30));
  await page.goto("./?detector=IDEA&sort=name");
  const as = (name: string) =>
    page.getByRole("group", { name: "Show the studies as" }).getByRole("button", { name });
  const titles = async () =>
    await page
      .locator("[data-study]")
      .evaluateAll((links) =>
        links.map((link) => link.querySelector("h2")?.textContent ?? link.textContent),
      );
  await expect(count(page)).toHaveText("10 of 32 studies");
  const all = await titles();
  expect(all).toEqual([1, 4, 7, 10, 13, 16, 19, 22, 25, 28].map((n) => `Study ${n}`));
  await expect(page.locator("tbody tr")).toHaveCount(10);
  await expect(page.getByRole("group", { name: "Show the studies as" })).toHaveText(
    "TableCardsList",
  );
  await as("Cards").click();
  await expect(page.locator(".study-card")).toHaveCount(10);
  await expect(page.locator(".study-card").first()).toContainText("VariesECAL cell size");
  expect(await titles()).toEqual(all);
  await as("List").click();
  await expect(page.locator(".study-row")).toHaveCount(10);
  await expect(page.locator(".study-row").first()).toContainText("Evaluatorscalo.photon");
  expect(await titles()).toEqual(all);
  expect(new URL(page.url()).search).toBe("?detector=IDEA&sort=name&as=list");
  await as("Table").click();
  await expect(page.locator("tbody tr")).toHaveCount(10);
  expect(await titles()).toEqual(all);
  expect(new URL(page.url()).search).toBe("?detector=IDEA&sort=name");

  // the head of a column sorts as the menu does
  const head = (name: string) => page.getByRole("columnheader", { name });
  await expect(head("Study")).toHaveAttribute("aria-sort", "ascending");
  await head("Trials").getByRole("button").click();
  await expect(head("Trials")).toHaveAttribute("aria-sort", "descending");
  await expect(page.getByLabel("Order")).toHaveValue("trials");
  expect(await titles()).toEqual([...all].reverse());

  // a row leads to its study wherever it is clicked, and Back to the table
  const cell = await page.locator("tbody tr").nth(2).locator("[data-of=samples]").boundingBox();
  await page.mouse.click((cell?.x ?? 0) + 20, (cell?.y ?? 0) + 20);
  await expect(heading(page)).toHaveText("This study cannot be shown");
  expect(new URL(page.url()).search).toBe(`?study=${idOf(22)}`);
  await page.goBack();
  await expect(page.getByRole("link", { name: "Study 22" })).toBeFocused();
  // but only from within the row: what lies beside the table leads nowhere
  await heading(page).click();
  await expect(count(page)).toHaveText("10 of 32 studies");
  expect(new URL(page.url()).search).toBe("?detector=IDEA&sort=trials");
  problems.length = 0; // the browser's own words on the 404
});

test("the search suggests values to filter by, and studies to open", async ({ page }) => {
  await publish(page, many(30));
  await page.goto("./");
  const suggested = page.getByRole("option");
  const list = page.getByRole("listbox", { name: "Suggestions" });
  await expect(list).toBeHidden();
  await search(page).click();
  await expect(list).toBeVisible();
  await expect(suggested.first()).toHaveAccessibleName(/^Detector CLD \d+ studies$/);

  // the keys choose, and what is typed before the last words stays
  await page.keyboard.type("made ide");
  await expect(suggested.first()).toHaveAccessibleName("Detector IDEA 10 studies");
  await page.keyboard.press("ArrowDown");
  await expect(suggested.first()).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("Enter");
  await expect(list).toBeHidden();
  await expect(search(page)).toBeFocused();
  await expect(search(page)).toHaveValue("made");
  await expect(count(page)).toHaveText("10 of 32 studies");
  expect(new URL(page.url()).search).toBe("?q=made&detector=IDEA");

  // Escape closes them, then clears, then leaves
  await page.keyboard.type(" cal");
  await expect(list).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(list).toBeHidden();
  await expect(search(page)).toHaveValue("made cal");
  await page.keyboard.press("Escape");
  await expect(search(page)).toHaveValue("");
  await page.keyboard.press("Escape");
  await expect(search(page)).not.toBeFocused();

  // a study is opened, and Back returns to the list
  await search(page).fill("study 13");
  await page.getByRole("option", { name: "Study Study 13" }).click();
  await expect(heading(page)).toHaveText("This study cannot be shown");
  expect(new URL(page.url()).search).toBe(`?study=${idOf(13)}`);
  await page.goBack();
  await expect(count(page)).toHaveText("1 of 32 studies");
  await expect(rowOf(page, "Study 13")).toBeFocused();
  problems.length = 0; // the browser's own words on the 404
});

test("asking for what is shown already leaves the reader where they are", async ({ page }) => {
  await publish(page, many(60));
  for (const [as, name] of [
    ["list", "List"],
    ["table", "Published"], // the newest are first already
  ] as const) {
    await page.goto(`./?as=${as}`);
    await expect(listed(page)).toHaveCount(24);
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
    await expect.poll(() => listed(page).count()).toBeGreaterThan(24);
    const n = await listed(page).count();
    const y = await scrolled(page);
    await page
      .getByRole("button", { name, exact: true })
      .evaluate((button: HTMLElement) => button.click());
    await page.waitForTimeout(100);
    expect(await scrolled(page)).toBe(y);
    expect(await listed(page).count()).toBeGreaterThanOrEqual(n);
  }
});

test("a filter with nothing to choose between is not there", async ({ page }) => {
  await page.goto("./");
  await expect(filter(page, "Detector")).toBeVisible(); // but for these two
  await expect(filter(page, "Key4hep")).toBeVisible();
  await expect(filter(page, "Objective")).toBeVisible();
  await publish(page, { ...catalog, studies: [quickstart] });
  await page.reload();
  await expect(count(page)).toHaveText("1 study");
  await expect(filter(page, "Key4hep")).toBeVisible();
  await expect(filter(page, "Objective")).toHaveCount(0);
  await expect(filter(page, "Building blocks")).toHaveCount(0);
});

test("every kind of plot is drawn, and a study without results says so", async ({ page }) => {
  const axis = (title: string, ends: number[] | null, more: object = {}) => ({
    title,
    ends,
    unit: null,
    direction: null,
    choices: null,
    ...more,
  });
  const goal = axis("Loss", [15000, 50000], { unit: "um", direction: "minimize" });
  const marks = { front: "AA", feasible: "gAgA", infeasible: "gA" };
  const plane = { front: "__AA", feasible: "AAgA", infeasible: "gAgA" };
  const none = { line: null, front: 1, outside: 0 };
  const previews = {
    dots: { ...none, kind: "dots", axes: [goal], points: [marks] },
    progress: {
      ...none,
      kind: "progress",
      axes: [axis("Trial", [0, 4]), goal],
      points: [plane],
      line: "AAgA__AA",
    },
    choices: {
      ...none,
      kind: "parameter",
      axes: [axis("Absorber", null, { choices: ["W", "Pb"] }), goal],
      points: [plane],
    },
    strips: { ...none, kind: "strips", axes: [goal, axis("Cost", [1, 2])], points: [marks, marks] },
    nothing: null,
  };
  const studies = Object.entries(previews).map(([title, preview], i) => ({
    ...quickstart,
    id: idOf(i + 1),
    title,
    preview,
    trials: 4,
    outcomes: { ...quickstart.outcomes, feasible: 3, infeasible: 1 },
  }));
  await publish(page, { ...catalog, studies });
  await page.goto("./?as=list");
  await expect(count(page)).toHaveText("5 studies");
  await expect(rowOf(page, "nothing")).toContainText("No results yet");
  await page.getByRole("button", { name: "Cards" }).click();
  await expect(rowOf(page, "nothing")).toContainText("Trials4");
  await page.getByRole("button", { name: "List", exact: true }).click();
  await expect(rowOf(page, "progress").locator(".stair")).toHaveCount(1); // it ends at the last trial
  await expect(rowOf(page, "progress")).toContainText("50000"); // with its unit, and no prefix
  await expect(rowOf(page, "choices")).toContainText("Pb");
  // each mark stands where its trial does: the infeasible one on top of the two alike below it
  const centers = await rowOf(page, "dots")
    .locator(".mini-area :is(circle.feasible, .cross)")
    .evaluateAll((all) =>
      all.map((mark) => {
        const { left, width, top, height } = mark.getBoundingClientRect();
        return [Math.round(left + width / 2), Math.round(top + height / 2)];
      }),
    );
  expect(centers).toHaveLength(3);
  expect(new Set(centers.map(([x]) => x)).size).toBe(1);
  const [first = 0, second = 0, cross = 0] = centers.map(([, y]) => y);
  expect(first - second).toBe(11);
  expect(second - cross).toBe(11);
});

test("a choice of an old link that no study has can be let go of", async ({ page }) => {
  await page.goto("./?topic=gone");
  await expect(count(page)).toHaveText("0 of 2 studies");
  await page.getByRole("button", { name: "Remove Topic: gone" }).click();
  await expect(count(page)).toHaveText("2 studies");
});

test("the keyboard alone finds and opens a study, and another from there", async ({ page }) => {
  await page.goto("./");
  await expect(listed(page)).toHaveCount(2);
  await page.keyboard.press("/");
  await expect(search(page)).toBeFocused();
  await page.keyboard.type("nothing/like it");
  await expect(count(page)).toHaveText("0 of 2 studies");
  await page.keyboard.press("Escape");
  await expect(search(page)).toHaveValue("");
  await expect(search(page)).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(search(page)).not.toBeFocused();

  await filter(page, "Detector").focus();
  await page.keyboard.press("Enter");
  await page.keyboard.press("Tab");
  await page.keyboard.press("Space");
  await expect(count(page)).toHaveText(/^\d of 2 studies$/);
  await page.keyboard.press("Space");
  await expect(count(page)).toHaveText("2 studies");
  await page.keyboard.press("Escape");
  await expect(filter(page, "Detector")).toBeFocused();

  await rowOf(page, quickstart.title).focus();
  await page.keyboard.press("Enter");
  await expect(heading(page)).toHaveText(quickstart.title);
  await page.locator(".chooser").press("Enter");
  await page.keyboard.type("barrel");
  await page.keyboard.press("Enter");
  await expect(heading(page)).toHaveText(synthetic.title);
  await expect(page.locator(".menu")).toBeHidden();
  expect(page.url()).toContain(`?study=${synthetic.id}`);
});

test("a thousand studies answer to every key within a tenth of a second", async ({ page }) => {
  await publish(page, many(1000));
  await page.goto("./");
  await expect(count(page)).toHaveText("1002 studies");
  const times = await search(page).evaluate(async (input: HTMLInputElement) => {
    const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
    const found: number[] = [];
    for (const text of ["s", "st", "study", "study 1", "study 11", "", "pi0", "e+"]) {
      const start = performance.now();
      set?.call(input, text);
      input.dispatchEvent(new Event("input", { bubbles: true }));
      await new Promise((drawn) => requestAnimationFrame(() => setTimeout(drawn)));
      found.push(performance.now() - start);
    }
    return found.sort((a, b) => a - b);
  });
  // the middle one, as other tests run at the same time
  expect(times[Math.floor(times.length / 2)]).toBeLessThan(100);
});

test("a catalog without a study says so", async ({ page }) => {
  await publish(page, { ...catalog, studies: [] });
  await page.goto("./");
  await expect(page.getByRole("heading", { name: "No study is published yet" })).toBeVisible();
});

test("a link to no study leads to all studies, also once its message is put away", async ({
  page,
}) => {
  await page.goto(`./?study=${idOf(9)}`);
  await expect(heading(page)).toHaveText("This study cannot be shown");
  await page.getByRole("alert").getByRole("button").click();
  await expect(page.getByRole("alert")).toHaveCount(0);
  await page.getByRole("link", { name: "All studies" }).click();
  await expect(count(page)).toHaveText("2 studies");
  problems.length = 0; // the browser's own words on the 404
});

test("a part of Studio that does not arrive is asked for by loading the page again", async ({
  page,
}) => {
  await page.goto("./");
  await expect(listed(page)).toHaveCount(2);
  await page.route("**/assets/Study-*.js", (route) => route.fulfill({ status: 404 }));
  await listed(page).first().click();
  await expect(heading(page)).toHaveText("Studio has to be loaded again");
  await page.unroute("**/assets/Study-*.js");
  await page.getByRole("button", { name: "Reload" }).click();
  await expect(heading(page)).toHaveText(synthetic.title);
  problems.length = 0; // the browser's own words on the 404
});

test("the choice of another study fits a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await publish(page, { ...catalog, studies: [{ ...quickstart, title: "Cells" }, synthetic] });
  await page.goto(`./?study=${quickstart.id}`);
  await page.locator(".chooser").click();
  const box = await page.getByRole("dialog", { name: "Find another study" }).boundingBox();
  expect(box?.x).toBeGreaterThanOrEqual(0);
  expect((box?.x ?? 0) + (box?.width ?? 0)).toBeLessThanOrEqual(390);
});

test("the list fits a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await publish(page, many(30));
  await page.goto("./");
  await expect(listed(page)).toHaveCount(24);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  await search(page).click();
  await expect(page.getByRole("listbox", { name: "Suggestions" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  await page.keyboard.press("Escape");
  await filter(page, "Detector").click();
  const box = await page.locator(".offers:popover-open").boundingBox();
  expect(box?.x).toBeGreaterThanOrEqual(0);
  expect((box?.x ?? 0) + (box?.width ?? 0)).toBeLessThanOrEqual(390);
  for (const as of ["cards", "list"]) {
    await page.goto(`./?as=${as}`);
    await expect(page.locator("[data-study]")).toHaveCount(24);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  }
  // no cell of the last row is cut either
  await page.goto("./?detector=IDEA");
  const last = page.locator("tbody tr").last();
  await expect(last).toBeVisible();
  const cut = await last
    .locator("td")
    .evaluateAll((cells) => cells.filter((cell) => cell.scrollHeight > cell.clientHeight).length);
  expect(cut).toBe(0);
});

test("cards and the table show a description only where the search found it there", async ({
  page,
}) => {
  await publish(page, { ...catalog, studies: many(1).studies.slice(2) });
  for (const as of ["cards", "table"]) {
    await page.goto(`./?as=${as}&q=${encodeURIComponent("made up")}`);
    await expect(listed(page)).toHaveCount(1);
    await expect(page.getByText("Made up.", { exact: true })).toBeVisible();
    await page.goto(`./?as=${as}&q=${encodeURIComponent("Study 1")}`);
    await expect(listed(page)).toHaveCount(1);
    await expect(page.getByText("Made up.", { exact: true })).toHaveCount(0);
  }
});
