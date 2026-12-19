import { type KeyboardEvent, memo, useEffect, useMemo, useRef, useState } from "react";
import { type Column, columnsOf, type Sorting, sorted } from "../results/columns";
import type { Results, Trial, TrialRef } from "../results/read";
import { Outcome } from "./Outcome";

interface Props {
  results: Results;
  selected: TrialRef | null;
  hovered: TrialRef | null;
  onSelect: (ref: TrialRef) => void;
  onHover: (ref: TrialRef | null) => void;
}

/** Every trial, sorted by any column. The arrow keys move the selection. */
export function TrialTable({ results, selected, hovered, onSelect, onHover }: Props) {
  const columns = useMemo(() => columnsOf(results), [results]);
  const [sorting, setSorting] = useState<Sorting>({ key: "number", descending: false });
  const rows = useMemo(() => {
    const column = columns.find((each) => each.key === sorting.key);
    return column ? sorted(results.trials, column, sorting.descending) : results.trials;
  }, [results, columns, sorting]);
  const body = useRef<HTMLTableSectionElement>(null);
  const chosen = selected?.[1] ?? null;

  // bring the selected row into view within the table, below its heading, when it is chosen and when
  // the rows are sorted; never by moving the page
  // biome-ignore lint/correctness/useExhaustiveDependencies: sorting moves the row, which is looked up here
  useEffect(() => {
    const view = body.current?.closest("section");
    const row = body.current?.querySelector<HTMLElement>(`[data-trial="${chosen}"]`);
    if (!view || !row) return;
    const heading = row.closest("table")?.tHead?.offsetHeight ?? 0;
    const covered = Number.parseFloat(getComputedStyle(view).paddingBottom); // by the footer
    const [highest, lowest] = [
      row.offsetTop - heading,
      row.offsetTop + row.offsetHeight + covered - view.clientHeight,
    ];
    view.scrollTop = Math.max(lowest, Math.min(view.scrollTop, highest));
  }, [chosen, rows]);

  // a table wider than its panel ends above the footer, which would cover its scrollbar
  useEffect(() => {
    const view = body.current?.closest("section");
    const table = body.current?.closest("table");
    if (!view || !table) return;
    const observer = new ResizeObserver(() => {
      view.dataset.wide = String(view.scrollWidth > view.clientWidth);
    });
    observer.observe(view);
    observer.observe(table);
    return () => observer.disconnect();
  }, []);

  const move = (event: KeyboardEvent) => {
    const at = rows.findIndex((trial) => trial.number === chosen);
    const to = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: rows.length - 1 }[event.key];
    const next = to === undefined ? undefined : rows[Math.max(0, Math.min(to, rows.length - 1))];
    if (next === undefined) return;
    event.preventDefault();
    onSelect([results.id, next.number]);
    body.current?.querySelector<HTMLElement>(`[data-trial="${next.number}"]`)?.focus();
  };

  return (
    <section className="trials" aria-label="Trials">
      {/* biome-ignore lint/a11y/noNoninteractiveElementToInteractiveRole: its rows are selected */}
      <table role="grid" aria-label="Trials">
        <thead>
          <tr>
            {columns.map((column) => (
              <Heading key={column.key} column={column} sorting={sorting} onSort={setSorting} />
            ))}
          </tr>
        </thead>
        <tbody ref={body} onKeyDown={move} onMouseLeave={() => onHover(null)}>
          {rows.map((trial, index) => (
            <TrialRow
              key={trial.number}
              study={results.id}
              trial={trial}
              columns={columns}
              selected={trial.number === chosen}
              hovered={trial.number === hovered?.[1]}
              reachable={trial.number === chosen || (chosen === null && index === 0)}
              onSelect={onSelect}
              onHover={onHover}
            />
          ))}
        </tbody>
      </table>
    </section>
  );
}

function Heading(props: { column: Column; sorting: Sorting; onSort: (sorting: Sorting) => void }) {
  const { column, sorting, onSort } = props;
  const active = sorting.key === column.key;
  const order = active ? (sorting.descending ? "descending" : "ascending") : "none";
  return (
    <th aria-sort={order} data-numeric={column.numeric} scope="col">
      <button
        type="button"
        title={column.source}
        onClick={() => onSort({ key: column.key, descending: active && !sorting.descending })}
      >
        {column.heading}
        {column.unit && <small> {column.unit}</small>}
        <i aria-hidden="true">{order === "descending" ? "↓" : "↑"}</i>
      </button>
    </th>
  );
}

interface RowProps {
  study: string;
  trial: Trial;
  columns: Column[];
  selected: boolean;
  hovered: boolean;
  reachable: boolean;
  onSelect: (ref: TrialRef) => void;
  onHover: (ref: TrialRef | null) => void;
}

// a selection changes two rows of any number of them: the others are not drawn again
const TrialRow = memo(function TrialRow(props: RowProps) {
  const { study, trial, columns, selected, hovered, reachable, onSelect, onHover } = props;
  return (
    <tr
      data-trial={trial.number}
      data-hovered={hovered}
      aria-selected={selected}
      tabIndex={reachable ? 0 : -1}
      onClick={() => onSelect([study, trial.number])}
      onKeyDown={(event) => event.key === "Enter" && onSelect([study, trial.number])}
      onMouseEnter={() => onHover([study, trial.number])}
    >
      {columns.map((column) => (
        <td key={column.key} data-numeric={column.numeric}>
          {column.key === "outcome" ? <Outcome trial={trial} /> : column.text(trial)}
        </td>
      ))}
    </tr>
  );
});
