import { useRef, useState } from "react";
import { Detector, hrefOf } from "../catalog/Card";
import type { Entry } from "../catalog/entry";
import { find, type Indexed } from "../catalog/search";
import { follow, isPlain } from "../links";
import { count, day } from "../results/format";
import { Icon } from "./Icon";

/** How many studies the menu lists at most: the search finds the others. */
const MOST = 8;

interface Props {
  title: string;
  studies: Indexed[];
  /** The id of the study shown. */
  current: string;
  onChoose: (entry: Entry) => void;
  /** The address of the list of studies as the reader left it, and how to go there. */
  list: string;
  onList: () => void;
}

/** The name of the study shown, after the way back to the list; it opens a search for another one. */
export function StudyHeading({ title, studies, current, onChoose, list, onList }: Props) {
  const button = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const [isOpen, setOpen] = useState(false);
  return (
    <>
      <nav className="path" aria-label="Where this is">
        <a href={list || "./"} onClick={(event) => isPlain(event) && follow(event, onList)}>
          Studies
        </a>
        <span aria-hidden="true">/</span>
      </nav>
      <h1>
        <button
          ref={button}
          type="button"
          className="chooser"
          popoverTarget="studies"
          title="Find another study"
        >
          <span>{title}</span>
          <Icon name="down" />
        </button>
      </h1>
      <div
        ref={menu}
        id="studies"
        popover="auto"
        className="sheet menu"
        role="dialog"
        aria-label="Find another study"
        onBeforeToggle={(event) => {
          if (event.newState === "open") setOpen(true); // the field is there for the first key
          const box = button.current?.getBoundingClientRect();
          if (!box) return;
          event.currentTarget.style.top = `${box.bottom + 6}px`;
          event.currentTarget.style.left = `${Math.max(12, box.left)}px`;
        }}
        onToggle={(event) => event.newState === "closed" && setOpen(false)}
      >
        {isOpen && (
          <Found
            studies={studies}
            current={current}
            onChoose={(entry) => {
              menu.current?.hidePopover();
              onChoose(entry);
            }}
          />
        )}
      </div>
    </>
  );
}

function Found({ studies, current, onChoose }: Pick<Props, "studies" | "current" | "onChoose">) {
  const [query, setQuery] = useState("");
  const { found } = find(studies, query, {}, query.trim() === "" ? "newest" : "best");
  const [first] = found;
  return (
    <>
      <input
        // the browser puts the keyboard there as the menu opens; React's autoFocus comes too early for it
        ref={(field) => field?.setAttribute("autofocus", "")}
        type="search"
        className="narrow shown"
        placeholder="Find another study"
        aria-label="Find another study"
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && first && query.trim() !== "") onChoose(first.entry);
        }}
      />
      <ul className="studies">
        {found.slice(0, MOST).map(({ entry }) => (
          <li key={entry.id}>
            <a
              href={hrefOf(entry)}
              aria-current={entry.id === current}
              onClick={(event) => isPlain(event) && follow(event, () => onChoose(entry))}
            >
              <strong>{entry.title}</strong>
              <span>
                <Detector entry={entry} /> {count(entry.trials, "trial")} · {day(entry.published)}
              </span>
            </a>
          </li>
        ))}
      </ul>
      {found.length === 0 && <p className="none">No study matches</p>}
    </>
  );
}
