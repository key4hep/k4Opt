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

const cards = (page: Page) => page.locator(".card");
const cardOf = (page: Page, title: string) =>
  cards(page).filter({ has: page.getByRole("heading", { name: title, exact: true }) });
const search = (page: Page) => page.getByRole("searchbox", { name: "Search the studies" });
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
  await expect(cards(page).getByRole("heading")).toHaveText([synthetic.title, quickstart.title]);
  await expect(count(page)).toHaveText("2 studies");
  const card = cardOf(page, quickstart.title);
  await expect(card).toContainText("Varies ECAL cell size");
  await expect(card).toContainText("CLD_o2_v09");
  await expect(card.getByRole("img")).toHaveAccessibleName(
    "Angular residual and Fired cells: 2 trials, 2 on the Pareto front",
  );
  await expect(card.locator("circle.front")).toHaveCount(3); // two trials, and the key
  await page.waitForLoadState("networkidle");
  // only the page itself, a font and the catalog: what draws a study comes with a study
  expect(asked.filter((url) => /Study|plotly|useOpening|snapshots/.test(url))).toEqual([]);
});

test("a study is opened, and Back returns to the list as it was", async ({ page }) => {
  await publish(page, many(100));
  await page.goto("./?detector=CLD&sort=trials");
  await expect(cards(page).first()).toContainText("Study 99");
  await expect(cards(page)).toHaveCount(24);
  await page.evaluate(() => window.scrollTo(0, 3000));
  await expect.poll(() => cards(page).count()).toBeGreaterThan(24);
  const card = cardOf(page, "Study 71");
  await card.evaluate((element) => element.scrollIntoView({ block: "center" }));
  const y = await scrolled(page);
  // of the made-up ones no snapshot is there: the address names it all the same
  await card.click();
  await expect(heading(page)).toHaveText("This study cannot be shown");
  expect(new URL(page.url()).search).toBe(`?study=${idOf(71)}`);
  problems.length = 0; // the browser's own words on the 404

  await page.goBack();
  await expect(count(page)).toHaveText("67 of 102 studies");
  await expect.poll(() => scrolled(page)).toBe(y);
  await expect(cardOf(page, "Study 71")).toBeFocused();
  expect(new URL(page.url()).search).toBe("?detector=CLD&sort=trials");
  await page.waitForTimeout(150); // it is noted once the page stands still
  await page.reload();
  await expect(cardOf(page, "Study 71")).toBeInViewport();
  await expect.poll(() => scrolled(page)).toBe(y);

  // the link above a study leads there, too
  await cardOf(page, "Study 71").click();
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
  await expect(cards(page)).toHaveCount(2);
});

test("a click with a key held opens the study elsewhere", async ({ page, context }) => {
  await page.goto("./");
  const [other] = await Promise.all([
    context.waitForEvent("page"),
    cards(page)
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

test("the same studies are shown as cards, a list and a table", async ({ page }) => {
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
  const listed = await titles();
  expect(listed).toEqual([1, 4, 7, 10, 13, 16, 19, 22, 25, 28].map((n) => `Study ${n}`));
  await as("List").click();
  await expect(page.locator(".study-row")).toHaveCount(10);
  await expect(page.locator(".study-row").first()).toContainText("Evaluatorscalo.photon");
  expect(await titles()).toEqual(listed);
  await as("Table").click();
  await expect(page.locator("tbody tr")).toHaveCount(10);
  expect(await titles()).toEqual(listed);
  expect(new URL(page.url()).search).toBe("?detector=IDEA&sort=name&as=table");

  // the head of a column sorts as the menu does
  const head = (name: string) => page.getByRole("columnheader", { name });
  await expect(head("Study")).toHaveAttribute("aria-sort", "ascending");
  await head("Trials").getByRole("button").click();
  await expect(head("Trials")).toHaveAttribute("aria-sort", "descending");
  await expect(page.getByLabel("Order")).toHaveValue("trials");
  expect(await titles()).toEqual([...listed].reverse());

  // a row leads to its study wherever it is clicked, and Back to the table
  const cell = await page.locator("tbody tr").nth(2).locator("[data-of=samples]").boundingBox();
  await page.mouse.click((cell?.x ?? 0) + 20, (cell?.y ?? 0) + 20);
  await expect(heading(page)).toHaveText("This study cannot be shown");
  expect(new URL(page.url()).search).toBe(`?study=${idOf(22)}`);
  await page.goBack();
  await expect(page.getByRole("link", { name: "Study 22" })).toBeFocused();
  await as("Cards").click();
  await expect(cards(page)).toHaveCount(10);
  problems.length = 0; // the browser's own words on the 404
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

test("a choice of an old link that no study has can be let go of", async ({ page }) => {
  await page.goto("./?topic=gone");
  await expect(count(page)).toHaveText("0 of 2 studies");
  await page.getByRole("button", { name: "Remove Topic: gone" }).click();
  await expect(count(page)).toHaveText("2 studies");
});

test("the keyboard alone finds and opens a study, and another from there", async ({ page }) => {
  await page.goto("./");
  await expect(cards(page)).toHaveCount(2);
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

  await cardOf(page, quickstart.title).focus();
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

test("a part of Studio that does not arrive is asked for by loading the page again", async ({
  page,
}) => {
  await page.goto("./");
  await expect(cards(page)).toHaveCount(2);
  await page.route("**/assets/Study-*.js", (route) => route.fulfill({ status: 404 }));
  await cards(page).first().click();
  await expect(heading(page)).toHaveText("Studio has to be loaded again");
  await page.unroute("**/assets/Study-*.js");
  await page.getByRole("button", { name: "Reload" }).click();
  await expect(heading(page)).toHaveText(synthetic.title);
  problems.length = 0; // the browser's own words on the 404
});

test("the list fits a phone", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await publish(page, many(30));
  await page.goto("./");
  await expect(cards(page)).toHaveCount(24);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  await filter(page, "Detector").click();
  const box = await page.locator(".offers:popover-open").boundingBox();
  expect(box?.x).toBeGreaterThanOrEqual(0);
  expect((box?.x ?? 0) + (box?.width ?? 0)).toBeLessThanOrEqual(390);
  for (const as of ["list", "table"]) {
    await page.goto(`./?as=${as}`);
    await expect(page.locator("[data-study]")).toHaveCount(24);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  }
});
