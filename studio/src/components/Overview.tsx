import { example } from "../examples";
import { number, when } from "../results/format";
import { type Results, summary } from "../results/read";
import { Icon } from "./Icon";

/** What the study asks and what it is made of, as far as its record or the example says. */
export function Overview({ results, isExample }: { results: Results; isExample: boolean }) {
  const goals = results.objectives.map((o) => `${o.direction} ${o.called}`).join(", ");
  const searched = results.parameters
    .filter((p) => p.searched)
    .map((p) => (p.domain === null ? p.called : `${p.called}: ${p.domain}`));
  const facts = [
    ["Detector", results.detector],
    ["Varies", searched.join("; ")],
    ["Optimizes", goals],
    ["Per trial", results.events],
    ["Search", results.strategy],
    ["Outcome", summary(results)],
  ].filter(([, value]) => value);
  return (
    <section className="overview" aria-label="Study">
      <div className="heading">
        <h1>{isExample ? example.title : results.name}</h1>
        <span className="origin" data-checked={isExample}>
          {isExample ? "Example, checked by k4Opt" : "Your file, not checked by k4Opt"}
        </span>
        <button type="button" className="button quiet" popoverTarget="provenance">
          Provenance
        </button>
      </div>
      {isExample && (
        <p className="question">
          {example.question} <span>{example.note}</span>
        </p>
      )}
      <dl className="facts">
        {facts.map(([name, value]) => (
          <div key={name}>
            <dt>{name}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      <Provenance results={results} isExample={isExample} />
    </section>
  );
}

function Provenance({ results, isExample }: { results: Results; isExample: boolean }) {
  const held = results.parameters.filter((p) => !p.searched);
  const first = results.trials[0];
  const fixed = held.flatMap((p): [string, string][] => {
    const values = new Set(results.trials.map((trial) => trial.candidate.get(p.name)));
    const value = first?.candidate.get(p.name);
    return values.size === 1 && value !== undefined ? [[p.called, number(value, p.unit)]] : [];
  });
  return (
    <div id="provenance" popover="auto" className="sheet">
      <div className="heading">
        <h2>Provenance</h2>
        <button
          type="button"
          className="button square quiet"
          popoverTarget="provenance"
          popoverTargetAction="hide"
          aria-label="Close"
        >
          <Icon name="close" />
        </button>
      </div>
      <p>
        {isExample
          ? "k4Opt checked this study when Studio was built: its identity, the judgment of every trial and the Pareto front."
          : "Studio checked only that the file has the structure of a k4Opt result. Whether its values hold together, k4Opt checks when it reads the file."}
      </p>
      <dl>
        {[
          ["Recorded name", results.name],
          ["Problem", results.problem],
          ["Started", when(results.created)],
          ...fixed.map(([name, value]) => [`Held, ${name}`, value]),
          ...results.provenance,
          ["Studio", __REVISION__],
        ].map(([name, value]) => (
          <div key={name}>
            <dt>{name}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
