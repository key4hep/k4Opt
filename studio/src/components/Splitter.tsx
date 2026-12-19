import { type KeyboardEvent, type PointerEvent, useEffect, useRef } from "react";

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

  const largest = () => Math.round((axis === "x" ? window.innerWidth : window.innerHeight) * 0.65);
  /** Say how large the panel is now, and may become. */
  const tell = () => {
    const box = document.querySelector(panel)?.getBoundingClientRect();
    const size = box && Math.round(axis === "x" ? box.width : box.height);
    edge.current?.setAttribute("aria-valuemax", String(largest()));
    if (size) edge.current?.setAttribute("aria-valuenow", String(size));
  };
  // biome-ignore lint/correctness/useExhaustiveDependencies: once the panel is laid out
  useEffect(() => tell(), []);
  const resize = (size: number) => {
    const held = Math.round(Math.max(smallest, Math.min(size, largest())));
    root.style.setProperty(property, `${held}px`);
    tell();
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
      title="Drag to resize, double-click to reset"
      onPointerDown={(event) => event.currentTarget.setPointerCapture(event.pointerId)}
      onPointerMove={drag}
      onKeyDown={step}
      onDoubleClick={() => {
        root.style.removeProperty(property);
        requestAnimationFrame(tell);
      }}
    />
  );
}
