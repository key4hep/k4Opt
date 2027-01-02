import { type ReactNode, useEffect, useState } from "react";
import { addressOfFile } from "../publication";
import { ReadError } from "../results/read";
import {
  buildText,
  k4optText,
  ownFiles,
  type PublishedFile,
  type Software,
  sizeText,
} from "../results/software";
import { Copy } from "./Copy";

/** Where the software sheet of a published study is read from, when it is asked for. */
export interface Sheet {
  study: string;
  load: () => Promise<Software>;
}

/** The sheet of `sheet`, read once `isWanted`: `null` while it comes, a text if it cannot be read. */
export function useSoftware(sheet: Sheet | null, isWanted: boolean): Software | string | null {
  const [found, setFound] = useState<{ of: Sheet; held: Software | string } | null>(null);
  useEffect(() => {
    if (!isWanted || sheet === null) return;
    let isCurrent = true;
    const put = (held: Software | string) => isCurrent && setFound({ of: sheet, held });
    sheet
      .load()
      .then(put, (error) =>
        put(
          `Software not shown: ${error instanceof ReadError ? error.message : "it could not be read"}.`,
        ),
      );
    return () => {
      isCurrent = false;
    };
  }, [sheet, isWanted]);
  return found?.of === sheet ? found.held : null;
}

/** A published file, to download under its own name. */
export function FileLink({ study, file }: { study: string; file: PublishedFile }) {
  return (
    <a href={addressOfFile(study, file.sha256)} download={file.name} title={file.sha256}>
      {file.name}
    </a>
  );
}

function Files({ study, files }: { study: string; files: PublishedFile[] }) {
  return (
    <ul className="files">
      {files.map((file) => (
        <li key={`${file.sha256} ${file.name} ${file.trial}`}>
          <FileLink study={study} file={file} />{" "}
          <span>
            {file.measurement !== null && `${file.measurement}, trial ${file.trial?.join(".")} · `}
            {sizeText(file.bytes)}
          </span>
        </li>
      ))}
    </ul>
  );
}

/** What the study ran on, whether it can be run again, and the files published with it. */
export function SoftwareFacts({ study, software }: { study: string; software: Software }) {
  const { key4hep, system, k4opt, packages, local, files, withheld, rerun } = software;
  const own = ownFiles(software);
  const written = files.filter(({ role }) => role === "artifact");
  const facts: [string, ReactNode][] = [
    ["Key4hep", buildText(key4hep)],
    ["System", system],
    [
      "k4opt",
      <>
        {k4optText(k4opt)} {k4opt.commit && <Copy name="commit of k4opt" text={k4opt.commit} />}
      </>,
    ],
    [
      "Local software",
      local.length > 0 &&
        local
          .map(({ name, kind, commit, isChanged }) =>
            [
              `${kind === "build" ? "build of" : "code in"} ${name}`,
              commit && `commit ${commit.slice(0, 12)}`,
              isChanged && "with local changes",
            ]
              .filter(Boolean)
              .join(", "),
          )
          .join("; "),
    ],
    [
      "Python packages",
      packages.length > 0 && (
        <details>
          <summary>{packages.length} installed beside Key4hep</summary>
          {packages.map(({ name, version }) => `${name} ${version}`).join(", ")}
        </details>
      ),
    ],
    [
      "Run again",
      [
        rerun.isReady
          ? "Everything it needs is public or published here."
          : `Also needs ${rerun.missing.join("; ")}.`,
        ...rerun.notes,
      ].join(" "),
    ],
    ["Files", own.length > 0 && <Files study={study} files={own} />],
    ["Written by measurements", written.length > 0 && <Files study={study} files={written} />],
    ["Withheld", withheld.length > 0 && `Looks like it holds a secret: ${withheld.join(", ")}.`],
  ];
  return (
    <>
      {facts
        .filter(([, value]) => value)
        .map(([name, value]) => (
          <div key={name}>
            <dt>{name}</dt>
            <dd>{value}</dd>
          </div>
        ))}
    </>
  );
}
