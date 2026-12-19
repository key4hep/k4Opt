import type { Theme } from "../figure/figure";
import { Icon } from "./Icon";

interface Props {
  theme: Theme;
  onTheme: (theme: Theme) => void;
  onFile: (file: File) => void;
  /** Open the bundled study, the page Studio starts with. */
  onExample: () => void;
  isExample: boolean;
}

export function Header({ theme, onTheme, onFile, onExample, isExample }: Props) {
  const other = theme === "dark" ? "light" : "dark";
  return (
    <header className="header">
      <button type="button" className="brand" onClick={onExample} title="Back to the start">
        <svg viewBox="-46 -74 136 136" aria-hidden="true">
          <path
            transform="scale(.8)"
            d="M0 0-30-50M0 0 55-85M0 0 85-18M0 0 45 70M0 0-25 55"
            strokeWidth="11"
            strokeLinecap="square"
          />
        </svg>
        <span>
          k4<b>Opt</b> Studio
        </span>
      </button>
      <div className="actions">
        <a
          className="button quiet"
          href="https://key4hep.github.io/k4Opt/guides/inspect-results/"
          target="_blank"
          rel="noreferrer"
        >
          Docs
        </a>
        {!isExample && (
          <button type="button" className="button quiet" onClick={onExample}>
            Show the example
          </button>
        )}
        <label className="button primary">
          Open results…
          <input
            type="file"
            accept=".json,application/json"
            onChange={(event) => {
              const file = event.target.files?.[0];
              event.target.value = ""; // the same file can be opened again
              if (file) onFile(file);
            }}
          />
        </label>
        <button
          type="button"
          className="button square"
          onClick={() => onTheme(other)}
          aria-label={`Use the ${other} theme`}
          title={`Use the ${other} theme`}
        >
          <Icon name={other} />
        </button>
      </div>
    </header>
  );
}
