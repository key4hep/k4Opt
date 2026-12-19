import { type ReactNode, useState } from "react";
import { duration, exact, number, parameterText, type Scalar } from "../results/format";
import {
  type ObjectiveValue,
  type Parameter,
  type Results,
  stagesOf,
  type Trial,
  tuning,
} from "../results/read";
import { Copy } from "./Copy";
import { Icon } from "./Icon";
import { Outcome } from "./Outcome";

const ROLES = {
  searched: "searched by this study",
  tuned: "tuned for each trial by a study of the level below",
  fixed: "the same for every trial of this study",
};

interface Props {
  results: Results;
  trial: Trial | null;
  /** Whether the filter leaves it out. It stays selected: no other trial takes its place. */
  isExcluded: boolean;
  isOpen: boolean;
  onToggle: () => void;
}

/** Everything the export says of the selected trial. Closed, it leaves the room to the figure. */
export function Inspector({ results, trial, isExcluded, isOpen, onToggle }: Props) {
  return (
    <aside className="inspector" aria-label="Selected trial">
      <div className="heading">
        {trial && <h2>Trial {trial.number}</h2>}
        {trial && <Outcome trial={trial} />}
        <button
          type="button"
          className="button square quiet"
          onClick={onToggle}
          aria-expanded={isOpen}
          aria-label="Trial details"
          title={isOpen ? "Hide the trial's details" : "Show the trial's details"}
        >
          <Icon name="panel" />
        </button>
      </div>
      {isOpen && trial && isExcluded && <p className="note">Does not match the filter.</p>}
      {isOpen && trial && <Details results={results} trial={trial} />}
      {isOpen && !trial && (
        <p className="notice">Select a trial in the figure or the table to see what it measured.</p>
      )}
    </aside>
  );
}

function Details({ results, trial }: { results: Results; trial: Trial }) {
  const [isExact, setExact] = useState(false);
  const tuned = tuning(trial);
  const troubled = trial.tasks.filter((task) => !["done", "valid"].includes(task.status));
  return (
    <>
      {trial.message && <p className="message">{trial.message}</p>}

      <Section
        title="Objectives"
        action={
          <button
            type="button"
            className="button quiet small"
            aria-pressed={isExact}
            title="Show every digit that was recorded"
            onClick={() => setExact(!isExact)}
          >
            Exact values
          </button>
        }
      >
        {results.objectives.map((objective) => {
          const held = trial.objectives.get(objective.label);
          return (
            <Row
              key={objective.label}
              name={objective.called}
              hint={`${objective.label}, to ${objective.direction}`}
              value={held ? number(held.value, held.unit, held.uncertainty) : "not measured"}
              missing={!held}
            >
              {held && noteOf(held, isExact)}
            </Row>
          );
        })}
      </Section>

      <Section title="Parameters">
        {results.parameters.map((parameter) => {
          const value = trial.candidate.get(parameter.name);
          return (
            <Row
              key={parameter.name}
              name={parameter.called}
              hint={`${parameter.name}, ${ROLES[parameter.role]}`}
              value={value === undefined ? "no value" : parameterText(parameter, value)}
              missing={value === undefined}
            >
              {isExact && value !== undefined && isRounded(parameter, value) && exact(value)}
            </Row>
          );
        })}
      </Section>

      {tuned && <p className="note">{tuned}</p>}

      {trial.limits.length > 0 && (
        <Section title="Constraints">
          {trial.limits.map((limit) => (
            <Row
              key={`${limit.called} ${limit.bound}`}
              name={`${limit.called} ${limit.bound === "max" ? "≤" : "≥"} ${number(limit.limit, limit.unit)}`}
              value={limit.satisfied === null ? "not judged" : limit.satisfied ? "met" : "violated"}
              missing={limit.satisfied === null}
              bad={limit.satisfied === false}
            >
              {limit.value === null
                ? "not measured"
                : `measured ${number(limit.value, limit.unit)}`}
            </Row>
          ))}
        </Section>
      )}

      {troubled.length > 0 && (
        <Section title="Did not succeed">
          {troubled.map((task) => (
            <Row key={task.label} name={task.label} value={task.status} bad={task.required}>
              {task.message}
            </Row>
          ))}
        </Section>
      )}

      <Section title="Execution">
        <Row
          name="Whole trial"
          value={trial.seconds === null ? "not recorded" : duration(trial.seconds)}
          missing={trial.seconds === null}
        >
          {trial.recovered && "finished by a resume"}
        </Row>
        {stagesOf(trial).map((stage) => (
          <Row key={stage.label} name={stage.label} value={duration(stage.seconds)} />
        ))}
      </Section>

      {trial.record && (
        <Section title="Record">
          <div className="row">
            <span>Id</span>
            <Copy name="record's id" text={trial.record.id} />
          </div>
          <div className="row">
            <span>SHA-256</span>
            <Copy name="record's SHA-256" text={trial.record.sha256} />
          </div>
        </Section>
      )}
    </>
  );
}

/** What is said under a measured value: every digit of it if asked, and always that it has no
 * uncertainty. */
function noteOf({ value, uncertainty }: ObjectiveValue, isExact: boolean): string | null {
  if (uncertainty === null)
    return isExact ? `${value}, no uncertainty recorded` : "no uncertainty recorded";
  return isExact ? `${value} ± ${uncertainty}` : null;
}

/** Whether the value of `parameter` is shown with fewer digits than it was recorded with. */
function isRounded(parameter: Parameter, value: Scalar): boolean {
  return (
    parameterText(parameter, value) !== parameterText({ ...parameter, isCategorical: true }, value)
  );
}

function Section(props: { title: string; action?: ReactNode; children: ReactNode }) {
  const { title, action, children } = props;
  return (
    <section>
      <header>
        <h3>{title}</h3>
        {action}
      </header>
      {children}
    </section>
  );
}

interface RowProps {
  name: string;
  value: string;
  hint?: string;
  missing?: boolean;
  bad?: boolean;
  children?: ReactNode;
}

function Row({ name, value, hint, missing = false, bad = false, children }: RowProps) {
  return (
    <div className="row" data-missing={missing} data-bad={bad}>
      <span title={hint}>{name}</span>
      <strong>{value}</strong>
      {children && <small>{children}</small>}
    </div>
  );
}
