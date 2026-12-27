// The details of a stage or an evaluator: how it is set up, and how often it ran in the whole study.

import { Fragment, type ReactNode, useState } from "react";
import { Copy } from "../components/Copy";
import { codeOf, linkToHub } from "../hub/link";
import { follow, isPlain } from "../links";
import { count } from "../results/format";
import { evaluatorSays } from "./Cards";
import { GLYPHS, type Model, some, type Thing } from "./model";
import { type Row, RowSection, Rows, shown } from "./Rows";
import { type MapNode, resolve } from "./read";
import { hasTrials, type Reader, tallyOf, tallyText, taskOf } from "./trials";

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
function evaluatorRows({ model, thing, things, node, onSelect, reader }: Props): Row[] {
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
  const named = model.classes.get(evaluator.title);
  const shelf = reader?.shelf;
  const inHub =
    source?.sha256 && named && shelf?.evaluators.get(codeOf(source.sha256, named, source.helpers));
  const hub = inHub ? linkToHub({ key: inHub }) : null;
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
          {metrics.map(({ metric, stage, unit, about }) => {
            const uses = decides.filter(({ end }) => end?.metric === metric && end.stage === stage);
            return (
              <li key={`${stage}/${metric}`}>
                {metric}
                {unit && ` (${unit})`}
                {about && <small>{about}</small>}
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
      "Source",
      hub !== null && (
        <a
          href={hub}
          onClick={(event) => isPlain(event) && follow(event, () => shelf?.onGo(hub))}
          title="k4OptHub has the same code, by its SHA-256."
        >
          View in k4OptHub
        </a>
      ),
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
  const labels = thing.ids.map(taskOf);
  const bad = thing.kind === "evaluator" ? "without a valid result" : "failed";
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
  const about = thing.evaluator && model.abouts.get(thing.evaluator.title);
  return (
    <>
      {about && <p className="about">{about}</p>}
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

/** How many trials were counted, and in how many studies. */
function tallied({ levels }: Reader, depth: number): string {
  const studies = [...levels.values()].filter(({ results }) => results.scope.level === depth);
  const trials = studies.reduce((n, { results }) => n + results.trials.length, 0);
  return depth === 0
    ? String(trials)
    : `${trials} settings, tried for ${count(studies.length, "trial")}`;
}
