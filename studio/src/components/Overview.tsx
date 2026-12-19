import { example } from "../examples";
import { number, when } from "../results/format";
import { type Fact, type Parameter, type Results, shortName, summary } from "../results/read";
import { Copy } from "./Copy";
import { Icon } from "./Icon";

interface Props {
  results: Results;
  isExample: boolean;
  isOpen: boolean;
  onToggle: () => void;
}

/** What the study asks and what it is made of, as far as its record or the example says. */
export function Overview({ results, isExample, isOpen, onToggle }: Props) {
  const goals = results.objectives.map((o) => `${o.direction} ${o.called}`).join(", ");
  const domains = (role: Parameter["role"]) =>
    results.parameters
      .filter((p) => p.role === role)
      .map((p) => (p.domain === null ? p.called : `${p.called}: ${p.domain}`))
      .join("; ");
  const facts = [
    ["Detector", results.detector],
    ["Varies", domains("searched")],
    ["Tunes for each trial", domains("tuned")],
    ["Optimizes", goals],
    ["Per trial", results.events],
    ["Search", results.strategy],
    ["Outcome", summary(results)],
  ].filter(([, value]) => value);
  return (
    <section className="overview" aria-label="Study">
      <div className="heading">
        <h1>{shortName(results)}</h1>
        <span className="origin" data-checked={isExample}>
          {isExample ? "Example, checked by k4Opt" : "Your file, not checked by k4Opt"}
        </span>
        {!isOpen && <span className="summary">{summary(results)}</span>}
        <div className="actions">
          <button type="button" className="button quiet" popoverTarget="provenance">
            Provenance
          </button>
          <button
            type="button"
            className="button square quiet"
            onClick={onToggle}
            aria-expanded={isOpen}
            aria-label="Study details"
            title={isOpen ? "Hide the study's details" : "Show the study's details"}
          >
            <Icon name={isOpen ? "up" : "down"} />
          </button>
        </div>
      </div>
      {isOpen && isExample && (
        <p className="question">
          {example.question} <span>{example.note}</span>
        </p>
      )}
      {isOpen && (
        <dl className="facts">
          {facts.map(([name, value]) => (
            <div key={name}>
              <dt>{name}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      )}
      <Provenance results={results} isExample={isExample} />
    </section>
  );
}

function Provenance({ results, isExample }: { results: Results; isExample: boolean }) {
  const fixed = results.parameters.flatMap((p): Fact[] =>
    p.held === null ? [] : [{ name: `Fixed, ${p.called}`, value: number(p.held, p.unit) }],
  );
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
          { name: "Recorded name", value: results.name },
          { name: "Problem", value: results.problem },
          { name: "Started", value: when(results.created) },
          ...fixed,
          ...results.provenance,
          { name: "Studio", digest: __REVISION__ },
        ].map(({ name, value, digest }: Fact) => (
          <div key={`${name} ${value}`}>
            <dt>{name}</dt>
            <dd>
              {value} {digest && <Copy name={`digest of ${value ?? name}`} text={digest} />}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
