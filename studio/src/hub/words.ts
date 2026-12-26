// What the Hub says of its entries, in a few words.

import { symbolOf } from "../catalog/particles";
import { exact, type Scalar, shownUnit } from "../results/format";
import type {
  Binding,
  Evaluator,
  Hub,
  Kind,
  Parameter,
  Problem,
  Reach,
  Sample,
  Study,
} from "./read";

export const KINDS: Record<Kind, { one: string; many: string; about: string }> = {
  study: { one: "Study", many: "Studies", about: "Design questions, ready to run" },
  problem: {
    one: "Problem",
    many: "Problems",
    about: "What can vary in a detector, and how it is measured",
  },
  samples: { one: "Samples", many: "Samples", about: "Particles to simulate" },
  evaluator: { one: "Evaluator", many: "Evaluators", about: "Measurements of a design" },
};

const distinct = <T>(items: T[]) => [...new Set(items)];

/** The detector of a compact file, by its folder in k4geo: `ALLEGRO`, `ALLEGRO_o1_v03`. */
export function detectorOf(
  geometry: string | null,
): { concept: string | null; model: string } | null {
  if (geometry === null) return null;
  const [, model] = /(?:^|\/)compact\/([^/]+)\//.exec(geometry) ?? [];
  if (model === undefined) return { concept: null, model: geometry.split("/").at(-1) ?? geometry };
  const [, concept = model] = /^(.+?)_o\d+_v\d+$/.exec(model) ?? [];
  return { concept: concept.split("_")[0] ?? concept, model };
}

/** `stochastic_term` as `stochastic term`, `resolution_at_45p6gev` as `resolution at 45.6 GeV`. */
export const metricName = (name: string) =>
  name
    .replace(/[_.]+/g, " ")
    .replace(
      /\b(\d+)(?:p(\d+))?gev\b/g,
      (_, whole, part) => `${part ? `${whole}.${part}` : whole} GeV`,
    );

export const parameterName = (parameter: Parameter) =>
  parameter.title ?? metricName(parameter.name);

/** `γ`, `e⁻ · π⁰`: what the samples fire. */
export const particlesOf = (samples: Sample[]) =>
  distinct(samples.flatMap(({ particle }) => (particle === null ? [] : [symbolOf(particle)])));

/** `1–150 GeV`, if every sample has one energy and all are in one unit. */
export function energiesOf(samples: Sample[]): string | null {
  const energies = samples.map(({ energy }) => energy);
  const [first] = energies;
  if (!first || !energies.every((energy) => energy?.unit === first.unit)) return null;
  const values = energies.map((energy) => energy?.value ?? 0);
  const [low, high] = [Math.min(...values), Math.max(...values)];
  return `${low === high ? low : `${low}–${high}`} ${first.unit}`;
}

/** `γ 1–150 GeV`. */
export const samplesText = (samples: Sample[]) =>
  [particlesOf(samples).join(", "), energiesOf(samples)].filter(Boolean).join(" ") ||
  `${samples.length} samples`;

/** `θ 85–95°`, if it is the same for all. */
export function directionOf(samples: Sample[]): string | null {
  const said = distinct(
    samples.map(({ theta }) => (theta ? `θ ${theta.low}–${theta.high}${theta.unit}` : "")),
  );
  return said.length === 1 ? said[0] || null : null;
}

/** The question a text ends with, which its first sentences lead to. */
export const closingQuestion = (text: string) =>
  /(?:^|[.!?]\s+)([^.!?]*(?:\.\d[^.!?]*)*\?)$/.exec(text)?.[1] ?? text;

const sentences = (text: string) =>
  text.replace(/\s+/g, " ").split(/(?<=[.!?])(?<!\b(?:e\.g|i\.e|vs)\.) (?=[A-Z`*])/);

/** The first sentence of a text. */
export const firstSentence = (text: string) => sentences(text)[0] ?? text;

/** `% sqrt(GeV)` as `% √GeV`; nothing for a number without a unit. */
export const unitText = (unit: string) => (shownUnit(unit) ?? "").replace("sqrt(GeV)", "√GeV");

const withUnit = (words: string, unit: string | null) => {
  const shown = unit === "deg" ? "°" : shownUnit(unit);
  return shown === null ? words : shown === "°" ? `${words}°` : `${words} ${shown}`;
};

export function reachText(reach: Reach, unit: string | null): string {
  if ("range" in reach)
    return withUnit(`${exact(reach.range[0])} to ${exact(reach.range[1])}`, unit);
  return withUnit(reach.values.map(exact).join(", "), unit);
}

export const valueText = (value: Scalar, unit: string | null) => withUnit(exact(value), unit);

export const defaultText = (parameter: Parameter) =>
  parameter.default === null
    ? "not given"
    : typeof parameter.default === "object"
      ? "the detector's own"
      : valueText(parameter.default, parameter.unit);

export const problemOf = (hub: Hub, study: Study): Problem | undefined =>
  hub.problems.find(({ key }) => study.configurations.some(({ problem }) => problem === key));

/** What a binding measures, in the words of its evaluator. */
export const bindingTitle = (hub: Hub, { binding, evaluator }: Binding) =>
  hub.evaluators.find(({ key }) => key === evaluator)?.title ?? binding;

/** `binding` and all it reads from, each after those it reads. */
export function chainOf(problem: Problem, binding: Binding): Binding[] {
  const before = binding.upstream.flatMap((name) => {
    const found = problem.bindings.find((each) => each.binding === name);
    return found && found !== binding ? chainOf(problem, found) : [];
  });
  return distinct([...before, binding]);
}

/** The samples a binding measures, itself or through what it reads. */
export function samplesOf(problem: Problem, binding: Binding): Sample[] {
  const names = new Set(chainOf(problem, binding).flatMap(({ samples }) => samples));
  return problem.samples.filter(({ name }) => names.has(name));
}

/** `2,000 events each`, or how many there are in all where the samples differ. */
export function eventsText(events: Map<string, number>): string {
  const counts = distinct([...events.values()]);
  const [first = 0] = counts;
  const total = [...events.values()].reduce((sum, n) => sum + n, 0);
  if (events.size === 0) return "none";
  if (events.size === 1) return first.toLocaleString("en-US");
  return counts.length === 1
    ? `${first.toLocaleString("en-US")} per sample`
    : `${total.toLocaleString("en-US")} in ${events.size} samples`;
}

/** The evaluators that write all of `artifacts`, for one that reads them. */
export const writersOf = (hub: Hub, artifacts: string[]): Evaluator[] =>
  artifacts.length === 0
    ? []
    : hub.evaluators.filter((each) =>
        artifacts.every((name) => each.artifacts.some((artifact) => artifact.name === name)),
      );

/** The files `evaluator` reads of others, by name. */
export const inputsOf = (evaluator: Evaluator): string[] =>
  distinct(evaluator.roles.flatMap(({ artifacts }) => artifacts));
