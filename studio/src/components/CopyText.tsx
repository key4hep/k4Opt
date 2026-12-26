import { useEffect, useRef, useState } from "react";
import { Icon } from "./Icon";

/** A button that copies `text`, and where the browser refuses, marks `source`, which shows it. */
export function CopyText(props: {
  text: string;
  /** What the button says; without it, it is an icon called `name`. */
  label?: string;
  name: string;
  source?: () => Element | null;
  isMain?: boolean;
}) {
  const { text, label, name, source, isMain = false } = props;
  const [state, setState] = useState<"copied" | "marked" | null>(null);
  const timer = useRef(0);
  useEffect(() => () => clearTimeout(timer.current), []);
  const say = (next: typeof state) => {
    setState(next);
    clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setState(null), 2500);
  };
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      say("copied");
    } catch {
      const shown = source?.();
      if (shown) getSelection()?.selectAllChildren(shown);
      say("marked");
    }
  };
  const said =
    state === "copied" ? "Copied" : state === "marked" ? "Press Ctrl+C to copy" : (label ?? "");
  return (
    <>
      <button
        type="button"
        className={`button copy-text ${label === undefined ? "square quiet" : isMain ? "primary" : ""}`}
        aria-label={label === undefined ? `Copy ${name}` : undefined}
        title={label === undefined ? `Copy ${name}` : undefined}
        onClick={() => void copy()}
      >
        <Icon name={state === null ? "copy" : "done"} />
        {label !== undefined && <span>{said}</span>}
      </button>
      <span className="hidden" role="status">
        {state === "copied" ? `${name} copied` : state === "marked" ? said : ""}
      </span>
    </>
  );
}
