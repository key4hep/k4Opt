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
  type GunSetting,
  type Hub,
  type Measurement,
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
  particleText,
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
      {entry.kind === "measurement" && (
        <MeasurementPage hub={hub} measurement={entry} onGo={onGo} />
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
    case "measurement":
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
            <PublishedResults names={problemsOf(hub, entry).map(({ key }) => key)} onGo={onGo} />
          </Facts>
        </>
      );
    case "problem":
      return (
        <Facts>
          <Named name="Source">
            <Source hub={hub} file={entry.key} />
          </Named>
        </Facts>
      );
    case "samples":
      return <p className="hub-lead">{entry.about}</p>;
  }
}

/** Leads from a study to the published ones of the problems it is about, by their files `names`. */
function PublishedResults({ names, onGo }: { names: string[]; onGo: (search: string) => void }) {
  if (names.length === 0) return null;
  const to = resultsWith("problem", names);
  return (
    <Named name="Results">
      <a
        href={to}
        title="Published studies of the same problem file. Their code may differ."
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
const resultsWith = (facet: "measurement" | "problem", names: string[]) =>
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

// ----------------------------------------------------------------------------------- measurements

function MeasurementPage(props: {
  hub: Hub;
  measurement: Measurement;
  onGo: (search: string) => void;
}) {
  const { hub, measurement, onGo } = props;
  const others = hub.measurements.filter((each) => each !== measurement);
  const names = new Map(others.map(({ name, key }) => [name, key]));
  return (
    <div className="hub-columns">
      <div>
        {measurement.applies !== null && (
          <div className="hub-folds">
            <Fold title="Applicability">
              <Prose text={measurement.applies} names={names} />
            </Fold>
          </div>
        )}
        <Section title="Use it">
          <Usage measurement={measurement} />
        </Section>
        <Section title="Metrics">
          <Metrics measurement={measurement} />
        </Section>
        <div className="hub-folds">
          {measurement.settings.length > 0 && <Settings measurement={measurement} />}
          <Texts title="Output files" held={measurement.artifacts} />
          <SourceCode
            hub={hub}
            file={measurement.file}
            parts={measurement.helpers}
            partsAre="Helper code it imports"
            importedBy={(part) =>
              hub.measurements.filter((each) => each !== measurement && each.helpers.includes(part))
            }
          />
        </div>
      </div>
      <aside>
        <Section title="Used in" id={CONNECTIONS}>
          <UsedIn hub={hub} entry={measurement} />
        </Section>
        <Results
          facet="measurement"
          name={measurement.class}
          isUnused={usesOf(hub, measurement.key).problems.length === 0}
          onGo={onGo}
        />
      </aside>
    </div>
  );
}

/** Leads to the published studies that say they used `name`. */
function Results(props: {
  facet: "measurement" | "problem";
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
        Published studies with this {facet === "measurement" ? "class" : "file"}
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

/** What a study writes to use `measurement`, and what goes in the blanks. */
function Usage({ measurement }: { measurement: Measurement }) {
  const code = useRef<HTMLElement>(null);
  const { text, blanks } = usageOf(measurement);
  return (
    <>
      <div className="hub-code">
        <header>
          <span>
            In a study or a problem file, under <code>measurements:</code>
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

/** What the measurement names, each with its words, folded; nothing if there is none. */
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

function Metrics({ measurement }: { measurement: Measurement }) {
  const { metrics } = measurement;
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
      </ul>
      {metrics.length === 0 && <p className="hub-hint">It declares no metrics.</p>}
    </>
  );
}

const isEmpty = (value: string | null) => value === null || /^(null|""|\[\]|\{\})?$/.test(value);

/** What a setting is where a study says nothing: `2 mm` as the class writes it, `none, in GeV` or
 * `required`. */
function defaultOf({ required, unit, default: value }: Measurement["settings"][number]): string {
  if (!required && value !== null && !isEmpty(value)) return value;
  return `${required ? "required" : "none"}${unit === null ? "" : `, in ${unit}`}`;
}

function Settings({ measurement }: { measurement: Measurement }) {
  return (
    <details className="hub-fold">
      <summary>
        Settings <span>{measurement.settings.length}</span>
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
          {measurement.settings.map((setting) => (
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
          <Results facet="problem" name={problem.key} onGo={onGo} />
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
  /** The other measurements that import a part. */
  importedBy?: (part: string) => Measurement[];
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
            <a href="https://github.com/key4hep/k4OptHub#readme" target="_blank" rel="noreferrer">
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
