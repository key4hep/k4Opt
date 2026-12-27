// The commands to run a trial again by hand, which k4opt made (k4opt/optimization/commands.py), and the
// text a shell takes for them. A file may come from anyone: whatever of it goes into a command is
// quoted, and what could be more than it looks is refused. Nothing is run here.

import { fields, finite, list, optional, ReadError, text } from "./read";

const FORMAT = "k4opt.commands/1";
const PROGRAMS: Record<string, string> = { simulation: "ddsim", reconstruction: "k4run" };

/** What of a trial's run is not there to run again, and why: the reasons k4opt gives. */
const REASONS = {
  arguments: "k4Opt cannot tell which of its arguments are the study's own paths",
  detector: "its detector is not only of the Key4hep release",
  events: "the simulation it reads has no command here",
  job: "its job directory is the author's own",
  options: "its options file, k4opt.opts.py, is missing or was changed since",
  path: "it names a private path",
  secret: "it holds what looks like a secret",
  setup: "its Key4hep setup is not a public one",
  unknown: "it reused a run that is not in this study",
};
const CHECKS = {
  verified: null,
  unverified: "This run did not record the file's checksum.",
  left_out: "not published",
  modified: "changed since the run",
  missing: "no longer in the study",
  withheld: "holds a private path or what looks like a secret",
};

/** The commands of the trials of a file, of any of its studies. */
export interface Commands {
  commands: unknown[];
  folders: unknown[];
  files: Record<string, unknown>;
  runs: Record<string, unknown>;
}

/** A file to put into the folder, or what to change by hand where there is none. */
export interface ChangedFile {
  path: string;
  /** `null` where it is not there, for the reason in `said`. */
  content: string | null;
  sha256: string | null;
  said: string | null;
  values: { name: string; old: string; new: string }[];
}

export interface Step {
  stage: string;
  /** The text for the shell, or why there is none. */
  command: string | null;
  fault: string | null;
  /** The trial that ran it, whose output this one read. */
  reused: { study: string; trial: number } | null;
}

/** How one sample of a trial is run again. */
export interface Run {
  sample: string;
  fault: string | null;
  prepare: string;
  /** Whether the Key4hep of `prepare` is a nightly, which later ones replace. */
  isNightly: boolean;
  files: ChangedFile[];
  /** Checks the files that are to be added; `null` if there are none. */
  check: string | null;
  steps: Step[];
}

/** The commands of an exported file. */
export function readCommands(data: unknown): Commands {
  const held = fields(data, "the commands");
  return {
    commands: list(held.commands, "the commands"),
    folders: list(held.folders, "the commands' folders"),
    files: fields(held.files, "the commands' files"),
    runs: fields(held.runs, "the commands' runs"),
  };
}

/** The commands of a published file, made of the snapshot with the checksum `snapshot`. */
export function readPublishedCommands(data: unknown, snapshot: string): Commands {
  const held = fields(data, "the commands");
  if (held.format !== FORMAT)
    throw new ReadError("the commands have a format Studio does not read");
  if (text(held.snapshot, "the commands' snapshot") !== snapshot)
    throw new ReadError("the commands are of another version of the study");
  return readCommands(held);
}

/** How the trial `path` (its number, after those of the trials above it) of `study` is run again: each
 * of its samples for which a program ran. */
export function runsOf(commands: Commands, study: string, path: number[]): Run[] {
  const trials = own(commands.runs, study);
  const samples = trials && own(fields(trials, "a study's runs"), String(path.at(-1)));
  if (!samples) return [];
  return Object.entries(fields(samples, "a trial's runs")).map(([sample, entry]) =>
    runOf(commands, sample, entry, path),
  );
}

function runOf(all: Commands, sample: string, entry: unknown, path: number[]): Run {
  const run: Run = {
    sample,
    fault: null,
    prepare: "",
    isNightly: false,
    files: [],
    check: null,
    steps: [],
  };
  const held = fields(entry, "a run");
  if (held.none !== undefined) return { ...run, fault: reason(held.none) };
  try {
    const name = `trial-${path.join("-")}-${sample.replace(/[^A-Za-z0-9._-]/g, "_")}`;
    const folder = fields(at(all.folders, held.folder, "a folder"), "a folder");
    const files = Object.entries(fields(held.files, "a run's files")).map(([to, file]) =>
      fileOf(all, to, file),
    );
    const added = files.filter((file) => file.content !== null);
    return {
      ...run,
      prepare: preparation(folder, name),
      isNightly: /^\/cvmfs\/\w+-nightlies\./.test(String(folder.setup)),
      files,
      check: added.length
        ? `sha256sum --check <<'END'\n${added.map((f) => `${f.sha256}  ${f.path}\n`).join("")}END`
        : null,
      steps: list(held.steps, "a run's steps").map((step) => stepOf(all, step)),
    };
  } catch (error) {
    if (error instanceof Unsafe) return { ...run, fault: error.message };
    throw error;
  }
}

function stepOf(all: Commands, value: unknown): Step {
  const held = fields(value, "a step");
  const stage = text(held.stage, "a step's stage");
  const reused = optional(held.reused, "a step's reused", (value, where) => {
    const of = fields(value, where);
    return { study: text(of.study, where), trial: finite(of.trial, where) };
  });
  const step = { stage, reused, command: null, fault: null };
  if (held.none !== undefined) return { ...step, fault: reason(held.none) };
  const argv = list(at(all.commands, held.command, "a command"), "a command").map((argument) =>
    text(argument, "an argument"),
  );
  try {
    if (argv[0] === undefined || argv[0] !== own(PROGRAMS, stage))
      throw new Unsafe("it is not a command of this stage");
    return { ...step, command: shell(argv) };
  } catch (error) {
    if (error instanceof Unsafe) return { ...step, fault: error.message };
    throw error;
  }
}

function fileOf(all: Commands, path: string, value: unknown): ChangedFile {
  const held = fields(value, `the file ${path}`);
  const sha256 = optional(held.text, `the text of ${path}`, text);
  const check = text(held.check, `the check of ${path}`);
  const said = own(CHECKS, check);
  if (said === undefined) throw new ReadError(`the check of ${path} is unknown`);
  if (sha256 !== null && !/^[0-9a-f]{64}$/.test(sha256))
    throw new ReadError(`the text of ${path} is named by no checksum`);
  return {
    path: within(path),
    content: sha256 === null ? null : text(own(all.files, sha256), `the text of ${path}`),
    sha256,
    said,
    values: list(held.values ?? [], `the values of ${path}`).map((item) => {
      const change = fields(item, `a value of ${path}`);
      const is = (key: string) => text(change[key], `a value of ${path}`);
      return { name: is("name"), old: is("old"), new: is("new") };
    }),
  };
}

const SETUP =
  /^\/cvmfs\/(sw\.hsf\.org|sw-nightlies\.hsf\.org|sft\.cern\.ch|sft-nightlies\.cern\.ch)\/[\w./+-]+\/setup\.sh$/;

/** What makes the folder `name`: the Key4hep of the run, the files of its job, and the detector. */
function preparation(folder: Record<string, unknown>, name: string): string {
  const setup = text(folder.setup, "a folder's setup");
  if (!SETUP.test(setup) || isLeaving(setup))
    throw new Unsafe("its Key4hep setup is not a public one");
  const detector = list(folder.detector, "a folder's detector").map((each) =>
    within(text(each, "a folder of the detector")),
  );
  if (detector.length === 0) throw new Unsafe("it names no folder of the detector");
  const job = optional(folder.job, "a folder's job", text);
  return [
    // each step only after the one before it: without its Key4hep the shell may still have another, and
    // a folder left from another run has the files of that one
    `source ${quote(setup)} &&`,
    `mkdir ${quote(name)} &&`,
    ...(job === null ? [] : [`cp -rL ${directory(job)}/. ${quote(name)}/ &&`]),
    `cd ${quote(name)} &&`,
    "mkdir geometry &&",
    `(cd ${variable("$K4GEO")} && cp -rL --parents ${detector.map(quote).join(" ")} "$OLDPWD"/geometry/)`,
  ].join("\n");
}

/** The value of a variable, `$NAME`, that has to have one: without it `$NAME/.` is the root of the disk. */
const variable = (name: string) => `"\${${name.slice(1)}:?is not set}"`;

/** A directory of the release, whose first part may be a variable: quoted, it is only ever a text. */
function directory(path: string): string {
  const [first = "", ...rest] = path.split("/");
  if (/^\$[A-Z][A-Z0-9_]*$/.test(first))
    return [variable(first), ...(rest.length ? [quote(within(rest.join("/")))] : [])].join("/");
  if (!path.startsWith("/cvmfs/") || isLeaving(path))
    throw new Unsafe("its job directory is not of the release");
  return quote(path);
}

/** `path` if it stays in the folder and is no option. */
function within(path: string): string {
  if (!/^[\w.+][\w.+-]*(\/[\w.+][\w.+-]*)*$/.test(path) || isLeaving(path))
    throw new Unsafe("a file's path is not one within the folder");
  return path;
}

/** Whether a part of `path` leads out of it, or nowhere: `.` alone would be all there is. */
const isLeaving = (path: string) => path.split("/").some((part) => part === ".." || part === ".");

/** Why what a file says is not put into a command. */
class Unsafe extends Error {}

// control characters, which may end a line or run it as it is pasted, and those that show a text in
// another order than it has, or not at all
const HIDDEN = /[\p{Cc}\p{Cf}\u2028\u2029]/u;

/** The arguments `argv` as bash and zsh read them back. */
export function shell(argv: string[]): string {
  return argv.map(quote).join(" ");
}

function quote(argument: string): string {
  if (HIDDEN.test(argument)) throw new Unsafe("it holds characters that cannot be seen");
  if (/^(?!=)[\w@%+=:,./-]+$/.test(argument)) return argument;
  return `'${argument.replaceAll("'", "'\\''")}'`;
}

function reason(value: unknown): string {
  return own(REASONS, text(value, "a reason")) ?? "k4Opt gives a reason Studio does not know";
}

function at(items: unknown[], index: unknown, what: string): unknown {
  const found = items[finite(index, what)];
  if (found === undefined) throw new ReadError(`${what} is missing`);
  return found;
}

/** The value of `key` in `held`, which a file may call anything: never one every object has. */
function own<T>(held: Record<string, T>, key: string): T | undefined {
  return Object.hasOwn(held, key) ? held[key] : undefined;
}
