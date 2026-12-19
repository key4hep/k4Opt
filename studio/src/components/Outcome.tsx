import type { Trial } from "../results/read";

/** How a trial ended, by the mark the figures draw it with and in words. */
export function Outcome({ trial }: { trial: Trial }) {
  const kind = trial.pareto ? "pareto" : trial.outcome;
  return (
    <span className="outcome" data-kind={kind}>
      <svg viewBox="0 0 12 12" aria-hidden="true">
        {kind === "infeasible" ? (
          <path d="M2.5 2.5l7 7M9.5 2.5l-7 7" />
        ) : (
          <circle cx="6" cy="6" r="4" />
        )}
      </svg>
      {trial.pareto ? "Pareto front" : trial.outcome}
    </span>
  );
}
