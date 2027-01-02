import { type ReactNode, useEffect, useId, useRef, useState } from "react";
import { type ChangedFile, type Commands, type Run, runsOf, type Step } from "../results/commands";
import type { Level } from "../results/levels";
import { ReadError, type Trial } from "../results/read";
import { ownFiles, type Software } from "../results/software";
import { Colored } from "./Colored";
import { CopyText } from "./CopyText";
import { Icon } from "./Icon";
import { FileLink, type Sheet, useSoftware } from "./Software";

/** Where the commands of a file are read from, when they are asked for. */
export interface Rerun {
  load: () => Promise<Commands>;
  /** Where k4opt published them; `null` for those the reader's own file holds. */
  address: string | null;
  /** The software sheet beside them, which names the files of the study published. */
  sheet?: Sheet | null;
}

const TITLES: Record<string, string> = { simulation: "Simulate", reconstruction: "Reconstruct" };

/** The steps to run `trial` again by hand, one sample at a time. They are read once this is opened. */
export function RunAgain(props: { level: Level; trial: Trial; rerun: Rerun }) {
  const { level, trial, rerun } = props;
  const [isOpen, setOpen] = useState(false);
  const [found, setFound] = useState<{ of: Rerun; held: Commands | string } | null>(null);
  const held = found?.of === rerun ? found.held : null;
  const software = useSoftware(rerun.sheet ?? null, isOpen);
  useEffect(() => {
    if (!isOpen) return;
    let isWanted = true;
    const put = (held: Commands | string) => isWanted && setFound({ of: rerun, held });
    // asked for again after they could not be read; else they and the sample chosen stay
    setFound((before) => (typeof before?.held === "string" ? null : before));
    rerun.load().then(
      (commands) => put(commands),
      (error) => put(refusal(error)),
    );
    return () => {
      isWanted = false;
    };
  }, [isOpen, rerun]);
  return (
    <section className="fold run-again">
      <details open={isOpen} onToggle={(event) => setOpen(event.currentTarget.open)}>
        <summary>
          <h3>Run this trial yourself</h3>
        </summary>
        {held === null ? (
          <p className="note">Loading…</p>
        ) : typeof held === "string" ? (
          <p className="note">{held}</p>
        ) : (
          <Runs
            commands={held}
            study={level.results.id}
            path={[...level.results.scope.path, trial.number]}
            address={rerun.address}
          />
        )}
        {rerun.sheet && typeof software === "object" && software !== null && (
          <StudyFiles study={rerun.sheet.study} software={software} />
        )}
      </details>
    </section>
  );
}

/** The files of the study that its author published, which a rerun needs. */
function StudyFiles({ study, software }: { study: string; software: Software }) {
  const files = ownFiles(software);
  if (files.length === 0) return null;
  return (
    <p className="note">
      Files of the study:{" "}
      {files.map((file, index) => (
        <span key={`${file.sha256} ${file.name}`}>
          {index > 0 && ", "}
          <FileLink study={study} file={file} />
        </span>
      ))}
      .
    </p>
  );
}

const refusal = (error: unknown) =>
  `Commands not shown: ${error instanceof ReadError ? error.message : "they could not be read"}.`;

function Runs(props: {
  commands: Commands;
  study: string;
  path: number[];
  address: string | null;
}) {
  const { commands, study, path, address } = props;
  const [chosen, setChosen] = useState<string | null>(null);
  const id = useId();
  let runs: Run[];
  try {
    runs = runsOf(commands, study, path, address);
  } catch (error) {
    return <p className="note">{refusal(error)}</p>;
  }
  const run = runs.find(({ sample }) => sample === chosen) ?? runs[0];
  if (run === undefined) return <p className="note">No ddsim or k4run ran for this trial.</p>;
  return (
    <>
      {runs.length > 1 && (
        <p className="row">
          <label htmlFor={id}>Sample</label>
          <select id={id} value={run.sample} onChange={(event) => setChosen(event.target.value)}>
            {runs.map(({ sample }) => (
              <option key={sample}>{sample}</option>
            ))}
          </select>
        </p>
      )}
      {run.fault ? (
        <p className="note">No commands: {run.fault}.</p>
      ) : run.whole !== null ? (
        <Whole key={run.sample} run={run} text={run.whole} study={study} />
      ) : (
        <Steps key={run.sample} run={run} study={study} />
      )}
      {run.steps.some(({ command }) => command !== null) && (
        <p className="note">
          Same settings. Results also depend on the software, detector and input files.
          {address === null && " These commands are from your file, not checked by k4Opt."}
        </p>
      )}
    </>
  );
}

const NIGHTLY = "This nightly build may have been replaced since the run.";

/** The run in one command, which also downloads the files k4Opt changed. */
function Whole({ run, text, study }: { run: Run; text: string; study: string }) {
  const { steps } = run;
  const title = steps.map(({ stage }) => TITLES[stage] ?? stage).join(" and ");
  return (
    <>
      <Command title={title.charAt(0) + title.slice(1).toLowerCase()} text={text} />
      <Downloads run={run} />
      {run.isNightly && <p className="note">{NIGHTLY}</p>}
      {steps.map((step) => (
        <Reused key={step.stage} step={step} study={study} />
      ))}
    </>
  );
}

/** The files that `run` downloads, and what is not known of them. */
function Downloads({ run: { isFetching, files } }: { run: Run }) {
  if (!isFetching) return null;
  const fetched = files.filter(({ content }) => content !== null);
  return (
    <>
      <p className="note">Downloads what k4Opt changed: {fetched.map(nameOf).join(", ")}.</p>
      {fetched.map(
        (file) =>
          file.said && (
            <p key={file.path} className="note">
              {nameOf(file)}: {file.said}
            </p>
          ),
      )}
    </>
  );
}

function Steps({ run, study }: { run: Run; study: string }) {
  const { check, steps } = run;
  const files = run.files.filter((file) => !run.isFetching || file.content === null);
  // nothing to prepare a folder for
  if (steps.every(({ command }) => command === null))
    return steps.map((step) => <Stage key={step.stage} step={step} study={study} />);
  return (
    <ol>
      <li>
        <Command title="Prepare a folder" text={run.prepare} />
        <Downloads run={run} />
        {run.isNightly && <p className="note">{NIGHTLY}</p>}
      </li>
      {files.length > 0 && (
        <li>
          <h4>Add the changed files</h4>
          {check && <p className="note">Put each at the path shown, inside the folder.</p>}
          {files.map((file) => (
            <Changed key={file.path} file={file} />
          ))}
          {check && <Command title="Check the downloaded files" text={check} isMinor />}
        </li>
      )}
      {steps.map((step) => (
        <li key={step.stage}>
          <Stage step={step} study={study} />
        </li>
      ))}
    </ol>
  );
}

function Stage({ step, study }: { step: Step; study: string }) {
  const title = TITLES[step.stage] ?? step.stage;
  if (step.command === null)
    return (
      <>
        <h4>{title}</h4>
        <p className="note">No command: {step.fault}.</p>
      </>
    );
  return (
    <Command title={title} text={step.command}>
      <Reused step={step} study={study} />
    </Command>
  );
}

const Reused = ({ step: { stage, reused }, study }: { step: Step; study: string }) =>
  reused && (
    <p className="note">
      The {stage} was reused from trial {reused.trial}
      {reused.study !== study && " of another level of the study"}.
    </p>
  );

const nameOf = ({ path }: ChangedFile) => path.slice(path.lastIndexOf("/") + 1);

/** One file k4opt changed: to download, or what to change in it by hand. */
function Changed({ file }: { file: ChangedFile }) {
  const { path, content, sha256, said, values } = file;
  const name = nameOf(file);
  if (content === null && sha256 !== null)
    return (
      <div className="changed-file" data-missing>
        <code>{path}</code>
        <p>Not here ({said}). Copy it from the study into the folder.</p>
      </div>
    );
  return (
    <div className="changed-file" data-missing={content === null}>
      <code>{path}</code>
      {content !== null && (
        <button
          type="button"
          className="button square quiet"
          aria-label={`Download ${name}`}
          title={`Download ${name}`}
          onClick={() => download(name, content)}
        >
          <Icon name="download" />
        </button>
      )}
      {content === null && values.length === 0 && (
        <p>Not here ({said}). Ask the author which values k4Opt set in it.</p>
      )}
      {content === null && values.length > 0 && (
        <p>
          Not here ({said}). Set by hand before you run:
          {values.map((value) => (
            <span key={value.name}>
              {value.name}: {value.old} → {value.new}
            </span>
          ))}
        </p>
      )}
      {content !== null && said && <p>{said}</p>}
    </div>
  );
}

function download(name: string, content: string) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([content], { type: "text/plain" }));
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function Command(props: { title: string; text: string; isMinor?: boolean; children?: ReactNode }) {
  const { title, text, isMinor = false, children } = props;
  const shown = useRef<HTMLPreElement>(null);
  return (
    <>
      <div className="command-title">
        {isMinor ? <span>{title}</span> : <h4>{title}</h4>}
        <CopyText text={text} name={`command to ${lowered(title)}`} source={shown} />
      </div>
      {/* biome-ignore lint/a11y/noNoninteractiveTabindex: it scrolls, which the keyboard does too */}
      <pre ref={shown} tabIndex={0}>
        <Colored text={text} language="shell" />
      </pre>
      {children}
    </>
  );
}

const lowered = (title: string) => title.charAt(0).toLowerCase() + title.slice(1);
