import { type ReactNode, useState } from "react";
import { parameterText, when } from "../results/format";
import { introOf, type Level } from "../results/levels";
import { type Fact, type Parameter, type Results, summary } from "../results/read";
import type { View } from "../useOpening";
import { Breadcrumbs } from "./Breadcrumbs";
import { Copy } from "./Copy";
import { Icon } from "./Icon";
import { type Sheet, SoftwareFacts, useSoftware } from "./Software";

interface Props {
  level: Level;
  title: ReactNode;
  origin: { short: string; whole: string; isChecked: boolean };
  isOpen: boolean;
  onToggle: () => void;
  onGo: (study: string, trial: number | null) => void;
  view: View;
  onView: (view: View) => void;
  /** Why the map of the study cannot be shown, if it cannot. */
  refused: string | null;
  /** The software sheet of a published study; `null` for a file of the reader's own. */
  sheet: Sheet | null;
}

/** What the study asks and what it is made of, as far as its record says. */
export function Overview(props: Props) {
  const { level, title, origin, isOpen, onToggle, onGo, view, onView, refused, sheet } = props;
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
        {(!isOpen || view === "study") && <span className="summary">{summary(results)}</span>}
        <div className="actions">
          <fieldset className="views" aria-label="What is shown of the study">
            {(["study", "results"] as const).map((each) => (
              <button
                key={each}
                type="button"
                aria-pressed={view === each}
                disabled={each === "study" && refused !== null}
                title={each === "study" && refused !== null ? `No map: ${refused}` : undefined}
                onClick={() => onView(each)}
              >
                {each === "study" ? "Study" : "Results"}
              </button>
            ))}
          </fieldset>
          <button type="button" className="button quiet" popoverTarget="provenance">
            Provenance
          </button>
          {view === "results" && (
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
          )}
        </div>
      </div>
      {refused !== null && (
        <p className="refused" role="note">
          The map of this study cannot be shown: {refused}. Its results are complete.
        </p>
      )}
      {results.isMeasuredAgain && (
        <p className="refused" role="note">
          Some results are still of a class before its fix; its k4opt run command with
          --repeat-failed measures them again.
        </p>
      )}
      {view === "results" && intro && <p className="intro">{intro}</p>}
      {view === "results" && <Breadcrumbs level={level} onGo={onGo} />}
      {view === "results" && isOpen && (
        <dl className="facts">
          {facts.map(([name, value]) => (
            <div key={name}>
              <dt>{name}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      )}
      <Provenance results={results} said={origin.whole} sheet={sheet} />
    </section>
  );
}

function Provenance(props: { results: Results; said: string; sheet: Sheet | null }) {
  const { results, said, sheet } = props;
  const [isShown, setShown] = useState(false);
  const software = useSoftware(sheet, isShown);
  const fixed = results.parameters.flatMap((p): Fact[] =>
    p.held === null ? [] : [{ name: `Fixed, ${p.called}`, value: parameterText(p, p.held) }],
  );
  return (
    <div
      id="provenance"
      popover="auto"
      className="sheet"
      onToggle={(event) => setShown((event.nativeEvent as ToggleEvent).newState === "open")}
    >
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
          ...(results.authors.length > 0
            ? [{ name: "Authors", value: results.authors.join(", ") }]
            : []),
          { name: "Problem", value: results.problem },
          { name: "Started", value: when(results.created) },
          ...fixed,
          ...results.provenance,
        ].map(({ name, value, digest }: Fact) => (
          <div key={`${name} ${value} ${digest}`}>
            <dt>{name}</dt>
            <dd>
              {value} {digest && <Copy name={`digest of ${value ?? name}`} text={digest} />}
            </dd>
          </div>
        ))}
        {sheet !== null && typeof software === "object" && software !== null && (
          <SoftwareFacts study={sheet.study} software={software} />
        )}
        <div>
          <dt>Studio</dt>
          <dd>
            <Copy name="digest of Studio" text={__REVISION__} />
          </dd>
        </div>
      </dl>
      {sheet !== null && software === null && <p className="note">Loading the software…</p>}
      {typeof software === "string" && <p className="note">{software}</p>}
    </div>
  );
}
