// The details of a stage or an evaluator: how it is set up, what it did for the trial selected, and
// how often it ran in the whole study.

import { Fragment, type ReactNode, useState } from "react";
import { Copy } from "../components/Copy";
import { count, parameterText } from "../results/format";
import type { Results, Trial } from "../results/read";
import { evaluatorSays } from "./Cards";
import { GLYPHS, type Model, some, type Thing } from "./model";
import { type Row, RowSection, Rows, shown } from "./Rows";
import { type MapNode, resolve } from "./read";
import {
  hasTrials,
  outcomeOf,
  type Place,
  pathOf,
  placeAt,
  type Reader,
  size,
  tallyOf,
  tallyText,
  taskOf,
  whyFirst,
} from "./trials";

type Settings = Record<string, unknown>;

interface Props {
  model: Model;
  thing: Thing;
  things: ReadonlyMap<string, Thing>;
  node: MapNode;
  onSelect: (key: string | null) => void;
  reader?: Reader | undefined;
}

/** What the settings of the executors are called; others keep the name the study gives them. */
const NAMES: Record<string, string> = {
  "physics.list": "Physics list",
  options: "Options file",
  directory: "Job directory",
  geometry: "Geometry option",
};

/** The samples a part stands for, by its nodes. */
export function samplesOf(model: Model, thing: Thing): string[] {
  return [...new Set(thing.ids.flatMap((id) => model.map.nodes.get(id)?.sample ?? []))];
}

function settingsAt(model: Model, path: readonly (string | number)[]): Settings {
  const held = resolve({ problem: model.definition }, [...path]);
  return held && typeof held === "object" && !Array.isArray(held) ? (held as Settings) : {};
}

/** What a particle gun fires, part by part: `π⁰`, `50 GeV`, `θ 80–100°`, `φ 0–360°`. */
export function gunOf({ executor: _, particle, energy, direction, ...rest }: Settings): string[] {
  const fired = typeof particle === "string" ? (GLYPHS[particle] ?? particle) : shown(particle);
  const { theta, phi, unit, distribution, ...others } = (
    direction && typeof direction === "object" ? direction : {}
  ) as Settings;
  const angle = (sign: string, value: unknown) => {
    if (value === undefined) return "";
    const range = Array.isArray(value) ? value.map(shown).join("–") : shown(value);
    return `${sign} ${range}${unit === "deg" ? "°" : ` ${shown(unit)}`}`;
  };
  return [
    fired,
    shown(energy),
    angle("θ", theta),
    angle("φ", phi),
    distribution === undefined || distribution === "uniform" ? "" : shown(distribution),
    shown(others),
    shown(rest),
  ].filter(Boolean);
}

/** The same in a line, which breaks between its parts alone. */
const gunLine = (settings: Settings): ReactNode =>
  gunOf(settings).map((part, i) => (
    <Fragment key={part}>
      {i > 0 && ", "}
      <span className="whole">{part}</span>
    </Fragment>
  ));

/** How a stage is set up; `node` is the one of the sample chosen. */
function stageRows(model: Model, node: MapNode): Row[] {
  const { executor, ...settings } = settingsAt(model, node.defined);
  const gun = [...model.map.nodes.values()].find((n) => n.inside === node.id);
  const rows: Row[] =
    executor === "gun"
      ? [["Particle", gunLine(settings)]]
      : Object.entries(settings).map(([name, value]) => [NAMES[name] ?? name, shown(value)]);
  if (gun) {
    const fired = settingsAt(model, gun.defined);
    if (fired.executor === "gun") rows.push(["Particle", gunLine(fired)]);
  }
  const events = node.events;
  rows.push(["Events", events === null ? "" : events.toLocaleString("en")]);
  rows.push(["Seed", node.seed ?? ""]);
  return rows;
}

/** How an evaluator is set up; `node` is the one of the sample chosen. */
function evaluatorRows({ model, thing, things, node, onSelect }: Props): Row[] {
  const { evaluator } = thing;
  if (evaluator === undefined) return [];
  const held = settingsAt(model, node.defined);
  const { stage, collections, settings } = held;
  const read = Object.entries((collections ?? {}) as Settings);
  const reads = read.map(([role, name]) =>
    read.length > 1 ? `${role} ${shown(name)}` : shown(name),
  );
  const metrics = model.metrics.get(evaluator.title) ?? [];
  const source = model.sources.get(evaluator.title);
  const decides = model.map.edges
    .filter((e) => e.kind === "measures" && e.source === node.id)
    .flatMap((e) => things.get(e.target) ?? []);
  return [
    [
      "Reads",
      evaluator.gathers > 0
        ? evaluatorSays(model, evaluator).replace(/^reads /, "")
        : [shown(stage), reads.join(", ")].filter(Boolean).join(": "),
    ],
    ...Object.entries((settings ?? {}) as Settings).map(
      ([name, value]): Row => [name, shown(value)],
    ),
    [
      "Measures",
      metrics.length > 0 && (
        <ul>
          {metrics.map(({ metric, stage, unit }) => {
            const uses = decides.filter(({ end }) => end?.metric === metric && end.stage === stage);
            return (
              <li key={`${stage}/${metric}`}>
                {metric}
                {unit && ` (${unit})`}
                {uses.map(({ key, kind, title }) => (
                  <small key={key}>
                    {kind}{" "}
                    <button type="button" onClick={() => onSelect(key)}>
                      {title}
                    </button>
                  </small>
                ))}
              </li>
            );
          })}
        </ul>
      ),
    ],
    [
      "Role",
      node.required
        ? evaluator.role === "required" && "required: without it a candidate is not valid"
        : "diagnostic: it decides nothing",
    ],
    [
      "Commit",
      source?.commit && (
        <>
          <Copy name="commit" text={source.commit} />
          {source.isChanged && <small>with changes</small>}
        </>
      ),
    ],
    ["SHA-256", source?.sha256 && <Copy name="SHA-256" text={source.sha256} />],
  ];
}

/** The value of the parameter `name`, as the results write it, or with every digit. */
function valueText(study: Results, trial: Trial, name: string, isExact = false): string {
  const parameter = study.parameters.find((p) => p.name === name);
  if (parameter === undefined) return "";
  const value = trial.candidate.get(name) ?? parameter.held;
  return value === undefined || value === null
    ? "not chosen" // the tuning found no valid setting, or has not ended
    : parameterText(isExact ? { ...parameter, isCategorical: true } : parameter, value);
}

/** What tells the trial from the others of its study: `ECAL cell size 5.1 mm · Hit threshold 0.5`. */
function candidateText({ study, trial }: Place): string {
  if (trial === null) return "";
  const own = study.parameters.filter((p) => p.role !== "fixed");
  return inLine(own.map((p) => `${p.called} ${valueText(study, trial, p.name)}`));
}

/** What the settings below `place` are tried for: what was searched there and at each level above it,
 * without what is still being tuned. */
function givenText(place: Place): string {
  const given: string[] = [];
  for (let at: Place | null = place; at !== null; at = at.above) {
    const { study, trial } = at;
    if (trial === null) continue;
    const own = study.parameters.filter((p) => p.role === "searched");
    given.unshift(...own.map((p) => `${p.called} ${valueText(study, trial, p.name)}`));
  }
  return inLine(given);
}

/** Five of them at most: of more, four and how many are left. */
const inLine = (said: string[]) =>
  (said.length > 5 ? [...said.slice(0, 4), `${said.length - 4} more`] : said).join(" · ");

function TrialPicker({ place, reader }: { place: Place; reader: Reader }) {
  const { study, trial, above } = place;
  const first = whyFirst(place);
  return (
    <>
      {above?.trial && (
        <p>
          For trial {pathOf(above)}: {givenText(above)}
        </p>
      )}
      <label className="pick">
        {above ? "Setting" : "Trial"}
        <select
          value={trial?.number ?? ""}
          onChange={(event) => reader.onPick([study.id, Number(event.target.value)])}
        >
          {trial === null && (
            <option value="" disabled>
              {above ? "Select a setting" : "Select a trial"}
            </option>
          )}
          {study.trials.map(({ number, outcome }) => (
            <option key={number} value={number}>
              {number}
              {outcome === "feasible" ? "" : `, ${outcome}`}
            </option>
          ))}
        </select>
        {first && <small>{first}</small>}
      </label>
      {trial && <p className="candidate">{candidateText(place)}</p>}
    </>
  );
}

/** What the trial set of this task, with every digit, and what became of it. */
function trialRows(model: Model, id: string, name: string, place: Place): Row[] {
  const { study, trial } = place;
  if (trial === null) return [];
  const label = taskOf(id);
  const task = trial.tasks.find((each) => each.label === label);
  const set = model.map.edges.filter((e) => e.kind === "sets" && e.target === id);
  return [
    ...set.map(
      ({ what, parameter }): Row => [
        // `Tool.Parameters[Option]` is called by the option, with the whole name below its value
        what?.match(/\[([^[\]]+)\]$/)?.[1] ?? what ?? "",
        <>
          {valueText(study, trial, parameter ?? "", true)}
          {what?.endsWith("]") && <small>{what.replace(/(\.Parameters)?\[[^[\]]+\]$/, "")}</small>}
        </>,
        what ?? "", // two tools may have an option of one name
      ],
    ),
    ["Execution", outcomeOf(trial, task, name)],
    ["Memory", task && !task.reused && task.memory !== null ? `up to ${size(task.memory)}` : ""],
    ["Message", task === undefined ? (trial.message ?? "") : (task.message ?? "")],
  ];
}

/** How often it is planned to run, where it does. */
function plannedRows(model: Model, node: MapNode): Row[] {
  const { levels } = model.map;
  const top = levels[0]?.trials ?? model.tried.length;
  const candidates = (level: number) =>
    levels
      .slice(1, level + 1)
      .reduce<number | null>(
        (n, each) => (n === null || each.trials === null ? null : n * each.trials),
        top,
      );
  if (!node.isTask || node.level === null) return [];
  const all = candidates(node.level);
  const runs = node.fresh === null ? 1 : candidates(node.fresh);
  if (all === null)
    return [
      [
        "Planned, at most",
        node.fresh === node.level
          ? "one run for each candidate"
          : runs === null
            ? "one run for several candidates, which share its output"
            : `${runs}, the other candidates reuse an output`,
      ],
    ];
  if (runs !== null && runs < all)
    return [["Planned, at most", `${some(runs, "run")}, the other ${all - runs} reuse an output`]];
  return [["Planned, at most", `${some(all, "run")}, one for each candidate`]];
}

export function TaskDetails(props: Props) {
  const { model, thing, node, reader } = props;
  const [wanted, setWanted] = useState<string | null>(null);
  const samples = samplesOf(model, thing);
  const sample = wanted !== null && samples.includes(wanted) ? wanted : (samples[0] ?? null);
  const strip = thing.pass?.strips.find((s) => sample !== null && s.members.includes(sample));
  const labelOf = (name: string) => {
    const label = strip?.labels[strip.members.indexOf(name)];
    return label === undefined ? name : `${label}${strip?.unit ? ` ${strip.unit}` : ""}`;
  };
  // the task of the sample chosen, of the several the card may stand for
  const id = thing.ids.find((each) => model.map.nodes.get(each)?.sample === sample) ?? node.id;
  const own = model.map.nodes.get(id) ?? node;
  const host = model.map.nodes.get(node.inside ?? "");
  const runs = node.given === null && !host;
  const place = reader && runs && node.level !== null ? placeAt(reader, node.level) : null;
  const isRecorded = place !== null && place.study.trials.length > 0;
  const labels = thing.ids.map(taskOf);
  const bad = thing.kind === "evaluator" ? "without a valid result" : "failed";
  // the settings of a tuning step are those tried for a trial: it may have none, or not be selected
  const above =
    reader && thing.kind === "stage" && runs && !isRecorded
      ? lastAbove(reader, node.level ?? 0)
      : null;
  const tally =
    reader && runs && node.level !== null && hasTrials(reader.levels, node.level)
      ? tallyOf(reader.levels, node.level, [taskOf(id)])
      : null;
  const where: ReactNode = host
    ? `within ${host.name ?? "its stage"}, as part of each of its runs`
    : node.given === "file"
      ? "never: its output is a file"
      : node.given !== null && "never: its output is supplied";
  const rows = (
    thing.kind === "evaluator" ? evaluatorRows({ ...props, node: own }) : stageRows(model, own)
  ).filter(
    ([, value]) => !(model.isSketch && typeof value === "string" && /\byours\b/.test(value)),
  );
  return (
    <>
      {samples.length > 1 && (
        <label className="pick">
          Sample
          <select value={sample ?? ""} onChange={(event) => setWanted(event.target.value)}>
            {samples.map((name) => (
              <option key={name} value={name}>
                {labelOf(name)}
              </option>
            ))}
          </select>
        </label>
      )}
      {reader && place && isRecorded && thing.kind === "stage" && (
        <section>
          <TrialPicker place={place} reader={reader} />
          <Rows rows={trialRows(model, id, thing.title, place)} />
        </section>
      )}
      {above?.trial && <p>No settings are recorded for trial {pathOf(above)}.</p>}
      {reader && above?.trial === null && (
        <section>
          <TrialPicker place={above} reader={reader} />
        </section>
      )}
      <RowSection title="Settings" rows={[...rows, ["Runs", where]]} />
      {tally && reader && node.level !== null && (
        <details className="statistics">
          <summary>
            Execution statistics <span>{tallyText(tally, bad)}</span>
          </summary>
          <Rows
            rows={[
              [
                `All ${samples.length} samples`,
                samples.length > 1 && tallyText(tallyOf(reader.levels, node.level, labels), bad),
              ],
              ["Trials", tallied(reader, node.level)],
              ...plannedRows(model, own),
            ]}
          />
        </details>
      )}
      {!tally && model.isSearched && runs && (
        <RowSection title="Planned, if every stage succeeds" rows={plannedRows(model, own)} />
      )}
    </>
  );
}

/** The trial shown at the last level above `depth` that has one to show or to select. */
function lastAbove(reader: Reader, depth: number): Place | null {
  for (let at = depth - 1; at >= 0; at--) {
    const place = placeAt(reader, at);
    if (place !== null && place.study.trials.length > 0) return place;
  }
  return null;
}

/** How many trials were counted, and in how many studies. */
function tallied({ levels }: Reader, depth: number): string {
  const studies = [...levels.values()].filter(({ results }) => results.scope.level === depth);
  const trials = studies.reduce((n, { results }) => n + results.trials.length, 0);
  return depth === 0
    ? String(trials)
    : `${trials} settings, tried for ${count(studies.length, "trial")}`;
}
