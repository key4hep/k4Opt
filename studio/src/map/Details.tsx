// What the definition and the plan say of the part of the map selected, what its trials recorded,
// and what it depends on and influences: every dependency, also one another path implies and the
// map does not draw.

import { number } from "../results/format";
import { evaluatorSays } from "./Cards";
import { eventsOf, type Model, setsOf, some, type Thing, thingOf, traceOf } from "./model";
import { type MapEdge, resolve } from "./read";

export type Way = "both" | "up" | "down";

interface Props {
  model: Model;
  thing: Thing;
  things: Map<string, Thing>;
  onSelect: (key: string | null) => void;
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
  return String(value);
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

export function Details({ model, thing, things, onSelect, way, onWay }: Props) {
  const rows: [string, string][] = [];
  const plan: [string, string][] = [];
  const { levels } = model.map;
  const isNested = levels.length > 1;
  const top = levels[0]?.trials ?? model.tried.length;
  /** How many candidates a level has in all, over every trial above it. */
  const candidates = (level: number) =>
    levels.slice(1, level + 1).reduce((n, each) => n * (each.trials ?? 1), top);
  const node = thing.node;
  // the parameters the trials of the top study differ in: not those fixed for all
  const searched = model.outer.filter((p) => p.level === 0);

  const param = thing.param ?? thing.value?.param;
  if (param) {
    const values = param.range
      ? `${param.range.join(" to ")} ${param.unit}`
      : `${(param.values ?? (param.fixed === null ? ["fixed"] : [param.fixed])).join(", ")} ${param.unit}`;
    rows.push(["Name", param.name], ["Values", values], ["Sets", param.sets.join(", ")]);
    if (thing.value)
      rows.push([
        "Here",
        thing.value.isChosen
          ? "the value the pass before has chosen"
          : "the value the pass above tries",
      ]);
  }
  if (thing.geometry) {
    rows.push(
      ["File", thing.geometry.file],
      ["Varied", thing.geometry.varies.join(", ") || "nothing"],
    );
    plan.push([
      "Definition",
      isNested ? "the same in every pass, for one candidate" : "one for each candidate",
    ]);
    for (const level of [...levels].reverse())
      plan.push([
        isNested ? `Built, pass ${levels.length - level.level}` : "Built",
        `${candidates(level.level)} times, once for every candidate`,
      ]);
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
    if (many)
      rows.push([
        "Samples",
        strip.members
          .filter((member) => samples.includes(member))
          .map((member) => strip.labels[strip.members.indexOf(member)] ?? member)
          .join(", ") + (strip.unit ? ` ${strip.unit}` : ""),
      ]);
    else rows.push(["Name", samples[0] ?? ""], ["Title", shown(held.title)]);
    const generation = held.generation as Record<string, unknown> | undefined;
    if (generation && !many)
      rows.push(["Particle", shown(generation.particle)], ["Energy", shown(generation.energy)]);
    rows.push(["Stages", strip.stages.map((stage) => stage.title).join(", ")]);
    if (events !== null) plan.push(["Events", many ? `${events}, by sample` : events]);
  }
  if (node && (thing.kind === "stage" || thing.kind === "evaluator")) {
    const defined = resolve({ problem: model.definition }, node.defined);
    if (defined && typeof defined === "object" && !Array.isArray(defined))
      for (const [name, value] of Object.entries(defined))
        if (name !== "roles" && name !== "samples") rows.push([name, shown(value)]);
    if (events !== null) plan.push(["Events", many ? `${events}, by sample` : events]);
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
      if (runs < all)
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
  const end = thing.end;
  if (end?.kind === "choice")
    rows.push(
      ["Keeps", `the ${end.isUp ? "highest" : "lowest"} ${end.title}`],
      [
        "Among",
        end.within.length ? `valid settings with ${end.within.join(", ")}` : "valid settings",
      ],
      ["At a tie", "the setting tried first"],
      ["If none is valid", "nothing is chosen, and the trial stays unscored"],
      ["Then", "the chosen setting is measured again, on other events"],
    );
  if (end?.kind === "objective")
    rows.push(
      ["Wanted", end.isUp ? "as high as possible" : "as low as possible"],
      ["Unit", end.unit || "none"],
    );
  if (end?.kind === "constraint") rows.push(["Limit", end.bound]);

  const trials =
    end?.kind === "objective"
      ? model.tried
          .map((t) => ({
            n: t.number,
            at: searched.map((p) => t.candidate.get(p.name)),
            got: t.objectives.get(end.label),
            outcome: t.outcome,
          }))
          .sort((a, b) =>
            typeof a.at[0] === "number" && typeof b.at[0] === "number"
              ? a.at[0] - b.at[0]
              : a.n - b.n,
          )
      : [];

  /** The parts `thing` depends on (`up`) or leads to (`down`), and how. A parameter leads to what its
   * own value sets, also through the choices that hand it on; a value a pass takes comes from the
   * parameter or choice that gives it. */
  const linked = (w: "up" | "down") => {
    const { edges } = model.map;
    const value = thing.value;
    const param = thing.param;
    const steps: { id: string; how: string; isImplied: boolean }[] = [];
    const how = (edge: MapEdge) =>
      edge.kind === "sets"
        ? `sets ${edge.what}${edge.source.endsWith("/choice") && param ? ", as chosen" : ""}`
        : edge.kind === "measures"
          ? "measures"
          : edge.role
            ? `as ${edge.role}`
            : "reads";
    if (w === "down") {
      const out =
        value && thing.pass
          ? setsOf(model, value, thing.pass.level)
          : param
            ? edges.filter((e) => e.kind === "sets" && e.parameter === param.name)
            : edges.filter((e) => thing.ids.includes(e.source));
      for (const edge of out)
        steps.push({ id: edge.target, how: how(edge), isImplied: edge.implied });
    } else if (value) {
      steps.push({
        id: value.from,
        how: value.isChosen ? "chooses it" : "tries it",
        isImplied: false,
      });
    } else {
      for (const edge of edges.filter((e) => thing.ids.includes(e.target)))
        steps.push({ id: edge.source, how: how(edge), isImplied: edge.implied });
      for (const name of node?.chooses ?? [])
        steps.push({
          id: `parameter:${name}`,
          how: "the values it chooses among",
          isImplied: false,
        });
    }
    const found = new Map<string, { other: Thing; how: string; isImplied: boolean }>();
    for (const step of steps) {
      const other = thingOf(things, step.id);
      if (!other || other.key === thing.key) continue;
      const known = found.get(other.key);
      if (known && !(known.isImplied && !step.isImplied)) continue;
      found.set(other.key, { other, how: step.how, isImplied: step.isImplied });
    }
    return [...found.values()];
  };
  const named = (t: Thing) =>
    (t.kind === "stage" || t.kind === "evaluator") && t.pass && isNested
      ? `${t.title} · pass ${t.pass.index}`
      : t.title;
  const links = (title: string, items: ReturnType<typeof linked>, w: "up" | "down") => {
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
  const rules = thing.geometry?.rules ?? [];
  const along = searched.length === 1 ? searched[0] : undefined;
  return (
    <aside className="details" aria-label="Details">
      <header>
        <span data-kind={thing.kind}>
          {KIND_NAMES[thing.kind]}
          {thing.pass && isNested ? ` · pass ${thing.pass.index}` : ""}
        </span>
        <h2>{thing.title}</h2>
        <button type="button" className="close" aria-label="Close" onClick={() => onSelect(null)}>
          ×
        </button>
      </header>
      {rows.some(([, v]) => v) && (
        <section>
          <h3>From the study's definition</h3>
          <dl>
            {rows
              .filter(([, v]) => v)
              .map(([name, value]) => (
                <div key={name}>
                  <dt>{name}</dt>
                  <dd>{value}</dd>
                </div>
              ))}
          </dl>
        </section>
      )}
      {plan.length > 0 && (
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
                  <td>
                    {t.at
                      .map((v) => (typeof v === "number" ? +v.toPrecision(4) : String(v)))
                      .join(", ")}
                  </td>
                  <td>{t.got ? number(t.got.value, null, t.got.uncertainty) : t.outcome}</td>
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
