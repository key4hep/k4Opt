import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { expect, type Page, test } from "@playwright/test";
import { averages, made } from "../tests/made";

const read = (path: string) => readFileSync(new URL(path, import.meta.url)).toString();
const grid = JSON.parse(read("../tests/fixtures/grid.json"));
const nested = JSON.parse(read("../tests/fixtures/nested.json"));
const exact = JSON.parse(read("../tests/effects.json"));
const [listed] = JSON.parse(read("../tests/catalog.json")).studies; // what the catalog says of a study

const problems: string[] = [];
test.beforeEach(({ page }) => {
  problems.length = 0;
  page.on("pageerror", (error) => problems.push(String(error)));
  page.on("console", (message) => message.type() === "error" && problems.push(message.text()));
});
test.afterEach(() => expect(problems).toEqual([]));

const tab = (page: Page) => page.getByRole("tab", { name: "Parameter effects" });
const panel = (page: Page, name: string) => page.getByRole("group", { name, exact: true });
const status = (page: Page) => page.locator("button.effect-status"); // not before the averages are there
const selected = (page: Page) => page.locator("tr[aria-selected=true]");

/** Open `content` as a file of the reader's own, at its results. */
async function load(page: Page, content: unknown) {
  await page.goto("./local.html");
  await page.locator("input[type=file]").setInputFiles({
    name: "study.json",
    mimeType: "application/json",
    buffer: Buffer.from(JSON.stringify(content)),
  });
  const results = page.getByRole("button", { name: "Results" });
  await expect(results.or(page.locator(".refused")).first()).toBeVisible();
  if (await results.isVisible()) await results.click();
}

/** Open `content` as a file of the reader's own, at the effects of its parameters. */
async function open(page: Page, content: unknown) {
  await load(page, content);
  await tab(page).click();
}

const digest = (text: string) => createHash("sha256").update(text).digest("hex");

/** Answer the page's requests with `files`; what is asked for. */
async function serve(page: Page, files: Record<string, string>) {
  const asked: string[] = [];
  await page.route("**/data/**", (route) => {
    const path = new URL(route.request().url()).pathname.replace(/^.*\/data\//, "");
    // a published study asks for it on its own, for the link to its recipe
    if (path === "hub.json") return route.fulfill({ json: read("../tests/hub.json") });
    asked.push(path);
    const body = files[path];
    return route.fulfill(body ? { body, contentType: "application/json" } : { status: 404 });
  });
  return asked;
}

/** The files of the study `data` in a publication with its averages, and its entry in the catalog. */
function published(data: { study: { id: string } }, name: string, made: object) {
  const { id } = data.study;
  const study = JSON.stringify(data);
  const snapshot = digest(study);
  const effects = JSON.stringify({ format: "k4opt.effects/1", snapshot, ...made });
  return {
    link: `./?study=${id}&snapshot=${snapshot.slice(0, 16)}&effects=${digest(effects).slice(0, 16)}`,
    entry: {
      ...listed,
      id,
      name,
      title: name,
      snapshot: { sha256: snapshot },
      effects: { sha256: digest(effects) },
    },
    files: {
      [`studies/${id}/snapshots/${snapshot.slice(0, 16)}.json`]: study,
      [`studies/${id}/effects/${digest(effects).slice(0, 16)}.json`]: effects,
    },
  };
}

const catalogOf = (studies: object[]) => JSON.stringify({ format: "k4opt.catalog/1", studies });

/** Open the published study `data` at its averages. */
async function publishOne(page: Page, data: { study: { id: string } }, made: object) {
  const { link, entry, files } = published(data, "made-up", made);
  await serve(page, { "catalog.json": catalogOf([entry]), ...files });
  await page.goto(link);
}

/** Where a value of two parameters is in the middle of a panel's cell, as shares of the panel. */
async function clickAt(page: Page, name: string, across: number, up: number) {
  const box = await panel(page, name).boundingBox();
  if (!box) throw new Error("no panel");
  await page.mouse.click(
    box.x + 7 + across * (box.width - 14),
    box.y + box.height - 7 - up * (box.height - 14),
  );
}

test("the effects of a grid are the means of its trials, of either objective", async ({ page }) => {
  await open(page, { ...grid, effects: exact });
  await expect(status(page)).toHaveText(/Exact averages/);
  await clickAt(page, "ECAL cell size and Pandora ECAL hit threshold", 0.3, 0.6);
  const reading = page.locator(".reading");
  await expect(reading).toContainText(
    "ECAL cell size 5.1 mm, Pandora ECAL hit threshold 0.5: average",
  );
  await page.getByLabel("Objective", { exact: true }).selectOption({ index: 1 });
  await expect(reading).toContainText("91.82 M");
  await clickAt(page, "ECAL cell size", 0.12, 0.5);
  await expect(reading).toContainText("at least 68% of combinations:");
});

test("a trial is selected in the panels, the table and the inspector alike", async ({ page }) => {
  await open(page, made());
  await page.locator('tr[data-trial="3"]').click();
  await expect(page.locator('.matrix [data-kind="selected"][data-trial="3"]')).toHaveCount(10);
  // and the other way round: where trial 5 is drawn
  const [across, up] = [((5 * 7) % 40) / 40, (Math.round(30 * (((5 * 11) % 40) / 40)) + 0) / 30];
  await clickAt(page, "The size and The layers", across, up);
  await expect(selected(page)).toHaveAttribute("data-trial", "5");
});

test("a second click on a trial, or Escape, leaves none selected", async ({ page }) => {
  await open(page, made());
  const circles = page.locator('.matrix [data-kind="selected"]');
  const [across, up] = [((5 * 7) % 40) / 40, Math.round(30 * (((5 * 11) % 40) / 40)) / 30];
  const click = () => clickAt(page, "The size and The layers", across, up);
  await click();
  await expect(selected(page)).toHaveAttribute("data-trial", "5");
  await click();
  await expect(selected(page)).toHaveCount(0);
  await expect(circles).toHaveCount(0);
  await expect(page.getByText("Select a trial in the figure or the table")).toBeVisible();
  // and in the other figures
  await page.getByRole("tab", { name: "Scatter" }).click();
  await expect(selected(page)).toHaveCount(0);
  await tab(page).click();
  // Escape closes the reading first, also from a button in it
  await click();
  await clickAt(page, "The thickness and The material", 0.32, 0.02);
  const reading = page.locator(".reading");
  await reading
    .getByRole("button", { name: /^Select trial/ })
    .first()
    .click();
  await page.keyboard.press("Escape");
  await expect(reading).toHaveCount(0);
  await expect(circles).toHaveCount(10);
  await page.keyboard.press("Escape");
  await expect(circles).toHaveCount(0);
});

test("a click on an average says what it is, and selects a trial only if asked", async ({
  page,
}) => {
  await open(page, made());
  const before = await selected(page).getAttribute("data-trial");
  await clickAt(page, "The thickness and The material", 0.32, 0.02);
  const reading = page.locator(".reading");
  await expect(reading).toContainText("predicted average");
  expect(await selected(page).getAttribute("data-trial")).toBe(before);
  const near = reading.getByRole("button", { name: /^Select trial/ }).nth(1);
  const number = (await near.textContent()) ?? "";
  expect(number).not.toBe(before);
  await near.click();
  await expect(selected(page)).toHaveAttribute("data-trial", number);
  await reading.getByRole("button", { name: /^Close/ }).click();
  await expect(reading).toHaveCount(0);
});

test("a panel fills the figure, is read by keyboard, and Escape brings back the others", async ({
  page,
}) => {
  await open(page, made());
  await page.getByRole("button", { name: "Enlarge The size and The layers" }).focus();
  await page.keyboard.press("Enter");
  const large = panel(page, "The size and The layers");
  await expect(large).toBeFocused();
  await expect(page.locator(".panel")).toHaveCount(1);
  for (const key of ["ArrowRight", "ArrowRight", "ArrowUp", "ArrowUp"])
    await page.keyboard.press(key);
  await expect(page.locator(".reading")).toContainText("The size 7.5 mm, The layers 30");
  await expect(page.locator(".reading")).toContainText("No valid trials nearby.");
  await page.keyboard.press("Escape");
  await expect(page.locator(".panel")).toHaveCount(10);
  await expect(page.getByRole("button", { name: "Enlarge The size and The layers" })).toBeFocused();
});

test("cuts fade trials, and leave the averages", async ({ page }) => {
  await open(page, made());
  const drawn = () =>
    page.locator(".matrix canvas").evaluate((canvas: HTMLCanvasElement) => canvas.toDataURL());
  const isDrawn = () =>
    page.locator(".matrix canvas").evaluate((canvas: HTMLCanvasElement) => {
      const { data } =
        canvas.getContext("2d")?.getImageData(0, 0, canvas.width, canvas.height) ?? {};
      return data?.some((part) => part > 0) ?? false;
    });
  await expect.poll(isDrawn).toBe(true);
  const before = await drawn();
  await page.getByRole("button", { name: /^infeasible|^no result/ }).click();
  await expect(page.getByText("Cuts fade trials but do not change the averages")).toBeVisible();
  await expect.poll(drawn).not.toBe(before);
  await expect(status(page)).toHaveText(/Predicted averages/);
});

test("a panel put away while it filled the figure does not fill it once it is back", async ({
  page,
}) => {
  await open(page, made());
  await page.getByRole("button", { name: "Enlarge The size and The material" }).click();
  await expect(page.getByRole("button", { name: "Show all panels" })).toHaveCSS("opacity", "1");
  await page.getByRole("button", { name: "Parameters" }).click();
  const material = page.getByRole("checkbox", { name: "The material" });
  await material.uncheck();
  await expect(page.locator(".panel")).toHaveCount(6);
  await material.check();
  await expect(page.locator(".panel")).toHaveCount(10);
});

test("an average of a parameter put away is not read once it is back", async ({ page }) => {
  await open(page, made());
  await clickAt(page, "The thickness and The material", 0.32, 0.02);
  await expect(page.locator(".reading")).toBeVisible();
  await page.getByRole("button", { name: "Parameters" }).click();
  const material = page.getByRole("checkbox", { name: "The material" });
  await material.uncheck();
  await expect(page.locator(".panel")).toHaveCount(6);
  await material.check();
  await expect(page.locator(".panel")).toHaveCount(10);
  await expect(page.locator(".reading")).toHaveCount(0);
});

test("the parameters are chosen and put in another order", async ({ page }) => {
  await open(page, made());
  await page.getByRole("button", { name: "Parameters" }).click();
  const menu = page.getByRole("dialog", { name: "Parameters" });
  await menu.getByRole("checkbox", { name: "The material" }).uncheck();
  await expect(page.locator(".panel")).toHaveCount(6);
  await menu.getByRole("button", { name: "Move The layers up" }).click();
  await expect(panel(page, "The layers and The size")).toBeVisible();
  await menu.getByRole("button", { name: "Back to the first ones" }).click();
  await expect(page.locator(".panel")).toHaveCount(10);
});

test("how the averages were made is told in a few facts, with model and software", async ({
  page,
}) => {
  await open(page, made());
  await status(page).click();
  const told = page.getByRole("dialog", { name: "Predicted averages" });
  await expect(told).toContainText("averaged over the full ranges");
  await expect(told).toContainText("Prediction quality0.81");
  await told.getByText("Model and software").click();
  await expect(told).toContainText("scikit-learn");
});

test("the label opens a panel that stays in the window, also when it gets longer", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 560 });
  await publishOne(page, made(null), averages(grid.study.id));
  await status(page).click();
  const told = page.getByRole("dialog", { name: "Predicted averages" });
  await told.getByText("Model and software").click();
  await expect
    .poll(async () => {
      const box = await told.boundingBox();
      return box && box.y + box.height;
    })
    .toBeLessThanOrEqual(560);
});

test("an objective in several units is told, and another can be chosen", async ({ page }) => {
  const data = structuredClone(grid);
  data.trials.forEach(
    (trial: { assessment: { objectives: { unit: string }[] } | null }, i: number) => {
      const first = trial.assessment?.objectives?.[0];
      if (first && i % 2) first.unit = "mm";
    },
  );
  await open(page, data);
  await expect(page.getByText(/is recorded in several units/).first()).toBeVisible();
  await page.getByLabel("Objective", { exact: true }).selectOption({ index: 1 });
  await expect(page.locator(".panel").first()).toBeVisible();
});

test.describe("on a touch screen", () => {
  test.use({ hasTouch: true, isMobile: true, viewport: { width: 390, height: 844 } });
  test("a panel shows the button that enlarges it", async ({ page }) => {
    await open(page, made());
    const button = page.getByRole("button", { name: "Enlarge The size and The layers" });
    await expect(button).toHaveCSS("opacity", "1");
    await button.tap();
    await expect(page.locator(".panel")).toHaveCount(1);
  });
});

test("a file without averages shows its trials, and says how to get them", async ({ page }) => {
  await open(page, made(null));
  await expect(status(page)).toHaveText(/Measurements only/);
  await expect(
    page.locator(".note").getByText(/No averages in this file\. Export the study again/),
  ).toBeVisible();
  await expect(page.locator(".panel")).toHaveCount(10);
  await open(page, made({ ...averages(grid.study.id), studies: [{}] }));
  await expect(page.locator(".note").getByText(/^Averages not shown:/)).toBeVisible();
});

test("one varied parameter has no tab: the scatter plot shows its effect", async ({ page }) => {
  await load(page, nested); // which varies one parameter at each level
  await expect(page.locator(".plot")).toBeVisible();
  await expect(tab(page)).toHaveCount(0);
  await page.locator(".explore").first().click();
  await expect(page.locator(".plot")).toBeVisible();
  await expect(tab(page)).toHaveCount(0);
});

test("the panels are downloaded as an image, with what is said beside them", async ({ page }) => {
  await open(page, made());
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: "Download as PNG" }).click(),
  ]);
  expect(download.suggestedFilename()).toBe("π⁰-photons-resolved-Parameter-effects.png");
});

for (const [where, width, height] of [
  ["phone", 390, 844],
  ["laptop", 1280, 720],
] as const)
  test(`a ${where} has room for the panels, without scrolling sideways`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await open(page, made());
    await expect(page.locator(".panel").first()).toBeVisible();
    const over = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(over).toBe(0);
  });

test.describe("published averages", () => {
  const { id } = grid.study;
  const study = JSON.stringify(made(null));
  const snapshot = digest(study);
  const file = (skill: number) => {
    const held = averages(id);
    for (const { objectives } of held.studies) for (const each of objectives) each.skill = skill;
    return JSON.stringify({ format: "k4opt.effects/1", snapshot, ...held });
  };
  const [first, second] = [file(0.61), file(0.72)];
  const name = (text: string) => digest(text).slice(0, 16);
  const link = `./?study=${id}&snapshot=${snapshot.slice(0, 16)}`;

  /** The publication, whose catalog names the averages `latest`; and what is asked of it. */
  async function publish(page: Page, latest: string | null) {
    const entry = {
      ...listed,
      id,
      snapshot: { sha256: snapshot },
      effects: latest && { sha256: digest(latest) },
    };
    const files: Record<string, string> = {
      "catalog.json": catalogOf([entry]),
      [`studies/${id}/snapshots/${snapshot.slice(0, 16)}.json`]: study,
      [`studies/${id}/effects/${name(first)}.json`]: first,
      [`studies/${id}/effects/${name(second)}.json`]: second,
    };
    return serve(page, files);
  }

  test("are asked for once they are looked at, and named in the address", async ({ page }) => {
    const asked = await publish(page, second);
    await page.goto(`${link}&view=results`);
    await expect(tab(page)).toBeVisible();
    expect(asked.filter((path) => path.includes("/effects/"))).toEqual([]);
    await tab(page).click();
    await expect(status(page)).toHaveText(/Predicted averages/);
    await expect(page).toHaveURL(new RegExp(`effects=${name(second)}`));
    await page.getByRole("tab", { name: "Scatter" }).click();
    await expect(page).not.toHaveURL(/effects=/);
  });

  test("stay those of the link when others are made later, which it tells", async ({ page }) => {
    await publish(page, second);
    await page.goto(`${link}&effects=${name(first)}`);
    await expect(tab(page)).toHaveAttribute("aria-selected", "true");
    await page.locator('tr[data-trial="3"]').click();
    await status(page).click();
    await expect(page.getByRole("dialog", { name: "Predicted averages" })).toContainText("0.61");
    await page.keyboard.press("Escape");
    await page.getByRole("link", { name: "Newer averages" }).click();
    await expect(page).toHaveURL(new RegExp(`effects=${name(second)}`));
    await expect(selected(page)).toHaveAttribute("data-trial", "3");
    await status(page).click();
    await expect(page.getByRole("dialog", { name: "Predicted averages" })).toContainText("0.72");
    await expect(page.getByRole("link", { name: "Newer averages" })).toHaveCount(0);
  });

  test("that are not there leave the study, and no others in their place", async ({ page }) => {
    await publish(page, second);
    await page.goto(`${link}&effects=${"0".repeat(16)}`);
    await expect(
      page.locator(".note").getByText(/not shown: the publication holds no such averages/),
    ).toBeVisible();
    await expect(page.locator(".panel")).toHaveCount(10);
    expect(problems.splice(0)).toHaveLength(1); // the browser's own word of the 404
  });

  test("are not missed where a study has none", async ({ page }) => {
    await publish(page, null);
    await page.goto(`${link}&view=results`);
    await tab(page).click();
    await expect(page.locator(".note").getByText("No averages for this study.")).toBeVisible();
  });

  /** Two studies with a map, the first at its averages. */
  async function two(page: Page) {
    const [one, other] = [id, `${id.slice(0, -1)}${id.endsWith("0") ? 1 : 0}`].map((id, i) => {
      const data = structuredClone(grid);
      data.study.id = id;
      const [held] = exact.studies;
      return published(data, `study-${i}`, { ...exact, studies: [{ ...held, id }] });
    });
    if (!one || !other) throw new Error("no two studies");
    const asked = await serve(page, {
      "catalog.json": catalogOf([one.entry, other.entry]),
      ...one.files,
      ...other.files,
    });
    await page.goto(one.link);
    await expect(status(page)).toHaveText(/Exact averages/);
    const next = async () => {
      await page
        .getByRole("button", { name: /study-0/ })
        .first()
        .click();
      await page.getByText("study-1").first().click();
      await expect(page).toHaveURL(new RegExp(other.entry.id));
    };
    return { asked, next };
  }

  test("asked for by a link are not shown again of the next study", async ({ page }) => {
    const { next } = await two(page);
    await page.getByRole("tab", { name: "Scatter" }).click();
    await next();
    await expect(page.getByRole("tab", { name: "Scatter" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
  });

  test("are checked with the whole checksum of the catalog", async ({ page }) => {
    const { link, entry, files } = published(made(null), "made-up", averages(id));
    const { sha256 } = entry.effects;
    entry.effects.sha256 = `${sha256.slice(0, 16)}${"0".repeat(48)}`; // the name fits, the rest not
    await serve(page, { "catalog.json": catalogOf([entry]), ...files });
    await page.goto(link);
    await expect(page.locator(".note").getByText(/their checksum differs/)).toBeVisible();
  });

  test("are left again by Back, and the address names what is shown", async ({ page }) => {
    const { next } = await two(page);
    await page.getByRole("tab", { name: "Scatter" }).click();
    const before = page.url();
    expect(before).not.toContain("effects=");
    await next();
    await tab(page).click();
    await expect(page).toHaveURL(/effects=/);
    await page.goBack();
    await expect(page).toHaveURL(before);
    await expect(page.getByRole("tab", { name: "Scatter" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    await page.goForward();
    await expect(page).toHaveURL(/effects=/);
    await expect(tab(page)).toHaveAttribute("aria-selected", "true");
  });

  test("of the next study are not asked for while its map is shown", async ({ page }) => {
    const { asked, next } = await two(page);
    await page.getByRole("button", { name: "Study", exact: true }).click();
    await next();
    const effects = () => asked.filter((path) => path.includes("/effects/")).length;
    await expect(page.locator(".study")).toHaveAttribute("data-view", "study");
    expect(effects()).toBe(1);
    await page.getByRole("button", { name: "Results" }).click();
    await expect(status(page)).toHaveText(/Exact averages/); // as the study before was left
    expect(effects()).toBe(2);
  });
});

test("Escape closes the panel and the reading first, wherever the keyboard is", async ({
  page,
}) => {
  await open(page, made());
  const circle = page.locator('.matrix [data-kind="selected"][data-trial="3"]');
  const reading = page.locator(".reading");
  await page.locator('tr[data-trial="3"]').click();
  await clickAt(page, "The thickness and The material", 0.32, 0.02);
  await expect(reading).toBeVisible();
  await page.getByRole("button", { name: "Enlarge The thickness and The material" }).click();
  await expect(page.locator(".panel")).toHaveCount(1);
  await page.locator('tr[data-trial="3"]').focus();
  await expect(circle).toHaveCount(1);
  await page.keyboard.press("Escape");
  await expect(page.locator(".panel")).toHaveCount(10);
  await expect(reading).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(reading).toHaveCount(0);
  await expect(circle).toHaveCount(10);
  await expect(page.locator('tr[data-trial="3"]')).toBeFocused(); // the keyboard stays there
  await page.keyboard.press("Escape");
  await expect(circle).toHaveCount(0);
});

/** Keep the trials from number `from` on, and hide the others. */
async function keepFrom(page: Page, from: number) {
  await page.getByRole("button", { name: "Cut", exact: true }).click();
  const editor = page.getByRole("dialog", { name: "Cut" });
  await editor.getByLabel("Keep trials by").selectOption({ label: "Trial" });
  await editor.getByLabel(/^From/).fill(String(from));
  await editor.getByRole("button", { name: "Apply" }).click();
  await page.getByLabel("Show excluded trials").uncheck();
}

for (const name of ["The size and The layers", "The thickness and The material"])
  test(`a hidden trial is let go of by a click on its circle, also among others: ${name}`, async ({
    page,
  }) => {
    await open(page, made());
    await page.locator('tr[data-trial="5"]').click();
    await keepFrom(page, 6); // of which some are at the same place, or near
    const circles = page.locator('.matrix [data-kind="selected"]');
    await expect(circles).toHaveCount(10);
    const names = await page
      .locator(".panel")
      .evaluateAll((all) => all.map((each) => each.getAttribute("aria-label")));
    const circle = circles.nth(names.indexOf(name)).locator("circle").last();
    const box = await circle.boundingBox();
    if (!box) throw new Error("no circle");
    const [x, y] = [box.x + box.width / 2, box.y + box.height / 2];
    await page.mouse.move(x, y);
    await expect(page.getByRole("tooltip")).toContainText("trial 5:");
    await page.mouse.click(x, y);
    await expect(circles).toHaveCount(0);
    // nothing of it stays, though the pointer does
    await expect(page.locator('.matrix [data-kind="hovered"]')).toHaveCount(0);
    await expect(page.getByRole("tooltip")).toHaveCount(0);
  });

test("the scatter plot lets go of the selected one of several trials at one place", async ({
  page,
}) => {
  await load(page, made());
  for (const [axis, name] of [
    ["Horizontal axis", "The thickness"],
    ["Vertical axis", "The material"],
  ] as const) {
    const choice = page.getByLabel(axis);
    const value = await choice
      .locator("option", { hasText: name })
      .first()
      .evaluate((option: HTMLOptionElement) => option.value);
    await choice.selectOption(value);
  }
  const outline = page.locator(".plot .traceselected .point");
  const label = page.locator(".hoverlayer .hovertext");
  const letGo = async (number: number) => {
    await page.locator(`tr[data-trial="${number}"]`).click();
    if ((await selected(page).count()) === 0)
      await page.locator(`tr[data-trial="${number}"]`).click();
    return async () => {
      await expect(async () => {
        await page.mouse.move(700, 20);
        await outline.hover({ force: true });
        await expect(label).toContainText(`trial ${number}:`, { timeout: 300 });
      }).toPass();
      await outline.click({ force: true });
      await expect(selected(page)).toHaveCount(0);
      await expect(outline).toHaveCount(0);
    };
  };
  for (const number of [5, 8]) await (await letGo(number))();
  const click = await letGo(5);
  await keepFrom(page, 6);
  await click();
  await expect(label.filter({ hasText: "trial 5:" })).toHaveCount(0);
});

test("a trial selected elsewhere closes the reading, and one listed in it does not", async ({
  page,
}) => {
  await open(page, made());
  const reading = page.locator(".reading");
  const read = () => clickAt(page, "The thickness and The material", 0.32, 0.02);
  await read();
  await expect(reading).toContainText("Trials nearest to this point");
  const text = (await reading.textContent()) ?? "";
  const near = reading.getByRole("button", { name: /^Select trial/ });
  const numbers = await near.allTextContents();
  expect(numbers.length).toBeGreaterThan(1);
  for (const [place, number] of numbers.entries()) {
    await near.nth(place).click();
    await expect(selected(page)).toHaveAttribute("data-trial", number);
    await expect(reading).toHaveText(text);
  }
  // to select none is to select no other
  await selected(page).click();
  await expect(selected(page)).toHaveCount(0);
  await expect(reading).toBeVisible();

  await page.locator('tr[data-trial="3"]').click(); // in the table
  await expect(reading).toHaveCount(0);
  await read(); // with one selected, another average can be read
  await expect(reading).toBeVisible();
  const [across, up] = [((5 * 7) % 40) / 40, Math.round(30 * (((5 * 11) % 40) / 40)) / 30];
  await clickAt(page, "The size and The layers", across, up); // in the figure
  await expect(selected(page)).toHaveAttribute("data-trial", "5");
  await expect(reading).toHaveCount(0);
});
