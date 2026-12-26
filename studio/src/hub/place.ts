// Where the reader is on a page of the Hub, kept with its entry of the browser's history.

import { useEffect, useLayoutEffect, useState } from "react";
import type { Kind } from "./read";

export interface Place {
  y: number;
  /** In the list: the entry opened from it last, and the tab a search began at. */
  opened?: string | null;
  tab?: Kind;
}

/** Goes to where the reader was, and keeps where they scroll to; `more` is kept with it. Gives what was
 * kept. */
export function usePlace(onPlace: (place: Place) => void, more?: () => Partial<Place>): Place {
  const [left] = useState((): Place => {
    const kept = (history.state ?? {}) as Partial<Place>;
    return { ...kept, y: typeof kept.y === "number" ? kept.y : 0 };
  });
  // the browser would look for the place before the page is there
  useLayoutEffect(() => {
    history.scrollRestoration = "manual";
    window.scrollTo(0, left.y);
    // what has no height yet, such as a map, has it with the next frame
    const frame = requestAnimationFrame(() => window.scrollTo(0, left.y));
    return () => {
      cancelAnimationFrame(frame);
      history.scrollRestoration = "auto";
    };
  }, [left]);
  useEffect(() => {
    let timer = 0;
    const scrolled = () => {
      clearTimeout(timer);
      timer = window.setTimeout(() => {
        const y = Math.round(window.scrollY);
        // coming back to the place is no scrolling of the reader's
        onPlace(y === left.y ? left : { ...more?.(), y });
      }, 100);
    };
    window.addEventListener("scroll", scrolled);
    return () => {
      clearTimeout(timer);
      window.removeEventListener("scroll", scrolled);
    };
  }, [onPlace, left, more]);
  return left;
}
