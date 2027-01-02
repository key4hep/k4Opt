import { type ReactNode, useRef, useState } from "react";
import { count, duration, exact, number, parameterText, type Scalar } from "../results/format";
import { type Level, roleOf, tuning } from "../results/levels";
import {
  type Measurement,
  type ObjectiveValue,
  type Parameter,
  stagesOf,
  type Trial,
  type TrialRef,
  trialOf,
} from "../results/read";
import { Copy } from "./Copy";
import { Icon } from "./Icon";
import { Outcome } from "./Outcome";
import { type Rerun, RunAgain } from "./RunAgain";

const ROLES = {
  searched: "searched by this study",
  tuned: "the best of what was tried for this trial",
  fixed: "the same for every trial of this study",
};

interface Props {
  level: Level;
  trial: Trial | null;
  /** Whether the filter leaves it out. It stays selected: no other trial takes its place. */
  isExcluded: boolean;
  isOpen: boolean;
  /** The commands to run trials of its study again; `null` if there are none. */
  rerun: Rerun | null;
  onToggle: () => void;
  onSelect: (ref: TrialRef | null) => void;
  onGo: (study: string, trial: number | null) => void;
}

/** Everything the export says of the selected trial. Closed, it leaves the room to the figure, but for
 * the way to the study that tuned the trial. */
export function Inspector(props: Props) {
  const { level, trial, isExcluded, isOpen, rerun, onToggle, onSelect, onGo } = props;
  const toggle = useRef<HTMLButtonElement>(null);
  const deselect = () => {
    onSelect(null);
    toggle.current?.focus(); // the button pressed goes with the trial
  };
  const isEmpty = level.results.trials.length === 0;
  return (
    <aside className="inspector" aria-label="Selected trial">
      <div className="heading">
        {trial && <h2>Trial {trial.number}</h2>}
        {trial && (
          <button
            type="button"
            className="button square quiet deselect"
            onClick={deselect}
            aria-label="Deselect trial"
            title="Deselect trial (Esc)"
          >
            <Icon name="close" />
          </button>
        )}
        {trial && <Outcome trial={trial} />}
        {!isOpen && trial && <Explore trial={trial} onGo={onGo} />}
        <button
          type="button"
          className="button square quiet"
          ref={toggle}
          onClick={onToggle}
          aria-expanded={isOpen}
          aria-label="Trial details"
          title={isOpen ? "Hide the trial's details" : "Show the trial's details"}
        >
          <Icon name="panel" />
        </button>
      </div>
      {isOpen && trial && isExcluded && <p className="note">Does not match the filter.</p>}
      {isOpen && trial && (
        <Details level={level} trial={trial} rerun={rerun} onSelect={onSelect} onGo={onGo} />
      )}
      {isOpen && !trial && (
        <p className="notice">
          {isEmpty
            ? "No trial of this study is recorded yet."
            : "Select a trial in the figure or the table to see what it measured."}
        </p>
      )}
    </aside>
  );
}

/** The way to the settings tried for `trial`, if there are any. */
function Explore({ trial: { inner }, onGo }: { trial: Trial; onGo: Props["onGo"] }) {
  if (inner === null) return null;
  const label = `See the ${count(inner.trials.length, "setting")} tried`;
  return (
    <button
      type="button"
      className="button explore"
      aria-label={label}
      title={label}
      onClick={() => onGo(inner.id, null)}
    >
      <Icon name="enter" />
      <span>{label}</span>
    </button>
  );
}

function Details(props: Pick<Props, "level" | "rerun" | "onSelect" | "onGo"> & { trial: Trial }) {
  const { level, trial, rerun, onSelect, onGo } = props;
  const { results } = level;
  const [isExact, setExact] = useState(false);
  const tuned = tuning(results, trial);
  const others = new Set(trial.others.map(({ label }) => label));
  /** Why the trial has no value to judge at `label`. */
  const missing = (label: string) => (others.has(label) ? "measured, not judged" : "not measured");
  const troubled = trial.tasks.filter((task) => !["done", "valid"].includes(task.status));
  return (
    <>
      {trial.message && <p className="message">{trial.message}</p>}
      <Role level={level} trial={trial} isExact={isExact} onSelect={onSelect} />

      {trial.confirmed && <Confirmation trial={trial} level={level} />}

      {results.objectives.length > 0 && (
        <Section
          title={trial.confirmed ? "Objectives, in the search" : "Objectives"}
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
                value={
                  held ? number(held.value, held.unit, held.uncertainty) : missing(objective.label)
                }
                missing={!held}
              >
                {held && noteOf(held, isExact)}
              </Row>
            );
          })}
        </Section>
      )}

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

      {tuned && (
        <Section title="Settings tried">
          <p className="note">{tuned}</p>
          <Searched trial={trial} isExact={isExact} />
          <Explore trial={trial} onGo={onGo} />
        </Section>
      )}

      {trial.limits.length > 0 && (
        <Section title="Constraints" className="limits">
          {trial.limits.map((limit) => (
            <Row
              key={`${limit.called} ${limit.bound}`}
              name={`${limit.called} ${limit.bound === "max" ? "≤" : "≥"} ${number(limit.limit, limit.unit)}`}
              value={limit.satisfied === null ? "not judged" : limit.satisfied ? "met" : "violated"}
              missing={limit.satisfied === null}
              bad={limit.satisfied === false}
            >
              {limit.value === null
                ? missing(limit.label)
                : `measured ${number(limit.value, limit.unit, limit.uncertainty)}`}
            </Row>
          ))}
        </Section>
      )}

      {trial.others.length > 0 && results.objectives.length === 0 && (
        <Section title="Measured">
          {trial.others.map((each) => (
            <Row
              key={each.label}
              name={each.called}
              hint={each.label}
              value={number(each.value, each.unit, each.uncertainty)}
            >
              {saidOf(each, isExact)}
            </Row>
          ))}
        </Section>
      )}

      {trial.others.length > 0 && results.objectives.length > 0 && (
        <section className="fold">
          <details>
            <summary>
              <h3>Also measured</h3> <span>{trial.others.length}</span>
            </summary>
            {trial.others.map((each) => (
              <Row
                key={each.label}
                name={each.called}
                hint={each.label}
                value={number(each.value, each.unit, each.uncertainty)}
              >
                {saidOf(each, isExact)}
              </Row>
            ))}
          </details>
        </section>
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

      {trial.record && rerun && <RunAgain level={level} trial={trial} rerun={rerun} />}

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

/** What the trial `trial` selected of its inner study measured there, where the search compared it with
 * the others: a measurement of that trial, not of `trial`. */
function Searched({ trial, isExact }: { trial: Trial; isExact: boolean }) {
  const { inner, selected } = trial;
  const found = inner && trialOf(inner, selected);
  if (!found) return null;
  return inner.objectives.map(({ label, called }) => {
    const held = found.objectives.get(label);
    return (
      held && (
        <Row
          key={label}
          name={`${called}, when chosen`}
          hint={`${label}, of trial ${found.number} of the settings tried`}
          value={number(held.value, held.unit, held.uncertainty)}
        >
          {noteOf(held, isExact)}
        </Row>
      )
    );
  });
}

/** What a trial of an inner study is to the trial above: the one the optimization selected, whatever
 * the reader looks at, and what that trial then measured itself. */
function Role(props: Pick<Props, "level" | "onSelect"> & { trial: Trial; isExact: boolean }) {
  const { level, trial, isExact, onSelect } = props;
  const role = roleOf(level, trial);
  if (role === null || level.above === null) return null;
  const { results } = level;
  const { trial: tuned } = level.above;
  const { selected } = tuned;
  const isUsed = selected?.[1] === trial.number;
  return (
    <div className="role" data-used={isUsed}>
      <p>{role}</p>
      {selected && !isUsed && (
        <button type="button" className="button" onClick={() => onSelect(selected)}>
          Show trial {selected[1]}
        </button>
      )}
      {isUsed &&
        results.objectives.map(({ label, called }) => {
          const held = tuned.objectives.get(label);
          return (
            held && (
              <Row
                key={label}
                name={`${called}, on independent events`}
                hint={`${label}, of trial ${tuned.number}, which uses these settings`}
                value={number(held.value, held.unit, held.uncertainty)}
              >
                {noteOf(held, isExact)}
              </Row>
            )
          );
        })}
    </div>
  );
}

/** The candidate measured again on new events, first: what it is, beside what the search saw. No
 * verdict on a constraint, only how far the value is from it in units of its uncertainty. */
function Confirmation({ trial, level }: { trial: Trial; level: Level }) {
  const again = trial.confirmed;
  if (again === null) return null;
  return (
    <Section title={`On new events, round ${again.round}`}>
      <p className="note">
        Measured again after the search, on events that did not select it.
        {again.outcome !== "complete" &&
          ` It ended ${again.outcome}${again.message ? `: ${again.message}` : "."}`}
      </p>
      {level.results.objectives.map((objective) => {
        const held = again.objectives.get(objective.label);
        const then = trial.objectives.get(objective.label);
        return (
          <Row
            key={objective.label}
            name={objective.called}
            hint={`${objective.label}, to ${objective.direction}`}
            value={held ? number(held.value, held.unit, held.uncertainty) : "not measured"}
            missing={!held}
          >
            {then && `in the search ${number(then.value, then.unit, then.uncertainty)}`}
          </Row>
        );
      })}
      {again.limits.map((limit) => {
        const sigmas =
          limit.margin !== null && limit.uncertainty ? limit.margin / limit.uncertainty : null;
        return (
          <Row
            key={`${limit.called} ${limit.bound}`}
            name={`${limit.called} ${limit.bound === "max" ? "≤" : "≥"} ${number(limit.limit, limit.unit)}`}
            value={
              limit.value === null
                ? "not measured"
                : number(limit.value, limit.unit, limit.uncertainty)
            }
            missing={limit.value === null}
          >
            {sigmas !== null &&
              `${Math.abs(sigmas).toFixed(1)} σ ${sigmas > 0 ? "beyond" : "within"} the limit`}
          </Row>
        );
      })}
    </Section>
  );
}

/** What is said under a measured value: every digit of it if asked, and always that it has no
 * uncertainty. */
function noteOf({ value, uncertainty }: ObjectiveValue, isExact: boolean): string | null {
  if (uncertainty === null)
    return isExact ? `${value}, no uncertainty recorded` : "no uncertainty recorded";
  return isExact ? `${value} ± ${uncertainty}` : null;
}

/** What is said under what no objective or limit judges, if there is anything to say. */
function saidOf(each: Measurement, isExact: boolean): ReactNode {
  const words = [
    each.about,
    each.status !== "valid" && `the measurement is marked ${each.status}`,
  ].filter(Boolean);
  if (words.length === 0 && !isExact) return null;
  return (
    <>
      {words.join("; ")}
      {isExact && <span className="exact">{noteOf(each, true)}</span>}
    </>
  );
}

/** Whether the value of `parameter` is shown with fewer digits than it was recorded with. */
function isRounded(parameter: Parameter, value: Scalar): boolean {
  return (
    parameterText(parameter, value) !== parameterText({ ...parameter, isCategorical: true }, value)
  );
}

function Section(props: {
  title: string;
  className?: string;
  action?: ReactNode;
  children: ReactNode;
}) {
  const { title, className, action, children } = props;
  return (
    <section className={className}>
      <header>
        <h3 tabIndex={className ? -1 : undefined}>{title}</h3>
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
