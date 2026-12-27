import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Icon } from "../../components/Icon";
import type { Theme } from "../../figure/figure";
import { count } from "../../results/format";
import { useEscape } from "../../useEscape";
import { LIST, linkToHub, type MapLink, ORDER } from "../link";
import { KindMark } from "../parts";
import type { Place } from "../place";
import { entriesOf, type Hub } from "../read";
import type { Indexed } from "../search";
import { Views } from "../Views";
import { KINDS } from "../words";
import { Engine } from "./engine";
import { Find } from "./Find";
import { degreeOf, networkOf } from "./network";
import { Panel } from "./Panel";
import { Timeline } from "./Timeline";
import { hubAt, networkAt, periodOf } from "./time";
import "../../styles/atlas.css";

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
    if (isBeside) setReached("");
    else setReached(key === null ? "Nothing chosen." : `Chosen: ${titleOf(key)}.`);
    // it may be out of sight
    if (isBeside && key === chosen?.key) engine.current?.approach();
    move({ focus: key, kind: null });
    if (key === null) canvas.current?.focus({ preventScroll: true });
    else if (isBeside) requestAnimationFrame(() => title.current?.focus({ preventScroll: true }));
  };
  const keep = () => onPlace(placeNow());
  // while the map moves, what lies below the panel is not softened anew for every frame: styles/atlas.css
  const moving = useRef(0);
  const stir = () => {
    clearTimeout(moving.current);
    main.current?.setAttribute("data-moving", "true");
    moving.current = window.setTimeout(() => main.current?.removeAttribute("data-moving"), 160);
  };
  const latest = useRef({ choose, keep, stir });
  latest.current = { choose, keep, stir };

  // biome-ignore lint/correctness/useExhaustiveDependencies: what it shows later is told below
  useLayoutEffect(() => {
    if (!canvas.current || !light.current) return;
    const kept = ((history.state ?? {}) as Partial<Place>).spot ?? null;
    let timer = 0;
    const made = new Engine(
      canvas.current,
      light.current,
      network,
      present,
      look,
      {
        onChoose: (key) => latest.current.choose(key),
        onReach: (mark) =>
          setReached(
            mark === null
              ? ""
              : `${KINDS[mark.kind].one}: ${mark.title}. ${count(degreeOf(mark), "connection")}.`,
          ),
        onMoved: () => {
          latest.current.stir();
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
    latest.current.stir();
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
  const colored = useRef(theme); // it is made in the colors of its theme
  useEffect(() => {
    if (colored.current !== theme) engine.current?.recolor();
    colored.current = theme;
  }, [theme]);
  // biome-ignore lint/correctness/useExhaustiveDependencies: another entry is read from its start
  useLayoutEffect(() => {
    panel.current?.scrollTo(0, 0);
    if (!panel.current) return;
    const sizes = new ResizeObserver(() => engine.current?.makeRoom());
    sizes.observe(panel.current);
    return () => sizes.disconnect();
  }, [chosen?.key]);
  useEscape("window", main, at.focus !== null || kind ? () => choose(null) : null);

  const open = (key: string) => {
    keep();
    onGo(linkToHub({ key }));
  };
  const linkOf = (key: string) => linkToHub({ ...at, focus: key, kind: null });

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
      <Find
        {...{ entries, present, query, linkOf }}
        onQuery={setQuery}
        onChoose={(key) => choose(key, true)}
        onHint={(key) => engine.current?.hint(key)}
        onList={(address) => {
          keep();
          onGo(address);
        }}
      />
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
        <Panel
          ref={panel}
          title={title}
          {...{ hub, network: present, entry: chosen, linkOf }}
          canGoBack={past.length > 0}
          onBack={() => choose(past.at(-1) ?? null, true, past.slice(0, -1))}
          onClear={() => choose(null)}
          onChoose={(key) => choose(key, true)}
          onHint={(key) => engine.current?.hint(key)}
          onOpen={() => open(chosen.key)}
        />
      )}
      <div className="atlas-legend" data-over>
        {/* biome-ignore lint/a11y/useSemanticElements: no fields */}
        <div className="glass" role="group" aria-label="Highlight">
          {ORDER.map((each) => (
            <button
              key={each}
              type="button"
              data-kind={each}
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
        {isGone && (
          <p>
            <code>{at.focus}</code> is not in the Hub.
          </p>
        )}
      </div>
      {/* biome-ignore lint/a11y/useSemanticElements: no fields */}
      <div className="atlas-zoom glass" role="group" aria-label="Zoom" data-over>
        <button type="button" onClick={() => engine.current?.all()}>
          <Icon name="expand" />
          <span>Show all</span>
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
