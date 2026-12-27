import { readFileSync } from "node:fs";
import { expect, type Page, test } from "@playwright/test";
import { manyOf } from "../tests/many";

const hub = JSON.parse(readFileSync(new URL("../tests/hub.json", import.meta.url)).toString());
const many = manyOf(hub);
const PROBLEM = "problems/cld-ecal-granularity.yaml";
const PROBLEM_TITLE = hub.problems.find(({ key }: { key: string }) => key === PROBLEM).title;

const problems: string[] = [];
test.beforeEach(async ({ page }) => {
  problems.length = 0;
  page.on("pageerror", (error) => problems.push(String(error)));
  page.on("console", (message) => message.type() === "error" && problems.push(message.text()));
  await publish(page, hub);
});
test.afterEach(() => expect(problems).toEqual([]));

async function publish(page: Page, hub: object) {
  await page.unroute("**/data/**");
  await page.route("**/data/**", (route) =>
    route.request().url().endsWith("/hub.json")
      ? route.fulfill({ json: hub })
      : route.fulfill({ json: { format: "none" } }),
  );
}

const map = (page: Page) => page.getByRole("application", { name: "Map of the Hub" });
const panel = (page: Page) => page.getByRole("complementary", { name: "Chosen entry" });
const view = (page: Page, name: string) =>
  page.getByRole("navigation", { name: "View" }).getByRole("link", { name });
const find = (page: Page) => page.getByRole("searchbox", { name: "Find an entry" });
const query = (page: Page) => new URL(page.url()).search;
const focusOf = (page: Page) => new URLSearchParams(query(page)).get("focus");

test("from the list to the map and back", async ({ page }) => {
  await page.goto("./?hub");
  await expect(view(page, "List")).toHaveAttribute("aria-current", "page");
  await view(page, "Map").click();
  await expect(map(page)).toBeFocused();
  expect(query(page)).toBe("?hub&view=map");
  // another arrangement is no step for Back
  await view(page, "Groups").click();
  await expect(view(page, "Groups")).toHaveAttribute("aria-current", "page");
  expect(query(page)).toBe("?hub&view=groups");
  await page.goBack();
  await expect(page.locator(".hub-row").first()).toBeVisible();
  expect(query(page)).toBe("?hub");
});

test("an address opens the map as it was, with all that is connected as links", async ({
  page,
}) => {
  await page.goto(`./?hub&view=columns&focus=${encodeURIComponent(PROBLEM)}`);
  await expect(view(page, "Columns")).toHaveAttribute("aria-current", "page");
  await expect(panel(page).getByRole("heading", { level: 2 })).toHaveText(PROBLEM_TITLE);
  const { uses } = await page.evaluate(() => ({
    uses: [...document.querySelectorAll<HTMLElement>("aside a[data-key]")].map(
      ({ dataset }) => dataset.key,
    ),
  }));
  const problem = hub.problems.find(({ key }: { key: string }) => key === PROBLEM);
  for (const key of problem.sampleFiles) expect(uses).toContain(key);
  for (const { configurations, key } of hub.studies)
    if (configurations.some((run: { problem: string }) => run.problem === PROBLEM))
      expect(uses).toContain(key);
});

test("an entry is chosen beside the map, and opened from there", async ({ page }) => {
  await page.goto(`./?hub&view=map&focus=${encodeURIComponent(PROBLEM)}`);
  const link = panel(page).locator("a[data-key]").last();
  const key = await link.getAttribute("data-key");
  await link.click();
  await expect.poll(() => focusOf(page)).toBe(key);
  await expect(panel(page).getByRole("heading", { level: 2 })).toBeFocused();
  await panel(page).getByRole("button", { name: "Back to the entry before" }).click();
  await expect.poll(() => focusOf(page)).toBe(PROBLEM);

  await panel(page).getByRole("link", { name: "Open page" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(PROBLEM_TITLE);
  await page.goBack();
  await expect(panel(page)).toContainText(PROBLEM_TITLE);
  await expect(map(page)).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(panel(page)).toHaveCount(0);
  expect(query(page)).toBe("?hub&view=map");
});

test("the page of an entry leads to it on the map", async ({ page }) => {
  await page.goto(`./?hub=${encodeURIComponent(PROBLEM)}`);
  await page.getByRole("link", { name: "Show on the map" }).click();
  await expect(panel(page)).toContainText(PROBLEM_TITLE);
  expect(focusOf(page)).toBe(PROBLEM);
});

test("the keyboard reaches and chooses entries, and the map is one stop", async ({ page }) => {
  await publish(page, many);
  await page.goto("./?hub&view=map");
  await expect(map(page)).toBeVisible();
  expect(await page.locator("main [tabindex]").count()).toBe(1);
  await map(page).focus();
  await page.keyboard.press("ArrowRight");
  const said = page.locator("main > [role=status]");
  await expect(said).toContainText("connections");
  const first = await said.textContent();
  await page.keyboard.press("ArrowDown");
  await expect(said).not.toHaveText(first ?? "");
  await page.keyboard.press("Enter");
  await expect(panel(page)).toBeVisible();
  await expect(map(page)).toBeFocused();

  await page.keyboard.press("/");
  await expect(find(page)).toBeFocused();
  await find(page).fill("Measurement 7 ");
  await page.keyboard.press("Enter");
  await expect(panel(page)).toContainText("Measurement 7 ");
  await expect(find(page)).toHaveValue("");
});

test("a click on a mark chooses it, one beside it clears", async ({ page }) => {
  await page.goto("./?hub&view=map");
  await page.waitForTimeout(1300); // the entries have spread
  const box = await map(page).boundingBox();
  if (!box) throw new Error("no map");
  let at: [number, number] | null = null;
  for (let y = box.y + 90; y < box.y + box.height - 110 && !at; y += 22)
    for (let x = box.x + 60; x < box.x + box.width - 60 && !at; x += 22) {
      await page.mouse.move(x, y);
      if ((await map(page).getAttribute("data-over")) === "true") at = [x, y];
    }
  if (!at) throw new Error("no entry on the map");
  await page.mouse.click(...at);
  // the name of an area shows it whole, and chooses nothing
  if (await panel(page).isVisible()) {
    expect(focusOf(page)).not.toBeNull();
    await page.mouse.click(box.x + 30, box.y + box.height / 2);
    await expect(panel(page)).toHaveCount(0);
  }
});

test("a kind is highlighted, and the address says so", async ({ page }) => {
  await page.goto("./?hub&view=map");
  const kind = page
    .getByRole("group", { name: "Highlight" })
    .getByRole("button", { name: "Evaluators" });
  await kind.click();
  await expect(kind).toHaveAttribute("aria-pressed", "true");
  expect(query(page)).toBe("?hub&view=map&kind=evaluator");
  await kind.click();
  expect(query(page)).toBe("?hub&view=map");
});

test("Back returns to the part of the map that was seen", async ({ page }) => {
  await publish(page, many);
  await page.goto(`./?hub&view=map&focus=${encodeURIComponent(many.problems[3].key)}`);
  await expect(panel(page)).toBeVisible();
  for (let i = 0; i < 2; i++) await page.getByRole("button", { name: "Zoom in" }).click();
  await page.waitForTimeout(500);
  const spot = () => page.evaluate(() => history.state?.spot);
  const before = await spot();
  expect(before.zoom).toBeGreaterThan(0);
  await panel(page).getByRole("link", { name: "Open page" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(many.problems[3].title);
  await page.goBack();
  await expect(panel(page)).toBeVisible();
  await page.waitForTimeout(400);
  const after = await spot();
  for (const of of ["x", "y", "zoom"]) expect(after[of]).toBeCloseTo(before[of], 3);
});

test("on a phone, nothing is wider than the window and the panel is below", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 });
  for (const at of ["view=map", `view=map&focus=${encodeURIComponent(PROBLEM)}`]) {
    await page.goto(`./?hub&${at}`);
    await expect(map(page)).toBeVisible();
    const beyond = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(beyond).toBeLessThanOrEqual(0);
  }
  const box = await panel(page).boundingBox();
  expect(box?.y).toBeGreaterThan(300);
});

test("with less motion wanted, the map stands still at once", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(`./?hub&view=map&focus=${encodeURIComponent(PROBLEM)}`);
  await expect(panel(page)).toBeVisible();
  await page.waitForTimeout(300);
  const picture = () => map(page).screenshot();
  expect((await picture()).equals(await picture())).toBe(true);
});

test("the Hub as it was on a day", async ({ page }) => {
  const strip = page.getByRole("group", { name: "The Hub over time" });
  await page.goto("./?hub&view=map");
  await expect(map(page)).toBeVisible();
  await expect(strip).toHaveCount(0); // all came on one day

  await publish(page, many);
  const last = many.problems.toSorted((a: { added: string }, b: { added: string }) =>
    b.added.localeCompare(a.added),
  )[0];
  await page.goto(`./?hub&view=map&focus=${encodeURIComponent(last.key)}`);
  await expect(panel(page)).toBeVisible();
  await expect(strip).toContainText("299 entries");
  const day = strip.getByRole("slider", { name: "Day" });
  await day.focus();
  await page.keyboard.press("Home");
  await expect(strip).not.toContainText("299 entries");
  // an entry that was not there yet is no longer chosen
  await expect(panel(page)).toHaveCount(0);
  expect(focusOf(page)).toBeNull();
  const count = () => strip.locator("p span").textContent();
  const first = await count();
  await strip.getByRole("button", { name: "Play" }).click();
  await expect.poll(count).not.toBe(first);
  await strip.getByRole("button", { name: "Pause" }).click();
  await strip.getByRole("button", { name: "Now" }).click();
  await expect(strip).toContainText("299 entries");
});
