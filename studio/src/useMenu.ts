import { type RefObject, useCallback, useEffect, useRef } from "react";

/** A panel over the page that stays in the window: below what opened it, or above, or where there is
 * room, and again once it has become longer. What opened it closes it as well. */
export function useMenu(): {
  panel: RefObject<HTMLDivElement | null>;
  open: (from: HTMLElement) => void;
} {
  const panel = useRef<HTMLDivElement>(null);
  const opener = useRef<HTMLElement>(null);
  // whether what opened the panel was pressed while it was open: the browser closes it for that press,
  // and the click that follows would open it again
  const isClosing = useRef(false);
  const place = useCallback(() => {
    const box = opener.current?.getBoundingClientRect();
    const element = panel.current;
    if (!box || !element?.matches(":popover-open")) return;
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
    window.addEventListener("scroll", place); // that of the page, not of a part of it
    return () => {
      resized.disconnect();
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place);
    };
  }, [place]);
  useEffect(() => {
    const pressed = ({ target }: PointerEvent) => {
      const isOpen = panel.current?.matches(":popover-open") ?? false;
      isClosing.current = isOpen && target instanceof Node && !!opener.current?.contains(target);
    };
    window.addEventListener("pointerdown", pressed, true);
    return () => window.removeEventListener("pointerdown", pressed, true);
  }, []);
  const open = useCallback(
    (from: HTMLElement) => {
      const isOpen = isClosing.current || panel.current?.matches(":popover-open");
      isClosing.current = false;
      if (isOpen && opener.current === from) {
        panel.current?.hidePopover();
        return;
      }
      opener.current = from;
      panel.current?.showPopover();
      place();
    },
    [place],
  );
  return { panel, open };
}
