import type { Theme } from "../figure/figure";
import { Icon } from "./Icon";

interface Props {
  theme: Theme;
  onTheme: (theme: Theme) => void;
  onFile: (file: File) => void;
  /** Back to the bundled study; not given while it is open. */
  onExample: (() => void) | null;
}

export function Header({ theme, onTheme, onFile, onExample }: Props) {
  const other = theme === "dark" ? "light" : "dark";
  return (
    <header className="header">
      <a className="brand" href="https://key4hep.github.io/k4Opt/" rel="noreferrer">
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
      </a>
      <div className="actions">
        {onExample && (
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
