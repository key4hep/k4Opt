import { useSyncExternalStore } from "react";

/** The colors the Hub comes in, by their names in styles/schemes.css; the first unless one was chosen. */
export const SCHEMES = {
  graphite: "Graphite",
  silver: "Silver",
  steel: "Steel",
  titanium: "Titanium",
  indigo: "Indigo",
  mineral: "Mineral",
  clear: "Clear",
};
export type Scheme = keyof typeof SCHEMES;

const KEY = "k4opt-studio-colors";
const listeners = new Set<() => void>();
let chosen = stored();

function stored(): Scheme {
  try {
    const held = localStorage.getItem(KEY);
    if (held !== null && Object.hasOwn(SCHEMES, held)) return held as Scheme;
  } catch {
    // a browser that keeps nothing
  }
  return "graphite";
}

function choose(next: Scheme) {
  chosen = next;
  try {
    localStorage.setItem(KEY, next);
  } catch {
    // chosen for this visit only
  }
  for (const changed of listeners) changed();
}

function subscribe(changed: () => void) {
  listeners.add(changed);
  return () => void listeners.delete(changed);
}

/** The colors of the Hub, on each of its pages, and how to choose others. */
export const useScheme = () => [useSyncExternalStore(subscribe, () => chosen), choose] as const;
