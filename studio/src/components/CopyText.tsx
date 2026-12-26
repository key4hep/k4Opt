import { type RefObject, useEffect, useRef, useState } from "react";
import { Icon } from "./Icon";

const COPY_KEYS = /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘C" : "Ctrl+C";

/** A button that copies `text`, and where the browser refuses, marks `source`, which shows it. */
export function CopyText(props: {
  text: string;
  /** What the button says; without it, it is an icon called `name`. */
  label?: string;
  name: string;
  source: RefObject<Element | null>;
  isMain?: boolean;
}) {
  const { text, label, name, source, isMain = false } = props;
  const [state, setState] = useState<"copied" | "marked" | "failed" | null>(null);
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
      const selection = getSelection();
      if (source.current) selection?.selectAllChildren(source.current);
      say(source.current && selection?.toString() ? "marked" : "failed");
    }
  };
  const said =
    state === "copied"
      ? "Copied"
      : state === "marked"
        ? `Press ${COPY_KEYS} to copy`
        : state === "failed"
          ? "Not copied"
          : label;
  // an icon alone would not say what is left to do
  const isWide = label !== undefined || state === "marked" || state === "failed";
  return (
    <>
      <button
        type="button"
        className={`button copy-text ${!isWide ? "square quiet" : isMain ? "primary" : ""}`}
        aria-label={!isWide ? `Copy ${name}` : undefined}
        title={label === undefined ? `Copy ${name}` : undefined}
        onClick={() => void copy()}
      >
        <Icon name={state === "copied" ? "done" : "copy"} />
        {isWide && <span>{said}</span>}
      </button>
      <span className="hidden" role="status">
        {state === "copied" ? `${name} copied` : state === null ? "" : said}
      </span>
    </>
  );
}
