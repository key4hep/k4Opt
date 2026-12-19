import { type KeyboardEvent, type PointerEvent, useRef } from "react";

interface Props {
  /** The panel whose size it sets, which reaches to the right (`x`) or lower (`y`) edge of the window. */
  panel: string;
  axis: "x" | "y";
  /** The property of the style sheet that holds the size. */
  property: string;
  label: string;
  smallest: number;
}

const STEP = 24;

/** The edge of a panel, moved by dragging or with the arrow keys; a double click puts it back. The
 * size is the page's alone: no study changes it, and nothing keeps it after a visit. */
export function Splitter({ panel, axis, property, label, smallest }: Props) {
  const edge = useRef<HTMLHRElement>(null);
  const root = document.documentElement;

  const resize = (size: number) => {
    const largest = (axis === "x" ? window.innerWidth : window.innerHeight) * 0.65;
    const held = Math.round(Math.max(smallest, Math.min(size, largest)));
    root.style.setProperty(property, `${held}px`);
    edge.current?.setAttribute("aria-valuenow", String(held));
  };
  const drag = (event: PointerEvent) => {
    if (!event.currentTarget.hasPointerCapture(event.pointerId)) return;
    resize(axis === "x" ? window.innerWidth - event.clientX : window.innerHeight - event.clientY);
  };
  const step = (event: KeyboardEvent) => {
    const by = { ArrowLeft: STEP, ArrowUp: STEP, ArrowRight: -STEP, ArrowDown: -STEP }[event.key];
    const box = document.querySelector(panel)?.getBoundingClientRect();
    if (by === undefined || box === undefined) return;
    event.preventDefault();
    resize((axis === "x" ? box.width : box.height) + by);
  };

  return (
    <hr
      ref={edge}
      className="splitter"
      data-axis={axis}
      tabIndex={0}
      aria-orientation={axis === "x" ? "vertical" : "horizontal"}
      aria-label={label}
      aria-valuemin={smallest}
      aria-valuenow={smallest}
      title="Drag to resize, double-click to reset"
      onPointerDown={(event) => event.currentTarget.setPointerCapture(event.pointerId)}
      onPointerMove={drag}
      onKeyDown={step}
      onDoubleClick={() => root.style.removeProperty(property)}
    />
  );
}
