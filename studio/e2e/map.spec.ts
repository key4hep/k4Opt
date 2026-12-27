import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { expect, type Locator, type Page, test } from "@playwright/test";

const file = (path: string) => readFileSync(new URL(path, import.meta.url));
const read = (path: string) => JSON.parse(file(path).toString());
const catalog = read("../tests/catalog.json");
const [quickstart] = catalog.studies.map((entry: { id: string; snapshot: { sha256: string } }) => ({
  id: entry.id,
  snapshot: entry.snapshot.sha256.slice(0, 16),
}));
const NESTED = new URL("../tests/fixtures/nested.json", import.meta.url).pathname;

const problems: string[] = [];
test.beforeEach(async ({ page }) => {
  problems.length = 0;
  page.on("pageerror", (error) => problems.push(String(error)));
  page.on("console", (message) => message.type() === "error" && problems.push(message.text()));
  await page.addInitScript(() =>
    document.addEventListener("securitypolicyviolation", (event) =>
      console.error(`refused by the policy of the page: ${event.violatedDirective}`),
    ),
  );
  const files: Record<string, Buffer> = {
    "catalog.json": file("../tests/catalog.json"),
    "hub.json": file("../tests/hub.json"),
    [`studies/${quickstart.id}/snapshots/${quickstart.snapshot}.json`]: file(
      "../tests/fixtures/quickstart.json",
    ),
  };
  await page.route("**/data/**", (route) => {
    const body = files[new URL(route.request().url()).pathname.replace(/^.*\/data\//, "")];
    return body
      ? route.fulfill({ body, contentType: "application/json" })
      : route.fulfill({ status: 404 });
  });
});
test.afterEach(() => expect(problems).toEqual([]));

const views = (page: Page) => page.getByRole("group", { name: "What is shown of the study" });
const map = (page: Page) => page.getByRole("region", { name: "Map of the study" });
const card = (page: Page, key: string) => map(page).locator(`[data-key="${key}"]`);
const details = (page: Page) => page.getByRole("complementary", { name: "Details" });
const selectedRow = (page: Page) => page.locator("tr[aria-selected=true]");
async function openFile(page: Page, content: string | object, name = "study.json") {
  await page.goto("./local.html");
  await page.locator("input[type=file]").setInputFiles({
    name,
    mimeType: "application/json",
    buffer: Buffer.from(typeof content === "string" ? content : JSON.stringify(content)),
  });
}

test("the name of a sample stands above its steps, also after the list of studies", async ({
  page,
}) => {
  await page.goto("./?as=cards"); // whose cards have styles of their own
  await page.locator(`[data-study="${quickstart.id}"]`).click();
  const step = map(page)
    .getByRole("button", { name: /simulation/ })
    .first();
  await expect(step).toBeVisible();
  const name = map(page).locator(".pipeline header").first();
  await expect(async () => {
    // again while the cards still rise into place: the two are measured one after the other
    const [above, below] = [await name.boundingBox(), await step.boundingBox()];
    expect((above?.y ?? 0) + (above?.height ?? 0)).toBeLessThanOrEqual((below?.y ?? 0) + 1);
    expect(Math.abs((above?.x ?? 0) - (below?.x ?? 0))).toBeLessThanOrEqual(24);
  }).toPass({ timeout: 5000 });
});

test("a study opens on its map, and its results are a click away, and back", async ({ page }) => {
  await page.goto(`./?study=${quickstart.id}&snapshot=${quickstart.snapshot}`);
  await expect(views(page).getByRole("button", { name: "Study" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(card(page, "geometry")).toBeVisible();
  await expect(page.locator(".plot")).toHaveCount(0); // the results are not drawn before they are seen
  await views(page).getByRole("button", { name: "Results" }).click();
  await expect(page.locator(".plot")).toBeVisible();
  await expect(map(page)).toBeHidden();
  await page.locator('tr[data-trial="1"]').click();
  expect(page.url()).toContain("&trial=1");
  await views(page).getByRole("button", { name: "Study" }).click();
  expect(page.url()).toContain("&trial=1&view=study");
  await expect(card(page, "geometry")).toBeVisible();
  await page.goBack();
  await expect(page.locator(".plot")).toBeVisible();
  await expect(selectedRow(page)).toHaveAttribute("data-trial", "1");
  await page.goBack();
  await expect(card(page, "geometry")).toBeVisible(); // where the study opened
});

const detector = (page: Page) => card(page, "geometry").locator(".picture");

test("the detector is in 3D, and turning it selects nothing", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" }); // it stands still
  await page.goto(`./?study=${quickstart.id}&snapshot=${quickstart.snapshot}`);
  await expect(detector(page)).toHaveAttribute("data-state", "shown");
  const canvas = detector(page).locator("canvas");
  const box = await canvas.boundingBox();
  if (!box) throw new Error("no detector");
  const [x, y] = [box.x + box.width / 2, box.y + box.height / 2];
  await page.mouse.move(x, y);
  await expect(canvas).toHaveAttribute("data-yaw", "0.86");
  await page.mouse.down();
  await page.mouse.move(x - 50, y, { steps: 5 });
  await page.mouse.up();
  await expect(canvas).not.toHaveAttribute("data-yaw", "0.86");
  expect(Number(await canvas.getAttribute("data-yaw"))).toBeGreaterThan(1.2);
  await expect(card(page, "geometry")).toHaveAttribute("aria-pressed", "false");
  const after = await canvas.boundingBox();
  expect(after?.x).toBeCloseTo(box.x, 0); // the map did not move with it
  await canvas.click();
  await expect(card(page, "geometry")).toHaveAttribute("aria-pressed", "true");
});

test("the detector of a study from the disk is there without a connection", async ({ page }) => {
  await openFile(page, file("../tests/fixtures/quickstart.json").toString());
  await expect(detector(page)).toHaveAttribute("data-state", "shown");
});

test("a browser without WebGL shows a plain panel for the detector", async ({ page }) => {
  await page.addInitScript(() => {
    HTMLCanvasElement.prototype.getContext = () => null;
  });
  await page.goto(`./?study=${quickstart.id}&snapshot=${quickstart.snapshot}`);
  await expect(detector(page)).toContainText("DD4hep geometry");
});

test("what is selected on the map and in the results stays apart, each as it was", async ({
  page,
}) => {
  await page.goto(`./?study=${quickstart.id}&snapshot=${quickstart.snapshot}&trial=1`);
  await expect(selectedRow(page)).toHaveAttribute("data-trial", "1");
  await views(page).getByRole("button", { name: "Study" }).click();
  await card(page, "geometry").click();
  await expect(details(page)).toContainText("Geometry");
  await expect(card(page, "geometry")).toHaveAttribute("aria-pressed", "true");
  await views(page).getByRole("button", { name: "Results" }).click();
  await expect(selectedRow(page)).toHaveAttribute("data-trial", "1");
  await page.locator('tr[data-trial="0"]').click();
  await views(page).getByRole("button", { name: "Study" }).click();
  await expect(card(page, "geometry")).toHaveAttribute("aria-pressed", "true");
  await expect(details(page)).toBeVisible();
  await details(page).getByRole("button", { name: "Close" }).focus();
  await page.keyboard.press("Escape");
  await expect(details(page)).toBeHidden();
});

test("the passes of a nested study are folded, opened, traced and gone through", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await openFile(page, file("../tests/fixtures/nested.json").toString(), "nested.json");
  const tools = map(page).locator(".tools");
  for (const pass of ["Step 1: Optimize the cluster size", "Step 3: Measure"])
    await expect(tools.getByRole("button", { name: pass })).toBeVisible();
  for (const loop of ["For each barrel radius", "For each hit threshold"])
    await expect(map(page).getByRole("heading", { name: loop })).toBeVisible();
  // a click between the cards of a loop is one on the canvas: it lets go of what is selected
  await card(page, "parameter:radius").click();
  await expect(details(page)).toBeVisible();
  const loop = await map(page).locator(".loop").first().boundingBox();
  if (!loop) throw new Error("the loop is not drawn");
  await page.mouse.click(loop.x + 60, loop.y + loop.height - 60);
  await expect(details(page)).toBeHidden();
  const toggle = tools.getByRole("button", { name: /^(Collapse all|Open all)$/ });
  if ((await toggle.textContent()) === "Collapse all") await toggle.click();
  await tools.getByRole("button", { name: "Open all" }).click();
  await expect(map(page).locator(".frame:not(.folded)")).toHaveCount(3);
  // a pass folded by hand stays folded when the rest follows
  await map(page).getByRole("button", { name: "Collapse step 3" }).click();
  await expect(map(page).locator(".frame.folded")).toHaveCount(1);
  await tools.getByRole("button", { name: "Collapse all" }).click();
  await expect(map(page).locator(".frame.folded")).toHaveCount(3);
  await expect(toggle).toHaveText("Open all");
  for (const pass of [/^Open step 1/, /^Open step 3/])
    await map(page).getByRole("button", { name: pass }).click();
  await expect(map(page).locator(".frame.folded")).toHaveCount(1);

  // a parameter of the top reaches into every pass, and its trace is listed whole
  await card(page, "parameter:radius").click();
  await expect(details(page).getByRole("heading", { name: "Barrel radius" })).toBeVisible();
  await expect(details(page)).toContainText("Influences");
  await expect(card(page, "geometry")).toHaveAttribute("data-dim", "false");
  await details(page).getByRole("button", { name: "det_v1" }).click();
  await expect(details(page).getByRole("heading", { name: "det_v1" })).toBeVisible();
  await expect(details(page)).toContainText("never: only a stage can take another's output");
});

test("the keyboard stops once at the map, and the arrow keys go from part to part", async ({
  page,
}) => {
  await openFile(page, file("../tests/fixtures/quickstart.json").toString());
  await card(page, "geometry").focus();
  await page.keyboard.press("ArrowRight");
  const moved = await page.evaluate(() => document.activeElement?.getAttribute("data-key"));
  expect(moved).not.toBe("geometry");
  expect(moved).toBeTruthy();
  await page.keyboard.press("Enter");
  await expect(details(page)).toBeVisible();
  await expect(map(page).locator('[data-key][tabindex="0"]')).toHaveCount(1);
  await page.keyboard.press("Escape");
  await expect(details(page)).toBeHidden();
});

test("a map that does not hold together leaves the results whole, and says why", async ({
  page,
}) => {
  const study = read("../tests/fixtures/quickstart.json");
  study.map.edges.push({ kind: "reads", source: "0/geometry", target: "0/nowhere" });
  await openFile(page, study);
  await expect(page.locator(".plot")).toBeVisible();
  await expect(page.getByRole("note")).toContainText(
    "The map of this study cannot be shown: an edge ends at 0/nowhere",
  );
  await expect(views(page).getByRole("button", { name: "Study" })).toBeDisabled();
});

test("the text of a map is never markup", async ({ page }) => {
  const study = read("../tests/fixtures/quickstart.json");
  const name = Object.keys(study.study.problem.definition.parameters)[0] as string;
  study.study.problem.definition.parameters[name].title = '<img src=x onerror="window.hit=1">';
  await openFile(page, study);
  await expect(map(page).getByText('<img src=x onerror="window.hit=1">').first()).toBeVisible();
  expect(await page.evaluate(() => (window as unknown as { hit?: number }).hit)).toBeUndefined();
});

test("nothing of a private file leaves the page from its map, full screen or folded", async ({
  page,
  context,
}) => {
  await page.goto("./local.html");
  await page.waitForLoadState("networkidle");
  const requests: string[] = [];
  context.on("request", (request) => requests.push(request.url()));
  await page.locator("input[type=file]").setInputFiles(NESTED);
  await expect(card(page, "geometry")).toBeVisible();
  await card(page, "parameter:radius").click();
  await map(page)
    .locator(".tools")
    .getByRole("button", { name: /^(Collapse all|Open all)$/ })
    .click();
  await page.mouse.wheel(0, 300);
  await page.waitForTimeout(500);
  expect(requests).toEqual([]);
  expect(page.url()).toMatch(/local\.html$/);
  expect(await page.evaluate(() => ({ ...localStorage, ...sessionStorage }))).toEqual({});
});

test("however long the names of a study, its map and its controls keep their room", async ({
  page,
}) => {
  const study = read("../tests/fixtures/nested.json");
  const { parameters } = study.study.problem.definition;
  parameters.radius.title = "An inner radius with a name as long as anyone would write ".repeat(5);
  parameters.size.title = "one_unbroken_name_".repeat(20);
  const { objectives, constraints } = study.study.optimization;
  for (const held of [...objectives, ...constraints])
    held.title = "one_unbroken_identifier_".repeat(20);
  /** Whether nothing in `part` is wider or higher than it. */
  const holds = (part: Locator) =>
    part.evaluate((e) => {
      const own = e.getBoundingClientRect();
      return [...e.querySelectorAll("*")].every((inner) => {
        const r = inner.getBoundingClientRect();
        return r.right <= own.right + 1 && r.bottom <= own.bottom + 1 && r.top >= own.top - 1;
      });
    });
  for (const [width, height, least] of [
    [1280, 720, 400],
    [844, 390, 150],
  ] as const) {
    await page.setViewportSize({ width, height });
    await openFile(page, study);
    const canvas = map(page).locator(".canvas");
    expect((await canvas.boundingBox())?.height).toBeGreaterThan(least);
    const toggle = map(page)
      .locator(".tools")
      .getByRole("button", { name: /^(Collapse all|Open all)$/ });
    if ((await toggle.textContent()) === "Collapse all") await toggle.click();
    await expect(map(page).locator(".frame.folded")).toHaveCount(3);
    for (const step of await map(page).locator(".frame.folded").all()) {
      expect(await holds(step)).toBe(true);
      const [name, says] = [step.locator("> div"), step.locator("ul")];
      const [a, b] = [await name.boundingBox(), await says.boundingBox()];
      expect((a?.x ?? 0) + (a?.width ?? 0)).toBeLessThanOrEqual(b?.x ?? 0);
    }

    await toggle.click();
    await expect(map(page).locator(".frame:not(.folded)")).toHaveCount(3);
    for (const step of await map(page).locator(".frame:not(.folded)").all())
      expect(await holds(step)).toBe(true);
    // nor does a name run out of its card
    const wide = await map(page)
      .locator(".node:not([data-kind=loop], [data-kind=pass])")
      .evaluateAll((cards) =>
        cards.flatMap((e) => {
          const { right } = e.getBoundingClientRect();
          const out = [...e.querySelectorAll("b, small, p, span, em")].filter(
            (inner) => inner.getBoundingClientRect().right > right + 1,
          );
          return out.map((inner) => inner.textContent);
        }),
      );
    expect(wide).toEqual([]);
  }
});

test("a long name leaves the buttons of a phone in reach", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const study = read("../tests/fixtures/nested.json");
  for (const held of Object.values<{ title: string }>(study.study.problem.definition.parameters))
    held.title = "Pandora_ECal_Barrel_Layer_Reconstructed_Energy_Threshold";
  for (const held of study.study.optimization.objectives)
    held.title = "one_unbroken_identifier_".repeat(20);
  await openFile(page, study);
  const stack = map(page).locator(".stack");
  await expect(stack.locator("section")).toHaveCount(3);
  expect(await stack.evaluate((e) => e.scrollWidth - e.clientWidth)).toBe(0);
  for (const fold of await stack.getByRole("button", { name: /^Collapse step/ }).all()) {
    const box = await fold.boundingBox();
    expect((box?.x ?? 0) + (box?.width ?? 0)).toBeLessThanOrEqual(390);
  }
});

test("the details count no runs where the study does not say how many trials a level has", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  const study = read("../tests/fixtures/nested.json");
  study.map.levels[1].trials = null;
  await openFile(page, study);
  await expect(map(page).locator(".loop p")).toHaveText(["3 values"]);
  const toggle = map(page)
    .locator(".tools")
    .getByRole("button", { name: /^(Collapse all|Open all)$/ });
  if ((await toggle.textContent()) === "Collapse all") await toggle.click();
  await toggle.click();
  await card(page, "2/gamma/simulation").click();
  await expect(details(page)).toContainText("3, the other candidates reuse an output");
  await card(page, "geometry").click();
  await expect(details(page)).toContainText("3 times, once for every candidate"); // the last step
  await expect(details(page).locator("dd", { hasText: /^once for every candidate$/ })).toHaveCount(
    2,
  );
});

test("a phone shows the same cards one below the other", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openFile(page, file("../tests/fixtures/nested.json").toString(), "nested.json");
  const stack = map(page).locator(".stack");
  await expect(stack).toBeVisible();
  await expect(stack.locator("section")).toHaveCount(3);
  // each loop holds what it repeats
  const outer = stack.locator(".round", { hasText: "For each barrel radius" }).first();
  await expect(outer.locator("section")).toHaveCount(3);
  await expect(outer.locator(".round").locator("section")).toHaveCount(2);
  await stack.getByRole("button", { name: "Parameter Barrel radius" }).click();
  await expect(details(page)).toBeVisible();
  await expect(views(page)).toBeInViewport();
});

test("a phone names what sets a stage or an evaluator: it has no arrows", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const study = read("../tests/fixtures/grid.json");
  await openFile(page, study);
  const stack = map(page).locator(".stack");
  const threshold = study.study.problem.definition.parameters.ecal_mip_threshold.title;
  const size = study.study.problem.definition.parameters.ecal_cell_size.title;
  await expect(stack.locator(".tile", { hasText: "reconstruction" })).toContainText(
    `uses ${threshold}`,
  );
  await expect(stack.locator(".evaluator", { hasText: "readout" })).toContainText(`uses ${size}`);
  expect(await stack.evaluate((e) => e.scrollWidth - e.clientWidth)).toBe(0);
});

test("a sample's details are of the sample, not of its first task", async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await openFile(page, file("../tests/fixtures/nested.json").toString(), "nested.json");
  const toggle = map(page)
    .locator(".tools")
    .getByRole("button", { name: /^(Collapse all|Open all)$/ });
  if ((await toggle.textContent()) === "Open all") await toggle.click();
  await card(page, "0/strip/gamma").click();
  await expect(details(page).getByRole("heading", { name: "10 GeV γ" })).toBeVisible();
  const particle = details(page).locator("dl > div", { hasText: "particle" });
  await expect(particle.locator("dd")).toHaveText("gamma");
  await expect(details(page)).toContainText("4 events");
  await expect(details(page)).not.toContainText("by sample");
  await expect(details(page)).not.toContainText("Runs");
});

test("a study whose map is refused names its results in the address, and Results stays one step", async ({
  page,
}) => {
  const study = read("../tests/fixtures/quickstart.json");
  study.map.edges.push({ kind: "reads", source: "0/geometry", target: "0/nowhere" });
  const bytes = Buffer.from(JSON.stringify(study));
  const sha256 = createHash("sha256").update(bytes).digest("hex");
  const listed = read("../tests/catalog.json");
  const entry = listed.studies.find((e: { id: string }) => e.id === quickstart.id);
  entry.snapshot = {
    ...entry.snapshot,
    sha256,
    path: `studies/${quickstart.id}/snapshots/${sha256.slice(0, 16)}.json`,
  };
  await page.route("**/data/catalog.json", (route) => route.fulfill({ json: listed }));
  await page.route(`**/snapshots/${sha256.slice(0, 16)}.json`, (route) =>
    route.fulfill({ body: bytes, contentType: "application/json" }),
  );
  await page.goto(`./?study=${quickstart.id}&snapshot=${sha256.slice(0, 16)}`);
  await expect(page.locator(".plot")).toBeVisible();
  await page.locator('tr[data-trial="1"]').click();
  await expect.poll(() => page.url()).toContain("&trial=1");
  expect(page.url()).not.toContain("view=");
  const steps = await page.evaluate(() => history.length);
  await views(page).getByRole("button", { name: "Results" }).click();
  expect(await page.evaluate(() => history.length)).toBe(steps);
});

test("the keyboard enters the map where the selection is drawn, else at the geometry", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await openFile(page, file("../tests/fixtures/quickstart.json").toString());
  const toggle = map(page)
    .locator(".tools")
    .getByRole("button", { name: /^(Collapse all|Open all)$/ });
  if ((await toggle.textContent()) === "Open all") await toggle.click();
  await card(page, "0/gamma_10gev/simulation").click();
  await expect(map(page).locator('[data-key][tabindex="0"]')).toHaveAttribute(
    "data-key",
    "0/gamma_10gev/simulation",
  );
  await map(page)
    .getByRole("button", { name: /^Collapse / })
    .first()
    .click();
  await expect(card(page, "0/gamma_10gev/simulation")).toHaveCount(0);
  await expect(map(page).locator('[data-key][tabindex="0"]')).toHaveAttribute(
    "data-key",
    "geometry",
  );
});

test("what decides is folded to its heading by its arrow, and with everything else", async ({
  page,
}) => {
  await page.goto(`./?study=${quickstart.id}&snapshot=${quickstart.snapshot}`);
  const reached = map(page).locator(".reached");
  await expect(reached.first()).toBeVisible();
  const all = await reached.count();
  const fold = map(page).locator(".foldable > .fold").first();
  await fold.click();
  await expect(fold).toHaveAttribute("aria-expanded", "false");
  await expect(reached).toHaveCount(all - 1);
  await expect(details(page)).toHaveCount(0); // folding selects nothing
  await map(page).getByRole("button", { name: "Collapse all" }).click();
  await expect(reached).toHaveCount(0);
  await map(page).getByRole("button", { name: "Open all" }).click();
  await expect(reached).toHaveCount(all);
});

/** The quickstart with a second sample like its first in everything but its title and events, and a
 * constraint on each. */
function twinned() {
  const study = read("../tests/fixtures/quickstart.json");
  const { samples } = study.study.problem.definition;
  const { optimization } = study.study;
  const [first = ""] = Object.keys(samples);
  const { nodes, edges } = study.map;
  const measured = nodes.find((n: { kind: string }) => n.kind === "objective");
  const { direction: _, ...asked } = optimization.objectives[measured.defined[2]];
  const limit = { min: -123456.789, max: 123456.789 };
  optimization.constraints = [{ ...asked, title: "A limit with a long name of its own", ...limit }];
  const id = measured.id.replace("objective:", "constraint:");
  const element = measured.element.replace("objective:", "constraint:");
  const defined = ["optimization", "constraints", 0];
  nodes.push({ ...measured, id, element, kind: "constraint", defined });
  const into = edges.find((e: { target: string }) => e.target === measured.id);
  edges.push({ ...into, target: id });

  const copy = (value: unknown) => JSON.parse(JSON.stringify(value).replaceAll(first, "twin"));
  const own = nodes.filter((n: { sample?: string }) => n.sample === first);
  const ids = new Set(own.map((n: { id: string }) => n.id));
  samples.twin = { ...samples[first], title: "A second sample with a long name" };
  for (const node of own.map(copy)) {
    if (node.events) node.events = 123456;
    if (node.kind === "objective" || node.kind === "constraint") {
      const all = optimization[`${node.kind}s`];
      node.defined = ["optimization", `${node.kind}s`, all.push(copy(all[node.defined[2]])) - 1];
    }
    nodes.push(node);
  }
  edges.push(
    ...edges
      .filter((e: { source: string; target: string }) => ids.has(e.source) || ids.has(e.target))
      .map(copy),
  );
  study.map.alike = [[first, "twin"]];
  return study;
}

test("an evaluator leads to what its metrics decide for the sample chosen alone", async ({
  page,
}) => {
  const study = twinned();
  await openFile(page, study);
  await openAll(page);
  const evaluator = study.map.nodes.find(
    (n: { kind: string; sample?: string }) => n.kind === "evaluator" && n.sample !== null,
  );
  await card(page, evaluator.id).click();
  const uses = details(page).locator("dd li small");
  const measured = study.map.edges.filter(
    (e: { kind: string; source: string }) => e.kind === "measures" && e.source === evaluator.id,
  );
  await expect(uses).toHaveCount(measured.length);
  await expect(uses.filter({ hasText: "A second sample" })).toHaveCount(0);
  await details(page).getByRole("combobox", { name: "Sample" }).selectOption("twin");
  await expect(uses.filter({ hasText: "A second sample" })).toHaveCount(measured.length);
  await expect(uses).toHaveCount(measured.length);
});

test("alike samples shown each have their names and events clear of their dots, and a card each of what decides", async ({
  page,
}) => {
  await openFile(page, twinned());
  const shared = map(page).locator(".card.alike");
  await expect(shared).not.toHaveCount(0);
  await map(page).getByRole("button", { name: "Show each" }).click();
  await expect(shared).toHaveCount(0);
  const lines = map(page).locator(".line");
  await expect(lines).toHaveCount(2);
  await expect(lines.nth(1)).toContainText("123,456 events");
  const covered = await lines.evaluateAll((all) =>
    all.flatMap((line) => {
      const parts = [...line.children].map((e) => e.getBoundingClientRect());
      return parts.flatMap((a, i) =>
        parts.slice(i + 1).filter((b) => a.left < b.right && b.left < a.right),
      );
    }),
  );
  expect(covered).toEqual([]);
});

test("a shared card holds its rows and its arrow, open or folded, however long its limit", async ({
  page,
}) => {
  await openFile(page, twinned());
  const shared = map(page).locator(".card.alike");
  await expect(shared.filter({ hasText: "2 constraints" })).toHaveCount(1);
  const outside = () =>
    shared.evaluateAll((cards) =>
      cards.flatMap((card) => {
        const box = card.getBoundingClientRect();
        return [...card.querySelectorAll("header, .fold, .one, footer")]
          .map((e) => ({ is: e.className || e.tagName, at: e.getBoundingClientRect() }))
          .filter(({ at }) => at.right > box.right + 1 || at.bottom > box.bottom + 1)
          .map(({ is }) => is);
      }),
    );
  expect(await outside()).toEqual([]);
  for (const fold of await shared.locator(".fold").all()) await fold.click();
  await expect(shared.locator(".one")).toHaveCount(0);
  expect(await outside()).toEqual([]);
});

for (const [where, study] of [
  ["a card of its own", read("../tests/fixtures/quickstart.json")],
  ["a card of alike samples", twinned()],
] as const)
  test(`the best value and its uncertainty are shown whole on ${where}`, async ({ page }) => {
    for (const trial of study.trials)
      for (const objective of trial.assessment?.objectives ?? [])
        Object.assign(objective, { value: 123456.78912, uncertainty: 0.00123 });
    await openFile(page, study);
    const best = map(page).locator(".reached footer span", { hasText: "±" });
    await expect(best.first()).toContainText("123.4567891 ± 1.2e-6 k");
    const cut = await best.evaluateAll((all) =>
      all.filter((e) => {
        const line = (e.parentElement as Element).getBoundingClientRect();
        return e.scrollWidth > e.clientWidth || e.getBoundingClientRect().right > line.right + 1;
      }),
    );
    expect(cut).toHaveLength(0);
  });

for (const [how, name] of [
  ["its card", /^Collapse (?!all)/],
  ["everything", "Collapse all"],
] as const)
  test(`the keyboard still enters the map after ${how} is folded over the selection`, async ({
    page,
  }) => {
    await openFile(page, twinned());
    const shared = map(page).locator(".card.alike").first();
    const row = shared.locator(".one [data-key]").first();
    const entry = map(page).locator('[data-key][tabindex="0"]');
    await row.click();
    await expect(entry).toHaveAttribute("data-key", (await row.getAttribute("data-key")) ?? "");
    await (how === "its card" ? shared : map(page)).getByRole("button", { name }).click();
    await expect(row).toHaveCount(0);
    await expect(entry).toHaveAttribute("data-key", "geometry");
  });

test("a study that starts folded in a small window is opened by one click", async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 700 });
  await openFile(page, file("../tests/fixtures/grid.json").toString());
  const folded = map(page).locator('.pipeline[data-folded="true"]');
  await expect(folded).not.toHaveCount(0);
  await expect(map(page).locator(".reached").first()).toBeVisible(); // what decides starts open
  await map(page).getByRole("button", { name: "Open all" }).click();
  await expect(folded).toHaveCount(0);
  await map(page).getByRole("button", { name: "Collapse all" }).click();
  await expect(map(page).locator(".reached")).toHaveCount(0);
});

const GRID = "../tests/fixtures/grid.json";
const trialOf = (page: Page) => details(page).getByRole("combobox", { name: /^Trial/ });
const openAll = async (page: Page) => {
  const toggle = map(page)
    .locator(".tools")
    .getByRole("button", { name: /^(Collapse all|Open all)$/ });
  if ((await toggle.textContent()) === "Collapse all") await toggle.click();
  await toggle.click();
};

test("the trial chosen on the map is the one of the results, and the way to an objective keeps it", async ({
  page,
}) => {
  await openFile(page, file(GRID).toString());
  await openAll(page);
  await card(page, "0/pi0_50gev/simulation").click();
  await expect(details(page)).toContainText("The first on the Pareto front.");
  await trialOf(page).selectOption("4");
  await expect(details(page)).toContainText("Reused an earlier simulation");
  await expect(details(page)).toContainText("4 runs, 8 reuses");
  await card(page, "0/pi0_50gev/reconstruction").click();
  await expect(trialOf(page)).toHaveValue("4");
  await details(page).getByRole("button", { name: "Close" }).click(); // it covers the last cards
  await card(page, "0/objective:readout/geometry/ecal_barrel.channels").click();
  await details(page).getByRole("button", { name: "View in Results" }).click();
  await expect(page.locator(".plot")).toBeVisible();
  await expect(selectedRow(page)).toHaveAttribute("data-trial", "4");
  await expect(page.getByRole("combobox", { name: "Vertical axis" })).toHaveValue(
    "objective:readout/geometry/ecal_barrel.channels",
  );
  // and the other way around
  await page.locator('tr[data-trial="7"]').click();
  await views(page).getByRole("button", { name: "Study" }).click();
  await card(page, "0/pi0_50gev/reconstruction").click();
  await expect(trialOf(page)).toHaveValue("7");
});

test("a constraint leads to those of the trial", async ({ page }) => {
  // its metric is that of an objective, too
  await openFile(page, file("../tests/fixtures/synthetic.json").toString());
  await openAll(page);
  await card(page, "0/constraint:test.trade_off/analysis/a").click();
  await details(page).getByRole("button", { name: "View in Results" }).click();
  await expect(page.getByRole("heading", { name: "Constraints" })).toBeFocused();
});

test("the way to the results chooses no trial", async ({ page }) => {
  await openFile(page, file(GRID).toString());
  await openAll(page);
  await card(page, "0/objective:readout/geometry/ecal_barrel.channels").click();
  await details(page).getByRole("button", { name: "View in Results" }).click();
  await expect(selectedRow(page)).toHaveAttribute("data-trial", "3");
  await views(page).getByRole("button", { name: "Study" }).click();
  await card(page, "0/pi0_50gev/simulation").click();
  await expect(details(page)).toContainText("The first on the Pareto front.");
});

test("no trial is shown on the map where none is selected in the results", async ({ page }) => {
  await openFile(page, file(GRID).toString());
  await views(page).getByRole("button", { name: "Results" }).click();
  await selectedRow(page).click();
  await expect(selectedRow(page)).toHaveCount(0);
  await views(page).getByRole("button", { name: "Study" }).click();
  await openAll(page);
  await card(page, "0/pi0_50gev/simulation").click();
  await expect(trialOf(page)).toHaveValue("");
  await expect(details(page)).not.toContainText("The first on the Pareto front.");
  await expect(details(page)).toContainText("4 runs, 8 reuses");
  await trialOf(page).selectOption("4");
  await expect(details(page)).toContainText("Reused an earlier simulation");
});

test("each trial of a nested study has settings of its own on the map", async ({ page }) => {
  await page.setViewportSize({ width: 1920, height: 1080 });
  await openFile(page, file("../tests/fixtures/nested.json").toString(), "nested.json");
  await openAll(page);
  await card(page, "0/gamma/simulation").click();
  await trialOf(page).selectOption("0");
  await card(page, "1/gamma/simulation").click();
  await expect(details(page)).toContainText("For trial 0: Barrel radius");
  const setting = details(page).getByRole("combobox", { name: /^Setting/ });
  await setting.selectOption("1");
  await expect(details(page)).toContainText("For trial 0: Barrel radius"); // of the same trial
  await card(page, "0/gamma/simulation").click();
  await expect(trialOf(page)).toHaveValue("0");
  await trialOf(page).selectOption("1");
  await card(page, "1/gamma/simulation").click();
  await expect(details(page)).toContainText("For trial 1: Barrel radius");
  await card(page, "0/gamma/simulation").click();
  await trialOf(page).selectOption("0");
  await card(page, "1/gamma/simulation").click();
  await expect(setting).toHaveValue("1"); // as it was left
});

test("the address names the trial chosen on the map", async ({ page }) => {
  await page.goto(`./?study=${quickstart.id}&snapshot=${quickstart.snapshot}`);
  await openAll(page);
  await card(page, "0/gamma_10gev/simulation").click();
  await trialOf(page).selectOption("1");
  expect(page.url()).toContain("&trial=1&view=study");
  await page.reload();
  await openAll(page);
  await card(page, "0/gamma_10gev/simulation").click();
  await expect(trialOf(page)).toHaveValue("1");
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(map(page).locator(".stack")).toBeVisible();
  await expect(trialOf(page)).toBeInViewport();
  expect(await details(page).evaluate((e) => e.scrollWidth - e.clientWidth)).toBe(0);
});
