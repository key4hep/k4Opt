// The details of what a study starts from: a parameter, the geometry or a sample.

import { eventsOf, type Model, settingsOf, type Thing } from "./model";
import { type Row, RowSection, shown } from "./Rows";
import { resolve } from "./read";
import { samplesOf } from "./TaskDetails";

type Settings = Record<string, unknown>;

export function SetupDetails({ model, thing }: { model: Model; thing: Thing }) {
  const rows: Row[] = [];
  const plan: Row[] = [];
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
    const { file, varies, fixed } = thing.geometry;
    const held = fixed.map((p) =>
      `${p.title} ${p.fixed === null ? p.held : `${p.fixed} ${p.unit}`}`.trim(),
    );
    rows.push(
      ["File", file],
      ["Varied", varies.map((p) => p.title).join(", ") || (model.isSearched ? "nothing" : "")],
      model.isSearched
        ? ["Fixed", held.join(", ")]
        : ["Parameters", fixed.map((p) => p.title).join(", ")],
    );
    plan.push(...geometryPlan(model));
  }
  if (thing.kind === "sample" && thing.strip) {
    // a sample, or a group of them: what it is, not what its first task is
    const { strip, node } = thing;
    const samples = samplesOf(model, thing);
    const many = samples.length > 1;
    const labelOf = (sample: string) => strip.labels[strip.members.indexOf(sample)] ?? sample;
    const definitions = resolve({ problem: model.definition }, ["problem", "samples"]) as
      | Record<string, Settings>
      | undefined;
    if (many)
      rows.push([
        "Samples",
        strip.members
          .filter((member) => samples.includes(member))
          .map(labelOf)
          .join(", ") + (strip.unit ? ` ${strip.unit}` : ""),
      ]);
    else
      rows.push(
        ["Name", samples[0] ?? ""],
        ["Title", shown(definitions?.[samples[0] ?? ""]?.title)],
      );
    // what is fired, once where the samples agree, by sample where they do not
    const fired = samples.map((sample) => ({
      label: labelOf(sample),
      settings: (definitions?.[sample]?.generation ?? {}) as Settings,
    }));
    rows.push(...settingsOf(fired, shown));
    rows.push(["Stages", strip.stages.map((stage) => stage.title).join(", ")]);
    const events = eventsOf(
      samples.map(
        (sample) =>
          [...model.map.nodes.values()].find(
            (n) => n.level === node?.level && n.sample === sample && n.events !== null,
          )?.events ?? null,
      ),
    );
    if (events !== null)
      plan.push(["Events", events.includes(" to ") ? `${events}, by sample` : events]);
  }
  // of an evaluator alone, what stands for the reader's own says nothing
  const said = rows.filter(
    ([, value]) => !(model.isSketch && typeof value === "string" && /\byours\b/.test(value)),
  );
  return (
    <>
      <RowSection
        title={model.isSketch ? "Definition" : "From the study's definition"}
        rows={said}
      />
      {model.isSearched && <RowSection title="Planned, if every stage succeeds" rows={plan} />}
    </>
  );
}

/** How often the geometry is built, step by step. */
function geometryPlan(model: Model): Row[] {
  const { levels } = model.map;
  const isNested = levels.length > 1;
  const top = levels[0]?.trials ?? model.tried.length;
  const candidates = (level: number) =>
    levels
      .slice(1, level + 1)
      .reduce<number | null>(
        (n, each) => (n === null || each.trials === null ? null : n * each.trials),
        top,
      );
  return [
    [
      "Definition",
      isNested ? "the same in every step, for one candidate" : "one for each candidate",
    ],
    ...[...levels].reverse().map((level): Row => {
      const all = candidates(level.level);
      return [
        isNested ? `Built, step ${levels.length - level.level}` : "Built",
        `${all === null ? "" : `${all} times, `}once for every candidate`,
      ];
    }),
    ["Reused", "never: only a stage can take another's output"],
  ];
}
