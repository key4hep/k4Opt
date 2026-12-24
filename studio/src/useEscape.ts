import { type RefObject, useEffect, useRef } from "react";

/** Call `act` when Escape is pressed, wherever the keyboard is, unless `act` is `null`, `within` is out
 * of sight, or the key has another use. What listens on the document comes before what listens on the
 * window, and one press does one thing. */
export function useEscape(
  on: "document" | "window",
  within: RefObject<HTMLElement | null>,
  act: (() => void) | null,
) {
  const latest = useRef(act);
  latest.current = act;
  const isOn = act !== null;
  useEffect(() => {
    if (!isOn) return;
    const target: EventTarget = on === "document" ? document : window;
    const press = (event: Event) => {
      const { key, repeat, defaultPrevented } = event as KeyboardEvent;
      if (key !== "Escape" || repeat || defaultPrevented) return;
      // the browser closes an open menu, or the choices of a field, itself
      if (document.querySelector(":popover-open")) return;
      if (event.target instanceof Element && event.target.matches("select")) return;
      if (!within.current?.checkVisibility()) return;
      event.preventDefault();
      latest.current?.();
    };
    target.addEventListener("keydown", press);
    return () => target.removeEventListener("keydown", press);
  }, [on, within, isOn]);
}
