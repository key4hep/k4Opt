import type { Trial } from "../results/read";

// The marks of trials with values are those of the figures; the others, which the figures draw
// alike, each have a shape of their own, so that none is told by color alone.
const CIRCLE = "M6 2a4 4 0 1 1 0 8 4 4 0 0 1 0-8Z";
const MARKS: Record<string, string> = {
  infeasible: "M2.5 2.5l7 7M9.5 2.5l-7 7",
  invalid: `${CIRCLE}M3.2 8.8l5.6-5.6`,
  failed: "M6 1.8 10.6 10H1.4ZM6 5v2",
  error: "M6 1.8 10.6 10H1.4ZM6 5v2",
  rejected: `${CIRCLE}M4 6h4`,
  malformed: "M2.5 2.5h7v7h-7Z",
  running: "M6 2a4 4 0 1 1-4 4",
};

/** The mark of trials that ended as `kind` says. */
export function Mark({ kind }: { kind: string }) {
  return (
    <svg className="mark" data-kind={kind} viewBox="0 0 12 12" aria-hidden="true">
      <path d={Object.hasOwn(MARKS, kind) ? MARKS[kind] : CIRCLE} />
    </svg>
  );
}

/** How a trial ended, by a mark and in words. */
export function Outcome({ trial }: { trial: Trial }) {
  return (
    <span className="outcome">
      <Mark kind={trial.pareto ? "pareto" : trial.outcome} />
      {trial.pareto ? "Pareto front" : trial.outcome}
    </span>
  );
}
