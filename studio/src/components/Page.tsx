import type { ReactNode } from "react";
import type { Theme } from "../figure/figure";
import { follow, isPlain } from "../links";
import { Footer } from "./Footer";
import { Icon } from "./Icon";
import { SectionLinks, type Sections } from "./Sections";

interface Props {
  theme: Theme;
  onTheme: (theme: Theme) => void;
  sections: Sections;
  /** What the page offers to open. */
  action: ReactNode;
  /** Whether another study is on its way: what is shown is then marked as the one before. */
  isBusy?: boolean;
  problem: string | null;
  onDismiss: () => void;
  children: ReactNode;
}

/** What both pages of Studio have in common: the header, why something was not opened, and the footer. */
export function Page(props: Props) {
  const { theme, onTheme, sections, action, isBusy = false, problem, onDismiss, children } = props;
  const other = theme === "dark" ? "light" : "dark";
  return (
    <div className="app" aria-busy={isBusy}>
      <header className="header">
        <a
          className="brand"
          href="./"
          title="The published studies"
          onClick={(event) => {
            if (sections.onHome && isPlain(event)) follow(event, sections.onHome);
          }}
        >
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
        <SectionLinks sections={sections} />
        <div className="actions">
          <a
            className="button quiet"
            href="https://key4hep.github.io/k4Opt/guides/inspect-results/"
            target="_blank"
            rel="noreferrer"
          >
            Docs
          </a>
          {action}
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
      {isBusy && (
        <p className="busy" role="status">
          <span className="hidden">Loading the study</span>
        </p>
      )}
      {problem !== null && (
        <div className="problem" role="alert">
          <span>
            <strong>Not opened:</strong> {problem}.
          </span>
          <button
            type="button"
            className="button square quiet"
            aria-label="Dismiss"
            onClick={onDismiss}
          >
            <Icon name="close" />
          </button>
        </div>
      )}
      {children}
      <Footer />
    </div>
  );
}
