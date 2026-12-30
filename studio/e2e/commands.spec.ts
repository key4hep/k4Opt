import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { expect, type Page, test } from "@playwright/test";

const read = (path: string) => readFileSync(new URL(path, import.meta.url)).toString();
const grid = JSON.parse(read("../tests/fixtures/grid.json"));
const nested = JSON.parse(read("../tests/fixtures/nested.json"));
const commands = JSON.parse(read("../tests/commands.json"));
const again = JSON.parse(read("../tests/fixtures/run-again.json"));
const software = JSON.parse(read("../tests/software.json"));
const [listed] = JSON.parse(read("../tests/catalog.json")).studies;
const { id } = grid.study;

const problems: string[] = [];
test.beforeEach(({ page }) => {
  problems.length = 0;
  page.on("pageerror", (error) => problems.push(String(error)));
  page.on("console", (message) => message.type() === "error" && problems.push(message.text()));
});
test.afterEach(() => expect(problems).toEqual([]));

const section = (page: Page) => page.locator(".run-again");
const steps = (page: Page) => section(page).getByRole("listitem");
const digest = (text: string) => createHash("sha256").update(text).digest("hex");

/** Open `content` as a file of the reader's own, at trial `number`. */
async function open(page: Page, content: unknown, number = 0) {
  await page.goto("./local.html");
  await page.locator("input[type=file]").setInputFiles({
    name: "study.json",
    mimeType: "application/json",
    buffer: Buffer.from(JSON.stringify(content)),
  });
  await page.getByRole("button", { name: "Results" }).click();
  await page.locator(`tbody tr[data-trial="${number}"]`).click();
  await expect(page.getByRole("heading", { name: `Trial ${number}`, exact: true })).toBeVisible();
}

const unfold = (page: Page) => page.getByText("Run this trial yourself").click();

test("the steps of a trial, each to copy as it is shown", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await open(page, { ...grid, commands });
  await expect(steps(page)).toHaveCount(0);
  await unfold(page);
  await expect(steps(page).getByRole("heading")).toHaveText([
    "Prepare a folder",
    "Add the changed files",
    "Simulate",
    "Reconstruct",
  ]);
  await expect(section(page)).toContainText("not checked by k4Opt");
  const simulate = steps(page).nth(2);
  await simulate.getByRole("button", { name: "Copy command to simulate" }).click();
  const copied = await page.evaluate(() => navigator.clipboard.readText());
  expect(copied).toMatch(/^ddsim \\\n {2}--compactFile=geometry\//);
  expect(await simulate.locator("pre").textContent()).toBe(copied);
  await expect(simulate.locator("[data-part=name]")).toHaveText("ddsim");
});

test("the commands k4opt wrote, with a file of the study to copy by hand", async ({ page }) => {
  await open(page, again, 2);
  await unfold(page);
  await expect(section(page)).toContainText("The simulation was reused from trial 1.");
  await expect(steps(page).getByRole("heading")).toHaveText([
    "Prepare a folder",
    "Add the changed files",
    "Simulate",
    "Reconstruct",
  ]);
  await expect(steps(page).nth(1)).toContainText("Copy it from the study into the folder.");
  await expect(steps(page).nth(1).locator("pre")).toContainText("reco.py");
  await expect(steps(page).nth(3).locator("pre")).toContainText("k4run reco.py k4opt.opts.py");
});

test("a changed file is downloaded as it ran", async ({ page }) => {
  await open(page, { ...grid, commands });
  await unfold(page);
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: "Download ECalBarrel_o2_v01_03.xml" }).click(),
  ]);
  expect(download.suggestedFilename()).toBe("ECalBarrel_o2_v01_03.xml");
  const text = readFileSync(await download.path()).toString();
  await expect(steps(page).nth(1).locator("pre")).toContainText(digest(text));
});

test("another trial has steps of its own, and says whose output it reused", async ({ page }) => {
  await open(page, { ...grid, commands }, 1);
  await unfold(page);
  await expect(section(page)).toContainText("cd trial-1-pi0_50gev");
  await expect(section(page)).toContainText("The simulation was reused from trial 0.");
});

test("values are named where a changed file is not there", async ({ page }) => {
  const left = structuredClone(commands);
  for (const file of Object.values<{ text: string | null; check: string }>(
    left.runs[id]["0"].pi0_50gev.files,
  ))
    if ("values" in file) Object.assign(file, { text: null, check: "withheld" });
  await open(page, { ...grid, commands: left });
  await unfold(page);
  await expect(section(page)).toContainText("what looks like a secret). Set by hand");
  await expect(section(page)).toContainText("ECal_cell_size: 5.1*mm → 2.5*mm");

  for (const file of Object.values<{ check: string; values?: unknown }>(
    left.runs[id]["0"].pi0_50gev.files,
  ))
    delete file.values;
  await open(page, { ...grid, commands: left });
  await unfold(page);
  await expect(section(page)).toContainText("Ask the author which values k4Opt set in it.");
});

test("folded and unfolded again, the sample chosen stays", async ({ page }) => {
  const two = structuredClone(commands);
  const samples = two.runs[id]["0"];
  samples.other = structuredClone(samples.pi0_50gev);
  await open(page, { ...grid, commands: two });
  await unfold(page);
  await section(page).getByLabel("Sample").selectOption("other");
  await expect(section(page)).toContainText("cd trial-0-other");
  await unfold(page);
  await expect(section(page).locator("details")).not.toHaveAttribute("open");
  await unfold(page);
  await expect(section(page)).toContainText("cd trial-0-other");
});

test("without any command there is nothing to prepare, only why", async ({ page }) => {
  const none = structuredClone(commands);
  none.runs[id]["0"].pi0_50gev.steps = [
    { stage: "simulation", none: "path" },
    { stage: "reconstruction", none: "events" },
  ];
  await open(page, { ...grid, commands: none });
  await unfold(page);
  await expect(section(page).getByText("No command:")).toHaveCount(2);
  await expect(section(page)).not.toContainText("Prepare a folder");
  await expect(section(page)).not.toContainText("Same settings.");
  // whose numbers are of the steps to follow
  const titles = section(page).locator("h4");
  for (const title of await titles.all())
    expect(await title.evaluate((h4) => getComputedStyle(h4, "::before").content)).toBe("none");
});

test("a file without commands has no such section, and one of no use says so", async ({ page }) => {
  await open(page, grid);
  await expect(section(page)).toHaveCount(0);
  await open(page, { ...grid, commands: { ...commands, runs: 1 } });
  await unfold(page);
  await expect(section(page)).toContainText("Commands not shown:");
  await open(page, { ...nested, commands });
  await unfold(page);
  await expect(section(page)).toContainText("No ddsim or k4run ran for this trial.");
});

test("a browser that refuses to copy marks the command", async ({ page }) => {
  await page.addInitScript(() => {
    navigator.clipboard.writeText = () => Promise.reject(new Error("no"));
  });
  await open(page, { ...grid, commands });
  await unfold(page);
  await page.getByRole("button", { name: "Copy command to reconstruct" }).click();
  const marked = await page.evaluate(() => getSelection()?.toString().trim());
  expect(marked).toMatch(/^k4run CLDReconstruction\.py k4opt\.opts\.py \\\n {2}--/);
});

test("on a phone, nothing is wider than the page", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page, { ...grid, commands });
  if (!(await section(page).isVisible()))
    await page.getByRole("button", { name: "Trial details" }).click();
  await unfold(page);
  await expect(steps(page)).toHaveCount(4);
  const over = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(over).toBe(0);
});

test.describe("of a published study", () => {
  const study = JSON.stringify(grid);
  const snapshot = digest(study);
  const file = JSON.stringify({ format: "k4opt.commands/1", snapshot, ...commands });
  const sheet = JSON.stringify({ ...software, study: id, snapshot });

  async function publish(page: Page, held: string, sha256 = digest(file), withSheet = false) {
    const asked: string[] = [];
    const entry = {
      ...listed,
      id,
      snapshot: { sha256: snapshot },
      commands: { sha256 },
      software: withSheet ? { sha256: digest(sheet) } : null,
    };
    const files: Record<string, string> = {
      "catalog.json": JSON.stringify({ format: "k4opt.catalog/1", studies: [entry] }),
      [`studies/${id}/snapshots/${snapshot.slice(0, 16)}.json`]: study,
      [`studies/${id}/commands/${sha256.slice(0, 16)}.json`]: held,
      [`studies/${id}/software/${digest(sheet).slice(0, 16)}.json`]: sheet,
    };
    await page.route("**/data/**", (route) => {
      const path = new URL(route.request().url()).pathname.replace(/^.*\/data\//, "");
      if (path === "hub.json") return route.fulfill({ json: read("../tests/hub.json") });
      asked.push(path);
      const body = files[path];
      return route.fulfill(body ? { body, contentType: "application/json" } : { status: 404 });
    });
    await page.goto(`./?study=${id}&trial=0`);
    await expect(section(page)).toBeVisible();
    return () => asked.filter((path) => path.includes("/commands/")).length;
  }

  test("the commands are asked for once, when they are opened, and stay open", async ({ page }) => {
    const asked = await publish(page, file);
    expect(asked()).toBe(0);
    await unfold(page);
    const whole = section(page).locator("pre");
    await expect(whole).toHaveCount(1);
    const { origin } = new URL(page.url());
    const path = `data/studies/${id}/commands/${digest(file).slice(0, 16)}.json`;
    await expect(whole).toContainText(`curl -fsS ${origin}/${path} |`);
    await expect(whole).toContainText("ddsim");
    await expect(whole).toContainText("k4run");
    await expect(section(page)).toContainText("Simulate and reconstruct");
    await expect(section(page)).toContainText("Downloads what k4Opt changed: ECalBarrel");
    await expect(section(page)).not.toContainText("not checked");
    await page.locator("tbody tr").filter({ hasText: /^1\D/ }).first().click();
    await expect(section(page)).toContainText("cd trial-1-pi0_50gev");
    await expect(section(page).getByText(/reused/)).toHaveText(
      "The simulation was reused from trial 0.",
    );
    expect(asked()).toBe(1);
  });

  test("a file to change by hand leaves the others downloaded, with what is not known of them", async ({
    page,
  }) => {
    const left = structuredClone(commands);
    const files = left.runs[id]["0"].pi0_50gev.files;
    for (const [path, file] of Object.entries<object>(files))
      if (path !== "k4opt.opts.py") Object.assign(file, { text: null, check: "withheld" });
    const held = JSON.stringify({ format: "k4opt.commands/1", snapshot, ...left });
    await publish(page, held, digest(held));
    await unfold(page);
    await expect(steps(page)).toHaveCount(4);
    await expect(steps(page).first()).toContainText("Downloads what k4Opt changed: k4opt.opts.py.");
    await expect(steps(page).nth(1)).toContainText("Set by hand before you run");
    await expect(page.getByRole("button", { name: /^Download k4opt/ })).toHaveCount(0);
  });

  test("others than those published are refused", async ({ page }) => {
    await publish(page, file.replace("--gun.particle=pi0", "--gun.particle=mu-"));
    await unfold(page);
    await expect(section(page)).toContainText("their checksum differs");
    await expect(section(page).locator("pre")).toHaveCount(0);
  });

  test("the software and the files of the study are shown once they are opened", async ({
    page,
  }) => {
    const asked = await publish(page, file, digest(file), true);
    expect(asked()).toBe(0);
    await page.getByRole("button", { name: "Provenance" }).click();
    const sheet = page.locator("#provenance");
    await expect(sheet).toContainText("nightly devkey-head of 2026-12-30 · x86_64-el9-gcc16-opt");
    await expect(sheet).toContainText("0.1.0, commit feacb07fe907");
    await expect(sheet).toContainText("Also needs the local build of DD4hep.");
    await expect(sheet).toContainText("Looks like it holds a secret: log.txt.");
    const yaml = sheet.getByRole("link", { name: "one.yaml" });
    const [sha256] = software.files.map((each: { sha256: string }) => each.sha256);
    await expect(yaml).toHaveAttribute("href", `data/studies/${id}/files/${sha256.slice(0, 16)}`);
    await expect(yaml).toHaveAttribute("download", "one.yaml");
    await expect(sheet.getByText("hits.plot, trial 1")).toBeVisible();
    await page.keyboard.press("Escape");
    await unfold(page);
    await expect(section(page)).toContainText("Files of the study: one.yaml, m.py,");
    expect(asked()).toBe(1);
  });
});
