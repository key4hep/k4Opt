// What Studio says of the averages of a study: how they were made, how far to trust them, and why there
// are none. Every sentence is general: only names and numbers are of the study.

import type { Averages, Effect, Status } from "../results/effects";
import { count, number, parameterText } from "../results/format";
import type { Parameter, Results } from "../results/read";

/** The mark and the name of each status, as the terminal has them. */
export const STATUS: Record<Status, { mark: string; name: string }> = {
  exact: { mark: "●", name: "Exact averages" },
  predicted: { mark: "≈", name: "Predicted averages" },
  limited: { mark: "◐", name: "Predicted, limited evidence" },
  measured: { mark: "○", name: "Measurements only" },
};

/** Why there are measurements only, by the reasons k4opt gives. */
const REASONS: Record<string, string> = {
  one: "No averages: only one parameter varied in the trials with a result.",
  few: "No averages: too few combinations were measured.",
  constant: "No averages: every trial gave the same value.",
  skill: "No averages: a model cannot predict these trials well enough.",
  unavailable:
    "No averages: scikit-learn was missing or did not work. Install it and export or publish again.",
  failed: "No averages: no model could be fitted to the trials.",
  size: "No averages: they would make the file too large to open.",
};

const listed = new Intl.ListFormat("en-GB");

export interface Asked {
  averages: Averages;
  effect: Effect | null;
  /** The parameters that had more than one value. */
  inputs: Parameter[];
  results: Results;
}

/** What there is, as the page names it; none while it is on its way. */
export function statusOf({ averages, effect }: Asked): Status | null {
  return averages.state === "loading" ? null : (effect?.status ?? "measured");
}

/** Why the panels hold measurements only; none if they do not. */
export function reasonOf({ averages, effect }: Asked): string | null {
  if (averages.state === "loading") return "Loading the averages…";
  if (averages.state === "none") return averages.said;
  if (effect === null) return NONE;
  if (effect.status !== "measured") return null;
  const { reason } = effect;
  return (reason !== null && Object.hasOwn(REASONS, reason) && REASONS[reason]) || NONE;
}

const NONE = "No averages for this study.";

/** What is said beside the panels; `flat` names the parameters whose curve hardly changes. */
export function notesOf(asked: Asked, flat: string[], hasCuts: boolean): string[] {
  const { effect, results } = asked;
  const reason = reasonOf(asked);
  const notes: string[] = reason === null ? [] : [reason];
  const isShown = effect !== null && effect.status !== "measured";
  if (isShown) {
    const why =
      (effect.skill ?? 0) < 0.5
        ? "Weak prediction"
        : effect.held.size > 0 && (effect.supported ?? 0) >= 0.5
          ? "A parameter never varied"
          : "Few trials support this";
    notes.push(
      effect.status === "exact"
        ? "Mean of all combinations with these values"
        : `Model prediction, averaged over the full ranges of ${othersOf(effect)}`,
    );
    if (effect.status === "limited")
      notes.push(
        `${why}: use it only to choose what to measure next.`,
        "No band: with so little evidence it could be far too narrow.",
      );
    else if (effect.averages.some((a) => a.band?.some((ends) => ends !== null)))
      notes.push("The band shows how much the other parameters matter. It is not an uncertainty.");
    if (effect.used < effect.configurations)
      notes.push(`Uses ${number(effect.used)} of ${number(effect.configurations)} combinations`);
  }
  for (const [name, value] of effect?.held ?? []) {
    const parameter = results.parameters.find((p) => p.name === name);
    if (parameter && (isShown || !asked.inputs.includes(parameter)))
      notes.push(
        `${parameter.called} was always ${parameterText(parameter, value)}: effect unknown`,
      );
  }
  const invalid = results.trials.filter((t) => ["invalid", "rejected"].includes(t.outcome)).length;
  if (isShown && invalid > 0)
    notes.push(
      `${invalid} of ${count(results.trials.length, "trial")} invalid: averages may include designs that do not work`,
    );
  const hasSurfaces = effect?.averages.some((a) => a.parameters.length === 2);
  if (isShown && !hasSurfaces)
    notes.push("Too many parameters or values for averages by two parameters");
  if (isShown && hasSurfaces && flat.length > 0)
    notes.push(
      `Nearly flat for ${listed.format(flat)}: check the two-parameter plots for interactions`,
    );
  if (isShown && hasCuts) notes.push("Cuts fade trials but do not change the averages");
  return notes;
}

const othersOf = ({ held }: Effect) => `the other parameters${held.size > 0 ? " that varied" : ""}`;

/** How the averages were made and how far to trust them, at a glance. */
export interface Explained {
  summary: string;
  facts: { name: string; value: string; hint?: string }[];
  caution: string | null;
}

export function explained(asked: Asked): Explained {
  const { effect } = asked;
  if (effect === null) return { summary: reasonOf(asked) ?? NONE, facts: [], caution: null };
  const left = effect.leftOut.map(([outcome, n]) => `${n} ${outcome}`).join(", ");
  const measured = {
    name: "Measured",
    value: count(effect.configurations, "combination"),
    ...(left && { hint: `Not used: ${left}` }),
  };
  const hasSurfaces = effect.averages.some((a) => a.parameters.length === 2);
  const quality = effect.skill === null ? [] : [qualityOf(effect.skill)];
  if (effect.status === "measured")
    return { summary: reasonOf(asked) ?? NONE, facts: [measured, ...quality], caution: null };
  if (effect.status === "exact")
    return {
      summary: `Every combination ${effect.held.size > 0 ? "of the parameters that varied " : ""}was measured. Each average is a plain mean, without a model.`,
      facts: [measured],
      caution: null,
    };
  return {
    summary: `A model fitted to the trials predicts the objective. Its predictions are averaged over the full ranges of ${othersOf(effect)}.`,
    facts: [
      measured,
      ...quality,
      {
        name: "Well supported",
        value: `${Math.round(100 * (effect.supported ?? 0))}% of ${hasSurfaces ? "two-parameter averages" : "averages"}`,
        hint: "Hatched or dashed: weakly supported. Blank: no trials nearby.",
      },
    ],
    caution:
      "Use this to choose what to measure next, not to rule out designs. A flat average can hide an effect.",
  };
}

const qualityOf = (skill: number) => ({
  name: "Prediction quality",
  value: skill.toFixed(2),
  hint: "1 is perfect, 0 no better than the mean. Tested only where there are trials.",
});
