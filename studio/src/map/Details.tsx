// What the definition and the plan say of the part of the map selected, what its trials recorded,
// and what it depends on and influences: every dependency, also one another path implies and the
// map does not draw.

import { useEffect, useRef } from "react";
import { exact, number, type Scalar } from "../results/format";
import { evaluatorSays } from "./Cards";
import {
  bestOf,
  eventsOf,
  type Link,
  linksOf,
  type Model,
  nameOf,
  settingsOf,
  some,
  type Thing,
  traceOf,
  triedText,
} from "./model";
import { resolve } from "./read";

export type Way = "both" | "up" | "down";

interface Props {
  model: Model;
  thing: Thing;
  things: Map<string, Thing>;
  onSelect: (key: string | null) => void;
  /** Let go of what is selected, and lead back to it. */
  onClose: () => void;
  way: Way;
  onWay: (way: Way) => void;
}

/** A value of the definition, in a line. */
function shown(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (Array.isArray(value)) return value.map(shown).join(", ");
  if (typeof value === "object") {
    const held = value as Record<string, unknown>;
    if ("value" in held && "unit" in held) return `${shown(held.value)} ${shown(held.unit)}`;
    return Object.entries(held)
      .map(([name, each]) => `${name} ${shown(each)}`)
      .join("; ");
  }
  return exact(value as Scalar);
}

const KIND_NAMES: Record<Thing["kind"], string> = {
  parameter: "Parameter",
  value: "Parameter",
  geometry: "Geometry",
  sample: "Sample",
  stage: "Stage",
  evaluator: "Evaluator",
  objective: "Objective",
  constraint: "Constraint",
  choice: "Choice",
};

export function Details({ model, thing, things, onSelect, onClose, way, onWay }: Props) {
  const aside = useRef<HTMLElement>(null);
  const title = useRef<HTMLHeadingElement>(null);
  // a link followed in them goes away with what they said: the keyboard goes on at the new title
  // biome-ignore lint/correctness/useExhaustiveDependencies: another part is another text
  useEffect(() => {
    if (aside.current) aside.current.scrollTop = 0;
    if (document.activeElement === document.body) title.current?.focus({ preventScroll: true });
  }, [thing.key]);
  const rows: [string, string][] = [];
  const plan: [string, string][] = [];
  const { levels } = model.map;
  const isNested = levels.length > 1;
  const top = levels[0]?.trials ?? model.tried.length;
  /** How many candidates a level has in all, over every trial above it; `null` where that is not
   * known. */
  const candidates = (level: number) =>
    levels
      .slice(1, level + 1)
      .reduce<number | null>(
        (n, each) => (n === null || each.trials === null ? null : n * each.trials),
        top,
      );
  const node = thing.node;
  // the parameters the trials of the top study differ in: not those fixed for all
  const searched = model.outer.filter((p) => p.level === 0);

  const param = thing.param ?? thing.value?.param;
  if (param) {
    const values = param.range
      ? `${param.range.join(" to ")} ${param.unit}`
      : `${(param.values ?? (param.fixed === null ? [param.held] : [param.fixed])).join(", ")} ${param.unit}`;
    rows.push(["Name", param.name], ["Values", values], ["Sets", param.sets.join(", ")]);
    if (thing.value)
      rows.push([
        "Here",
        thing.value.isChosen
          ? "the value the step before has chosen"
          : "the value of this round of the loop around it",
      ]);
  }
  if (thing.geometry) {
    rows.push(
      ["File", thing.geometry.file],
      ["Varied", thing.geometry.varies.join(", ") || (model.isSearched ? "nothing" : "")],
      [model.isSearched ? "Fixed" : "Set", thing.geometry.fixed.join(", ")],
    );
    plan.push([
      "Definition",
      isNested ? "the same in every step, for one candidate" : "one for each candidate",
    ]);
    for (const level of [...levels].reverse()) {
      const all = candidates(level.level);
      plan.push([
        isNested ? `Built, step ${levels.length - level.level}` : "Built",
        `${all === null ? "" : `${all} times, `}once for every candidate`,
      ]);
    }
    plan.push(["Reused", "never: only a stage can take another's output"]);
  }
  // the samples a part stands for, by its nodes
  const samples = [...new Set(thing.ids.flatMap((id) => model.map.nodes.get(id)?.sample ?? []))];
  const many = samples.length > 1;
  const events =
    node === null
      ? null
      : eventsOf(
          samples.map(
            (sample) =>
              [...model.map.nodes.values()].find(
                (n) => n.level === node.level && n.sample === sample && n.events !== null,
              )?.events ?? null,
          ),
        );
  if (thing.kind === "sample" && thing.strip) {
    // a sample, or a group of them: what it is, not what its first task is
    const strip = thing.strip;
    const definitions = resolve({ problem: model.definition }, ["problem", "samples"]) as
      | Record<string, Record<string, unknown>>
      | undefined;
    const held = definitions?.[samples[0] ?? ""] ?? {};
    const fired = samples.map((sample) => ({
      label: strip.labels[strip.members.indexOf(sample)] ?? sample,
      settings: (definitions?.[sample]?.generation ?? {}) as Record<string, unknown>,
    }));
    if (many)
      rows.push([
        "Samples",
        strip.members
          .filter((member) => samples.includes(member))
          .map((member) => strip.labels[strip.members.indexOf(member)] ?? member)
          .join(", ") + (strip.unit ? ` ${strip.unit}` : ""),
      ]);
    else rows.push(["Name", samples[0] ?? ""], ["Title", shown(held.title)]);
    // what is fired, once where the samples agree, by sample where they do not
    rows.push(...settingsOf(fired, shown));
    rows.push(["Stages", strip.stages.map((stage) => stage.title).join(", ")]);
    if (events !== null)
      plan.push(["Events", events.includes(" to ") ? `${events}, by sample` : events]);
  }
  if (node && (thing.kind === "stage" || thing.kind === "evaluator")) {
    // a stage of several samples is defined in each: what they share once, the rest by sample
    const [root, list, , ...rest] = node.defined;
    const perSample = root === "problem" && list === "samples" && many;
    const strip =
      node.level === null
        ? undefined
        : model.passes
            .find((p) => p.level === node.level)
            ?.strips.find((s) => s.members.includes(samples[0] ?? ""));
    const held = (perSample ? samples : [null]).map((sample) => {
      const defined = resolve(
        { problem: model.definition },
        sample === null ? node.defined : ["problem", "samples", sample, ...rest],
      );
      return {
        label: (sample !== null && strip?.labels[strip.members.indexOf(sample)]) || (sample ?? ""),
        settings: (defined && typeof defined === "object" && !Array.isArray(defined)
          ? defined
          : {}) as Record<string, unknown>,
      };
    });
    rows.push(...settingsOf(held, shown, ["roles", "samples"]));
    if (events !== null)
      plan.push(["Events", events.includes(" to ") ? `${events}, by sample` : events]);
    if (node.seed !== null && !many) plan.push(["Seed", node.seed]);
    const host = model.map.nodes.get(node.inside ?? "");
    if (node.given === "file") plan.push(["Runs", "never: its output is a file"]);
    else if (node.given !== null) plan.push(["Runs", "never: its output is supplied"]);
    else if (host)
      plan.push(["Runs", `within ${host.name ?? "its stage"}, as part of each of its runs`]);
    else if (node.isTask && node.level !== null) {
      const all = candidates(node.level);
      const runs = node.fresh === null ? 1 : candidates(node.fresh);
      const each = many ? " for each sample" : "";
      if (all === null)
        plan.push([
          "Runs, at most",
          node.fresh === node.level
            ? `one${each} for each candidate`
            : runs === null
              ? `one${each} for several candidates, which share its output`
              : `${runs}${each}, the other candidates reuse an output`,
        ]);
      else if (runs !== null && runs < all)
        plan.push(
          ["Candidates", `${all}${each}`],
          ["Runs, at most", `${runs}${each}, the other ${all - runs} reuse an output`],
        );
      else plan.push(["Runs, at most", `${all}${each}, one for each candidate`]);
    }
    if (!node.required) plan.push(["Role", "diagnostic: it decides nothing"]);
    else if (thing.evaluator?.role === "required")
      plan.push(["Role", "required: without it a candidate is not valid"]);
  }
  if (thing.evaluator) {
    const metrics = model.metrics.get(thing.evaluator.title) ?? [];
    if (metrics.length)
      rows.push([
        "Measures",
        metrics.map((m) => `${m.metric}${m.unit ? ` (${m.unit})` : ""}`).join(", "),
      ]);
    rows.push(["Does", evaluatorSays(model, thing.evaluator)]);
  }
  const { group } = thing;
  // what those that share a card ask is the same; each has its own best trial
  const end = thing.end ?? group?.ends[0];
  if (group) rows.push(["Samples", group.names.join(", ")]);
  if (end?.kind === "choice")
    rows.push(
      ["Keeps", `the ${end.isUp ? "highest" : "lowest"} ${end.title}`],
      [
        "Among",
        end.within.length ? `valid settings with ${end.within.join(", ")}` : "valid settings",
      ],
      ["At a tie", "the setting tried first"],
      ["If none is valid", "nothing is chosen, and the trial stays unscored"],
      [
        "Then",
        "the best setting is evaluated on statistically independent events (same samples, new random seed), so that the result does not profit from the fluctuations it was chosen on",
      ],
    );
  if (end?.kind === "objective")
    rows.push(
      ["Wanted", end.isUp ? "as high as possible" : "as low as possible"],
      ["Unit", end.unit || "none"],
    );
  if (end?.kind === "constraint") rows.push(["Limit", end.bound]);

  const trials =
    end?.kind === "objective" && !group
      ? model.tried
          .map((t) => ({
            n: t.number,
            at: searched.map((p) => t.candidate.get(p.name)),
            texts: searched.map((p) => triedText(p, t.candidate.get(p.name))),
            got: t.objectives.get(end.label),
            outcome: t.outcome,
          }))
          .sort((a, b) =>
            typeof a.at[0] === "number" && typeof b.at[0] === "number"
              ? a.at[0] - b.at[0]
              : a.n - b.n,
          )
      : [];

  const bests =
    group?.kind === "objective"
      ? group.ends.flatMap((each, i) => {
          const best = bestOf(model, each);
          return best ? [{ ...best, key: each.key, name: group.names[i] }] : [];
        })
      : [];

  const linked = (w: "up" | "down") => linksOf(model, things, thing, w);
  const named = (t: Thing) => nameOf(model, t);
  const links = (title: string, items: Link[], w: "up" | "down") => {
    const total = [...traceOf(model, thing, w)].filter(
      (id) => model.map.nodes.has(id) && !thing.ids.includes(id),
    ).length;
    return (
      <section>
        <h3>
          {title}
          <button
            type="button"
            aria-pressed={way === w}
            onClick={() => onWay(way === w ? "both" : w)}
          >
            {way === w ? "Show both ways" : "Trace only this"}
          </button>
        </h3>
        {items.length ? (
          <ul>
            {items.map(({ other, how, isImplied }) => (
              <li key={other.key}>
                <button type="button" onClick={() => onSelect(other.key)}>
                  {named(other)}
                </button>
                <small>
                  {how}
                  {isImplied ? ", not drawn: another path leads there" : ""}
                </small>
              </li>
            ))}
          </ul>
        ) : (
          <p>Nothing.</p>
        )}
        <p className="count">{total} in all, directly or not</p>
      </section>
    );
  };
  // of an evaluator alone, what stands for the reader's own says nothing
  const said = rows.filter(([, v]) => v && !(model.isSketch && /\byours\b/.test(v)));
  const rules = thing.geometry?.rules ?? [];
  const along = searched.length === 1 ? searched[0] : undefined;
  return (
    <aside ref={aside} className="details" aria-label="Details">
      <header>
        <span data-kind={thing.kind}>
          {group ? some(group.ends.length, group.kind) : KIND_NAMES[thing.kind]}
          {thing.pass && isNested ? ` · step ${thing.pass.index}` : ""}
        </span>
        <h2 ref={title} tabIndex={-1}>
          {thing.title}
        </h2>
        <button type="button" className="close" aria-label="Close" onClick={onClose}>
          ×
        </button>
      </header>
      {said.length > 0 && (
        <section>
          <h3>{model.isSketch ? "Definition" : "From the study's definition"}</h3>
          <dl>
            {said.map(([name, value]) => (
              <div key={name}>
                <dt>{name}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}
      {model.isSearched && plan.length > 0 && (
        <section>
          <h3>Planned, if every stage succeeds</h3>
          <dl>
            {plan.map(([name, value]) => (
              <div key={name}>
                <dt>{name}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}
      {bests.length > 0 && (
        <section>
          <h3>Best of each</h3>
          <table>
            <thead>
              <tr>
                <th>Sample</th>
                <th>Trial</th>
                <th>{end?.unit || "Value"}</th>
              </tr>
            </thead>
            <tbody>
              {bests.map((best) => (
                <tr key={best.key}>
                  <td>{best.name}</td>
                  <td>{best.number}</td>
                  <td>{number(best.value, null, best.uncertainty)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
      {trials.length > 0 && end && (
        <section>
          <h3>Recorded</h3>
          <table>
            <thead>
              <tr>
                <th>Trial</th>
                <th>{along ? `${along.title}${along.unit ? `, ${along.unit}` : ""}` : "Design"}</th>
                <th>{end.unit || "Value"}</th>
              </tr>
            </thead>
            <tbody>
              {trials.slice(0, 14).map((t) => (
                <tr key={t.n}>
                  <td>{t.n}</td>
                  <td>{t.texts.join(", ")}</td>
                  <td>
                    {t.got ? number(t.got.value, null, t.got.uncertainty) : t.outcome}
                    {t.got && t.outcome !== "feasible" && <small> · {t.outcome}</small>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {trials.length > 14 && (
            <p className="count">and {some(trials.length - 14, "more trial")}</p>
          )}
        </section>
      )}
      {rules.length > 0 && (
        <section>
          <h3>{some(rules.length, "rule")}, as written</h3>
          <p>
            DD4hep evaluates them for every candidate. k4Opt does not know which depends on which.
          </p>
          <dl className="code">
            {rules.map(([name, rule]) => (
              <div key={name}>
                <dt>{name}</dt>
                <dd>{rule}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}
      {links("Depends on", linked("up"), "up")}
      {links("Influences", linked("down"), "down")}
    </aside>
  );
}
