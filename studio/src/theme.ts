import { useCallback, useLayoutEffect, useState, useSyncExternalStore } from "react";
import type { Theme } from "./figure/figure";

const KEY = "k4opt-studio-theme"; // all Studio keeps in the browser
const preference = window.matchMedia("(prefers-color-scheme: dark)");
export const narrow = window.matchMedia("(max-width: 1000px)"); // one column: styles/app.css

/** Whether `query` holds now, and whenever it changes. */
function useMedia(query: MediaQueryList): boolean {
  return useSyncExternalStore(
    (changed) => {
      query.addEventListener("change", changed);
      return () => query.removeEventListener("change", changed);
    },
    () => query.matches,
  );
}

export const useNarrow = () => useMedia(narrow);

function stored(): Theme | null {
  try {
    const held = localStorage.getItem(KEY);
    return held === "light" || held === "dark" ? held : null;
  } catch {
    return null; // a browser that keeps nothing
  }
}

/** The theme shown, the system's unless one was chosen, and how to choose one. */
export function useTheme(): [Theme, (theme: Theme) => void] {
  const [chosen, setChosen] = useState(stored);
  const system = useMedia(preference) ? "dark" : "light";
  const theme = chosen ?? system;
  useLayoutEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);
  const choose = useCallback((next: Theme) => {
    document.documentElement.dataset.theme = next; // before the plot reads the page's colors
    setChosen(next);
    try {
      localStorage.setItem(KEY, next);
    } catch {
      // chosen for this visit only
    }
  }, []);
  return [theme, choose];
}
