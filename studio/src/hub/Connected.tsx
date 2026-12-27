// What an entry of the Hub is used in and made of, as links to the others.

import type { ReactNode } from "react";
import { listed } from "../catalog/words";
import { count } from "../results/format";
import {
  includedIn,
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
import type { Entry, Evaluator, Hub, Problem, SampleFile, Study } from "./read";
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

const titleOf = ({ key, entry }: Named<Entry>) => entry?.title ?? key;

const throughText = (through: Named<SampleFile>[]) =>
  through.length === 0 ? [] : [`through ${listed(through.map(titleOf))}`];

const StudyRows = ({ uses }: { uses: StudyUse[] }) =>
  uses.map(({ study, runs }) => (
    <Row key={study.key} of={{ key: study.key, entry: study }} says={[runs.join(", ")]} />
  ));

/** The problems that use samples or an evaluator, with their studies. */
export function UsedIn(props: {
  hub: Hub;
  entry: SampleFile | Evaluator;
  /** Whether it stands on the page of the entry, which also says how to use it. */
  isOnPage?: boolean;
}) {
  const { hub, entry, isOnPage = true } = props;
  const { problems, samples } = usesOf(hub, entry.key);
  return (
    <>
      {problems.length === 0 && (
        <p className="hub-hint">
          No problem in the Hub uses {entry.kind === "samples" ? "them" : "it"} yet.
          {isOnPage && (
            <>
              {" "}
              <em>Use it</em> shows what to write.
            </>
          )}
        </p>
      )}
      {problems.length + samples.length > 0 && (
        <List>
          {problems.map(({ problem, through, studies }) => (
            <Row
              key={problem.key}
              of={{ key: problem.key, entry: problem }}
              says={throughText(through)}
            >
              {studies.length > 0 && (
                <List>
                  <StudyRows uses={studies} />
                </List>
              )}
            </Row>
          ))}
          {samples.map((file) => (
            <Row key={file.key} of={{ key: file.key, entry: file }} says={["includes these"]} />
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
        <Row key={each.key} of={each} says={throughText(each.through)} />
      ))}
      {parts.evaluators.map((each) => (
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
          <Unlinked name={implementation} says="Evaluator, not from the Hub" />
        </li>
      ))}
    </>
  );
}

const isEmpty = ({ samples, evaluators, others }: Parts) =>
  samples.length + evaluators.length + others.length === 0;

/** The samples and evaluators of a problem. */
export function MadeOfProblem({ hub, problem }: { hub: Hub; problem: Problem }) {
  return (
    <List>
      <PartRows parts={partsOf(hub, problem.key)} />
    </List>
  );
}

/** The problems of a study, each with its samples and evaluators. */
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

/** The sample files that a sample file includes. */
export const Included = ({ hub, file }: { hub: Hub; file: SampleFile }) => (
  <List>
    {includedIn(hub, file).map((of) => (
      <Row key={of.key} of={of} />
    ))}
  </List>
);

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
  const { problems, samples, studies } = usesOf(hub, entry.key);
  const said = [
    ...(problems.length > 0 ? [count(problems.length, "problem")] : []),
    ...(studies.length > 0 ? [count(studies.length, "study", "studies")] : []),
    ...(problems.length === 0 && samples.length > 0 ? [count(samples.length, "sample file")] : []),
  ];
  return said.length === 0 ? "Not used in a problem yet" : `Used in ${said.join(", ")}`;
}
