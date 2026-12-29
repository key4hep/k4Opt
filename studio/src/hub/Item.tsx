import {
  Fragment,
  type MouseEvent,
  type ReactNode,
  type RefObject,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { symbolOf } from "../catalog/particles";
import { writeAsked } from "../catalog/search";
import { listed } from "../catalog/words";
import { tokensOf, wordsOf } from "../code";
import { Tokens } from "../components/Colored";
import { CopyText } from "../components/CopyText";
import { Icon } from "../components/Icon";
import type { Theme } from "../figure/figure";
import { follow, isPlain } from "../links";
import { Detector } from "../map/Detector";
import { modelOf } from "../map/detectors";
import { GeometrySettings, isExplained } from "../map/GeometrySettings";
import { mapOfPlan, type Plan } from "../map/model";
import { StudyMap } from "../map/StudyMap";
import { count } from "../results/format";
import { connectedText, MadeOfProblem, MadeOfProblems, StudiedIn, UsedIn } from "./Connected";
import { usesOf } from "./connections";
import { type ListLink, linkToHub } from "./link";
import { DetectorLabel, Prose, Sign } from "./parts";
import { linksOf, type Place, usePlace } from "./place";
import {
  type Configuration,
  type Described,
  type Entry,
  type Evaluator,
  type GunSetting,
  type Hub,
  type Problem,
  type Samples,
  type Study,
  sourceOf,
} from "./read";
import { useScheme } from "./scheme";
import { usageOf } from "./usage";
import {
  defaultText,
  detectorOf,
  eventsText,
  firstSentence,
  KINDS,
  metricName,
  parameterName,
  problemsOf,
  reachText,
  unitText,
  valueText,
} from "./words";

interface Props {
  hub: Hub;
  entry: Entry;
  theme: Theme;
  /** The address of the list as it was left. */
  list: string;
  onList: () => void;
  /** Keep how far the reader scrolled. */
  onPlace: (place: Place) => void;
  /** Go to an address of Studio. */
  onGo: (search: string) => void;
}

/** The page of one entry of the Hub. */
export function Item({ hub, entry, theme, list, onList, onPlace, onGo }: Props) {
  const onMove = (to: ListLink) => onGo(linkToHub(to));
  const [scheme] = useScheme();
  const title = useRef<HTMLHeadingElement>(null);
  const run = useRef<string | null>(null);
  const left = usePlace(
    onPlace,
    useCallback(() => ({ run: run.current }), []),
  );
  run.current ??= left.run ?? null;
  // back at the link that led away, or else at the start
  useEffect(() => {
    const link = left.link === undefined ? undefined : linksOf()[left.link];
    (link ?? title.current)?.focus({ preventScroll: true });
  }, [left]);
  const open = (event: MouseEvent) => {
    const link = (event.target as Element).closest<HTMLElement>("a[data-key]");
    if (link?.dataset.key === undefined || !isPlain(event)) return;
    const { key } = link.dataset;
    follow(event, () => onGo(linkToHub({ key })));
  };
  // the map of an entry shows its detector already
  const geometry =
    entry.kind === "problem" && entry.map === null
      ? entry.geometry
      : entry.kind === "study" && entry.configurations.every(({ map }) => map === null)
        ? (problemsOf(hub, entry)[0]?.geometry ?? null)
        : null;
  return (
    // biome-ignore lint/a11y/useKeyWithClickEvents: and Enter on a link is a click
    <main className="hub hub-item" data-scheme={scheme} data-kind={entry.kind} onClick={open}>
      <nav className="hub-path" aria-label="Where this is">
        <a
          href={list}
          onClick={(event) => {
            if (isPlain(event)) follow(event, onList);
          }}
        >
          Hub
        </a>
        <Icon name="next" />
        <a
          href={linkToHub({ query: "", kind: entry.kind })}
          onClick={(event) => {
            if (isPlain(event)) follow(event, () => onMove({ query: "", kind: entry.kind }));
          }}
        >
          {KINDS[entry.kind].many}
        </a>
      </nav>
      <div className="hub-head" data-has-detector={geometry !== null}>
        <header>
          <div className="hub-title">
            <Sign entry={entry} size={24} />
            <h1 ref={title} tabIndex={-1}>
              {entry.title}
            </h1>
          </div>
          <ToConnections hub={hub} entry={entry} onGo={onGo} />
          <Lead hub={hub} entry={entry} onGo={onGo} />
          {entry.kind === "problem" && <Varies problem={entry} />}
        </header>
        {geometry !== null && <Nominal key={geometry} geometry={geometry} />}
      </div>
      {entry.kind === "evaluator" && (
        <EvaluatorPage hub={hub} evaluator={entry} theme={theme} onGo={onGo} />
      )}
      {entry.kind === "problem" && (
        <ProblemPage hub={hub} problem={entry} theme={theme} onGo={onGo} />
      )}
      {entry.kind === "samples" && <SamplesPage hub={hub} samples={entry} />}
      {entry.kind === "study" && <StudyPage hub={hub} study={entry} theme={theme} run={run} />}
    </main>
  );
}

/** The detector as k4geo has it, to turn; its name where it cannot be shown. */
function Nominal({ geometry }: { geometry: string }) {
  const detector = detectorOf(geometry);
  const load = modelOf(geometry);
  const name = detector?.model ?? geometry;
  const plain = (
    <div className="picture">
      <span>{name}</span>
    </div>
  );
  return (
    <figure className="hub-detector">
      {load ? (
        <Detector load={load} title={name} delay={0}>
          {plain}
        </Detector>
      ) : (
        plain
      )}
      <figcaption>
        {detector && <DetectorLabel of={detector} />}
        <span>Nominal geometry</span>
      </figcaption>
    </figure>
  );
}

function Lead(props: { hub: Hub; entry: Entry; onGo: (search: string) => void }) {
  const { hub, entry, onGo } = props;
  switch (entry.kind) {
    case "evaluator":
      return (
        <>
          {entry.summary !== null && (
            <p className="hub-lead">
              <Prose text={entry.summary} isInline />
            </p>
          )}
          <Facts>
            <Named name="Implementation">
              <CodeToCopy text={entry.key} name="the implementation" />
            </Named>
            <Named name="Source">
              <Source hub={hub} file={entry.file} />
            </Named>
            {entry.page !== null && (
              <Named name="Description">
                <Source hub={hub} file={entry.page} />
              </Named>
            )}
          </Facts>
        </>
      );
    case "study":
      return (
        <>
          {entry.question !== null && (
            <p className="hub-lead">
              <Prose text={entry.question} isInline />
            </p>
          )}
          <Facts>
            {entry.status !== null && (
              <Named name="Status" isWide>
                <span>
                  <Prose text={sentence(entry.status)} isInline />
                </span>
              </Named>
            )}
            {entry.authors.length > 0 && <Named name="By">{listed(entry.authors)}</Named>}
            <Named name="README">
              <a href={sourceOf(hub, `${entry.key}/README.md`)} target="_blank" rel="noreferrer">
                Method and checks
              </a>
            </Named>
            <PublishedResults
              names={problemsOf(hub, entry).flatMap(({ name }) => name ?? [])}
              onGo={onGo}
            />
          </Facts>
        </>
      );
    case "problem":
      return (
        <Facts>
          {entry.name !== null && (
            <Named name="Name">
              <code>{entry.name}</code>
            </Named>
          )}
          <Named name="Source">
            <Source hub={hub} file={entry.key} />
          </Named>
        </Facts>
      );
    case "samples":
      return <p className="hub-lead">{entry.about}</p>;
  }
}

/** Leads from a study to the published ones of the problems it is about, by their `names`. */
function PublishedResults({ names, onGo }: { names: string[]; onGo: (search: string) => void }) {
  if (names.length === 0) return null;
  const to = resultsWith("problem", names);
  return (
    <Named name="Results">
      <a
        href={to}
        title="Published studies of the same problem, by its name. Their code may differ."
        onClick={(event) => {
          if (isPlain(event)) follow(event, () => onGo(to));
        }}
      >
        Published studies
      </a>
    </Named>
  );
}

/** The address of the published studies that say they used one of `names`. */
const resultsWith = (facet: "evaluator" | "problem", names: string[]) =>
  writeAsked({ query: "", chosen: { [facet]: names }, sort: null, as: "table" });

/** `text` as code, with a button that copies it. */
function CodeToCopy({ text, name }: { text: string; name: string }) {
  const code = useRef<HTMLElement>(null);
  return (
    <>
      <code ref={code}>{text}</code>
      <CopyText text={text} name={name} source={code} />
    </>
  );
}

const sentence = (text: string) =>
  text.charAt(0).toUpperCase() + text.slice(1) + (/[.!?]$/.test(text) ? "" : ".");

const Facts = ({ children }: { children: ReactNode }) => <dl className="hub-named">{children}</dl>;

function Named(props: { name: string; isWide?: boolean; children: ReactNode }) {
  return (
    <div data-wide={props.isWide}>
      <dt>{props.name}</dt>
      <dd>{props.children}</dd>
    </div>
  );
}

function Source({ hub, file }: { hub: Hub; file: string }) {
  return (
    <a href={sourceOf(hub, file)} target="_blank" rel="noreferrer" title={file}>
      {file.split("/").at(-1)}
    </a>
  );
}

function Section(props: { title: string; about?: ReactNode; id?: string; children: ReactNode }) {
  return (
    <section className="hub-section">
      <h2 id={props.id} tabIndex={props.id === undefined ? undefined : -1}>
        {props.title}
      </h2>
      {props.about && <p className="hub-hint">{props.about}</p>}
      {props.children}
    </section>
  );
}

const CONNECTIONS = "connections";

/** Says how the entry is connected, and leads to the section on it. */
function ToConnections(props: { hub: Hub; entry: Entry; onGo: (search: string) => void }) {
  const { hub, entry, onGo } = props;
  const map = linkToHub({ view: "map", focus: entry.key, kind: null });
  // no link to #connections: a step of the history is another page of the Hub
  const go = () => {
    const section = document.getElementById(CONNECTIONS);
    section?.focus({ preventScroll: true });
    section?.scrollIntoView();
  };
  return (
    <p className="hub-jumps">
      <button type="button" className="hub-jump" onClick={go}>
        {connectedText(hub, entry)}
      </button>
      <a
        className="hub-jump"
        href={map}
        onClick={(event) => {
          if (isPlain(event)) follow(event, () => onGo(map));
        }}
      >
        Show on the map
      </a>
    </p>
  );
}

// ------------------------------------------------------------------------------------- evaluators

function EvaluatorPage(props: {
  hub: Hub;
  evaluator: Evaluator;
  theme: Theme;
  onGo: (search: string) => void;
}) {
  const { hub, evaluator, theme, onGo } = props;
  const others = hub.evaluators.filter((each) => each !== evaluator);
  const names = new Map(others.map(({ name, key }) => [name, key]));
  return (
    <>
      <Labels hub={hub} evaluator={evaluator} onList={(to) => onGo(linkToHub(to))} />
      {evaluator.map && (
        <Section title="How it works">
          <PlanMap plan={evaluator.map} theme={theme} />
        </Section>
      )}
      <div className="hub-columns">
        <div>
          {evaluator.applies !== null && (
            <div className="hub-folds">
              <Fold title="Applicability">
                <Prose text={evaluator.applies} names={names} />
              </Fold>
            </div>
          )}
          <Section title="Use it">
            <Usage hub={hub} evaluator={evaluator} />
          </Section>
          <Section title="Metrics">
            <Metrics hub={hub} evaluator={evaluator} />
          </Section>
          <div className="hub-folds">
            {evaluator.settings.length > 0 && <Settings evaluator={evaluator} />}
            <Texts title="Diagnostics" held={evaluator.diagnostics} />
            <Texts title="Output files" held={evaluator.artifacts} />
            <SourceCode
              hub={hub}
              file={evaluator.file}
              parts={evaluator.helpers}
              partsAre="Helper code it imports"
              importedBy={(part) =>
                hub.evaluators.filter((each) => each !== evaluator && each.helpers.includes(part))
              }
            />
          </div>
        </div>
        <aside>
          <Section title="Used in" id={CONNECTIONS}>
            <UsedIn hub={hub} entry={evaluator} />
          </Section>
          <Results
            facet="evaluator"
            name={evaluator.class}
            isUnused={usesOf(hub, evaluator.key).problems.length === 0}
            onGo={onGo}
          />
        </aside>
      </div>
    </>
  );
}

/** Leads to the published studies that say they used `name`. */
function Results(props: {
  facet: "evaluator" | "problem";
  name: string;
  /** Whether no problem of the Hub uses it now. */
  isUnused?: boolean;
  onGo: (search: string) => void;
}) {
  const { facet, name, isUnused = false, onGo } = props;
  const to = resultsWith(facet, [name]);
  return (
    <Section title="Results">
      <a
        className="hub-more"
        href={to}
        onClick={(event) => {
          if (isPlain(event)) follow(event, () => onGo(to));
        }}
      >
        Published studies with this {facet === "evaluator" ? "class" : "name"}
        <Icon name="next" />
      </a>
      <p className="hub-hint">
        {isUnused
          ? "They come from an earlier or another problem: none in the Hub uses it now."
          : "Their code may differ."}
      </p>
    </Section>
  );
}

/** What an evaluator is for, as k4OptHub labels it: each label finds the others with it. */
function Labels(props: { hub: Hub; evaluator: Evaluator; onList: (to: ListLink) => void }) {
  const { hub, evaluator, onList } = props;
  if (evaluator.labels.length === 0) return null;
  return (
    <dl className="hub-labels">
      {evaluator.labels.map(({ group, labels }) => (
        <div key={group} data-tone={hub.groups.indexOf(group) % 4}>
          <dt>{group}</dt>
          <dd>
            {labels.map((label) => {
              const to: ListLink = { query: label, kind: "evaluator" };
              return (
                <a
                  key={label}
                  className="hub-label"
                  href={linkToHub(to)}
                  title={`Evaluators for “${label}”`}
                  onClick={(event) => {
                    if (isPlain(event)) follow(event, () => onList(to));
                  }}
                >
                  {label}
                </a>
              );
            })}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function Fold({ title, n, children }: { title: string; n?: number | string; children: ReactNode }) {
  return (
    <details className="hub-fold">
      <summary>
        {title} {n !== undefined && <span>{n}</span>}
      </summary>
      {children}
    </details>
  );
}

/** What a problem writes to use `evaluator`, and what goes in the blanks. */
function Usage({ hub, evaluator }: { hub: Hub; evaluator: Evaluator }) {
  const code = useRef<HTMLElement>(null);
  const { text, blanks, reads } = usageOf(hub, evaluator);
  return (
    <>
      {reads.map((each) => (
        <p key={each.key} className="hub-first">
          It works on the results of{" "}
          <a href={linkToHub({ key: each.key })} data-key={each.key}>
            {each.title}
          </a>
          : add that one to your problem too.
        </p>
      ))}
      <div className="hub-code">
        <header>
          <span>
            In a problem file of k4OptHub, under <code>evaluators:</code>
          </span>
          <CopyText isMain text={text} label="Copy" name="The YAML" source={code} />
        </header>
        <Code ref={code} text={text} />
      </div>
      {blanks.length > 0 && (
        <table className="hub-table hub-blanks">
          <thead>
            <tr>
              <th>Fill in</th>
              <th>With</th>
              <th>Type</th>
            </tr>
          </thead>
          <tbody>
            {blanks.map(({ key, name, about, type, holds }) => (
              <tr key={key}>
                <td>
                  <code>{name}</code>
                </td>
                <td>{about}</td>
                <td>
                  {type} {holds !== null && <code>{holds}</code>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

/** What the evaluator names, each with its words, folded; nothing if there is none. */
function Texts({ title, held }: { title: string; held: Described[] }) {
  if (held.length === 0) return null;
  return (
    <Fold title={title} n={held.length}>
      {held.map(({ name, about }) => (
        <p key={name}>
          <strong>{name}</strong>
          {about && `: ${about}`}
        </p>
      ))}
    </Fold>
  );
}

function Metrics({ hub, evaluator }: { hub: Hub; evaluator: Evaluator }) {
  const { metrics } = evaluator;
  const own = new Set(metrics.map(({ name }) => name));
  // those the settings of a problem add, which differ from problem to problem
  const added = new Set(
    hub.problems
      .flatMap(({ bindings }) => bindings.filter((each) => each.evaluator === evaluator.key))
      .flatMap((binding) => binding.metrics.map(({ name }) => name))
      .filter((name) => !own.has(name)),
  );
  return (
    <>
      <ul className="hub-metrics">
        {metrics.map(({ name, unit, about }) => (
          <li key={name}>
            <div>
              <code>{name}</code>
              {about && <p>{about}</p>}
            </div>
            <span>{unitText(unit)}</span>
          </li>
        ))}
        {evaluator.metricPatterns.map(({ name, about }) => (
          <li key={name}>
            <div>
              <code>{name}</code>
              <p>{about}</p>
            </div>
          </li>
        ))}
      </ul>
      {metrics.length === 0 && !evaluator.namesMetrics && (
        <p className="hub-hint">It declares no metrics.</p>
      )}
      {evaluator.namesMetrics && (
        <p className="hub-hint">
          Its settings add further ones
          {added.size > 0 && ", such as "}
          {[...added].slice(0, 3).map((name, i) => (
            <Fragment key={name}>
              {i > 0 && ", "}
              <code>{name}</code>
            </Fragment>
          ))}
          .
        </p>
      )}
    </>
  );
}

const isEmpty = (value: string | null) => value === null || /^(null|""|\[\]|\{\})?$/.test(value);

/** What a setting is where a problem says nothing: `2 mm`, `none, in GeV` or `required`. */
function defaultOf({ required, unit, default: value }: Evaluator["settings"][number]): string {
  if (!required && !isEmpty(value)) return unit === null ? `${value}` : `${value} ${unit}`;
  return `${required ? "required" : "none"}${unit === null ? "" : `, in ${unit}`}`;
}

function Settings({ evaluator }: { evaluator: Evaluator }) {
  return (
    <details className="hub-fold">
      <summary>
        Settings <span>{evaluator.settings.length}</span>
      </summary>
      <table className="hub-table">
        <thead>
          <tr>
            <th>Setting</th>
            <th>What it is</th>
            <th>Default</th>
          </tr>
        </thead>
        <tbody>
          {evaluator.settings.map((setting) => (
            <tr key={setting.name}>
              <td>
                <code>{setting.name}</code>
              </td>
              <td>{setting.about}</td>
              <td>
                {defaultOf(setting)}
                {setting.limits !== "" && <small>{setting.limits}</small>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}

/** Code in colors; a whole file also with the numbers of its lines, which are not copied. */
function Code(props: {
  text: string;
  language?: "python" | "yaml";
  isFile?: boolean;
  ref?: React.Ref<HTMLElement>;
}) {
  const { language = "yaml", isFile = false, ref } = props;
  const text = props.text.trimEnd();
  const tokens = useMemo(() => tokensOf(text, language), [text, language]);
  return (
    // biome-ignore lint/a11y/noNoninteractiveTabindex: so that the keyboard can scroll it
    <pre className="hub-yaml" data-file={isFile || undefined} tabIndex={0}>
      {isFile && (
        <span className="hub-lines" aria-hidden="true">
          {text
            .split("\n")
            .map((_, i) => i + 1)
            .join("\n")}
        </span>
      )}
      <code ref={ref}>
        <Tokens tokens={tokens} />
      </code>
    </pre>
  );
}

// --------------------------------------------------------------------------------------- problems

function ProblemPage(props: {
  hub: Hub;
  problem: Problem;
  theme: Theme;
  onGo: (search: string) => void;
}) {
  const { hub, problem, theme, onGo } = props;
  return (
    <>
      {problem.map && <GeometryChanges plan={problem.map} />}
      {problem.map && (
        <Section title="How it works">
          <PlanMap plan={problem.map} theme={theme} />
        </Section>
      )}
      <div className="hub-columns">
        <div>
          <div className="hub-folds">
            {problem.note !== null && (
              <Fold title="Author’s notes">
                <Prose text={problem.note} />
              </Fold>
            )}
            <SourceCode
              hub={hub}
              file={problem.key}
              parts={problem.includes}
              partsAre="Files it includes"
            />
          </div>
        </div>
        <aside>
          <Section title="Studied in" id={CONNECTIONS}>
            <StudiedIn hub={hub} problem={problem} />
          </Section>
          <Section title="Made of">
            <MadeOfProblem hub={hub} problem={problem} />
          </Section>
          {problem.name !== null && <Results facet="problem" name={problem.name} onGo={onGo} />}
        </aside>
      </div>
    </>
  );
}

/** The parameters of a problem. */
function Varies({ problem }: { problem: Problem }) {
  return (
    <Section title="Parameters a study can vary">
      <table className="hub-table">
        <thead>
          <tr>
            <th>Parameter</th>
            <th>Default</th>
          </tr>
        </thead>
        <tbody>
          {problem.parameters.map((parameter) => (
            <tr key={parameter.name}>
              <td>
                {parameterName(parameter)} <code>{parameter.name}</code>
              </td>
              <td>{defaultText(parameter)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Section>
  );
}

/** What a problem changes in its detector besides its parameters. */
function GeometryChanges({ plan }: { plan: Plan }) {
  const geometry = useMemo(() => mapOfPlan(plan)?.geometry, [plan]);
  return (
    geometry &&
    isExplained(geometry) && (
      <Section title="Detector geometry">
        <GeometrySettings geometry={geometry} />
      </Section>
    )
  );
}

/** The map of a study, as beside its results, of what has not run. */
function PlanMap({ plan, theme }: { plan: Plan; theme: Theme }) {
  const model = useMemo(() => mapOfPlan(plan), [plan]);
  return model && <StudyMap model={model} theme={theme} isShown isInPage />;
}

/** The file of an entry, to read and copy, and the `parts` it is made of, which are no entries. */
function SourceCode(props: {
  hub: Hub;
  file: string;
  parts?: string[];
  partsAre?: string;
  /** The other evaluators that import a part. */
  importedBy?: (part: string) => Evaluator[];
}) {
  const { hub, file, parts = [], partsAre, importedBy = () => [] } = props;
  return (
    <Fold title="Source code" n={nameOf(file)}>
      <SourceFile hub={hub} file={file} />
      {parts.length > 0 && (
        <div className="hub-parts">
          <h3>{partsAre}</h3>
          {parts.map((part) => {
            const others = importedBy(part);
            return (
              <Fragment key={part}>
                <Fold title={nameOf(part)}>
                  <SourceFile hub={hub} file={part} />
                </Fold>
                {others.length > 0 && (
                  <p className="hub-hint">
                    {nameOf(part)} is also imported by{" "}
                    {others.map(({ key, title }, i) => (
                      <Fragment key={key}>
                        {i > 0 && ", "}
                        <a href={linkToHub({ key })} data-key={key}>
                          {title}
                        </a>
                      </Fragment>
                    ))}
                    .
                  </p>
                )}
              </Fragment>
            );
          })}
        </div>
      )}
    </Fold>
  );
}

const nameOf = (file: string) => file.slice(file.lastIndexOf("/") + 1);

function SourceFile({ hub, file }: { hub: Hub; file: string }) {
  const code = useRef<HTMLElement>(null);
  const text = hub.texts.get(file) ?? "";
  return (
    <div className="hub-code">
      <header>
        <a href={sourceOf(hub, file)} target="_blank" rel="noreferrer">
          {file}
        </a>
        <CopyText text={text} label="Copy" name="The file" source={code} />
      </header>
      <Code ref={code} isFile text={text} language={file.endsWith(".py") ? "python" : "yaml"} />
    </div>
  );
}

// ---------------------------------------------------------------------------------------- studies

function StudyPage(props: {
  hub: Hub;
  study: Study;
  theme: Theme;
  /** The run whose map the reader chose. */
  run: RefObject<string | null>;
}) {
  const { hub, study, theme, run } = props;
  const mapped = study.configurations.filter(({ map }) => map !== null);
  const [name, setName] = useState(run.current);
  const shown =
    mapped.find((each) => each.name === name) ??
    mapped.find(({ optimizes }) => optimizes) ??
    mapped[0];
  return (
    <>
      {shown?.map && (
        <Section title="How it works">
          {mapped.length > 1 && (
            <fieldset className="views hub-which" aria-label="Which run">
              {mapped.map((each) => (
                <button
                  key={each.name}
                  type="button"
                  aria-pressed={each === shown}
                  onClick={() => {
                    run.current = each.name;
                    setName(each.name);
                  }}
                >
                  {each.name}
                </button>
              ))}
            </fieldset>
          )}
          <PlanMap key={shown.name} plan={shown.map} theme={theme} />
        </Section>
      )}
      <Section
        title="Run it"
        about={
          <>
            <a
              href="https://key4hep.github.io/k4Opt/hub/run-a-study/"
              target="_blank"
              rel="noreferrer"
            >
              In a k4OptHub checkout
            </a>
            . Add --workers N for N tasks at once; each needs its own memory.
          </>
        }
      >
        <div className="hub-ways">
          {study.configurations.map((configuration) => (
            <Way key={configuration.name} hub={hub} configuration={configuration} />
          ))}
        </div>
      </Section>
      <Section title="Made of" id={CONNECTIONS}>
        <MadeOfProblems hub={hub} study={study} />
      </Section>
    </>
  );
}

function Way({ hub, configuration }: { hub: Hub; configuration: Configuration }) {
  const problem = hub.problems.find(({ key }) => key === configuration.problem);
  const parameters = new Map(problem?.parameters.map((each) => [each.name, each]));
  const nameOf = (name: string) => {
    const parameter = parameters.get(name);
    return parameter ? parameterName(parameter) : metricName(name);
  };
  const [level, ...inner] = configuration.levels;
  const [explain, run] = configuration.commands;
  return (
    <article className="hub-way">
      <header>
        <h3>{configuration.name}</h3>
        <span>
          {configuration.optimizes === null
            ? ""
            : !configuration.optimizes
              ? "one design"
              : level?.trials != null
                ? count(level.trials, "design")
                : "a search"}
        </span>
      </header>
      {configuration.description !== null && <p>{firstSentence(configuration.description)}</p>}
      <dl>
        {configuration.levels.flatMap(({ searches }, depth) =>
          searches.map((reach) => (
            <div key={reach.parameter}>
              <dt>
                {nameOf(reach.parameter)}
                {depth > 0 && ", tuned for each"}
              </dt>
              <dd>{reachText(reach, parameters.get(reach.parameter)?.unit ?? null)}</dd>
            </div>
          )),
        )}
        {[...configuration.fixed].map(([name, value]) => (
          <div key={name}>
            <dt>{nameOf(name)}</dt>
            <dd>{valueText(value, parameters.get(name)?.unit ?? null)}</dd>
          </div>
        ))}
        {configuration.optimizes === false &&
          problem?.parameters
            .filter(({ name }) => !configuration.fixed.has(name))
            .map((parameter) => (
              <div key={parameter.name}>
                <dt>{parameterName(parameter)}</dt>
                <dd>{defaultText(parameter)}, the default</dd>
              </div>
            ))}
        {configuration.events.size > 0 && (
          <div>
            <dt>Events</dt>
            <dd>{eventsText(configuration.events)}</dd>
          </div>
        )}
        {level?.strategy != null && (
          <div>
            <dt>Search</dt>
            <dd>
              {[level, ...inner]
                .map(({ strategy }) =>
                  (strategy ?? "")
                    .replace(/^.*:/, "")
                    .replace(/^[a-z]/, (first) => first.toUpperCase()),
                )
                .join(", then ")}
            </dd>
          </div>
        )}
      </dl>
      {run !== undefined && <Command text={run} />}
      <Fold title={configuration.note === null ? "Details" : "Notes and details"}>
        {configuration.description !== null && <p>{configuration.description}</p>}
        {configuration.note !== null && <Prose text={configuration.note} />}
        {explain !== undefined && (
          <>
            <p>See what it would run:</p>
            <Command text={explain} />
          </>
        )}
      </Fold>
    </article>
  );
}

function Command({ text }: { text: string }) {
  const code = useRef<HTMLElement>(null);
  return (
    <div className="hub-command">
      <div>
        <code ref={code}>
          {wordsOf(text).map((word, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: the words of a command never move
            <Fragment key={i}>
              {i > 0 && " "}
              <span>
                <Tokens tokens={word} />
              </span>
            </Fragment>
          ))}
        </code>
        <CopyText text={text} name="the command" source={code} />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------------------- samples

const SETTINGS: Record<string, string> = {
  particle: "Particle",
  energy: "Energy",
  momentum: "Momentum",
  theta: "Polar angle θ",
  phi: "Azimuthal angle φ",
  vertex: "Vertex",
  distribution: "Distribution",
  file: "File",
};

function SamplesPage({ hub, samples }: { hub: Hub; samples: Samples }) {
  const code = useRef<HTMLElement>(null);
  return (
    <div className="hub-columns">
      <div>
        <Section title="Events">
          <table className="hub-table hub-events">
            <tbody>
              {samples.settings.map((setting) => (
                <tr key={setting.name}>
                  <th scope="row">{SETTINGS[setting.name] ?? setting.name}</th>
                  <td>{settingText(setting)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Section>
        <Section title="Use it">
          <div className="hub-code">
            <header>
              <span>In a problem file</span>
              <CopyText isMain text={samples.yaml} label="Copy" name="The samples" source={code} />
            </header>
            <Code ref={code} text={samples.yaml} />
          </div>
        </Section>
      </div>
      <aside>
        <Section title="Used in" id={CONNECTIONS}>
          <UsedIn hub={hub} entry={samples} />
        </Section>
      </aside>
    </div>
  );
}

/** `π⁰ (pi0)`; `K⁰ (kaon0L)`, whose name says which; the name alone of one without a symbol. */
function particleText(name: string): string {
  const [symbol] = symbolOf(name).split("_");
  return symbol === name ? name : `${symbol} (${name})`;
}

/** `1, 2, 5 GeV`, `10–25, 90°`, `(0, 0, 100) mm`. */
function settingText({ name, unit, values }: GunSetting): string {
  if (values.length === 0) return "set by a parameter";
  const one = (value: GunSetting["values"][number]) =>
    !Array.isArray(value)
      ? name === "particle"
        ? particleText(String(value))
        : String(value)
      : value.length === 2
        ? [...new Set(value)].join("–")
        : `(${value.join(", ")})`;
  const shown = values.map(one).join(", ");
  return unit === null ? shown : `${shown}${unit === "deg" ? "°" : ` ${unit}`}`;
}
