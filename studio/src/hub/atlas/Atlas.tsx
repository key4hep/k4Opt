import {
  type MouseEvent,
  type PointerEvent,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { Icon } from "../../components/Icon";
import type { Theme } from "../../figure/figure";
import { follow, isPlain } from "../../links";
import { count } from "../../results/format";
import { useEscape } from "../../useEscape";
import { useSlash } from "../../useSlash";
import {
  connectedText,
  Included,
  MadeOfProblem,
  MadeOfProblems,
  StudiedIn,
  UsedIn,
} from "../Connected";
import { includedIn } from "../connections";
import { LIST, linkToHub, type MapLink, ORDER } from "../link";
import type { Place } from "../place";
import { type Entry, entriesOf, type Hub, type Kind } from "../read";
import { type Indexed, search } from "../search";
import { Views } from "../Views";
import { KINDS } from "../words";
import { Engine } from "./engine";
import { degreeOf, networkOf } from "./network";
import { Timeline } from "./Timeline";
import { hubAt, networkAt, periodOf } from "./time";
import "../../styles/atlas.css";

const CONTRIBUTE = "https://key4hep.github.io/k4Opt/hub/contribute/";
/** How many entries the search field offers. */
const OFFERED = 8;
const HINTS = {
  map: "A line means “uses”. An area is a detector. Distance has no meaning.",
  columns: "A line means “uses”.",
  groups: "A line means “uses”. A box is a problem with its own studies and parts.",
};

interface Props {
  hub: Hub;
  entries: Indexed[];
  theme: Theme;
  at: MapLink;
  /** Whether the reader came here from another page of Studio. */
  isStep: boolean;
  /** Show this instead, which is no step for Back. */
  onMove: (to: MapLink, place: Place) => void;
  onPlace: (place: Place) => void;
  /** Go to an address of Studio. */
  onGo: (search: string) => void;
}

/** The entries of the Hub and how they are connected, on a map. */
export function Atlas(props: Props) {
  const { hub: today, entries, theme, at, isStep, onMove, onPlace, onGo } = props;
  const network = useMemo(() => networkOf(today), [today]);
  const period = useMemo(() => periodOf(today), [today]);
  const [day, setDay] = useState(() => {
    const kept = ((history.state ?? {}) as Partial<Place>).day;
    return Math.min(period?.days ?? 0, kept ?? Number.POSITIVE_INFINITY);
  });
  // the day on which it became what it is on `day`
  const since = useMemo(
    () => Math.max(0, ...[...(period?.added.values() ?? [])].filter((each) => each <= day)),
    [period, day],
  );
  const isToday = period === null || since === period.days;
  const hub = useMemo(
    () => (isToday || period === null ? today : hubAt(today, period, since)),
    [today, period, since, isToday],
  );
  const present = useMemo(
    () => (hub === today ? network : networkAt(hub, network)),
    [hub, today, network],
  );
  const chosen = useMemo(
    () => entriesOf(hub).find(({ key }) => key === at.focus) ?? null,
    [hub, at.focus],
  );
  const isGone = at.focus !== null && !network.byKey.has(at.focus);
  const { view, kind } = at;
  const look = useMemo(() => ({ view, kind, chosen: chosen?.key ?? null }), [view, kind, chosen]);

  const main = useRef<HTMLElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const light = useRef<HTMLCanvasElement>(null);
  const panel = useRef<HTMLElement>(null);
  const title = useRef<HTMLHeadingElement>(null);
  const field = useRef<HTMLInputElement>(null);
  const engine = useRef<Engine | null>(null);
  const [query, setQuery] = useState("");
  const [reached, setReached] = useState("");
  /** The entries that were chosen before, to go back to those that are there on this day. */
  const [allPast, setPast] = useState<string[]>([]);
  const past = allPast.filter((key) => present.byKey.has(key));

  const placeNow = (): Place => ({
    ...{ y: 0, spot: engine.current?.spot() },
    day: period === null || day === period.days ? undefined : day, // now stays now when the Hub grows
  });
  const move = (to: Partial<MapLink>) => onMove({ ...at, ...to }, placeNow());
  const titleOf = (key: string) => network.byKey.get(key)?.title ?? key;
  /** Chooses an entry; `isBeside` if what was clicked goes away with it. */
  const choose = (key: string | null, isBeside = false, before?: string[]) => {
    if (before) setPast(before);
    else if (key === null || !chosen) setPast([]);
    else if (key !== chosen.key) setPast([...past, chosen.key]);
    setQuery("");
    // beside the map, the title takes the focus and is read out
    if (!isBeside) setReached(key === null ? "Nothing chosen." : `Chosen: ${titleOf(key)}.`);
    move({ focus: key, kind: null });
    if (key === null) canvas.current?.focus({ preventScroll: true });
    else if (isBeside) requestAnimationFrame(() => title.current?.focus({ preventScroll: true }));
  };
  const keep = () => onPlace(placeNow());
  const latest = useRef({ choose, keep });
  latest.current = { choose, keep };

  // biome-ignore lint/correctness/useExhaustiveDependencies: what it shows later is told below
  useLayoutEffect(() => {
    if (!canvas.current || !light.current) return;
    const kept = ((history.state ?? {}) as Partial<Place>).spot ?? null;
    let timer = 0;
    const made = new Engine(
      canvas.current,
      light.current,
      network,
      look,
      {
        onChoose: (key) => latest.current.choose(key),
        onReach: (mark) =>
          setReached(
            `${KINDS[mark.kind].one}: ${mark.title}. ${count(degreeOf(mark), "connection")}.`,
          ),
        onMoved: () => {
          clearTimeout(timer);
          const { href } = window.location;
          timer = window.setTimeout(() => {
            if (href === window.location.href) latest.current.keep();
          }, 150);
        },
      },
      kept,
    );
    engine.current = made;
    if (isStep) canvas.current.focus({ preventScroll: true });
    return () => {
      clearTimeout(timer);
      made.destroy();
      engine.current = null;
    };
  }, [network]);
  useEffect(() => engine.current?.showDay(present), [present]);
  // another day is kept once it stays, and now and then while it plays
  const keptAt = useRef(0);
  // biome-ignore lint/correctness/useExhaustiveDependencies: that it is another day is all it needs
  useEffect(() => {
    const { href } = window.location;
    const keepDay = () => {
      if (href !== window.location.href) return;
      keptAt.current = performance.now();
      latest.current.keep();
    };
    if (performance.now() - keptAt.current > 500) return keepDay();
    const timer = setTimeout(keepDay, 150);
    return () => clearTimeout(timer);
  }, [day]);
  useEffect(() => engine.current?.show(look), [look]);
  // biome-ignore lint/correctness/useExhaustiveDependencies: the theme has set the colors it reads
  useEffect(() => engine.current?.recolor(), [theme]);
  // biome-ignore lint/correctness/useExhaustiveDependencies: what the pointer was on is gone
  useEffect(() => engine.current?.hint(null), [query]);
  // biome-ignore lint/correctness/useExhaustiveDependencies: another entry is read from its start
  useLayoutEffect(() => {
    panel.current?.scrollTo(0, 0);
  }, [chosen?.key]);
  useSlash(field);
  useEscape("window", main, at.focus !== null || kind ? () => choose(null) : null);

  const found = useMemo(
    () =>
      query.trim() === ""
        ? []
        : search(entries, query).filter(({ entry }) => present.byKey.has(entry.key)),
    [entries, query, present],
  );
  const open = (key: string) => {
    keep();
    onGo(linkToHub({ key }));
  };
  const linkOf = (key: string) => linkToHub({ ...at, focus: key, kind: null });
  /** A click on an entry beside the map chooses it on the map. */
  const pick = (event: MouseEvent) => {
    const key = keyAt(event);
    if (key !== null && isPlain(event)) follow(event, () => choose(key, true));
  };
  const point = (event: PointerEvent) => engine.current?.hint(keyAt(event));

  return (
    <main ref={main} className="atlas" data-chosen={chosen !== null} data-timed={period !== null}>
      <h1 className="hidden">Map of the Hub</h1>
      <Views
        at={view}
        linkOf={(view) => linkToHub({ ...at, view })}
        onView={(to) => {
          if (to !== null) return move({ view: to });
          keep();
          onGo(LIST);
        }}
      />
      {/* biome-ignore lint/a11y/noStaticElementInteractions: it is the links within that are followed */}
      {/* biome-ignore lint/a11y/useKeyWithClickEvents: and Enter on a link is a click */}
      <div
        className="atlas-find"
        data-over
        onClick={pick}
        onPointerMove={point}
        onPointerLeave={() => engine.current?.hint(null)}
      >
        <input
          ref={field}
          type="search"
          className="shown"
          value={query}
          placeholder="Find an entry"
          aria-label="Find an entry"
          autoComplete="off"
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && found[0]) choose(found[0].entry.key, true);
            if (event.key !== "Escape" || query === "") return;
            event.preventDefault();
            setQuery("");
          }}
        />
        <span className="hidden" role="status">
          {query.trim() !== "" && count(found.length, "match", "matches")}
        </span>
        {query.trim() !== "" && (
          <div className="atlas-found atlas-sheet">
            {found.length === 0 && <p>Nothing found</p>}
            <ul>
              {found.slice(0, OFFERED).map(({ entry }) => (
                <li key={entry.key}>
                  <a href={linkOf(entry.key)} data-key={entry.key}>
                    <KindMark kind={entry.kind} />
                    {entry.title}
                  </a>
                </li>
              ))}
            </ul>
            {found.length > OFFERED && <p>and {found.length - OFFERED} more</p>}
          </div>
        )}
      </div>
      {/* biome-ignore lint/a11y/noInteractiveElementToNoninteractiveRole: it takes the keys itself */}
      <canvas
        ref={canvas}
        className="atlas-map"
        tabIndex={0}
        role="application"
        aria-label="Map of the Hub. Arrow keys go from entry to entry, Enter chooses, Escape clears, plus and minus zoom."
      />
      <canvas ref={light} className="atlas-light" />
      <p className="hidden" role="status">
        {reached}
      </p>
      {chosen && (
        // biome-ignore lint/a11y/useKeyWithClickEvents: Enter on a link is a click
        <aside
          ref={panel}
          className="atlas-panel atlas-sheet hub"
          aria-label="Chosen entry"
          data-over
          onClick={pick}
          onPointerMove={point}
          onPointerLeave={() => engine.current?.hint(null)}
        >
          <header>
            {past.length > 0 && (
              <button
                type="button"
                className="button square quiet"
                aria-label="Back to the entry before"
                title="Back to the entry before"
                onClick={() => choose(past.at(-1) ?? null, true, past.slice(0, -1))}
              >
                <Icon name="next" />
              </button>
            )}
            <KindMark kind={chosen.kind} />
            <span>
              {[KINDS[chosen.kind].one, network.byKey.get(chosen.key)?.detector]
                .filter(Boolean)
                .join(" · ")}
            </span>
            <button
              type="button"
              className="button square quiet"
              aria-label="Clear the choice"
              title="Clear the choice"
              onClick={() => choose(null)}
            >
              <Icon name="close" />
            </button>
          </header>
          <h2 ref={title} tabIndex={-1}>
            {chosen.title}
          </h2>
          <p>{present.byKey.get(chosen.key)?.line}</p>
          <a
            className="button primary"
            href={linkToHub({ key: chosen.key })}
            onClick={(event) => {
              if (isPlain(event)) follow(event, () => open(chosen.key));
            }}
          >
            Open page
          </a>
          <Connections hub={hub} entry={chosen} />
        </aside>
      )}
      <div className="atlas-legend" data-over>
        {/* biome-ignore lint/a11y/useSemanticElements: no fields */}
        <div role="group" aria-label="Highlight">
          {ORDER.map((each) => (
            <button
              key={each}
              type="button"
              aria-pressed={kind === each}
              onClick={() => {
                setPast([]);
                move({ focus: null, kind: kind === each ? null : each });
              }}
            >
              <KindMark kind={each} />
              {KINDS[each].many}{" "}
              <span>{present.marks.filter((mark) => mark.kind === each).length}</span>
            </button>
          ))}
        </div>
        <p data-gone={isGone}>
          {isGone ? (
            <>
              <code>{at.focus}</code> is not in the Hub.
            </>
          ) : (
            HINTS[view]
          )}
          {network.size === "many" && " Zoom in for names."}
          {network.size === "few" && (
            <>
              {" "}
              <a href={CONTRIBUTE} target="_blank" rel="noreferrer">
                Add your own entry
              </a>
            </>
          )}
        </p>
      </div>
      {/* biome-ignore lint/a11y/useSemanticElements: no fields */}
      <div className="atlas-zoom" role="group" aria-label="Zoom" data-over>
        <button type="button" onClick={() => engine.current?.all()}>
          Show all
        </button>
        <button type="button" aria-label="Zoom out" onClick={() => engine.current?.zoom(1 / 1.6)}>
          −
        </button>
        <button type="button" aria-label="Zoom in" onClick={() => engine.current?.zoom(1.6)}>
          +
        </button>
      </div>
      {period && (
        <Timeline
          hub={today}
          period={period}
          day={day}
          entries={present.marks.length}
          onDay={(to) => {
            setDay(to);
            // an entry that was not there yet cannot stay chosen
            if (chosen && (period.added.get(chosen.key) ?? 0) > to) {
              setPast([]);
              move({ focus: null });
            }
          }}
        />
      )}
    </main>
  );
}

const keyAt = ({ target }: { target: EventTarget }) =>
  (target as Element).closest<HTMLElement>("a[data-key]")?.dataset.key ?? null;

/** The mark of a kind, as on the map. */
const KindMark = ({ kind }: { kind: Kind }) => (
  <span className="sign" data-kind={kind} aria-hidden="true" />
);

/** All that is connected to an entry, as links. */
function Connections({ hub, entry }: { hub: Hub; entry: Entry }) {
  switch (entry.kind) {
    case "study":
      return (
        <section>
          <h3>Made of</h3>
          <MadeOfProblems hub={hub} study={entry} />
        </section>
      );
    case "problem":
      return (
        <>
          <section>
            <h3>Studied in</h3>
            <StudiedIn hub={hub} problem={entry} />
          </section>
          <section>
            <h3>Made of</h3>
            <MadeOfProblem hub={hub} problem={entry} />
          </section>
        </>
      );
    default:
      return (
        <>
          <section>
            <h3>{connectedText(hub, entry)}</h3>
            <UsedIn hub={hub} entry={entry} isOnPage={false} />
          </section>
          {entry.kind === "samples" && includedIn(hub, entry).length > 0 && (
            <section>
              <h3>Includes</h3>
              <Included hub={hub} file={entry} />
            </section>
          )}
        </>
      );
  }
}
