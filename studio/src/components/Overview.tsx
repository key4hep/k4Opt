import type { ReactNode } from "react";
import { parameterText, when } from "../results/format";
import { introOf, type Level } from "../results/levels";
import { type Fact, type Parameter, type Results, summary } from "../results/read";
import { Breadcrumbs } from "./Breadcrumbs";
import { Copy } from "./Copy";
import { Icon } from "./Icon";

interface Props {
  level: Level;
  title: ReactNode;
  origin: { short: string; whole: string; isChecked: boolean };
  isOpen: boolean;
  onToggle: () => void;
  onGo: (study: string, trial: number | null) => void;
}

/** What the study asks and what it is made of, as far as its record says. */
export function Overview({ level, title, origin, isOpen, onToggle, onGo }: Props) {
  const { results } = level;
  const intro = introOf(level);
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
        {title}
        <span className="origin" data-checked={origin.isChecked} title={origin.whole}>
          {origin.short}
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
      {intro && <p className="intro">{intro}</p>}
      <Breadcrumbs level={level} onGo={onGo} />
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
      <Provenance results={results} said={origin.whole} />
    </section>
  );
}

function Provenance({ results, said }: { results: Results; said: string }) {
  const fixed = results.parameters.flatMap((p): Fact[] =>
    p.held === null ? [] : [{ name: `Fixed, ${p.called}`, value: parameterText(p, p.held) }],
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
      <p>{said}</p>
      <dl>
        {[
          { name: "Recorded name", value: results.name },
          { name: "Problem", value: results.problem },
          { name: "Started", value: when(results.created) },
          ...fixed,
          ...results.provenance,
          { name: "Studio", digest: __REVISION__ },
        ].map(({ name, value, digest }: Fact) => (
          <div key={`${name} ${value} ${digest}`}>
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
