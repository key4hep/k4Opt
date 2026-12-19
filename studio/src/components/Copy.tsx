import { useState } from "react";
import { Icon } from "./Icon";

/** An id or a digest: its first characters, and a button that copies all of it. */
export function Copy({ name, text }: { name: string; text: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <span className="copy">
      <code title={text}>{text.length > 9 ? `${text.slice(0, 8)}…` : text}</code>
      <button
        type="button"
        className="button square quiet"
        aria-label={copied ? `${name} copied` : `Copy the ${name}`}
        title={copied ? "Copied" : `Copy the ${name}`}
        onClick={
          () =>
            void navigator.clipboard
              ?.writeText(text)
              .then(() => setCopied(true))
              .catch(() => {}) // the browser keeps it to itself: the whole text is in the title
        }
        onBlur={() => setCopied(false)}
      >
        <Icon name={copied ? "done" : "copy"} />
      </button>
    </span>
  );
}
