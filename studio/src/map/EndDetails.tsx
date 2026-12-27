// The details of what decides: an objective, a constraint or a choice, or several that ask the same of
// alike samples. What the trials reached is in the results, which these lead to.

import { number } from "../results/format";
import type { Results } from "../results/read";
import { bestOf, type End, type EndGroup, type Model, type Thing } from "./model";
import { type Row, RowSection, Rows } from "./Rows";
import { placeAt, type Reader } from "./trials";

interface Props {
  model: Model;
  thing: Thing;
  onSelect: (key: string | null) => void;
  reader?: Reader | undefined;
}

/** What it asks for, in a line. */
function goalOf({ kind, isUp, bound, title }: End): string {
  if (kind === "constraint") return `Accepted if ${bound}`;
  if (kind === "choice") return `Keeps the ${isUp ? "highest" : "lowest"} ${title}`;
  return isUp ? "Maximize" : "Minimize";
}

/** The objective of `study` that a part of the map leads to; `null` for a constraint, also one on the
 * metric of an objective: it leads to the constraints. */
const objectiveIn = (study: Results, end: End) =>
  end.kind !== "constraint" && study.objectives.some((o) => o.label === end.label)
    ? end.label
    : null;

export function EndDetails({ model, thing, onSelect, reader }: Props) {
  const { group, pass } = thing;
  const end = thing.end ?? group?.ends[0];
  if (end === undefined) return null;
  const place = reader && pass ? placeAt(reader, pass.level) : null;
  const implemented = model.classes.get(end.evaluator);
  const about = model.metrics
    .get(end.evaluator)
    ?.find((each) => each.metric === end.metric && each.stage === end.stage)?.about;
  const rows: Row[] = [
    ["Measured by", implemented ? `${end.evaluator} · ${implemented}` : end.evaluator],
    ["Metric", end.metric],
    ["Unit", end.unit],
  ];
  return (
    <>
      <p className="goal">{goalOf(end)}</p>
      {about && <p className="about">{about}</p>}
      {!group && reader && place && place.study.trials.length > 0 && (
        <button
          type="button"
          className="button"
          onClick={() =>
            reader.onResults({
              study: place.study.id,
              trial: place.trial?.number ?? null,
              objective: objectiveIn(place.study, end),
            })
          }
        >
          View in Results
        </button>
      )}
      <section>
        <Rows rows={rows} />
      </section>
      {end.kind === "choice" && <RowSection title="How it chooses" rows={choiceRows(end)} />}
      {group && <Members model={model} group={group} onSelect={onSelect} />}
    </>
  );
}

function choiceRows({ within }: End): Row[] {
  return [
    ["Among", within.length > 0 ? `valid settings with ${within.join(", ")}` : "valid settings"],
    ["At a tie", "the setting tried first"],
    ["If none is valid", "nothing is chosen, and the trial stays unscored"],
    [
      "Then",
      "the best setting is evaluated on statistically independent events (same samples, new random seed), so that the result does not profit from the fluctuations it was chosen on",
    ],
  ];
}

/** Those of a shared card, each to select, with its own best trial where trials were recorded. */
function Members(props: { model: Model; group: EndGroup; onSelect: Props["onSelect"] }) {
  const { model, group, onSelect } = props;
  const members = group.ends.map((end, i) => ({
    end,
    name: group.names[i],
    best: group.kind === "objective" ? bestOf(model, end) : null,
  }));
  const hasBest = members.some(({ best }) => best !== null);
  return (
    <section>
      <h3>{hasBest ? "Best of each" : "Samples"}</h3>
      <table>
        {hasBest && (
          <thead>
            <tr>
              <th>Sample</th>
              <th>Trial</th>
              <th>{group.ends[0]?.unit || "Value"}</th>
            </tr>
          </thead>
        )}
        <tbody>
          {members.map(({ end, name, best }) => (
            <tr key={end.key}>
              <td>
                <button type="button" onClick={() => onSelect(end.key)}>
                  {name}
                </button>
              </td>
              {hasBest && <td>{best?.number}</td>}
              {hasBest && <td>{best && number(best.value, null, best.uncertainty)}</td>}
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
