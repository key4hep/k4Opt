import { type ReactNode, useEffect, useId, useRef, useState } from "react";
import { type ChangedFile, type Commands, type Run, runsOf, type Step } from "../results/commands";
import type { Level } from "../results/levels";
import { ReadError, type Trial } from "../results/read";
import { CopyText } from "./CopyText";
import { Icon } from "./Icon";

/** Where the commands of a file are read from, when they are asked for. */
export interface Rerun {
  load: () => Promise<Commands>;
  /** Whether k4opt published them, rather than the reader's own file holding them. */
  isChecked: boolean;
}

const TITLES: Record<string, string> = { simulation: "Simulate", reconstruction: "Reconstruct" };

/** The steps to run `trial` again by hand, one sample at a time. They are read once this is opened. */
export function RunAgain(props: { level: Level; trial: Trial; rerun: Rerun }) {
  const { level, trial, rerun } = props;
  const [isOpen, setOpen] = useState(false);
  const [found, setFound] = useState<{ of: Rerun; held: Commands | string } | null>(null);
  const held = found?.of === rerun ? found.held : null;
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
    <section className="run-again">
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
            isChecked={rerun.isChecked}
          />
        )}
      </details>
    </section>
  );
}

const refusal = (error: unknown) =>
  `Commands not shown: ${error instanceof ReadError ? error.message : "they could not be read"}.`;

function Runs(props: { commands: Commands; study: string; path: number[]; isChecked: boolean }) {
  const { commands, study, path, isChecked } = props;
  const [chosen, setChosen] = useState<string | null>(null);
  const id = useId();
  let runs: Run[];
  try {
    runs = runsOf(commands, study, path);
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
      ) : (
        <Steps key={run.sample} run={run} study={study} />
      )}
      {run.steps.some(({ command }) => command !== null) && (
        <p className="note">
          Same settings. Results also depend on the software, detector and input files.
          {!isChecked && " These commands are from your file, not checked by k4Opt."}
        </p>
      )}
    </>
  );
}

function Steps({ run, study }: { run: Run; study: string }) {
  const { files, check, steps } = run;
  // nothing to prepare a folder for
  if (steps.every(({ command }) => command === null))
    return steps.map((step) => <Stage key={step.stage} step={step} study={study} />);
  return (
    <ol>
      <li>
        <Command title="Prepare a folder" text={run.prepare} />
        {run.isNightly && (
          <p className="note">This nightly build may have been replaced since the run.</p>
        )}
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
  const { reused } = step;
  if (step.command === null)
    return (
      <>
        <h4>{title}</h4>
        <p className="note">No command: {step.fault}.</p>
      </>
    );
  return (
    <Command title={title} text={step.command}>
      {reused && (
        <p className="note">
          This trial reused the output of trial {reused.trial}
          {reused.study !== study && " of another level of the study"}.
        </p>
      )}
    </Command>
  );
}

/** One file k4opt changed: to download, or what to change in it by hand. */
function Changed({ file }: { file: ChangedFile }) {
  const { path, content, said, values } = file;
  const name = path.slice(path.lastIndexOf("/") + 1);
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
        {text}
      </pre>
      {children}
    </>
  );
}

const lowered = (title: string) => title.charAt(0).toLowerCase() + title.slice(1);
