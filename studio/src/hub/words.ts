// What the Hub says of its entries, in a few words.

import { symbolOf } from "../catalog/particles";
import { exact, type Scalar, shownUnit } from "../results/format";
import { problemsNamed } from "./connections";
import type { Binding, Hub, Kind, Parameter, Problem, Reach, Samples, Study } from "./read";

export const KINDS: Record<Kind, { one: string; many: string; about: string }> = {
  study: { one: "Study", many: "Studies", about: "Design questions, ready to run" },
  problem: {
    one: "Problem",
    many: "Problems",
    about: "What can vary in a detector, and how it is measured",
  },
  samples: { one: "Samples", many: "Samples", about: "Particles to simulate" },
  measurement: { one: "Measurement", many: "Measurements", about: "Classes that measure a design" },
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

/** `γ`, `e⁻`: what samples fire. */
export const particlesOf = (samples: Samples[]) =>
  distinct(samples.flatMap(({ particles }) => particles.map(symbolOf)));

/** `π⁰ (pi0)`; `K⁰ (kaon0L)`, whose name says which; the name alone of one without a symbol. */
export function particleText(name: string): string {
  const symbol = symbolOf(name);
  return symbol === name ? name : `${symbol.split("_")[0]} (${name})`;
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

/** The problems that the configurations of `study` use, each once. */
export const problemsOf = (hub: Hub, study: Study): Problem[] =>
  problemsNamed(hub, study).flatMap(({ entry }) => entry ?? []);

/** `binding` and all it reads from, each after those it reads. */
export function chainOf(problem: Problem, binding: Binding): Binding[] {
  const bindings = new Map(problem.bindings.map((each) => [each.binding, each]));
  const seen = new Set<Binding>();
  const chain: Binding[] = [];
  const follow = (each: Binding | undefined) => {
    if (!each || seen.has(each)) return;
    seen.add(each);
    for (const name of each.upstream) follow(bindings.get(name));
    chain.push(each);
  };
  follow(binding);
  return chain;
}

/** The samples a problem has, or those that `binding` measures, itself or through what it reads. */
export function samplesOf(hub: Hub, problem: Problem, binding?: Binding): Samples[] {
  const names = new Set(binding && chainOf(problem, binding).flatMap(({ samples }) => samples));
  const keys = problem.samples
    .filter(({ samples }) => !binding || samples.some((name) => names.has(name)))
    .map(({ key }) => key);
  return hub.samples.filter(({ key }) => keys.includes(key));
}

/** `2,000`, `2,000 per sample`, or how many there are in all where the samples differ; a sample
 * read from files without a count reads all of their events. */
export function eventsText(events: Map<string, number | null>): string {
  const all = "all events of its files";
  if ([...events.values()].includes(null)) {
    if (events.size === 1) return all;
    return [...events]
      .map(([name, n]) => `${name}: ${n === null ? all : n.toLocaleString("en-US")}`)
      .join(", ");
  }
  const counted = [...events.values()].filter((n) => n !== null);
  const counts = distinct(counted);
  const [first = 0] = counts;
  const total = counted.reduce((sum, n) => sum + n, 0);
  if (events.size === 0) return "none";
  if (events.size === 1) return first.toLocaleString("en-US");
  return counts.length === 1
    ? `${first.toLocaleString("en-US")} per sample`
    : `${total.toLocaleString("en-US")} in ${events.size} samples`;
}
