import { type RefObject, useCallback, useEffect, useRef } from "react";

/** A panel over the page that stays in the window: below what opened it, or above, or where there is
 * room, and again once it has become longer. */
export function useMenu(): {
  panel: RefObject<HTMLDivElement | null>;
  open: (from: HTMLElement) => void;
} {
  const panel = useRef<HTMLDivElement>(null);
  const opener = useRef<HTMLElement>(null);
  const place = useCallback(() => {
    const box = opener.current?.getBoundingClientRect();
    const element = panel.current;
    if (!box || !element) return;
    const { width, height } = element.getBoundingClientRect();
    const lowest = window.innerHeight - height - 12;
    const above = box.top - height - 6;
    const top = box.bottom + 6 <= lowest ? box.bottom + 6 : above >= 12 ? above : lowest;
    element.style.top = `${Math.max(12, top)}px`;
    element.style.left = `${Math.max(12, Math.min(box.left, window.innerWidth - width - 12))}px`;
  }, []);
  useEffect(() => {
    if (!panel.current) return;
    const resized = new ResizeObserver(place);
    resized.observe(panel.current, { box: "border-box" });
    window.addEventListener("resize", place);
    return () => {
      resized.disconnect();
      window.removeEventListener("resize", place);
    };
  }, [place]);
  const open = useCallback(
    (from: HTMLElement) => {
      opener.current = from;
      panel.current?.showPopover();
      place();
    },
    [place],
  );
  return { panel, open };
}
