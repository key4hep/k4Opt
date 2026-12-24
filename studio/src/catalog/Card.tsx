import { day } from "../results/format";
import type { Entry } from "./entry";
import { MiniPlot } from "./MiniPlot";
import { type Indexed, reasons } from "./search";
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

/** A study in a few lines: what it found, what it asks, what it varies, on what and by whom. */
export function Card({ study, query }: { study: Indexed; query: string }) {
  const { entry } = study;
  const samples = samplesOf(entry);
  return (
    <a
      className="card"
      href={hrefOf(entry)}
      data-study={entry.id}
      aria-labelledby={`${entry.id} title`}
    >
      <MiniPlot entry={entry} />
      <div className="card-words">
        <h2 id={`${entry.id} title`}>{entry.title}</h2>
        <p className="card-about">{entry.description}</p>
        <p className="card-varies" title={varied(entry).join(", ")}>
          <span>Varies</span> <Varied entry={entry} most={3} />
        </p>
        <Why study={study} query={query} />
      </div>
      <div className="card-facts">
        <Detector entry={entry} />
        <span title={samples.join(", ")}>{few(samples, samples.length > 2 ? 1 : 2)}</span>
      </div>
      <div className="card-facts">
        <span title={entry.authors.join(", ")}>{byOf(entry)}</span>
        <time dateTime={entry.published}>{day(entry.published)}</time>
      </div>
    </a>
  );
}
