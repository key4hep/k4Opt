import { execFileSync } from "node:child_process";
import {
  chmodSync,
  existsSync,
  mkdirSync,
  mkdtempSync,
  readdirSync,
  readFileSync,
  rmSync,
  symlinkSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { readCommands, readPublishedCommands, runsOf, shell } from "../src/results/commands";
import { parseResults } from "../src/results/read";
import grid from "./commands.json";
import again from "./fixtures/run-again.json";

// biome-ignore lint/suspicious/noExplicitAny: a test changes any part of a file
type Any = any;
const STUDY = "bde3068e-2e44-47b9-ae5c-5a947b31ff46";
const SAMPLE = "pi0_50gev";
const BARREL = "geometry/FCCee/CLD/compact/CLD_o2_v09/ECalBarrel_o2_v01_03.xml";

/** The first sample of trial `number`, after `change` was made to the file. */
function run(number = 0, change: (data: Any, entry: Any) => void = () => {}, path = [number]) {
  const data: Any = structuredClone(grid);
  change(data, data.runs[STUDY][String(number)][SAMPLE]);
  const [found] = runsOf(readCommands(data), STUDY, path);
  if (found === undefined) throw new Error("no run");
  return found;
}

const made: string[] = [];
afterEach(() => {
  for (const each of made.splice(0)) rmSync(each, { recursive: true, force: true });
});
function folder(): string {
  const path = mkdtempSync(join(tmpdir(), "k4opt-"));
  made.push(path);
  return path;
}

/** The preparation with a stand-in for its Key4hep, in `root`, whose setup ends with `status`. */
function prepared(text: string, root: string, status = 0): string {
  const setup = join(root, "setup.sh");
  writeFileSync(setup, `return ${status}\n`);
  return text.replace(/^source \S+/, `source ${setup}`);
}

describe("the text for the shell", () => {
  it("is read back by bash as the arguments it is of", () => {
    const argv = [
      "ddsim",
      "",
      "a b",
      "it's",
      '"quoted"',
      "$HOME `id` $(id)",
      "a;b|c&d<e>f",
      "*?[a]{b,c}",
      "~/x",
      "!!",
      "# no comment",
      "=ls",
      "--gun.energy=10*GeV",
      "\\",
      "π⁰ ü",
      "-n",
      "a=b,c:d/e%f@g+h",
      "--a=it's $HOME",
      "--b=",
      "--c==ls",
      "--d=~/x",
      "--e f=g",
    ];
    for (const before of [" ", " \\\n  "]) {
      const text = `printf '%s\\0' ${shell(argv, before)}`;
      const read = execFileSync("bash", ["-c", text], { encoding: "utf8" });
      expect(read.split("\0").slice(0, -1)).toEqual(argv);
    }
  });

  it("has each option on a line of its own, and only its value in quotes", () => {
    const argv = ["k4run", "a.py", "-n", "5", "--in", "x y", "--e=5*GeV", "--none=", "--all"];
    expect(shell(argv, " \\\n  ").split(" \\\n")).toEqual([
      "k4run a.py",
      "  -n 5",
      "  --in 'x y'",
      "  --e='5*GeV'",
      "  --none=''",
      "  --all",
    ]);
  });

  it.each([
    "\n",
    "\r",
    "\t",
    "\u001b",
    "\u0085",
    "\u009b",
    "\u2028",
    "\u2029",
    "\u202e",
    "\u2066",
    "\u200b",
    "\ufeff",
  ])("is refused for the hidden character %j", (hidden) => {
    expect(() => shell(["ddsim", `a${hidden}b`])).toThrow("cannot be seen");
    const { steps } = run(0, (data) => data.commands[0].push(`--x=a${hidden}b`));
    expect(steps[0]).toMatchObject({ command: null, fault: expect.stringContaining("seen") });
  });
});

describe("a trial run again", () => {
  it("has the commands k4opt made, and says whose output it read", () => {
    const { steps, files, fault } = run(1);
    expect(fault).toBeNull();
    expect(steps.map((step) => step.command?.split(/\s/)[0])).toEqual(["ddsim", "k4run"]);
    expect(steps[0]?.reused).toEqual({ study: STUDY, trial: 0 });
    expect(steps[1]?.reused).toBeNull();
    expect(files.map((file) => file.path)).toEqual([BARREL, "k4opt.opts.py"]);
  });

  it("is prepared in a folder of its own, named by the way to it", () => {
    expect(run(0).prepare).toMatchInlineSnapshot(`
      "source /cvmfs/sft-nightlies.cern.ch/lcg/views/devkey-head/Tue/x86_64-el9-gcc16-opt/setup.sh &&
      mkdir trial-0-pi0_50gev &&
      cp -rL "\${CLDCONFIG:?is not set}"/share/CLDConfig/. trial-0-pi0_50gev/ &&
      cd trial-0-pi0_50gev &&
      mkdir geometry &&
      (cd "\${K4GEO:?is not set}" && cp -rL --parents FCCee/CLD/compact/CLD_o2_v09 "$OLDPWD"/geometry/)"
    `);
    expect(run(2, () => {}, [4, 2]).prepare).toContain("cd trial-4-2-pi0_50gev &&\n");
    expect(run(0).isNightly).toBe(true);
    const release = "/cvmfs/sw.hsf.org/key4hep/releases/2026-11-01/setup.sh";
    expect(run(0, (data) => (data.folders[0].setup = release)).isNightly).toBe(false);
    expect(run(0, (data) => (data.folders[0].job = null)).prepare).not.toContain("CLDCONFIG");
  });

  it("works in bash, and its check finds a file that was not added", () => {
    const root = folder();
    const [geo, config, bin] = ["geo", "config", "bin"].map((name) => join(root, name)) as [
      string,
      string,
      string,
    ];
    const compact = join(geo, "FCCee/CLD/compact/CLD_o2_v09");
    for (const path of [compact, join(config, "share/CLDConfig"), bin])
      mkdirSync(path, { recursive: true });
    writeFileSync(join(geo, "shared.xml"), "shared");
    symlinkSync("../../../../shared.xml", join(compact, "link.xml"));
    writeFileSync(join(compact, "ECalBarrel_o2_v01_03.xml"), "as released");
    writeFileSync(join(config, "share/CLDConfig/CLDReconstruction.py"), "");
    for (const name of ["ddsim", "k4run"]) {
      writeFileSync(
        join(bin, name),
        `#!/bin/bash\nprintf '%s\\0' "\${0##*/}" "$@" > ${name}.args\n`,
      );
      chmodSync(join(bin, name), 0o755);
    }
    const found = run(0);
    const prepare = prepared(found.prepare, root);
    const env = { PATH: `${bin}:${process.env.PATH}`, K4GEO: geo, CLDCONFIG: config };
    const bash = (text: string, cwd: string) =>
      execFileSync("bash", ["-e", "-c", text], { cwd, env, encoding: "utf8", stdio: "pipe" });
    bash(prepare, root);
    const there = join(root, "trial-0-pi0_50gev");
    expect(readFileSync(join(there, dirname(BARREL), "link.xml"), "utf8")).toBe("shared");
    expect(existsSync(join(there, "CLDReconstruction.py"))).toBe(true);
    expect(() => bash(found.check ?? "", there)).toThrow();
    for (const { path, content } of found.files) writeFileSync(join(there, path), content ?? "");
    expect(bash(found.check ?? "", there)).toContain("k4opt.opts.py: OK");
    for (const step of found.steps) bash(step.command ?? "", there);
    for (const [name, argv] of [
      ["ddsim", grid.commands[0]],
      ["k4run", grid.commands[1]],
    ] as const) {
      const read = readFileSync(join(there, `${name}.args`), "utf8");
      expect(read.split("\0").slice(0, -1)).toEqual(argv);
    }
  });

  it("runs whole in bash, with the changed files downloaded and checked", () => {
    const root = folder();
    const [geo, config, bin] = ["geo", "config", "bin"].map((name) => join(root, name)) as [
      string,
      string,
      string,
    ];
    const compact = join(geo, "FCCee/CLD/compact/CLD_o2_v09");
    for (const path of [compact, join(config, "share/CLDConfig"), bin])
      mkdirSync(path, { recursive: true });
    writeFileSync(join(compact, "ECalBarrel_o2_v01_03.xml"), "as released", { mode: 0o444 });
    for (const name of ["ddsim", "k4run"])
      writeFileSync(join(bin, name), `#!/bin/bash\necho "$1" > ${name}.ran\n`, { mode: 0o755 });
    const published = join(root, "commands.json");
    const [found] = runsOf(readCommands(grid), STUDY, [0], `file://${published}`);
    expect(found).toMatchObject({ isFetching: true, check: null });
    const text = prepared(found?.whole ?? "", root);
    // Python leaves out its assertions where it is told to optimize
    const env = {
      PATH: `${bin}:${process.env.PATH}`,
      K4GEO: geo,
      CLDCONFIG: config,
      PYTHONOPTIMIZE: "1",
    };
    const there = join(root, "trial-0-pi0_50gev");
    const bash = () => {
      rmSync(there, { recursive: true, force: true });
      const options = { cwd: root, env, encoding: "utf8", stdio: "pipe" } as const;
      execFileSync("bash", ["--norc", "-c", text], options);
    };
    // one that cannot be downloaded, or is another, stops it before anything is simulated
    expect(bash).toThrow("curl");
    const other: Any = structuredClone(grid);
    // the second of them: the first, which is right, is not written either
    const last = found?.files.at(-1)?.sha256 ?? "";
    other.files[last] += " ";
    writeFileSync(published, JSON.stringify(other));
    expect(bash).toThrow("its checksum differs");
    expect(existsSync(join(there, "ddsim.ran"))).toBe(false);
    expect(readFileSync(join(there, BARREL), "utf8")).toBe("as released");
    writeFileSync(published, JSON.stringify(grid));
    // a download that is broken off after all that is needed of it
    const curl = join(bin, "curl");
    writeFileSync(curl, `#!/bin/bash\ncat ${published}\nexit 18\n`, { mode: 0o755 });
    expect(bash).toThrow();
    expect(existsSync(join(there, "ddsim.ran"))).toBe(false);
    rmSync(curl);
    bash();
    for (const { path, content } of found?.files ?? [])
      expect(readFileSync(join(there, path), "utf8")).toBe(content);
    expect(existsSync(join(there, "k4run.ran"))).toBe(true);
  });

  it("is whole only where nothing is left to do by hand", () => {
    const address = "https://example.org/data/x.json";
    const whole = (change: (entry: Any) => void, at: string | null = address) => {
      const data: Any = structuredClone(grid);
      change(data.runs[STUDY]["0"][SAMPLE]);
      return runsOf(readCommands(data), STUDY, [0], at)[0];
    };
    expect(whole(() => {})?.whole).toContain(`curl -fsS ${address} |`);
    expect(whole(() => {}, null)).toMatchObject({ whole: null, isFetching: false });
    const left = whole((entry) =>
      Object.assign(entry.files[BARREL], { text: null, check: "withheld" }),
    );
    expect(left).toMatchObject({ whole: null, isFetching: true, check: null });
    expect(left?.prepare).toContain("k4opt.opts.py");
    expect(left?.prepare).not.toContain(BARREL);
    const tooLarge = whole((entry) =>
      Object.assign(entry.files[BARREL], { text: null, check: "left_out" }),
    );
    expect(tooLarge).toMatchObject({ whole: null, check: null });
    expect(tooLarge?.files.find((file) => file.path === BARREL)?.said).toBe("too large to add");
    const bad = whole((entry) => {
      for (const key of Object.keys(entry)) delete entry[key];
      entry.none = "record";
    });
    expect(bad?.fault).toContain("record");
    const failed = whole((entry) => {
      entry.steps[1] = { stage: "reconstruction", none: "changed" };
    });
    expect(failed?.whole).toBeNull();
    for (const at of [address, null]) {
      const unchanged = whole((entry) => (entry.files = {}), at)?.whole;
      expect(unchanged).toContain("ddsim");
      expect(unchanged).not.toContain("curl");
    }
  });

  it.each(["job", null])("is never prepared in a folder that is there already (job: %s)", (job) => {
    const root = folder();
    const [geo, settings] = [join(root, "geo"), join(root, "config/share/CLDConfig/settings")];
    mkdirSync(join(geo, "FCCee/CLD/compact/CLD_o2_v09"), { recursive: true });
    mkdirSync(dirname(settings), { recursive: true });
    const found = run(0, (data) => {
      if (job === null) data.folders[0].job = null;
    });
    const prepare = prepared(found.prepare, root);
    const env = { PATH: process.env.PATH, K4GEO: geo, CLDCONFIG: join(root, "config") };
    // as pasted into a shell, which goes on after a command that failed
    const bash = () =>
      execFileSync("bash", ["-c", prepare], { cwd: root, env, encoding: "utf8", stdio: "pipe" });
    writeFileSync(settings, "first");
    bash();
    const there = join(root, "trial-0-pi0_50gev");
    const before = readdirSync(there).sort();
    writeFileSync(settings, "second");
    expect(bash).toThrow("File exists");
    expect(readdirSync(there).sort()).toEqual(before);
    if (job !== null) expect(readFileSync(join(there, "settings"), "utf8")).toBe("first");
  });

  it.each(["gone", "failed", "without a detector"])("stops where its Key4hep is %s", (what) => {
    const root = folder();
    // what the shell has from another setup, which would do
    const [geo, config] = [join(root, "geo"), join(root, "config")];
    mkdirSync(join(geo, "FCCee/CLD/compact/CLD_o2_v09"), { recursive: true });
    mkdirSync(join(config, "share/CLDConfig"), { recursive: true });
    const prepare = prepared(run(0).prepare, root, what === "failed" ? 1 : 0);
    if (what === "gone") rmSync(join(root, "setup.sh"));
    const other = { K4GEO: geo, CLDCONFIG: config };
    const env = { PATH: process.env.PATH, ...(what === "without a detector" ? {} : other) };
    const bash = () => execFileSync("bash", ["-c", prepare], { cwd: root, env, stdio: "pipe" });
    expect(bash).toThrow();
    expect(existsSync(join(root, "trial-0-pi0_50gev/geometry/FCCee"))).toBe(false);
    if (what !== "without a detector")
      expect(existsSync(join(root, "trial-0-pi0_50gev"))).toBe(false);
  });

  it.each(["CLDCONFIG", "K4GEO"])("copies nothing where its Key4hep sets no %s", (name) => {
    for (const value of [undefined, ""]) {
      const root = folder();
      const bin = join(root, "bin");
      mkdirSync(bin);
      // tells what it was asked to copy, and copies nothing
      writeFileSync(join(bin, "cp"), `#!/bin/bash\necho "$@" >> ${join(root, "copied")}\n`);
      chmodSync(join(bin, "cp"), 0o755);
      const { prepare } = run(0, (data) => {
        data.folders[0].job = "$CLDCONFIG";
      });
      const env: Any = { PATH: `${bin}:${process.env.PATH}`, K4GEO: root, CLDCONFIG: root };
      if (value === undefined) delete env[name];
      else env[name] = value;
      const text = prepared(prepare, root);
      expect(() =>
        execFileSync("bash", ["--norc", "-c", text], { cwd: root, env, stdio: "pipe" }),
      ).toThrow(`${name}: is not set`);
      const copied = join(root, "copied");
      const asked = existsSync(copied) ? readFileSync(copied, "utf8") : "";
      expect(asked).toBe(name === "K4GEO" ? `-rL ${root}/. trial-0-pi0_50gev/\n` : "");
    }
  });

  it("names the values to set where a file is not there, and does not check for it", () => {
    const { files, check } = run(0, (_, entry) => {
      Object.assign(entry.files[BARREL], { text: null, check: "withheld" });
    });
    expect(files[0]).toMatchObject({ content: null, said: expect.stringContaining("private") });
    expect(files[0]?.values).toHaveLength(1);
    expect(check).not.toContain(BARREL);
    expect(check).toContain("k4opt.opts.py");
  });

  it("says why there is no command", () => {
    const { steps } = run(0, (_, entry) => {
      entry.steps[1] = { stage: "reconstruction", none: "changed" };
    });
    expect(steps[1]?.fault).toContain("changed since the run");
    const [none] = runsOf(
      readCommands({ ...grid, runs: { [STUDY]: { "0": { [SAMPLE]: { none: "setup" } } } } }),
      STUDY,
      [0],
    );
    expect(none?.fault).toContain("setup");
    expect(runsOf(readCommands(grid), STUDY, [99])).toEqual([]);
    expect(runsOf(readCommands(grid), "constructor", [0])).toEqual([]);
  });
});

describe("a file that is not k4opt's", () => {
  const renamed = (name: string) => (_: Any, entry: Any) => {
    entry.files = { [name]: entry.files[BARREL] };
  };
  it.each<[string, (data: Any, entry: Any) => void]>([
    ["another setup", (d) => (d.folders[0].setup = "/tmp/setup.sh")],
    ["a setup elsewhere", (d) => (d.folders[0].setup = "/cvmfs/sft.cern.ch/../../tmp/setup.sh")],
    ["a setup that runs more", (d) => (d.folders[0].setup += "; id #/setup.sh")],
    ["a detector outside", (d) => (d.folders[0].detector = ["../../home"])],
    ["no detector", (d) => (d.folders[0].detector = [])],
    ["all of the detectors", (d) => (d.folders[0].detector = ["."])],
    ["a detector with an empty step", (d) => (d.folders[0].detector = ["FCCee/./CLD"])],
    ["a detector that is an option", (d) => (d.folders[0].detector = ["-t/tmp"])],
    ["a detector that is a command", (d) => (d.folders[0].detector = ["$(id)"])],
    ["a job elsewhere", (d) => (d.folders[0].job = "/home/ada/job")],
    ["a job that runs a command", (d) => (d.folders[0].job = '$A"$(id)"/x')],
    ["a job that leaves the release", (d) => (d.folders[0].job = "$CLDCONFIG/../../x")],
    ["a file outside", renamed("../.bashrc")],
    ["a file anywhere", renamed("/home/ada/.bashrc")],
    ["a file that ends the check", renamed("a\nEND\nid")],
  ])("gives no steps for %s", (_, change) => {
    const found = run(0, change);
    expect(found.fault).not.toBeNull();
    expect([found.prepare, found.steps, found.files]).toEqual(["", [], []]);
  });

  it("gives no command for another program, and a safe folder for any sample", () => {
    expect(run(0, (d) => (d.commands[0][0] = "rm")).steps[0]?.command).toBeNull();
    const data: Any = structuredClone(grid);
    const trial = data.runs[STUDY]["0"];
    data.runs[STUDY]["0"] = { "../$(id) x": trial[SAMPLE] };
    const [found] = runsOf(readCommands(data), STUDY, [0]);
    expect(found?.prepare).toContain("cd trial-0-..___id__x &&\n");
  });

  it("is refused where it is of another form or another snapshot", () => {
    const sha256 = "a".repeat(64);
    const published = { format: "k4opt.commands/1", snapshot: sha256, ...grid };
    expect(readPublishedCommands(published, sha256).commands).toHaveLength(2);
    expect(() => readPublishedCommands(published, "b".repeat(64))).toThrow("another version");
    expect(() => readPublishedCommands({ ...published, format: "x" }, sha256)).toThrow("format");
    expect(() => run(0, (d) => (d.commands = []))).toThrow("missing");
    expect(() => run(0, (_, entry) => (entry.files[BARREL].check = "constructor"))).toThrow();
  });
});

describe("the commands k4opt writes into results.json", () => {
  const results = parseResults(JSON.stringify(again));
  const commands = readCommands(results.commands);

  it("simulate and reconstruct each candidate in a folder of its own", () => {
    const [found] = runsOf(commands, results.id, [1], "https://example.org/data/c.json");
    expect(found?.sample).toBe("g");
    expect(found?.steps.map(({ stage }) => stage)).toEqual(["simulation", "reconstruction"]);
    expect(found?.steps[0]?.command).toMatch(/^ddsim \\\n {2}--compactFile=geometry\/compact\//);
    expect(found?.steps[1]?.command).toMatch(/^k4run reco\.py k4opt\.opts\.py \\\n/);
    expect(found?.prepare).toContain("mkdir trial-1-g &&");
    expect(found?.prepare).toContain("compact/det_v1");
    // the study's own file is copied by hand and checked; k4opt's options file is downloaded
    expect(found?.whole).toBeNull();
    expect(found?.isFetching).toBe(true);
    expect(found?.files.find(({ path }) => path === "reco.py")).toMatchObject({ content: null });
    expect(found?.check).toMatch(/^sha256sum --check <<'END'\n[0-9a-f]{64} {2}reco\.py\nEND$/);
  });

  it("say which simulation a candidate reused", () => {
    const [found] = runsOf(commands, results.id, [2]);
    expect(found?.steps[0]?.reused).toEqual({ study: results.id, trial: 1 });
    expect(found?.check).toContain("k4opt.opts.py");
  });
});
