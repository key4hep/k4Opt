import { day } from "../results/format";
import type { Entry } from "./entry";
import { MiniPlot, Outcome } from "./MiniPlot";
import { type Indexed, isDescribed, reasons } from "./search";
import { byOf, few, listed, samplesOf, toneOf, tuned, varied } from "./words";

/** The address of a study: its latest results. */
export const hrefOf = ({ id }: Entry) => `?study=${id}`;

/** The detector a study starts from, in the color of its concept. */
export function Detector({ entry }: { entry: Entry }) {
  const { concept, model } = entry.detector;
  return (
    <span className="detector" data-tone={toneOf(concept)}>
      {model}
    </span>
  );
}

/** Which building block a search found, where the card does not say it. */
export function Why({ study, query }: { study: Indexed; query: string }) {
  const found = reasons(study, query);
  if (found.length === 0) return null;
  return (
    <p className="why">
      {found.map(({ kind, called }) => (
        <span key={kind + called}>
          <span>{kind}</span> {called}
        </span>
      ))}
    </p>
  );
}

/** What a study varies, the first `most`, and what it tunes for each trial. */
export function Varied({ entry, most }: { entry: Entry; most: number }) {
  const tunes = tuned(entry);
  return (
    <>
      {few(varied(entry), most)}
      {tunes.length > 0 && (
        <>
          {" · "}
          <span>tunes</span> {listed(tunes)}
        </>
      )}
    </>
  );
}

/** A study in a few lines, each at the same place on every card: its question, its results, what it
 * varies and on what, and by whom. */
export function Card({ study, query }: { study: Indexed; query: string }) {
  const { entry } = study;
  const samples = samplesOf(entry);
  return (
    <a
      className="study-card"
      href={hrefOf(entry)}
      data-study={entry.id}
      aria-labelledby={`title-${entry.id}`}
    >
      <div className="card-head">
        <h2 id={`title-${entry.id}`}>{entry.title}</h2>
        {isDescribed(study, query) && <p>{entry.description}</p>}
        <Why study={study} query={query} />
      </div>
      <MiniPlot entry={entry} />
      <dl>
        <div>
          <dt>Varies</dt>
          <dd title={varied(entry).join(", ")}>
            <Varied entry={entry} most={2} />
          </dd>
        </div>
        <div>
          <dt>{samples.length > 1 ? "Samples" : "Sample"}</dt>
          <dd title={samples.join(", ")}>{few(samples, 2)}</dd>
        </div>
        <div>
          <dt>Trials</dt>
          <dd>
            <Outcome entry={entry} isNamed />
          </dd>
        </div>
      </dl>
      <div className="card-foot">
        <Detector entry={entry} />
        <span title={entry.authors.join(", ")}>
          {[byOf(entry), day(entry.published)].filter(Boolean).join(" · ")}
        </span>
      </div>
    </a>
  );
}
