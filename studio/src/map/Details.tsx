// The details of the part of the map selected: what matters of its kind, and what it depends on and
// influences: every dependency, also one another path implies and the map does not draw.

import { useEffect, useRef } from "react";
import { EndDetails } from "./EndDetails";
import { GeometrySettings, isExplained } from "./GeometrySettings";
import { type Link, linksOf, type Model, nameOf, some, type Thing, traceOf } from "./model";
import { SetupDetails } from "./SetupDetails";
import { samplesOf, TaskDetails } from "./TaskDetails";
import type { Reader } from "./trials";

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
  /** The trials of the study, and which are selected; none of a study that did not run. */
  reader?: Reader | undefined;
}

const KIND_NAMES: Record<Thing["kind"], string> = {
  parameter: "Parameter",
  value: "Parameter",
  geometry: "Geometry",
  sample: "Sample",
  stage: "Stage",
  measurement: "Measurement",
  objective: "Objective",
  constraint: "Constraint",
  choice: "Choice",
};

/** What is selected, before its name: `Stage · ddsim · step 1`. */
function kindOf(model: Model, { kind, group, measurement, key, pass }: Thing): string {
  const stage = pass?.strips.flatMap((strip) => strip.stages).find((s) => s.key === key);
  return [
    group ? some(group.ends.length, group.kind) : KIND_NAMES[kind],
    model.isSketch && stage?.by === "yours" ? null : stage?.by, // nothing is said of it yet
    measurement && model.classes.get(measurement.title),
    pass && model.map.levels.length > 1 && `step ${pass.index}`,
  ]
    .filter(Boolean)
    .join(" · ");
}

/** What a stage runs on: `50 GeV π⁰ in CLD_o2_v09`. */
function subjectOf(model: Model, thing: Thing): string | null {
  const [sample, ...others] = samplesOf(model, thing);
  if (thing.kind !== "stage" || sample === undefined || model.isSketch) return null;
  const strip = thing.pass?.strips.find((s) => s.members.includes(sample));
  const title = others.length > 0 ? some(others.length + 1, "sample") : (strip?.title ?? sample);
  return `${title} in ${model.geometry.title}`;
}

export function Details(props: Props) {
  const { model, thing, things, onSelect, onClose, way, onWay, reader } = props;
  const aside = useRef<HTMLElement>(null);
  const title = useRef<HTMLHeadingElement>(null);
  // a link followed in them goes away with what they said: the keyboard goes on at the new title
  // biome-ignore lint/correctness/useExhaustiveDependencies: another part is another text
  useEffect(() => {
    if (aside.current) aside.current.scrollTop = 0;
    if (document.activeElement === document.body) title.current?.focus({ preventScroll: true });
  }, [thing.key]);
  const links = (title: string, items: Link[], w: "up" | "down") => {
    if (items.length === 0) return null;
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
        <ul>
          {items.map(({ other, how, isImplied }) => (
            <li key={other.key}>
              <button type="button" onClick={() => onSelect(other.key)}>
                {nameOf(model, other)}
              </button>
              <small>
                {how}
                {isImplied ? ", not drawn: another path leads there" : ""}
              </small>
            </li>
          ))}
        </ul>
        {total > items.length && <p className="count">{total} in all, directly or not</p>}
      </section>
    );
  };
  const { node, geometry } = thing;
  const subject = subjectOf(model, thing);
  const isTask = thing.kind === "stage" || thing.kind === "measurement";
  return (
    <aside ref={aside} className="details" aria-label="Details">
      <header>
        <span data-kind={thing.kind}>{kindOf(model, thing)}</span>
        <h2 ref={title} tabIndex={-1}>
          {thing.title}
        </h2>
        {subject && <p>{subject}</p>}
        <button type="button" className="close" aria-label="Close" onClick={onClose}>
          ×
        </button>
      </header>
      {isTask && node ? (
        <TaskDetails
          model={model}
          thing={thing}
          things={things}
          node={node}
          onSelect={onSelect}
          reader={reader}
        />
      ) : thing.end || thing.group ? (
        <EndDetails model={model} thing={thing} onSelect={onSelect} reader={reader} />
      ) : (
        <SetupDetails model={model} thing={thing} />
      )}
      {geometry && isExplained(geometry) && (
        <section>
          <h3>Detector geometry</h3>
          <GeometrySettings geometry={geometry} />
        </section>
      )}
      {links("Depends on", linksOf(model, things, thing, "up"), "up")}
      {links("Influences", linksOf(model, things, thing, "down"), "down")}
    </aside>
  );
}
