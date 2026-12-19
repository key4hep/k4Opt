import type { ReactNode } from "react";
import { count, duration, number, type Scalar } from "../results/format";
import { type Results, stagesOf, type Trial } from "../results/read";
import { Outcome } from "./Outcome";

/** Everything the export says of the selected trial. */
export function Inspector({ results, trial }: { results: Results; trial: Trial | null }) {
  if (trial === null)
    return (
      <aside className="inspector" aria-label="Selected trial">
        <p className="notice">Select a trial in the figure or the table to see what it measured.</p>
      </aside>
    );
  const troubled = trial.tasks.filter((task) => !["done", "valid"].includes(task.status));
  return (
    <aside className="inspector" aria-label="Selected trial">
      <div className="heading">
        <h2>Trial {trial.number}</h2>
        <Outcome trial={trial} />
      </div>
      {trial.message && <p className="message">{trial.message}</p>}

      <Section title="Objectives">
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
              {held &&
                (held.uncertainty === null
                  ? `${held.value}, no uncertainty recorded`
                  : `${held.value} ± ${held.uncertainty}`)}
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
              hint={parameter.searched ? parameter.name : `${parameter.name}, held by the study`}
              value={value === undefined ? "no value" : number(value, parameter.unit)}
              missing={value === undefined}
            >
              {value !== undefined && rounded(value) && String(value)}
            </Row>
          );
        })}
      </Section>

      {trial.inner && (
        <p className="note">
          Tuned by an inner study of {count(trial.inner.trials, "trial")}
          {trial.inner.selected === null
            ? ", which found no feasible one."
            : `; its trial ${trial.inner.selected} was selected and measured again for the values above.`}
        </p>
      )}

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
          <div className="record">
            <code>{trial.record.id}</code>
            <code>sha256 {trial.record.sha256}</code>
          </div>
        </Section>
      )}
    </aside>
  );
}

/** Whether `value` is worded with fewer digits than it was recorded with. */
function rounded(value: Scalar): boolean {
  return typeof value === "number" && Number(number(value, "unit").replace(" unit", "")) !== value;
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <h3>{title}</h3>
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
      <output>{value}</output>
      {children && <small>{children}</small>}
    </div>
  );
}
