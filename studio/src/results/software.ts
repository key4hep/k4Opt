// The software sheet of a published study (k4opt/run/sheet.py): what it ran on, whether it can be
// run again, and the files published with it.

import { fields, finite, list, optional, ReadError, text } from "./read";

const FORMAT = "k4opt.software/1";
const DIGEST = /^[0-9a-f]{64}$/;

/** A file published with a study. */
export interface PublishedFile {
  name: string;
  /** What it is to the study: study, input, class, detector, artifact or file. */
  role: string;
  sha256: string;
  bytes: number;
  /** Of a file a measurement wrote: the numbers of its trial, and `measurement.artifact`. */
  trial: number[] | null;
  measurement: string | null;
}

export interface Software {
  key4hep: { kind: string; release: string | null; date: string | null; platform: string | null };
  system: string | null;
  k4opt: { version: string | null; commit: string | null; isChanged: boolean };
  packages: { name: string; version: string }[];
  local: { name: string; kind: string; commit: string | null; isChanged: boolean }[];
  files: PublishedFile[];
  withheld: string[];
  rerun: { isReady: boolean; missing: string[]; notes: string[] };
}

const may = (value: unknown, where: string) => optional(value, where, text);
const texts = (value: unknown, where: string) => list(value, where).map((v) => text(v, where));

/** The sheet in `data`, of the snapshot with the checksum `snapshot`. */
export function readSoftware(data: unknown, snapshot: string): Software {
  const held = fields(data, "the software sheet");
  if (held.format !== FORMAT)
    throw new ReadError("the software sheet has a format Studio does not read");
  if (text(held.snapshot, "the software sheet's snapshot") !== snapshot)
    throw new ReadError("the software sheet is of another version of the study");
  const build = fields(held.key4hep, "the software sheet's key4hep");
  const system = fields(held.system, "the software sheet's system");
  const k4opt = fields(held.k4opt, "the software sheet's k4opt");
  const rerun = fields(held.rerun, "the software sheet's rerun");
  const named = [system.os, system.architecture, system.glibc && `glibc ${system.glibc}`];
  return {
    key4hep: {
      kind: text(build.kind, "the build's kind"),
      release: may(build.release, "the build's release"),
      date: may(build.date, "the build's date"),
      platform: may(build.platform, "the build's platform"),
    },
    system: named.filter((each) => typeof each === "string" && each).join(" · ") || null,
    k4opt: {
      version: may(k4opt.version, "k4opt's version"),
      commit: may(k4opt.commit, "k4opt's commit"),
      isChanged: k4opt.changed === true,
    },
    packages: list(held.packages, "the packages").map((each) => {
      const of = fields(each, "a package");
      return { name: text(of.name, "a package's name"), version: text(of.version, "its version") };
    }),
    local: list(held.local, "the local software").map((each) => {
      const of = fields(each, "local software");
      return {
        name: text(of.name, "local software's name"),
        kind: text(of.kind, "local software's kind"),
        commit: may(of.commit, "local software's commit"),
        isChanged: of.changed === true,
      };
    }),
    files: list(held.files, "the files").map(readFile),
    withheld: texts(held.withheld, "what was withheld"),
    rerun: {
      isReady: rerun.ready === true,
      missing: texts(rerun.missing, "what a rerun misses"),
      notes: texts(rerun.notes, "the notes of a rerun"),
    },
  };
}

function readFile(value: unknown): PublishedFile {
  const of = fields(value, "a published file");
  const sha256 = text(of.sha256, "a file's sha256");
  if (!DIGEST.test(sha256)) throw new ReadError("the software sheet names a file by no checksum");
  return {
    name: text(of.name, "a file's name"),
    role: text(of.role, "a file's role"),
    sha256,
    bytes: finite(of.bytes, "a file's size"),
    trial: optional(of.candidate, "a file's trial", (v, where) =>
      list(v, where).map((n) => finite(n, where)),
    ),
    measurement: may(of.measurement, "a file's measurement"),
  };
}

/** The Key4hep build in words: `nightly devkey-head of 2026-12-30 · x86_64-el9-gcc16-opt`. */
export function buildText({ kind, release, date, platform }: Software["key4hep"]): string {
  if (kind !== "release" && kind !== "nightly") return "not recognized";
  const named = kind === "release" ? `release ${release ?? date}` : `nightly ${release ?? ""}`;
  const built = kind === "nightly" && date ? ` of ${date}` : "";
  return [`${named.trim()}${built}`, platform].filter(Boolean).join(" · ");
}

/** k4opt in words: `0.1.0, commit feacb07fe907, with local changes`. */
export function k4optText({ version, commit, isChanged }: Software["k4opt"]): string {
  const parts = [version ?? "version not known", commit && `commit ${commit.slice(0, 12)}`];
  return [...parts, isChanged && "with local changes"].filter(Boolean).join(", ");
}

/** The files of the study itself, which a rerun needs: not those its measurements wrote. */
export const ownFiles = (software: Software) =>
  software.files.filter(({ role }) => role !== "artifact");

/** A size in words: `12 kB`. */
export function sizeText(bytes: number): string {
  if (bytes < 1000) return `${bytes} B`;
  const [value, unit] = bytes < 1e6 ? [bytes / 1e3, "kB"] : [bytes / 1e6, "MB"];
  return `${value < 10 ? value.toFixed(1) : Math.round(value)} ${unit}`;
}
