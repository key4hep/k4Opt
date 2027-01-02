// What an entry of the Hub is used in and made of, as links to the others.

import type { ReactNode } from "react";
import { listed } from "../catalog/words";
import { count } from "../results/format";
import {
  type Named,
  type Parts,
  partsOf,
  problemsNamed,
  type StudyUse,
  studiesOf,
  usesOf,
} from "./connections";
import { linkToHub } from "./link";
import { Sign } from "./parts";
import type { Entry, Hub, Measurement, Problem, Samples, Study } from "./read";
import { KINDS } from "./words";

/** A link to an entry, with what it has to do with the page, and below it those it leads on to. An
 * entry the Hub does not hold is named without a link. */
function Row({
  of,
  says = [],
  children,
}: {
  of: Named<Entry>;
  says?: string[];
  children?: ReactNode;
}) {
  const { key, entry } = of;
  return (
    <li>
      {entry ? (
        <a href={linkToHub({ key })} data-key={key}>
          <Sign entry={entry} size={16} />
          <span>
            <strong>{entry.title}</strong>
            <span>{[KINDS[entry.kind].one, ...says].join(" · ")}</span>
          </span>
        </a>
      ) : (
        <Unlinked name={key} says={["Not in the Hub", ...says].join(" · ")} />
      )}
      {children}
    </li>
  );
}

const Unlinked = ({ name, says }: { name: string; says: string }) => (
  <p className="hub-unlinked">
    <code>{name}</code>
    <span>{says}</span>
  </p>
);

const List = ({ children }: { children: ReactNode }) => <ul className="hub-links">{children}</ul>;

const StudyRows = ({ uses }: { uses: StudyUse[] }) =>
  uses.map(({ study, runs }) => (
    <Row key={study.key} of={{ key: study.key, entry: study }} says={[runs.join(", ")]} />
  ));

/** The problems that use samples or a measurement, with their studies. */
export function UsedIn({ hub, entry }: { hub: Hub; entry: Samples | Measurement }) {
  const { problems } = usesOf(hub, entry.key);
  return (
    <>
      {problems.length === 0 && (
        <p className="hub-hint">
          No problem in the Hub uses it yet. <em>Use it</em> shows what to write.
        </p>
      )}
      {problems.length > 0 && (
        <List>
          {problems.map(({ problem, physics, studies }) => (
            <Row key={problem.key} of={{ key: problem.key, entry: problem }} says={physics}>
              {studies.length > 0 && (
                <List>
                  <StudyRows uses={studies} />
                </List>
              )}
            </Row>
          ))}
        </List>
      )}
    </>
  );
}

/** The studies of a problem. */
export function StudiedIn({ hub, problem }: { hub: Hub; problem: Problem }) {
  const uses = studiesOf(hub, problem.key);
  if (uses.length === 0) return <p className="hub-hint">No study in the Hub uses it yet.</p>;
  return (
    <List>
      <StudyRows uses={uses} />
    </List>
  );
}

function PartRows({ parts }: { parts: Parts }) {
  return (
    <>
      {parts.samples.map((each) => (
        <Row
          key={each.key}
          of={each}
          says={[...(each.entry ? [each.entry.about] : []), ...each.physics]}
        />
      ))}
      {parts.measurements.map((each) => (
        <Row
          key={each.key}
          of={each}
          says={[
            ...(each.bindings.length > 1 ? [`as ${listed(each.bindings)}`] : []),
            ...(each.reads.length > 0 ? [`reads ${listed(each.reads)}`] : []),
          ]}
        />
      ))}
      {parts.others.map((implementation) => (
        <li key={implementation}>
          <Unlinked name={implementation} says="Measurement, not from the Hub" />
        </li>
      ))}
    </>
  );
}

const isEmpty = ({ samples, measurements, others }: Parts) =>
  samples.length + measurements.length + others.length === 0;

/** The samples and measurements of a problem. */
export function MadeOfProblem({ hub, problem }: { hub: Hub; problem: Problem }) {
  return (
    <List>
      <PartRows parts={partsOf(hub, problem.key)} />
    </List>
  );
}

/** The problems of a study, each with its samples and measurements. */
export function MadeOfProblems({ hub, study }: { hub: Hub; study: Study }) {
  const problems = problemsNamed(hub, study);
  if (problems.length === 0)
    return <p className="hub-hint">The Hub does not say which problem it studies.</p>;
  return (
    <List>
      {problems.map((of) => {
        const runs = study.configurations.filter(({ problem }) => problem === of.key);
        const parts = partsOf(hub, of.key);
        return (
          <Row key={of.key} of={of} says={[runs.map(({ name }) => name).join(", ")]}>
            {!isEmpty(parts) && (
              <List>
                <PartRows parts={parts} />
              </List>
            )}
          </Row>
        );
      })}
    </List>
  );
}

/** `Used in 1 problem, 2 studies`: what the section on it holds. */
export function connectedText(hub: Hub, entry: Entry): string {
  if (entry.kind === "study")
    return `Made of ${count(problemsNamed(hub, entry).length, "problem")}`;
  if (entry.kind === "problem") {
    const studies = studiesOf(hub, entry.key);
    return studies.length === 0
      ? "Not studied yet"
      : `Studied in ${count(studies.length, "study", "studies")}`;
  }
  const { problems, studies } = usesOf(hub, entry.key);
  const said = [
    ...(problems.length > 0 ? [count(problems.length, "problem")] : []),
    ...(studies.length > 0 ? [count(studies.length, "study", "studies")] : []),
  ];
  return said.length === 0 ? "Not used in a problem yet" : `Used in ${said.join(", ")}`;
}
