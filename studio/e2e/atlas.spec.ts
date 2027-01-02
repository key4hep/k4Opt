import { readFileSync } from "node:fs";
import { expect, type Page, test } from "@playwright/test";
import { manyOf } from "../tests/many";

const hub = JSON.parse(readFileSync(new URL("../tests/hub.json", import.meta.url)).toString());
const many = manyOf(hub);
const PROBLEM = "problems/tracker/radius.yaml";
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
const find = (page: Page) => page.getByRole("combobox", { name: "Find an entry" });
const query = (page: Page) => new URL(page.url()).search;
const focusOf = (page: Page) => new URLSearchParams(query(page)).get("focus");

test("the Hub opens with the map, and the list is one step away", async ({ page }) => {
  await page.goto("./?hub");
  await expect(view(page, "Map")).toHaveAttribute("aria-current", "page");
  await view(page, "List").press("Enter");
  await expect(view(page, "List")).toHaveAttribute("aria-current", "page");
  await expect(view(page, "List")).toBeFocused();
  await expect(page.locator(".hub-row").first()).toBeVisible();
  expect(query(page)).toBe("?hub&kind=study");
  await view(page, "Map").click();
  await expect(map(page)).toBeFocused();
  expect(query(page)).toBe("?hub");
  // another arrangement is no step for Back
  await view(page, "Groups").click();
  await expect(view(page, "Groups")).toHaveAttribute("aria-current", "page");
  expect(query(page)).toBe("?hub&view=groups");
  await page.goBack();
  await expect(page.locator(".hub-row").first()).toBeVisible();
  expect(query(page)).toBe("?hub&kind=study");
});

for (const width of [1440, 390])
  test(`the views stay in their place, ${width} px wide`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await page.goto("./?hub");
    const box = () => page.getByRole("navigation", { name: "View" }).boundingBox();
    const before = await box();
    expect(before).not.toBeNull();
    for (const name of ["Columns", "Groups", "List", "Map"]) {
      await view(page, name).click();
      await expect(view(page, name)).toHaveAttribute("aria-current", "page");
      expect(await box(), name).toEqual(before);
    }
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
  for (const { key } of problem.samples) expect(uses).toContain(key);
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
  expect(query(page)).toBe("?hub");
});

test("the page of an entry leads to it on the map", async ({ page }) => {
  await page.goto(`./?hub=${encodeURIComponent(PROBLEM)}`);
  await page.getByRole("link", { name: "Show on the map" }).click();
  await expect(panel(page)).toContainText(PROBLEM_TITLE);
  expect(focusOf(page)).toBe(PROBLEM);
});

test("the keyboard reaches and chooses entries, and the map is one stop", async ({ page }) => {
  await publish(page, many);
  await page.goto("./?hub");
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
  await expect(said).toContainText("Chosen: ");
  await page.keyboard.press("ArrowUp");
  await expect(said).not.toContainText("Chosen: ");
  await page.keyboard.press("Escape");
  await expect(said).toBeEmpty(); // so that the next one is read out, even the same

  await page.keyboard.press("/");
  await expect(find(page)).toBeFocused();
  await find(page).fill("Measurement 7 ");
  await page.keyboard.press("Enter");
  await expect(panel(page)).toContainText("Measurement 7 ");
  await expect(find(page)).toHaveValue("");
});

test("Page Down reaches every entry, and Page Up goes back", async ({ page }) => {
  await page.goto("./?hub&view=groups");
  await map(page).focus();
  const said = page.locator("main > [role=status]");
  const all = [hub.studies, hub.problems, hub.measurements, hub.samples].flat().length;
  const seen: string[] = [];
  for (let i = 0; i < all; i++) {
    await page.keyboard.press("PageDown");
    await expect(said).not.toHaveText(seen.at(-1) ?? "");
    seen.push((await said.textContent()) ?? "");
  }
  expect(new Set(seen).size).toBe(all);
  await page.keyboard.press("PageDown");
  await expect(said).toHaveText(seen[0] ?? "");
  await page.keyboard.press("PageUp");
  await expect(said).toHaveText(seen.at(-1) ?? "");
});

test("a click on a mark chooses it, one beside it clears", async ({ page }) => {
  await page.goto("./?hub&view=columns"); // no names of areas here, which could be clicked, too
  await page.waitForTimeout(1300); // the entries have spread
  const box = await map(page).boundingBox();
  if (!box) throw new Error("no map");
  let at: [number, number] | null = null;
  for (let y = box.y + 90; y < box.y + box.height - 110 && !at; y += 22)
    for (let x = box.x + 60; x < box.x + box.width - 60 && !at; x += 22) {
      await page.mouse.move(x, y);
      if ((await map(page).getAttribute("data-pointing")) === "true") at = [x, y];
    }
  if (!at) throw new Error("no entry on the map");
  await page.mouse.click(...at);
  await expect(panel(page)).toBeVisible();
  expect(focusOf(page)).not.toBeNull();
  await page.waitForTimeout(700); // it came nearer
  await page.mouse.click(box.x + 6, box.y + 100);
  await expect(panel(page)).toHaveCount(0);
});

test("a pointer that crosses the map leaves its names", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("./?hub");
  await page.waitForTimeout(400);
  const before = await map(page).screenshot();
  await page.mouse.move(6, 300);
  await page.mouse.move(8, 302);
  await expect(map(page)).toHaveAttribute("data-pointing", "false");
  await page.waitForTimeout(200);
  expect((await map(page).screenshot()).equals(before)).toBe(true);
});

test("another entry is read from its start, and the one chosen is not gone back to", async ({
  page,
}) => {
  await publish(page, many);
  await page.setViewportSize({ width: 1200, height: 420 });
  await page.goto(`./?hub&view=map&focus=${encodeURIComponent(many.problems[3].key)}`);
  const top = () => panel(page).evaluate((each) => each.scrollTop);
  await panel(page).evaluate((each) => each.scrollTo(0, 200));
  expect(await top()).toBeGreaterThan(0);
  const back = panel(page).getByRole("button", { name: "Back to the entry before" });
  for (const [title, times] of [
    [many.problems[3].title, 0],
    [many.problems[4].title, 1],
  ] as const) {
    await find(page).fill(title);
    await page.keyboard.press("Enter");
    await expect(panel(page).getByRole("heading", { level: 2 })).toHaveText(title);
    await expect(back).toHaveCount(times);
  }
  expect(await top()).toBe(0);
});

test("an entry that is gone is said on a phone, too, and Escape forgets it", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 });
  await page.goto("./?hub&view=map&focus=problems/gone.yaml");
  await expect(page.getByText("problems/gone.yaml is not in the Hub.")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect.poll(() => query(page)).toBe("?hub");
  // also one that is too long for the window
  const long = `problems/${"gone_".repeat(20)}.yaml`;
  await page.goto(`./?hub&view=map&focus=${long}`);
  const said = page.getByRole("status").filter({ hasText: "is not in the Hub." });
  const box = await said.boundingBox();
  expect((box?.x ?? 0) + (box?.width ?? 999)).toBeLessThanOrEqual(390);
});

test("on a phone the map reaches the end of the window, and the footer is below it", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 800 });
  await page.goto("./?hub&view=map");
  const map = await page.locator(".atlas").boundingBox();
  expect((map?.y ?? 0) + (map?.height ?? 0)).toBeCloseTo(800, 0);
  const footer = page.locator(".app > .footer");
  await expect(footer).not.toBeInViewport();
  await page.evaluate(() => scrollTo(0, document.documentElement.scrollHeight));
  await expect(footer).toBeInViewport({ ratio: 1 });
});

test("a kind is highlighted, and the address says so", async ({ page }) => {
  await page.goto("./?hub");
  const kind = page
    .getByRole("group", { name: "Highlight" })
    .getByRole("button", { name: "Measurements" });
  await kind.click();
  await expect(kind).toHaveAttribute("aria-pressed", "true");
  expect(query(page)).toBe("?hub&view=map&kind=measurement");
  await kind.click();
  expect(query(page)).toBe("?hub");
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

test("Back finds the map where it was, also after a choice that did not move it", async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  for (const name of ["Map", "Columns", "Groups"]) {
    await page.goto("./?hub");
    await view(page, name).click();
    await find(page).fill(PROBLEM_TITLE);
    await page.keyboard.press("Enter");
    await expect(panel(page)).not.toHaveCSS("box-shadow", "none");
    await page.waitForTimeout(400);
    const spot = () => page.evaluate(() => history.state?.spot);
    const before = await spot();
    await panel(page).getByRole("link", { name: "Open page" }).click();
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(PROBLEM_TITLE);
    await page.goBack();
    await expect(panel(page)).toBeVisible();
    await page.waitForTimeout(400);
    expect(await spot(), name).toEqual(before);
  }
});

test("the map fits a window that changed meanwhile, and keeps what is left of a choice", async ({
  page,
}) => {
  await publish(page, many);
  const spot = async () => {
    await expect(map(page)).toBeVisible();
    await page.waitForTimeout(400);
    return page.evaluate(() => history.state?.spot);
  };
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.setViewportSize({ width: 800, height: 800 });
  await page.goto("./?hub");
  const small = await spot();
  await page.setViewportSize({ width: 1440, height: 900 });
  expect((await spot()).zoom).toBeGreaterThan(small.zoom * 1.1);
  await view(page, "List").click();
  await page.setViewportSize({ width: 800, height: 800 });
  await page.goBack();
  expect((await spot()).zoom).toBeCloseTo(small.zoom, 3);

  // an entry that is out of sight is come back to by finding it again
  await find(page).fill(many.problems[3].title);
  await page.keyboard.press("Enter");
  const near = await spot();
  await page.getByRole("button", { name: "Show all" }).click();
  expect((await spot()).zoom).toBeLessThan(near.zoom);
  await find(page).fill(many.problems[3].title);
  await page.keyboard.press("Enter");
  expect((await spot()).zoom).toBeCloseTo(near.zoom, 3);
  // it is that one the map stays with, also while another one is pointed at
  await map(page).focus();
  await page.keyboard.press("ArrowRight");
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.waitForTimeout(200);
  await page.setViewportSize({ width: 800, height: 800 });
  const again = await spot();
  await page.keyboard.press("Escape");
  await page.keyboard.press("Escape");
  await expect(panel(page)).toHaveCount(0);
  await page.setViewportSize({ width: 800, height: 780 });
  expect((await spot()).zoom).toBeCloseTo(again.zoom, 3);
});

test("what is left of a choice is kept without another move", async ({ page }) => {
  await page.goto(`./?hub&focus=${encodeURIComponent(PROBLEM)}`);
  await expect(panel(page)).toBeVisible();
  await expect.poll(() => page.evaluate(() => history.state?.spot?.isNear)).toBe(true);
  await map(page).focus();
  await page.keyboard.press("Escape");
  await expect(panel(page)).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => history.state?.spot?.isNear)).toBe(false);
});

test("a map that shows all does so again, also of a Hub that has grown", async ({ page }) => {
  const zoom = async () => {
    await expect(map(page)).toBeVisible();
    await page.waitForTimeout(400);
    return page.evaluate(() => history.state?.spot.zoom);
  };
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("./?hub");
  await zoom();
  await publish(page, many);
  await page.reload();
  const grown = await zoom();
  await page.goto("./");
  await page.goto("./?hub");
  expect(await zoom()).toBeCloseTo(grown, 3);

  // with an entry chosen, too, before and after another size
  await page.goto(`./?hub&view=map&focus=${encodeURIComponent(many.problems[3].key)}`);
  const near = await zoom();
  await page.setViewportSize({ width: 1200, height: 700 });
  const resized = await zoom();
  await page.getByRole("button", { name: "Show all" }).click();
  const all = await zoom();
  expect(all).toBeLessThan(near * 0.8);
  expect(resized).toBeGreaterThan(all * 1.5);
  await page.reload();
  expect(await zoom()).toBeCloseTo(all, 3);
  await page.setViewportSize({ width: 1440, height: 890 });
  expect(await zoom()).toBeLessThan(near * 0.8);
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
  const oneDay = Object.fromEntries(
    ["studies", "problems", "samples", "measurements"].map((name) => [
      name,
      hub[name].map((each: object) => ({ ...each, added: "2026-12-01" })),
    ]),
  );
  await publish(page, { ...hub, ...oneDay });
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

test("on a day before, an entry is not found by what it was used with later", async ({ page }) => {
  const CLD = "FCCee/CLD/compact/CLD_o2_v09/CLD_o2_v09.xml";
  const dated = (all: object[], added: string) => all.map((each) => ({ ...each, added }));
  await publish(page, {
    ...hub,
    measurements: dated(hub.measurements, "2026-01-01"),
    ...Object.fromEntries(
      ["studies", "problems", "samples"].map((name) => [name, dated(hub[name], "2026-02-01")]),
    ),
    problems: dated(hub.problems, "2026-02-01").map((problem) => ({ ...problem, geometry: CLD })),
  });
  await page.goto("./?hub");
  await find(page).fill("CLD");
  const found = page.locator(".atlas-found a[data-key]");
  await expect(found.first()).toBeVisible();
  const strip = page.getByRole("group", { name: "The Hub over time" });
  await strip.getByRole("slider", { name: "Day" }).fill("0");
  await expect(page.locator(".atlas-found")).toContainText("Nothing found");
  await expect(page.getByRole("listbox")).toHaveCount(0);
  // nor does its panel say so
  const { key } = hub.measurements.find(({ title }: { title: string }) => !title.includes("CLD"));
  await page.goto(`./?hub&focus=${encodeURIComponent(key)}`);
  await expect(panel(page)).toContainText("Measurement · CLD");
  await strip.getByRole("slider", { name: "Day" }).fill("0");
  await expect(panel(page)).toContainText("Measurement");
  await expect(panel(page)).not.toContainText("CLD");
  await find(page).fill("CLD");
  await strip.getByRole("button", { name: "Now" }).click();
  await expect(found.first()).toBeVisible();
});

test("on a phone, the days stop where the panel covers them", async ({ page }) => {
  await publish(page, many);
  await page.setViewportSize({ width: 390, height: 800 });
  await page.goto("./?hub");
  const strip = page.locator(".atlas-time");
  const day = () => strip.locator("input").inputValue();
  await strip.getByRole("button", { name: "Play" }).click();
  await expect.poll(async () => Number(await day()), { timeout: 15_000 }).toBeGreaterThan(300);
  await find(page).fill("energy");
  await page.keyboard.press("Enter");
  await expect(panel(page)).toBeVisible();
  await expect(strip).toBeHidden();
  await page.waitForTimeout(100);
  const before = await day();
  await page.waitForTimeout(500);
  expect(await day()).toBe(before);
  await page.keyboard.press("Escape");
  await expect(strip.getByRole("button", { name: "Play" })).toBeVisible();
});

test("the day stays while an entry is read, and leads to none that was not there", async ({
  page,
}) => {
  const day = (of: { added: string }) => of.added;
  const problem = many.problems.find(
    ({ samples, added }: { samples: { key: string }[]; added: string }) =>
      many.samples.some(
        (each: { key: string; added: string }) =>
          samples.some(({ key }) => key === each.key) && each.added < added,
      ),
  );
  const sample = many.samples.find(
    (each: { key: string; added: string }) =>
      problem.samples.some(({ key }: { key: string }) => key === each.key) &&
      each.added < problem.added,
  );
  const all = [many.studies, many.problems, many.samples, many.measurements].flat().map(day).sort();
  const since = (Date.parse(sample.added) - Date.parse(all[0] ?? "")) / 86_400_000;
  await publish(page, many);
  await page.goto(`./?hub&view=map&focus=${encodeURIComponent(problem.key)}`);
  await panel(page).locator(`a[data-key="${sample.key}"]`).first().click();
  const back = panel(page).getByRole("button", { name: "Back to the entry before" });
  await expect(back).toBeVisible();
  const strip = page.getByRole("group", { name: "The Hub over time" });
  const slider = strip.getByRole("slider", { name: "Day" });
  await slider.fill(String(since));
  await expect(panel(page)).toContainText(sample.title);
  await expect(back).toHaveCount(0);

  await panel(page).getByRole("link", { name: "Open page" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(sample.title);
  await page.goBack();
  await expect(slider).toHaveValue(String(since));
  await expect(panel(page)).toContainText(sample.title);

  // many small steps of a touchpad are few days
  await strip.hover();
  for (let i = 0; i < 3; i++) await page.mouse.wheel(0, 1);
  await expect(slider).toHaveValue(String(since));
  await page.mouse.wheel(0, 100);
  await expect(slider).not.toHaveValue(String(since));
  await strip.getByRole("button", { name: "Now" }).click();
  await expect(slider).toBeFocused();
});

test("a Hub that has grown shows what is new, and a day that played is come back to", async ({
  page,
}) => {
  await page.goto("./?hub");
  await expect(map(page)).toBeVisible();
  await page.waitForTimeout(400); // the place is kept
  await publish(page, many);
  await page.reload();
  const strip = page.getByRole("group", { name: "The Hub over time" });
  await expect(strip).toContainText("299 entries");

  await strip.getByRole("button", { name: "Play" }).click();
  await page.waitForTimeout(1200);
  await view(page, "List").click();
  await page.goBack();
  await expect(strip).toBeVisible();
  await expect(strip).not.toContainText("299 entries");
});

test("on a phone, the strip of time leaves the panel its size", async ({ page }) => {
  await publish(page, many);
  await page.setViewportSize({ width: 390, height: 800 });
  await page.goto(`./?hub&view=map&focus=${encodeURIComponent(many.problems[3].key)}`);
  const [box, field] = [await panel(page).boundingBox(), await find(page).boundingBox()];
  expect(box?.y).toBeGreaterThan((field?.y ?? 999) + (field?.height ?? 0) + 100);
});

test("the search is small, and grows while it is used", async ({ page }) => {
  await page.goto("./?hub");
  const width = async () => (await page.locator(".atlas-find").boundingBox())?.width ?? 0;
  expect(await width()).toBeLessThan(250);
  await find(page).click();
  await expect.poll(width).toBeGreaterThan(330);
  await map(page).focus();
  await expect.poll(width).toBeLessThan(250);
});

test("the arrow keys go through what is found, and all of it is one step away", async ({
  page,
}) => {
  await publish(page, many);
  await page.goto("./?hub");
  await find(page).fill("energy");
  const active = page.locator('.atlas-found [data-active="true"]');
  const first = await active.getAttribute("data-key");
  await page.keyboard.press("ArrowDown");
  await expect(active).not.toHaveAttribute("data-key", first ?? "");
  const key = await active.getAttribute("data-key");
  await expect(find(page)).toHaveAttribute("aria-activedescendant", "atlas-found-1");
  await expect(page.locator("#atlas-found-1")).toHaveAttribute("data-key", key ?? "");
  await expect(page.getByRole("option", { selected: true })).toHaveCount(1);
  await page.keyboard.press("Enter");
  await expect.poll(() => focusOf(page)).toBe(key);
  await find(page).fill("energy");
  await page.getByRole("link", { name: /^All \d+ matches/ }).click();
  await expect(page.locator(".hub-row").first()).toBeVisible();
  expect(query(page)).toBe("?hub&q=energy");
});

test("another search is shown from its first result", async ({ page }) => {
  await publish(page, many);
  await page.setViewportSize({ width: 390, height: 500 });
  await page.goto("./?hub");
  await find(page).fill("energy");
  await page.keyboard.press("ArrowUp");
  const active = page.locator('.atlas-found [data-active="true"]');
  const list = page.locator(".atlas-found");
  const isSeen = async () => {
    const [box, all] = [await active.boundingBox(), await list.boundingBox()];
    return box !== null && all !== null && box.y >= all.y - 1 && box.y < all.y + all.height;
  };
  await expect.poll(() => list.evaluate((each) => each.scrollTop)).toBeGreaterThan(0);
  await page.keyboard.press("Space");
  await expect(page.locator(".atlas-found a").first()).toHaveAttribute("data-active", "true");
  expect(await isSeen()).toBe(true);
});

test("Escape closes the search from its results, too, and keeps the entry", async ({ page }) => {
  await publish(page, many);
  await page.goto(`./?hub&view=map&focus=${encodeURIComponent(many.problems[3].key)}`);
  await find(page).fill("energy");
  await page.keyboard.press("Tab");
  await expect(page.locator(".atlas-found a").first()).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(page.locator(".atlas-found")).toHaveCount(0);
  await expect(find(page)).toBeFocused();
  await expect(panel(page)).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(panel(page)).toHaveCount(0);
});

test("what is picked in the search stays picked while days are played", async ({ page }) => {
  await publish(page, many);
  await page.goto("./?hub");
  const strip = page.locator(".atlas-time");
  const day = (at: number) =>
    strip.locator("input").evaluate((each: HTMLInputElement, at) => {
      const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      set?.call(each, String(Math.round(Number(each.max) * at)));
      each.dispatchEvent(new Event("input", { bubbles: true }));
    }, at);
  await day(0.5);
  await find(page).fill("energy");
  await page.keyboard.press("ArrowDown");
  const rows = page.locator(".atlas-found a[data-key]");
  const keys = () => rows.evaluateAll((all) => all.map((each) => each.getAttribute("data-key")));
  const before = await keys();
  await day(0.6);
  await expect.poll(keys).not.toEqual(before);
  await expect(page.locator('.atlas-found [data-active="true"]')).toHaveAttribute(
    "data-key",
    before[1] ?? "",
  );
  // the list it leads to is of today
  const said = await page.getByRole("link", { name: "matches in today’s Hub" }).textContent();
  await day(1);
  const all = Number.parseInt(said ?? "", 10);
  await expect(page.getByRole("link", { name: `All ${all} matches` })).toBeVisible();
});

test("a long group shows its first entries, and all when asked", async ({ page }) => {
  await publish(page, many);
  await page.goto(`./?hub&view=map&focus=${encodeURIComponent(many.measurements[0].key)}`);
  const problems = panel(page).locator("section").first();
  await expect(problems.getByRole("link")).toHaveCount(5);
  await problems.getByRole("button", { name: /^All/ }).click();
  expect(await problems.getByRole("link").count()).toBeGreaterThan(50);
  // the picture leads to what it shows, too
  await panel(page).locator("svg [data-key]").first().click();
  await expect.poll(() => focusOf(page)).not.toBe(many.measurements[0].key);
});

test("a press stops the map where it is, and keeps the choice", async ({ page }) => {
  await page.clock.install(); // so that the press comes while the map still moves
  await publish(page, many);
  await page.goto(`./?hub&focus=${encodeURIComponent(many.problems[3].key)}`);
  await expect(panel(page)).toBeVisible();
  await page.clock.pauseAt(Date.now() + 60_000);
  await page.clock.runFor(3000);
  const spot = () => page.evaluate(() => history.state?.spot);
  const before = await spot();
  await page.getByRole("button", { name: "Show all" }).click();
  await page.mouse.move(30, 200);
  await page.clock.runFor(120);
  await page.mouse.down();
  await page.mouse.up();
  await page.clock.runFor(1500);
  const caught = await spot();
  expect(caught.isFitted).toBe(false);
  expect(caught.zoom).toBeLessThan(before.zoom);
  expect(focusOf(page)).toBe(many.problems[3].key);
  await page.reload();
  await expect(panel(page)).toBeVisible();
  await page.clock.runFor(1500);
  expect((await spot()).zoom).toBeCloseTo(caught.zoom, 3);
});

test("the wheel loses nothing of a fast swipe, is soft in lines, and catches a thrown map", async ({
  page,
}) => {
  await page.clock.install();
  await publish(page, many);
  await page.goto("./?hub");
  await expect(map(page)).toBeVisible();
  await page.clock.pauseAt(Date.now() + 60_000);
  const spot = async () => {
    await page.clock.runFor(2000);
    return page.evaluate(() => history.state?.spot);
  };
  const showAll = async () => {
    await page.getByRole("button", { name: "Show all" }).click();
    return spot();
  };
  const wheel = (deltaY: number, deltaMode = 0) =>
    map(page).dispatchEvent("wheel", { deltaY, deltaMode, clientX: 640, clientY: 360 });
  const all = await spot();

  const swipe = [20, 40, 70, 90, 80, 45, 30, 15];
  for (const by of swipe) {
    await wheel(-by);
    await page.clock.runFor(16);
  }
  const asked = Math.exp(0.0016 * swipe.reduce((sum, by) => sum + by, 0));
  expect((await spot()).zoom / all.zoom).toBeCloseTo(asked, 2);

  // Firefox: three lines are one notch, which takes more than a frame
  await showAll();
  await wheel(-3, 1);
  await page.clock.runFor(20);
  await page.mouse.move(30, 200);
  await page.mouse.down();
  await page.mouse.up();
  expect((await spot()).zoom / all.zoom).toBeLessThan(Math.exp(0.0016 * 48) - 0.01);

  const start = await showAll();
  const toss = async () => {
    await page.mouse.move(700, 300);
    await page.mouse.down();
    for (let x = 680; x >= 560; x -= 20) {
      await page.mouse.move(x, 300);
      await page.clock.runFor(16);
    }
    await page.mouse.up();
  };
  await toss();
  const far = (await spot()).x - start.x;
  await showAll();
  await toss();
  await page.clock.runFor(50);
  await wheel(-1);
  const near = (await spot()).x - start.x;
  expect(near).toBeGreaterThan(0);
  expect(near).toBeLessThan(far * 0.8);
});

test("the menu of colors shows them in high contrast, too", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce", forcedColors: "active" });
  await page.goto("./?hub");
  await page.getByRole("button", { name: "Colors" }).click();
  const marks = page.locator('.atlas-colors .sign[data-kind="measurement"]');
  await expect(marks).toHaveCount(7);
  const looks = await marks.evaluateAll((all) =>
    all.map((each) => {
      const css = getComputedStyle(each);
      return css.backgroundColor + css.backgroundImage + css.color;
    }),
  );
  expect(new Set(looks).size).toBeGreaterThan(4);
});

test("the colors of the Hub are the reader's choice, on every page and next time", async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("./?hub");
  const picture = () => map(page).evaluate((each: HTMLCanvasElement) => each.toDataURL());
  const main = page.locator("main");
  await expect(main).toHaveAttribute("data-scheme", "graphite");
  await page.waitForTimeout(400);
  const before = await picture();
  const button = page.getByRole("button", { name: "Colors" });
  await button.click();
  await expect(page.getByRole("radio", { name: "Graphite" })).toBeChecked();
  await page.getByText("Steel", { exact: true }).click();
  await expect(main).toHaveAttribute("data-scheme", "steel");
  await expect.poll(picture).not.toBe(before);
  await page.keyboard.press("ArrowDown");
  await expect(main).toHaveAttribute("data-scheme", "titanium");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog", { name: "Colors" })).toBeHidden();
  await expect(button).toBeFocused();

  await view(page, "List").click();
  await expect(page.locator("main.hub")).toHaveAttribute("data-scheme", "titanium");
  await page.goto(`./?hub=${encodeURIComponent(PROBLEM)}`);
  await expect(main).toHaveAttribute("data-scheme", "titanium");
});

test("the keyboard chooses the colors, and Escape leads back to the button", async ({ page }) => {
  await page.goto("./?hub");
  const button = page.getByRole("button", { name: "Colors" });
  await button.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("radio", { name: "Graphite" })).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(page.locator("main")).toHaveAttribute("data-scheme", "silver");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog", { name: "Colors" })).toBeHidden();
  await expect(button).toBeFocused();
});

const frameOf = (page: Page) => map(page).evaluate((each) => getComputedStyle(each).boxShadow);

test("the keyboard gets a frame around the map", async ({ page }) => {
  await page.goto("./?hub&kind=study");
  await view(page, "Map").press("Enter");
  await expect(map(page)).toBeFocused();
  expect(await frameOf(page)).not.toBe("none");
});

test.describe("on a phone", () => {
  test.use({ hasTouch: true, isMobile: true, viewport: { width: 390, height: 844 } });

  test("the map has no frame", async ({ page }) => {
    await page.goto("./?hub");
    // as in Safari, which takes a focus set by the page for one of the keyboard
    await map(page).evaluate((each) => each.focus());
    expect(await map(page).evaluate((each) => each.matches(":focus-visible"))).toBe(true);
    expect(await frameOf(page)).toBe("none");
  });
});
