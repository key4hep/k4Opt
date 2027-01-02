import { count, day } from "../results/format";
import { Detector, hrefOf, Varied, Why } from "./Card";
import { MiniPlot } from "./MiniPlot";
import type { Indexed } from "./search";
import { buildOf, byOf, few, optimized, samplesOf } from "./words";

/** A study across the page: what it asks at more length, and what it is made of. */
export function Row({ study, query }: { study: Indexed; query: string }) {
  const { entry } = study;
  const id = `title-${entry.id}`;
  const facts = [
    ["Varies", <Varied key="varies" entry={entry} most={4} />],
    ["Optimizes", few(optimized(entry), 4)],
    ["Detector", <Detector key="detector" entry={entry} />],
    ["Samples", few(samplesOf(entry), 4)],
    ["Problem", entry.problem],
    ["Measurements", few([...new Set(entry.measurements.map((e) => e.class))], 3)],
    ["Key4hep", buildOf(entry)],
  ] as const;
  const said = [byOf(entry), day(entry.published), count(entry.trials, "trial")];
  return (
    <a className="study-row" href={hrefOf(entry)} data-study={entry.id} aria-labelledby={id}>
      <MiniPlot entry={entry} />
      <div>
        <h2 id={id}>{entry.title}</h2>
        <p className="row-by">{said.filter(Boolean).join(" · ")}</p>
        <p className="row-about">{entry.description}</p>
        <Why study={study} query={query} />
      </div>
      <dl>
        {facts.map(
          ([name, value]) =>
            value && (
              <div key={name}>
                <dt>{name}</dt>
                <dd>{value}</dd>
              </div>
            ),
        )}
      </dl>
    </a>
  );
}
