import {
  type MouseEvent,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { follow, isPlain } from "../links";
import { Card } from "./Card";
import type { Entry } from "./entry";
import { Row } from "./Row";
import { find, type Indexed, orderOf, readAsked, writeAsked } from "./search";
import { Table } from "./Table";
import { Toolbar } from "./Toolbar";

/** How many studies are drawn at first, and with each step further down. */
const STEP = 24;

/** Where the reader is in the list, kept with its entry of the browser's history. */
export interface Place {
  y: number;
  drawn: number;
  /** The study opened from it last. */
  opened: string | null;
}

function placeIn(state: unknown): Place {
  const { y, drawn, opened } = (state ?? {}) as Partial<Record<keyof Place, unknown>>;
  return {
    y: typeof y === "number" ? y : 0,
    drawn: typeof drawn === "number" ? drawn : STEP,
    opened: typeof opened === "string" ? opened : null,
  };
}

interface Props {
  studies: Indexed[];
  /** The query of the address, which says what is searched and filtered. */
  search: string;
  onSearch: (search: string) => void;
  /** Keep where the reader is. */
  onPlace: (place: Place) => void;
  onOpen: (entry: Entry) => void;
  /** A study is about to be opened, as far as one can tell. */
  onNear: () => void;
}

/** The published studies: searched, filtered and sorted, as a table, cards or a list. */
export function Catalog({ studies, search, onSearch, onPlace, onOpen, onNear }: Props) {
  const asked = useMemo(() => readAsked(search), [search]);
  const order = orderOf(asked);
  const { found, counts } = useMemo(
    () => find(studies, asked.query, asked.chosen, order),
    [studies, asked, order],
  );
  const [left] = useState(() => placeIn(history.state));
  const [drawn, setDrawn] = useState(left.drawn);
  const list = useRef<HTMLDivElement>(null);
  const place = useCallback(
    (opened: string | null = null): Place => ({ y: Math.round(window.scrollY), drawn, opened }),
    [drawn],
  );

  // where the reader was: the browser would look for it before the studies are there
  useLayoutEffect(() => {
    history.scrollRestoration = "manual";
    window.scrollTo(0, left.y);
    if (left.opened !== null)
      list.current
        ?.querySelector<HTMLElement>(`[data-study="${CSS.escape(left.opened)}"]`)
        ?.focus({ preventScroll: true });
    return () => {
      history.scrollRestoration = "auto";
    };
  }, [left]);
  const keep = useRef(() => {});
  keep.current = () => onPlace(place());
  useEffect(() => {
    let timer = 0;
    const scrolled = () => {
      clearTimeout(timer);
      timer = window.setTimeout(() => keep.current(), 100);
    };
    window.addEventListener("scroll", scrolled);
    return () => {
      clearTimeout(timer);
      window.removeEventListener("scroll", scrolled);
    };
  }, []);

  const ask = (next: typeof asked) => {
    const isSame =
      writeAsked({ ...next, sort: orderOf(next) }) === writeAsked({ ...asked, sort: order });
    if (isSame) return; // such as the view that is shown already
    onSearch(writeAsked(next));
    if (next.as !== asked.as) return; // the same studies
    setDrawn(STEP);
    window.scrollTo(0, 0);
  };
  const openStudy = (entry: Entry) => {
    onPlace(place(entry.id));
    onOpen(entry);
  };
  const open = (event: MouseEvent) => {
    const target = event.target as Element;
    const inRow = target.closest("tr")?.querySelector<HTMLElement>("[data-study]");
    // a row of the table leads where its title does, but not at the end of marking a text in it
    const link =
      target.closest<HTMLElement>("[data-study]") ??
      (getSelection()?.isCollapsed === false ? null : inRow);
    const study = studies.find(({ entry }) => entry.id === link?.dataset.study);
    if (!study || !isPlain(event)) return;
    follow(event, () => openStudy(study.entry));
  };
  const shown = found.slice(0, drawn);
  return (
    <main className="catalog">
      <Toolbar
        studies={studies}
        asked={asked}
        onAsk={ask}
        counts={counts}
        found={found.length}
        onOpen={openStudy}
        onNear={onNear}
      />
      {found.length === 0 ? (
        <Nothing
          isEmpty={studies.length === 0}
          onAll={() => ask({ ...asked, query: "", chosen: {} })}
        />
      ) : (
        // biome-ignore lint/a11y/noStaticElementInteractions: it is the links within that are followed
        // biome-ignore lint/a11y/useKeyWithClickEvents: and Enter on a link is a click
        <div ref={list} onClick={open} onPointerOver={onNear}>
          {asked.as === "table" ? (
            <Table
              studies={shown}
              query={asked.query}
              sort={order}
              onSort={(sort) => ask({ ...asked, sort })}
            />
          ) : (
            <ul className={asked.as === "cards" ? "cards" : "rows"}>
              {shown.map((study) => (
                <li key={study.entry.id}>
                  {asked.as === "cards" ? (
                    <Card study={study} query={asked.query} />
                  ) : (
                    <Row study={study} query={asked.query} />
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {found.length > drawn && <More onMore={() => setDrawn(drawn + STEP)} />}
    </main>
  );
}

function Nothing({ isEmpty, onAll }: { isEmpty: boolean; onAll: () => void }) {
  return isEmpty ? (
    <div className="nothing">
      <h2>No study is published yet</h2>
    </div>
  ) : (
    <div className="nothing">
      <h2>No study matches</h2>
      <p>Try fewer words, or remove a filter.</p>
      <button type="button" className="button" onClick={onAll}>
        Show all studies
      </button>
    </div>
  );
}

/** Draws more studies as it comes near the window, or when it is pressed. */
function More({ onMore }: { onMore: () => void }) {
  const button = useRef<HTMLButtonElement>(null);
  const latest = useRef(onMore);
  latest.current = onMore;
  useEffect(() => {
    if (!button.current) return;
    const seen = new IntersectionObserver(([entry]) => entry?.isIntersecting && latest.current(), {
      rootMargin: "800px",
    });
    seen.observe(button.current);
    return () => seen.disconnect();
    // anew each time: it tells only of a change, and after a step the button may still be near
  });
  return (
    <button ref={button} type="button" className="button more-studies" onClick={onMore}>
      Show more studies
    </button>
  );
}
