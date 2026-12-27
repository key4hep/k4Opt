import {
  type MouseEvent,
  type ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { few, listed } from "../catalog/words";
import { Icon } from "../components/Icon";
import { follow, isPlain } from "../links";
import { count } from "../results/format";
import { useSlash } from "../useSlash";
import { Sky } from "./atlas/Sky";
import { connectedText } from "./Connected";
import { type Arrangement, type ListLink, linkToHub, ORDER } from "./link";
import { DetectorLabel, Particles, Prose, Sign, Symbols } from "./parts";
import { type Place, usePlace } from "./place";
import type { Hub as Catalog, Kind, Sample } from "./read";
import { useScheme } from "./scheme";
import { type Found, type Indexed, SHOWN_METRICS, search } from "./search";
import { Views } from "./Views";
import {
  closingQuestion,
  directionOf,
  energiesOf,
  KINDS,
  metricName,
  parameterName,
  samplesText,
} from "./words";

/** How many entries of a kind a search shows among those of other kinds. */
const FIRST = 5;

interface Props {
  hub: Catalog;
  entries: Indexed[];
  at: ListLink;
  onMove: (to: ListLink, place: Place) => void;
  /** Keep where the reader is. */
  onPlace: (place: Place) => void;
  onOpen: (key: string) => void;
  onView: (view: Arrangement) => void;
  /** Whether the reader was on the map before. */
  isFromMap: boolean;
}

/** What k4OptHub offers: a tab for each kind, and one search for all. */
export function Hub(props: Props) {
  const { hub, entries, at, onMove: moveTo, onPlace, onOpen, onView, isFromMap } = props;
  const { query, kind } = at;
  const [scheme] = useScheme();
  const isSearch = query.trim() !== "";
  const found = useMemo(() => search(entries, query), [entries, query]);
  const of = (kind: Kind) => found.filter(({ entry }) => entry.kind === kind);
  const scale = useMemo(() => scaleOf(hub), [hub]);
  const field = useRef<HTMLInputElement>(null);
  const page = useRef<HTMLElement>(null);
  const tabs = useRef<HTMLElement>(null);
  const now = useCallback(() => ({ tab: tab.current, opened: opened.current }), []);
  const left = usePlace(onPlace, now);
  const opened = useRef(left.opened);
  // the tab to come back to once the search is cleared
  const tab = useRef<Kind>(kind ?? ORDER.find((each) => each === left.tab) ?? "study");
  if (kind !== null) tab.current = kind;
  const [wasOnMap] = useState(isFromMap);
  useEffect(() => {
    const row = left.opened && `.hub-row[data-key="${CSS.escape(left.opened)}"]`;
    const from = row || (wasOnMap ? ".hub-views [aria-current]" : null);
    if (from) page.current?.querySelector<HTMLElement>(from)?.focus({ preventScroll: true });
  }, [left, wasOnMap]);
  useSlash(field);
  const onMove = (to: ListLink) => {
    if (to.kind !== null) tab.current = to.kind;
    opened.current = null;
    moveTo(to, { y: 0, ...now() });
    window.scrollTo(0, 0);
  };
  const ask = (asked: string) => {
    if (asked.trim() === "") onMove({ query: asked, kind: tab.current });
    else onMove({ query: asked, kind: isSearch ? kind : null });
  };
  // the button pressed goes away: the keyboard goes on where its effect is seen
  const clear = () => {
    ask("");
    field.current?.focus();
  };
  const goToTab = (to: Kind | null) => {
    onMove({ query, kind: to });
    requestAnimationFrame(() =>
      tabs.current?.querySelector<HTMLElement>("[aria-current]")?.focus({ preventScroll: true }),
    );
  };
  // a row of tabs may be wider than a phone
  // biome-ignore lint/correctness/useExhaustiveDependencies: another tab is to be seen
  useEffect(() => {
    const [row, current] = [
      tabs.current,
      tabs.current?.querySelector<HTMLElement>("[aria-current]"),
    ];
    if (row && current)
      row.scrollLeft = current.offsetLeft - (row.clientWidth - current.offsetWidth) / 2;
  }, [kind, isSearch]);
  // among all, the kind of the best match comes first
  const shown = (
    kind === null ? [...ORDER].sort((a, b) => position(found, a) - position(found, b)) : [kind]
  ).filter((each) => of(each).length > 0);
  const open = (event: MouseEvent) => {
    const row = (event.target as Element).closest<HTMLElement>("a[data-key]");
    if (row?.dataset.key === undefined || !isPlain(event)) return;
    const { key } = row.dataset;
    follow(event, () => {
      opened.current = key;
      onPlace({ ...now(), y: Math.round(window.scrollY) });
      onOpen(key);
    });
  };
  const tabTo = (to: Kind | null, children: ReactNode, isEmpty = false) => (
    <a
      key={to}
      href={linkToHub({ query, kind: to })}
      aria-current={kind === to ? "page" : undefined}
      data-kind={to}
      data-empty={isEmpty}
      onClick={(event) => {
        if (isPlain(event)) follow(event, () => onMove({ query, kind: to }));
      }}
    >
      {children}
    </a>
  );
  return (
    <main ref={page} className="hub hub-list" data-scheme={scheme}>
      <h1 className="hidden">Hub</h1>
      <Sky />
      <Views at={null} linkOf={mapLink} onView={(view) => view && onView(view)} />
      <div className="hub-top">
        <div className="search">
          <label>
            <Icon name="search" />
            <span className="hidden">Search the Hub</span>
            <input
              ref={field}
              type="search"
              className="shown"
              value={query}
              placeholder="Search everything in the Hub"
              autoComplete="off"
              onChange={(event) => ask(event.target.value)}
              onKeyDown={(event) => event.key === "Escape" && ask("")}
            />
            {query === "" ? (
              <kbd title="Press / to search">/</kbd>
            ) : (
              <button
                type="button"
                className="button square quiet"
                aria-label="Clear the search"
                onClick={clear}
              >
                <Icon name="close" />
              </button>
            )}
          </label>
          <span className="hidden" role="status">
            {isSearch && count(kind === null ? found.length : of(kind).length, "match", "matches")}
          </span>
        </div>
        <nav ref={tabs} className="hub-tabs" aria-label="Kinds">
          {isSearch &&
            tabTo(
              null,
              <>
                All <span>{found.length}</span>
              </>,
            )}
          {ORDER.map((each) => {
            const n = of(each).length;
            return tabTo(
              each,
              <>
                {KINDS[each].many} <span>{n}</span>
              </>,
              n === 0,
            );
          })}
        </nav>
      </div>
      {/* biome-ignore lint/a11y/noStaticElementInteractions: it is the links within that are followed */}
      {/* biome-ignore lint/a11y/useKeyWithClickEvents: and Enter on a link is a click */}
      <div onClick={open}>
        {shown.map((each) => {
          const all = of(each);
          const rows = kind === null && all.length > FIRST + 1 ? all.slice(0, FIRST) : all;
          return (
            <section key={each} className="hub-kind" aria-label={KINDS[each].many}>
              <header>
                {kind === null ? <h2>{KINDS[each].many}</h2> : <p>{KINDS[each].about}</p>}
                {each !== "samples" && (
                  <span>{each === "evaluator" ? hub.groups[0] : "Detector"}</span>
                )}
              </header>
              <ul>
                {rows.map((row) => (
                  <li key={row.entry.key}>
                    <Row hub={hub} found={row} scale={scale} />
                  </li>
                ))}
              </ul>
              {rows.length < all.length && (
                <button type="button" className="hub-more" onClick={() => goToTab(each)}>
                  All {all.length} {KINDS[each].many.toLowerCase()}
                  <Icon name="next" />
                </button>
              )}
            </section>
          );
        })}
      </div>
      {shown.length === 0 && !isSearch && (
        <div className="nothing">
          <h2>None yet</h2>
        </div>
      )}
      {shown.length === 0 && isSearch && (
        <div className="nothing">
          <h2>
            {kind === null ? "Nothing" : `No ${KINDS[kind].many.toLowerCase()}`} found for “
            {query.trim()}”
          </h2>
          <div className="hub-actions">
            {found.length > 0 && (
              <button type="button" className="button primary" onClick={() => goToTab(null)}>
                Show {count(found.length, "other match", "other matches")}
              </button>
            )}
            <button type="button" className="button" onClick={clear}>
              Clear search
            </button>
          </div>
        </div>
      )}
      <p className="hub-version">
        <a href={`${hub.repository}/tree/${hub.revision}`} target="_blank" rel="noreferrer">
          k4OptHub {hub.revision.slice(0, 7)}
        </a>
      </p>
    </main>
  );
}

export const mapLink = (view: Arrangement) => linkToHub({ view, focus: null, kind: null });

const position = (found: Found[], kind: Kind) => {
  const at = found.findIndex(({ entry }) => entry.kind === kind);
  return at === -1 ? found.length : at;
};

function Row({ hub, found, scale }: { hub: Catalog; found: Found; scale: number[] }) {
  const { entry, detectors, why } = found;
  return (
    <a className="hub-row" href={linkToHub({ key: entry.key })} data-key={entry.key}>
      {entry.kind === "samples" ? (
        <span className="sign" data-kind="samples" aria-hidden="true">
          <Particles of={entry.members} />
        </span>
      ) : (
        <Sign entry={entry} />
      )}
      <span className="hub-said">
        <strong>{entry.title}</strong>
        <About found={found} />
        {entry.kind !== "study" && <span className="hub-used">{connectedText(hub, entry)}</span>}
        {why !== null && <span className="hub-why">{why}</span>}
      </span>
      <span className="hub-with">
        {entry.kind === "samples" ? (
          <Energies samples={found.samples} scale={scale} />
        ) : entry.kind === "evaluator" ? (
          (entry.labels.find(({ group }) => group === hub.groups[0])?.labels ?? [])
            .slice(0, 2)
            .map((label) => (
              <span key={label} className="hub-label">
                {label}
              </span>
            ))
        ) : (
          detectors
            .slice(0, 2)
            .map((detector) => <DetectorLabel key={detector.model} of={detector} />)
        )}
      </span>
    </a>
  );
}

/** What a row says below the title. */
function About({ found }: { found: Found }) {
  const { entry, samples } = found;
  switch (entry.kind) {
    case "study":
      return (
        entry.question !== null && (
          <span className="hub-about">
            <Prose text={closingQuestion(entry.question)} isInline isInLink />
          </span>
        )
      );
    case "problem":
      return (
        <span className="hub-facts">
          <span>Varies {listed(entry.parameters.map(parameterName), 2)}</span>
          {samples.length > 0 && (
            <span>
              <Symbols text={samplesText(samples)} />
            </span>
          )}
        </span>
      );
    case "samples":
      return (
        <span className="hub-facts">
          <span>{directionOf(entry.members) ?? count(entry.members.length, "sample")}</span>
        </span>
      );
    case "evaluator":
      return entry.metrics.length > 0 ? (
        <span className="hub-about">
          {few(
            entry.metrics.map(({ name }) => metricName(name)),
            SHOWN_METRICS,
          )}
        </span>
      ) : (
        entry.summary !== null && (
          <span className="hub-about">
            <Prose text={entry.summary} isInline isInLink />
          </span>
        )
      );
  }
}

/** The powers of ten, in GeV, that hold the energies of all samples; 0.1 to 1000 at least. */
export function scaleOf(hub: Catalog): number[] {
  const energies = hub.samples
    .flatMap(({ members }) => members)
    .flatMap(({ energy }) => (energy?.unit === "GeV" && energy.value > 0 ? [energy.value] : []));
  const low = Math.floor(Math.log10(Math.min(0.1, ...energies)));
  const high = Math.ceil(Math.log10(Math.max(1000, ...energies)));
  return Array.from({ length: high - low + 1 }, (_, i) => Number(`1e${low + i}`));
}

/** The energies of a file of samples on a logarithmic scale, the same for every file. */
function Energies({ samples, scale }: { samples: Sample[]; scale: number[] }) {
  const said = energiesOf(samples);
  if (
    said === null ||
    samples[0]?.energy?.unit !== "GeV" ||
    samples.some(({ energy }) => !((energy?.value ?? 0) > 0))
  )
    return <span>{said}</span>;
  const [low = 0.1] = scale;
  const high = scale.at(-1) ?? 1000;
  const at = (value: number) => `${(Math.log10(value / low) / Math.log10(high / low)) * 100}%`;
  return (
    <span className="energies" role="img" aria-label={said}>
      <span className="energies-line">
        {scale.map((ten) => (
          <i key={ten} data-ten style={{ left: at(ten) }} />
        ))}
        {samples.map(({ name, energy }) => (
          <i key={name} style={{ left: at(energy?.value ?? 1) }} />
        ))}
      </span>
      <span className="energies-ends">
        <span>{low}</span>
        <span>{high} GeV</span>
      </span>
    </span>
  );
}
