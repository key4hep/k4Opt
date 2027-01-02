// The cards of the map: a parameter, the geometry, a pipeline of the tasks of a sample, a measurement,
// an objective, a constraint or a choice, and the frame of a pass. Each part that stands for nodes of
// the map can be selected; what is not traced from the selection recedes.

import { type CSSProperties, createContext, type ReactNode, useContext, useMemo } from "react";
import { number } from "../results/format";
import { Detector } from "./Detector";
import { modelOf } from "./detectors";
import {
  canFold,
  chipsOf,
  type Folds,
  hasHistogram,
  hasPlot,
  pipeOf,
  rowHeight,
  runWidth,
  setBeside,
  stageNamesOf,
} from "./layout";
import {
  alongOf,
  bestOf,
  type End,
  type EndGroup,
  eventsOf,
  idsOfMember,
  idsOfStrip,
  isSame,
  type Loop,
  type Measurement,
  type Model,
  type Param,
  type Pass,
  type Stage,
  type Strip,
  some,
  type Tried,
  type Value,
  whole,
} from "./model";

/** What every card needs to know of the map as it is now. */
export interface Live {
  model: Model;
  /** What is traced from the selection; `null` without one. */
  lit: ReadonlySet<string> | null;
  selected: string | null;
  onSelect: (key: string | null) => void;
  folds: Folds;
  fold: (kind: keyof Folds, key: string | number) => void;
  hover: (key: string | null) => void;
  /** Whether arrows join the cards: not on a phone, where each says alone what sets it. */
  hasArrows: boolean;
  /** The one part the Tab key stops at, from which the arrow keys go on; each, where none. */
  onlyTab?: string;
}

export const LiveContext = createContext<Live | null>(null);

export function useLive(): Live {
  const live = useContext(LiveContext);
  if (live === null) throw new Error("a card is drawn outside of a map");
  return live;
}

const ICONS: Record<string, string> = {
  again: "M20 11a8 8 0 1 0-2.3 6.6M20 5v6h-6",
  param: "M4 7h9M17 7h3M4 17h3M11 17h9M15 4.5v5M9 14.5v5",
  geometry: "M12 3l7.8 4.5v9L12 21l-7.8-4.5v-9zM12 8.2l3.3 1.9v3.8L12 15.8l-3.3-1.9v-3.8z",
  simulation:
    "M12 12h.01M20 12c0 2-3.6 3.6-8 3.6S4 14 4 12s3.6-3.6 8-3.6 8 1.6 8 3.6zM8 5.07c1.73-1 4.92 1.32 7.12 5.13s2.59 7.73.86 8.73-4.92-1.32-7.12-5.13S6.27 6.07 8 5.07z",
  reconstruction: "M4 18c3-1 4-12 8-12s5 8 8 8M4 12h3M17 7h3",
  measurement: "M4.5 16.5a8 8 0 1 1 15 0M12 14l3.5-4.5",
  gather: "M4 5c5 0 5 7 9 7M4 19c5 0 5-7 9-7M4 12h16M17 9l3 3-3 3",
  check: "M5 12.5l4.5 4.5L19 7.5",
  limit: "M4 19h16M7 14h10M12 10V3M9 7l3 3 3-3",
  up: "M12 19V5M6 11l6-6 6 6",
  down: "M12 5v14M6 13l6 6 6-6",
  fold: "M7 10l5 5 5-5",
  file: "M7 3h7l4 4v14H7zM14 3v4h4",
};

export function MapIcon({ name, size = 16 }: { name: string; size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.9}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={ICONS[name] ?? ICONS.file} />
    </svg>
  );
}

/** A number as short as it reads: 52.1 M, 0.79, 7.82. */
function brief(value: number): string {
  const size = Math.abs(value);
  if (size >= 1e9) return `${+(value / 1e9).toPrecision(3)} G`;
  if (size >= 1e6) return `${+(value / 1e6).toPrecision(3)} M`;
  if (size >= 1e4) return `${+(value / 1e3).toPrecision(3)} k`;
  return String(+value.toPrecision(size >= 100 ? 3 : 2));
}

/** A part of the map that can be selected: it stands for `ids`. */
function Part(props: {
  k: string;
  ids: string[];
  className?: string;
  label: string;
  /** The level whose color it has. */
  level?: number;
  children: ReactNode;
}) {
  const { k, ids, className = "", label, children } = props;
  const { lit, selected, onSelect, hover, onlyTab } = useLive();
  return (
    <button
      type="button"
      data-key={k}
      title={label}
      aria-label={label}
      tabIndex={onlyTab === undefined || onlyTab === k ? 0 : -1}
      aria-pressed={selected === k}
      className={`part ${className}`}
      data-dim={lit !== null && !ids.some((id) => lit.has(id))}
      data-level={props.level}
      onClick={(event) => {
        event.stopPropagation();
        onSelect(selected === k ? null : k);
      }}
      onPointerEnter={() => hover(k)}
      onPointerLeave={() => hover(null)}
    >
      {children}
    </button>
  );
}

function Fold({ isOpen, label, onClick }: { isOpen: boolean; label: string; onClick: () => void }) {
  return (
    <button
      type="button"
      className="fold"
      data-open={isOpen}
      aria-expanded={isOpen}
      aria-label={label}
      title={label}
      onClick={(event) => {
        event.stopPropagation();
        onClick();
      }}
    >
      <MapIcon name="fold" size={18} />
    </button>
  );
}

/** From how many marks on they are drawn smaller and lighter, so that where they crowd shows. */
const MANY = 30;

/** The values a parameter can take, and those its trials tried. */
function Track({ param }: { param: Param }) {
  const { model } = useLive();
  const tried =
    param.level === 0
      ? model.tried.flatMap((t) => {
          const value = t.candidate.get(param.name);
          return typeof value === "number" ? [value] : [];
        })
      : [];
  if (param.range) {
    const [low, high] = param.bounds ?? (param.range.map(Number) as [number, number]);
    return (
      <div className="track">
        <div className="rail" data-many={tried.length > MANY}>
          {tried.map((value, i) => (
            <i
              // biome-ignore lint/suspicious/noArrayIndexKey: two trials may try one value
              key={i}
              style={{
                left: `${Math.min(100, Math.max(0, ((value - low) / (high - low || 1)) * 100))}%`,
              }}
              title={brief(value)}
            />
          ))}
        </div>
        <footer>
          <span>{param.range[0]}</span>
          {tried.length > 0 && <em>{tried.length} tried</em>}
          <span>
            {param.range[1]} {param.unit}
          </span>
        </footer>
      </div>
    );
  }
  return (
    <div className="values">
      {param.values === null && <span className="quiet">{param.held}</span>}
      {chipsOf(param).map((text) => (
        <span key={text} title={text}>
          {text}
        </span>
      ))}
      {param.unit && <em>{param.unit}</em>}
    </div>
  );
}

export function ParamCard({ param }: { param: Param }) {
  const { model } = useLive();
  const isIdle =
    (param.level ?? 0) > 0 &&
    !model.map.edges.some(
      (e) =>
        e.kind === "sets" && e.parameter === param.name && e.target.startsWith(`${param.level}/`),
    );
  return (
    <Part k={param.key} ids={param.ids} className="card param" label={`Parameter ${param.title}`}>
      <header data-level={param.level ?? "none"}>
        <span className="icon">
          <MapIcon name="param" />
        </span>
        <div>
          <b>{param.title}</b>
          {isIdle && <small>changes nothing that runs here</small>}
        </div>
      </header>
      <Track param={param} />
    </Part>
  );
}

export function ValueCard({ value }: { value: Value }) {
  const says = value.isChosen ? "the chosen value" : "the value being tried";
  return (
    <Part
      k={value.key}
      ids={value.ids}
      className="card value"
      label={`${value.param.title}, ${says}`}
    >
      <header data-level={value.param.level ?? 0}>
        <span className="icon solid">
          <MapIcon name={value.isChosen ? "check" : "param"} />
        </span>
        <div>
          <b>{value.param.title}</b>
          <small>{says}</small>
        </div>
      </header>
    </Part>
  );
}

/** The geometry: built anew for every candidate. A detector without a model gets a plain panel:
 * never a drawing that could pass for it. */
export function GeometryCard() {
  const { model } = useLive();
  const { geometry } = model;
  const load = modelOf(geometry.file);
  const plain = (
    <div className="picture" aria-hidden="true">
      <MapIcon name="geometry" size={34} />
      <span>DD4hep geometry</span>
    </div>
  );
  const varies =
    geometry.varies.length > 0
      ? some(geometry.varies.length, "varied parameter")
      : model.isSketch
        ? "as you describe it"
        : geometry.fixed.length > 0 && !model.isSearched
          ? some(geometry.fixed.length, "parameter")
          : "nothing varies";
  return (
    <Part
      k={geometry.key}
      ids={geometry.ids}
      className="card geometry"
      label={`Geometry ${geometry.title}`}
    >
      {load === undefined ? (
        plain
      ) : (
        <Detector load={load} title={geometry.title}>
          {plain}
        </Detector>
      )}
      <div className="text">
        <b>{geometry.title}</b>
        <small>{varies}</small>
        {geometry.changes.length > 0 && (
          <small>{some(geometry.changes.length, "geometry modification")}</small>
        )}
        {geometry.settings.length > 0 && <small>With geometry modifications</small>}
        {model.isSearched && (
          <small>
            {model.passes.length > 1 ? "Built anew in each step" : "Built anew for every candidate"}
          </small>
        )}
      </div>
    </Part>
  );
}

/** The tasks of one sample, or of alike samples shown as one: its stages in a row, its measurements at
 * the end, each a part of its own. */
export function PipelineCard({ strip }: { strip: Strip }) {
  const { model, folds, fold, lit } = useLive();
  const names = useMemo(() => stageNamesOf(model), [model]);
  const width = useMemo(() => runWidth(model), [model]);
  const g = pipeOf(model, strip, names, folds, width);
  const all = idsOfStrip(strip);
  const pass = model.passes.find((p) => p.strips.includes(strip));
  const setBy = (stage: Stage) => (pass ? setBeside(model, pass, stage) : []);
  const name = g.isMany ? `${strip.members.length} samples` : strip.title;
  const events = eventsOf(strip.events);
  const showsEvents = events !== null && !(g.isMany && g.isFolded && names.length < 2);
  const lastStage = strip.stages.at(-1);
  // where the first dot of a sample's row stands
  const firstX = g.tileX(strip.stages[0]?.title ?? names[0] ?? "") + 74;
  return (
    <div
      className="card pipeline"
      data-dim={lit !== null && !all.some((id) => lit.has(id))}
      data-many={g.isMany && !g.isOpen}
      data-folded={g.isFolded}
    >
      <header>
        <Part k={strip.key} ids={all} className="name" label={`Sample ${strip.title}`}>
          <span className="glyph">{strip.glyph}</span>
          <b>{name}</b>
          {showsEvents && <small>{events}</small>}
        </Part>
        {g.isMany && !g.isFolded && (
          <button
            type="button"
            className="more"
            onClick={(event) => {
              event.stopPropagation();
              fold("stacks", strip.key);
            }}
          >
            {g.isOpen ? "Show as one" : "Show each"}
          </button>
        )}
        {g.isFolded && (
          <span className="brief">
            {strip.stages.map((stage) => (
              <i
                key={stage.key}
                data-level={stage.fresh ?? "none"}
                title={[stage.title, stage.planned].filter(Boolean).join(": ")}
              >
                {stage.title}
              </i>
            ))}
            <em>
              {strip.measurements.length === 1
                ? strip.measurements[0]?.title
                : some(strip.measurements.length, "measurement")}
            </em>
          </span>
        )}
        <Fold
          isOpen={!g.isFolded}
          label={g.isFolded ? `Open ${strip.title}` : `Collapse ${strip.title}`}
          onClick={() => fold("pipes", strip.key)}
        />
      </header>
      {!g.isFolded && (
        <>
          {g.isMany && (
            <div className="chips">
              {strip.members.map((member, i) => (
                <Part
                  key={member}
                  k={`${strip.key}/${member}`}
                  ids={idsOfMember(strip, member)}
                  className="chip"
                  label={`Sample ${strip.labels[i]} ${strip.unit}`}
                >
                  {strip.labels[i]}
                </Part>
              ))}
              <em>{strip.unit}</em>
            </div>
          )}
          <svg className="inner" width={g.w} height={g.h} aria-hidden="true">
            {strip.stages.slice(1).map((stage, i) => {
              // a stage joined to the one before it only where it reads it
              const before = strip.stages[i];
              const reads = model.map.edges.some(
                (e) => e.kind === "reads" && e.source === before?.key && e.target === stage.key,
              );
              return (
                reads && (
                  <path
                    key={stage.key}
                    d={`M${g.tileX(before?.title ?? "") + 148} ${g.top + g.body / 2}H${g.tileX(stage.title)}`}
                  />
                )
              );
            })}
            {lastStage &&
              strip.measurements.map((measurement, i) => {
                const from = strip.stages.find((s) => s.title === measurement.reads) ?? lastStage;
                const x0 = g.tileX(from.title) + 148;
                const y0 = g.top + g.body / 2;
                const y1 = g.measurementY(i) + g.measurementH / 2;
                const d =
                  from === lastStage
                    ? `M${x0} ${y0}C${x0 + 14} ${y0} ${g.measurementX - 14} ${y1} ${g.measurementX} ${y1}`
                    : `M${x0 - 20} ${y0 + 38}V${g.top + g.body + 5}H${g.measurementX - 10}V${y1}H${g.measurementX}`;
                return <path key={measurement.key} d={d} />;
              })}
            {g.isOpen &&
              strip.members.map((member, i) => (
                <path key={member} className="thin" d={`M84 ${g.rowY(i) + 13}H${g.w}`} />
              ))}
          </svg>
          {strip.stages.map((stage) => (
            <div
              key={stage.key}
              className="at"
              style={{
                left: g.tileX(stage.title),
                top: g.top + (g.body - 76) / 2,
                width: 148,
                height: 76,
              }}
            >
              <Part
                k={stage.key}
                ids={stage.ids}
                className="tile"
                label={[`Stage ${stage.title}`, stage.planned].filter(Boolean).join(", ")}
              >
                <span>
                  <MapIcon name={stage.title} size={15} />
                  <b>{stage.title}</b>
                </span>
                <small>
                  {stage.by}
                  {setBy(stage).length > 0 && (
                    <i className="tags">
                      {setBy(stage).map((param) => (
                        <u
                          key={param.name}
                          data-level={param.level ?? 0}
                          title={`set by ${param.title}`}
                        />
                      ))}
                    </i>
                  )}
                </small>
                {stage.planned && <mark data-level={stage.fresh ?? "none"}>{stage.planned}</mark>}
              </Part>
            </div>
          ))}
          {strip.measurements.map((measurement, i) => (
            <div
              key={measurement.key}
              className="at"
              style={{
                left: g.measurementX,
                top: g.measurementY(i),
                width: 200,
                height: g.measurementH,
              }}
            >
              <MeasurementPart measurement={measurement} />
            </div>
          ))}
          {g.isOpen &&
            strip.members.map((member, i) => (
              <div
                key={member}
                className="at each"
                style={{ left: 8, right: 8, top: g.rowY(i), height: 26 }}
              >
                <Part
                  k={`${strip.key}/${member}`}
                  ids={idsOfMember(strip, member)}
                  className="line"
                  label={`Sample ${strip.labels[i]} ${strip.unit}, ${eventsOf([strip.events[i] ?? null]) ?? "no events"}`}
                >
                  <b style={{ maxWidth: firstX - 21 }}>
                    {strip.labels[i]} {strip.unit}
                  </b>
                  {events?.includes(" to ") && (
                    // on the line from its first dot to the next, a column further
                    <small style={{ left: firstX + (148 + 24) / 2 }}>
                      {eventsOf([strip.events[i] ?? null])}
                    </small>
                  )}
                  {strip.stages.map((stage) => (
                    <i key={stage.key} style={{ left: g.tileX(stage.title) + 74 }} />
                  ))}
                  {strip.measurements.length > 0 && (
                    <i className="measures" style={{ left: g.measurementX + 100 }} />
                  )}
                </Part>
              </div>
            ))}
        </>
      )}
    </div>
  );
}

/** What a measurement does, in a few words. */
export function measurementSays(model: Model, measurement: Measurement): string {
  if (measurement.gathers > 0) {
    const inputs = some(measurement.gathers, measurement.samples ? "sample" : "result");
    if (model.isSketch) return `reads ${measurement.roles.join(", ") || "results"}`;
    return `reads ${inputs}${measurement.roles.length ? ` as ${measurement.roles.join(", ")}` : ""}`;
  }
  if (measurement.role === "diagnostic") return "decides nothing";
  if (
    !model.isSketch &&
    measurement.role === "required" &&
    !measurement.feeds &&
    measurement.node.sample !== null
  )
    return "must succeed";
  const metrics = model.metrics.get(measurement.title)?.length ?? 0;
  const implemented = model.classes.get(measurement.title);
  if (metrics > 0) return `${implemented ? `${implemented}, ` : ""}${some(metrics, "metric")}`;
  return implemented ?? "no metric declared";
}

/** The names of the parameters that set a part, where no arrow says so. */
export function Uses({ params }: { params: Param[] }) {
  return (
    params.length > 0 && (
      <small className="uses">
        uses{" "}
        {params.map((param, i) => (
          <span key={param.name} data-level={param.level ?? 0} title={param.title}>
            {param.title}
            {i < params.length - 1 && ", "}
          </span>
        ))}
      </small>
    )
  );
}

export function MeasurementPart({
  measurement,
  className = "",
}: {
  measurement: Measurement;
  className?: string;
}) {
  const { model, hasArrows } = useLive();
  const says = measurementSays(model, measurement);
  const pass = model.passes.find((p) =>
    [...p.measurements, ...p.strips.flatMap((s) => s.measurements)].includes(measurement),
  );
  const uses = pass ? setBeside(model, pass, measurement, hasArrows) : [];
  return (
    <Part
      k={measurement.key}
      ids={measurement.ids}
      className={`measurement ${className}`}
      label={`Measurement ${measurement.title}, ${says}`}
    >
      <span className="icon" data-role={measurement.role}>
        <MapIcon name={measurement.gathers ? "gather" : "measurement"} />
      </span>
      <div>
        <b>{measurement.title}</b>
        <small>{says}</small>
        <Uses params={uses} />
      </div>
    </Part>
  );
}

/** What the trials reached, against the parameter they differ in, or side by side where several
 * vary; the best ringed. In a card several share (`group`), a row under the name of its sample. */
function Reached({ end, group }: { end: End; group?: { ends: End[]; name: string } }) {
  const { model } = useLive();
  const along = alongOf(model);
  const xAt = (trial: Tried, i: number) =>
    along === undefined ? i : trial.candidate.get(along.name);
  const points = model.tried.flatMap((trial, i) => {
    const got = trial.objectives.get(end.label);
    const at = xAt(trial, i);
    if (got === undefined || typeof at !== "number") return [];
    const isValid = trial.outcome === "complete";
    return [{ n: trial.number, x: at, y: got.value, u: got.uncertainty ?? 0, isValid }];
  });
  const [first] = points;
  if (first === undefined) return null;
  const W = 216;
  const H = group ? 44 : 62;
  const low = Math.min(...points.map((p) => p.y - p.u));
  const high = Math.max(...points.map((p) => p.y + p.u));
  // the rows of one card share their axis: a trial stands at the same place in each
  const xs = group
    ? model.tried.flatMap((trial, i) => {
        const at = xAt(trial, i);
        const isShown = group.ends.some((e) => trial.objectives.has(e.label));
        return isShown && typeof at === "number" ? [at] : [];
      })
    : points.map((p) => p.x);
  const left = Math.min(...xs);
  const right = Math.max(...xs);
  const xOf = (v: number) => 8 + ((v - left) / (right - left || 1)) * (W - 16);
  const yOf = (v: number) => H - 7 - ((v - low) / (high - low || 1)) * (H - 14);
  // the best of the valid trials alone: one that breaks a constraint is drawn open, never ringed
  const found = bestOf(model, end);
  const best = points.find((p) => p.n === found?.number) ?? null;
  const line = points.filter((p) => p.isValid).sort((p, q) => p.x - q.x);
  const word = end.isUp ? "highest" : "lowest";
  const says = found ? (
    <span title="of the trials that meet every constraint">
      {word} <b>{number(found.value, null, found.uncertainty)}</b>
    </span>
  ) : (
    <span>no valid trial</span>
  );
  return (
    <div className="reached" data-many={points.length > MANY}>
      {group && (
        <footer>
          <b title={group.name}>{group.name}</b>
          {says}
        </footer>
      )}
      <svg
        viewBox={`0 0 ${W} ${H}`}
        width={W}
        height={H}
        role="img"
        aria-label={`${some(points.length, "trial")}, ${best ? `${word} of the valid ${brief(best.y)}` : "none valid"}`}
      >
        {along && line.length > 1 && (
          <path d={`M${line.map((p) => `${xOf(p.x)} ${yOf(p.y)}`).join("L")}`} className="joined" />
        )}
        {[...points.filter((p) => p !== best), ...(best ? [best] : [])].map((p) => (
          <g key={p.n} data-best={p === best} data-valid={p.isValid}>
            {p.u > 0 && <path d={`M${xOf(p.x)} ${yOf(p.y - p.u)}V${yOf(p.y + p.u)}`} />}
            <circle
              cx={xOf(p.x)}
              cy={yOf(p.y)}
              r={p === best ? 3.5 : points.length > MANY ? 1.5 : 2.4}
            />
          </g>
        ))}
      </svg>
      {!group && (
        <footer>
          {says}
          <span>{trialsOf(model, [end])}</span>
        </footer>
      )}
    </div>
  );
}

/** How many trials measured `ends`: `256 trials`, or `200 to 250 of 256 trials`. */
function trialsOf(model: Model, ends: End[]): string {
  const counts = ends.map((e) => model.tried.filter((t) => t.objectives.has(e.label)).length);
  const [low, high] = [Math.min(...counts), Math.max(...counts)];
  const all = some(model.tried.length, "trial");
  if (low === model.tried.length) return all;
  return `${low === high ? low : `${low} to ${high}`} of ${all}`;
}

/** How often each value was the one chosen, by the choice of this pass: once for every trial of the
 * pass above. */
function Chosen({ end }: { end: End }) {
  const [param] = end.chooses;
  if (param?.domain === null || param === undefined || param.values === null || !hasHistogram(end))
    return null;
  const chosen = end.chosen.get(param.name) ?? [];
  const counts = param.domain.map((value) => chosen.filter((c) => isSame(c, value)).length);
  const most = Math.max(...counts);
  return (
    <div className="chosen">
      <div>
        {param.values.map((value, i) => (
          <span key={value} title={`${value}: chosen ${some(counts[i] ?? 0, "time")}`}>
            <i style={{ height: `${counts[i] ? 10 + ((counts[i] ?? 0) / most) * 22 : 2}px` }} />
            <small>{value}</small>
          </span>
        ))}
      </div>
      <em>how often each was chosen</em>
    </div>
  );
}

/** The heading of an objective or constraint, called `title`: what is wanted of it, and in what unit
 * or, where a folded card stands for several, of how many `samples`. */
function EndHead({ end, title, samples = 0 }: { end: End; title: string; samples?: number }) {
  const unit = end.unit ? `, in ${end.unit}` : "";
  return (
    <>
      <span className="icon">
        <MapIcon name={end.kind === "constraint" ? "limit" : end.isUp ? "up" : "down"} />
      </span>
      <div>
        <b>{title}</b>
        <small>
          {end.kind === "constraint"
            ? `must be ${end.bound}`
            : `${end.direction}${samples ? "" : unit}`}
          {samples > 0 && ` · ${some(samples, "sample")}`}
        </small>
      </div>
    </>
  );
}

/** An objective, a constraint or a choice; one that shows what the trials reached or chose can be
 * folded to its heading. */
export function EndCard({ end }: { end: End }) {
  const { model, folds, fold } = useLive();
  const word = end.isUp ? "highest" : "lowest";
  const isFoldable = canFold(model, end);
  const isFolded = isFoldable && folds.ends.has(end.key);
  const card =
    end.kind === "choice" ? (
      <Part
        k={end.key}
        ids={end.ids}
        className="card choice"
        label={`Choice: keep the ${word} ${end.title}`}
        level={model.map.nodes.get(end.key)?.level ?? 0}
      >
        <header>
          <span className="icon solid">
            <MapIcon name="check" />
          </span>
          <div>
            <small>Keep the {word}</small>
            <b>{end.title}</b>
          </div>
        </header>
        {end.within.map((constraint) => (
          <small key={constraint} className="within" title={constraint}>
            with {constraint}
          </small>
        ))}
        {!isFolded && <Chosen end={end} />}
      </Part>
    ) : (
      <Part
        k={end.key}
        ids={end.ids}
        className={`card outcome ${end.kind}`}
        label={`${end.kind} ${end.title}`}
      >
        <header>
          <EndHead end={end} title={whole(end.title)} />
        </header>
        {hasPlot(model, end) && !isFolded && <Reached end={end} />}
      </Part>
    );
  if (!isFoldable) return card;
  return (
    <div className="foldable">
      {card}
      <Fold
        isOpen={!isFolded}
        label={`${isFolded ? "Open" : "Collapse"} ${end.title}`}
        onClick={() => fold("ends", end.key)}
      />
    </div>
  );
}

/** Objectives, or constraints, that ask the same of alike samples: a row each, a part of its own. */
export function EndsCard({ group }: { group: EndGroup }) {
  const { model, lit, folds, fold } = useLive();
  const [first] = group.ends;
  if (first === undefined) return null;
  const isFolded = folds.ends.has(group.key);
  const rows = isFolded ? [] : group.ends;
  const count = some(group.ends.length, group.kind);
  return (
    <div
      className="card outcome alike"
      data-dim={lit !== null && !group.ids.some((id) => lit.has(id))}
    >
      <header>
        <Part k={group.key} ids={group.ids} className="name" label={`${count}: ${group.title}`}>
          <EndHead end={first} title={group.title} samples={isFolded ? group.ends.length : 0} />
        </Part>
        <Fold
          isOpen={!isFolded}
          label={`${isFolded ? "Open" : "Collapse"} ${group.title}`}
          onClick={() => fold("ends", group.key)}
        />
      </header>
      {rows.map((end, i) => (
        <div
          key={end.key}
          className="one"
          style={{ "--h": `${rowHeight(model, end)}px` } as CSSProperties}
        >
          <Part k={end.key} ids={end.ids} label={`${end.kind} ${end.title}`}>
            {hasPlot(model, end) ? (
              <Reached end={end} group={{ ends: group.ends, name: group.names[i] ?? "" }} />
            ) : (
              <b>{group.names[i]}</b>
            )}
          </Part>
        </div>
      ))}
      {!isFolded && (
        <footer>
          <span>{count}</span>
          {group.ends.some((end) => hasPlot(model, end)) && (
            <span>{trialsOf(model, group.ends)}</span>
          )}
        </footer>
      )}
    </div>
  );
}

export function PassFrame({ pass }: { pass: Pass }) {
  const { fold } = useLive();
  return (
    <div className="frame" data-level={pass.level}>
      <header>
        <span className="number">{pass.index}</span>
        <div>
          <h2 title={pass.title}>{pass.title}</h2>
          <p title={pass.why}>{pass.why}</p>
        </div>
      </header>
      <Fold
        isOpen
        label={`Collapse step ${pass.index}`}
        onClick={() => fold("passes", pass.level)}
      />
    </div>
  );
}

/** What a loop goes through, and how many times. */
export function LoopName({ loop }: { loop: Loop }) {
  return (
    <header className="loop-name">
      <MapIcon name="again" size={17} />
      <h2>{loop.title}</h2>
      {loop.why !== null && <p>{loop.why}</p>}
    </header>
  );
}

/** The frame around what is repeated for each candidate of a level. */
export function LoopFrame({ loop }: { loop: Loop }) {
  return (
    <div className="loop" data-level={loop.level}>
      <LoopName loop={loop} />
    </div>
  );
}

export function FoldedPass({ pass }: { pass: Pass }) {
  const { fold, lit } = useLive();
  const [first] = pass.ends;
  const samples = pass.strips.reduce((n, strip) => n + strip.members.length, 0);
  const measurements = pass.strips.reduce(
    (n, strip) => n + strip.measurements.length,
    pass.measurements.length,
  );
  return (
    <button
      type="button"
      className="frame folded"
      data-level={pass.level}
      aria-expanded={false}
      aria-label={`Open step ${pass.index}: ${pass.title}`}
      title={`${pass.title}: ${pass.why}`}
      data-dim={lit !== null && !pass.ids.some((id) => lit.has(id))}
      onClick={() => fold("passes", pass.level)}
    >
      <span className="number">{pass.index}</span>
      <div>
        <h2>{pass.title}</h2>
        <p>{pass.why}</p>
      </div>
      <ul>
        <li>{some(samples, "sample")}</li>
        <li>{some(measurements, "measurement")}</li>
        {first && (
          <li>
            {first.kind === "choice"
              ? `keeps the ${first.isUp ? "highest" : "lowest"} ${first.title}`
              : some(pass.ends.length, "outcome")}
          </li>
        )}
      </ul>
      <span className="fold" data-open={false}>
        <MapIcon name="fold" size={18} />
      </span>
    </button>
  );
}
