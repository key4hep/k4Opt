// Where the reader is on a page of the Hub, kept with its entry of the browser's history.

import { useLayoutEffect, useRef, useState } from "react";
import { isPlain } from "../links";
import type { Spot } from "./atlas/engine";
import type { Kind } from "./read";

export interface Place {
  y: number;
  /** The folds that are open, by their order on the page. */
  folds?: number[];
  /** The link to another entry that was followed last, by its order on the page. */
  link?: number;
  /** On a study's page: the run whose map is shown. */
  run?: string | null;
  /** In the list: the entry opened from it last, and the tab a search began at. */
  opened?: string | null;
  tab?: Kind;
  /** On the map: what part of it is seen. */
  spot?: Spot;
  /** And the day it shows, counted from the first; not there for today. */
  day?: number;
}

/** The folds of the page itself: those in the details of its map come and go. */
const foldsOf = () => [
  ...document.querySelectorAll<HTMLDetailsElement>(
    "details:is(.hub-fold, .geometry-settings):not(.map *)",
  ),
];

/** The links of the page to other entries. */
export const linksOf = () => [...document.querySelectorAll<HTMLElement>("a[data-key]:not(.map *)")];

/** Goes to where the reader was, and keeps where they go; `more` is kept with it. Gives what was
 * kept. */
export function usePlace(onPlace: (place: Place) => void, more: () => Partial<Place>): Place {
  const [left] = useState((): Place => {
    const kept = (history.state ?? {}) as Partial<Place>;
    return { ...kept, y: typeof kept.y === "number" ? kept.y : 0 };
  });
  // a list that shows something else is no new page: only the first time leads to the place
  const latest = useRef(onPlace);
  latest.current = onPlace;
  useLayoutEffect(() => {
    const folds = foldsOf();
    for (const i of left.folds ?? []) folds[i]?.setAttribute("open", "");
    // the browser would look for the place before the page is there
    history.scrollRestoration = "manual";
    // where the page put the reader: above their place while it is still too short for that
    let placed: number | null = null;
    const goBack = () => {
      window.scrollTo(0, left.y);
      placed = Math.round(window.scrollY);
    };
    goBack();
    // what has no height yet, such as a map, has it with the next frame
    const frame = requestAnimationFrame(goBack);
    let timer = 0;
    let { link } = left;
    const keep = () => {
      clearTimeout(timer);
      const y = Math.round(window.scrollY);
      if (y !== placed) placed = null;
      const open = foldsOf().flatMap((fold, i) => (fold.open ? [i] : []));
      latest.current({ ...more(), link, folds: open, y: placed === null ? y : left.y });
    };
    const keepSoon = () => {
      clearTimeout(timer);
      const { href } = window.location;
      timer = window.setTimeout(() => href === window.location.href && keep(), 100);
    };
    // a click may lead away before the timer is up, or change what is open
    const clicked = (event: MouseEvent) => {
      const at = linksOf().findIndex((each) => each.contains(event.target as Node));
      // with a key held, a link opens elsewhere: the reader stays here
      if (at < 0 || isPlain(event)) link = at < 0 ? undefined : at;
      keep();
      keepSoon();
    };
    window.addEventListener("scroll", keepSoon);
    window.addEventListener("click", clicked, true);
    return () => {
      cancelAnimationFrame(frame);
      clearTimeout(timer);
      window.removeEventListener("scroll", keepSoon);
      window.removeEventListener("click", clicked, true);
      history.scrollRestoration = "auto";
    };
  }, [left, more]);
  return left;
}
