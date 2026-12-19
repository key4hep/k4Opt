import { useRef } from "react";
import { type Entry, namesOf } from "../publication";
import { count, when } from "../results/format";
import { Icon } from "./Icon";

interface Props {
  entries: Entry[];
  /** The id of the study shown, if one is. */
  current: string | null;
  onChoose: (entry: Entry) => void;
}

/** The published studies, to choose one from. */
export function StudyList({ entries, current, onChoose }: Props) {
  const names = namesOf(entries);
  return (
    <ul className="studies">
      {entries.map((entry) => (
        <li key={entry.id}>
          <button type="button" aria-current={entry.id === current} onClick={() => onChoose(entry)}>
            <strong>{names.get(entry.id)}</strong>
            <span>
              {entry.detector} · {count(entry.trials, "trial")} · published{" "}
              {when(entry.published).split(",")[0]}
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}

/** The name of the study shown, which opens the list of the others. */
export function StudyMenu({ name, ...list }: Props & { name: string }) {
  const button = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  return (
    <>
      <h1>
        <button
          ref={button}
          type="button"
          className="chooser"
          popoverTarget="studies"
          title="Choose another study"
        >
          {name}
          <Icon name="down" />
        </button>
      </h1>
      <div
        ref={menu}
        id="studies"
        popover="auto"
        className="sheet menu"
        onBeforeToggle={(event) => {
          const box = button.current?.getBoundingClientRect();
          if (box) event.currentTarget.style.top = `${box.bottom + 6}px`;
        }}
      >
        <StudyList
          {...list}
          onChoose={(entry) => {
            menu.current?.hidePopover();
            list.onChoose(entry);
          }}
        />
      </div>
    </>
  );
}
