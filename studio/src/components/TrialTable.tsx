import { type KeyboardEvent, memo, useEffect, useMemo, useRef, useState } from "react";
import type { Kept } from "../figure/draw";
import { type Column, columnsOf, type Sorting, sorted } from "../results/columns";
import { count } from "../results/format";
import type { Results, Trial, TrialRef } from "../results/read";
import { Icon } from "./Icon";
import { Outcome } from "./Outcome";

interface Props {
  results: Results;
  selected: TrialRef | null;
  hovered: TrialRef | null;
  /** The trials the reader keeps; `null` for all. */
  kept: Kept | null;
  /** The trial of the study above that this one tunes, which may have selected one of these. */
  above: Trial | null;
  sorting: Sorting;
  onSort: (sorting: Sorting) => void;
  onSelect: (ref: TrialRef | null) => void;
  onHover: (ref: TrialRef | null) => void;
  onGo: (study: string, trial: number | null) => void;
}

/** So many trials are listed whole. Of more, only the rows in sight are drawn and some around them:
 * the rest would take seconds with every cut and every sorting. */
const WHOLE = 200;
const DRAWN = 100;
const AROUND = 25;

/** The trials, sorted by any column: those kept first, the others faint below them, if at all. The
 * arrow keys move the selection. */
export function TrialTable(props: Props) {
  const { results, selected, hovered, kept, above, sorting, onSort, onSelect, onHover, onGo } =
    props;
  const columns = useMemo(() => columnsOf(results), [results]);
  const rows = useMemo(() => {
    const column = columns.find((each) => each.key === sorting.key);
    const all = column ? sorted(results.trials, column, sorting.descending) : results.trials;
    if (kept === null) return all;
    const matches = (trial: Trial) => kept.matching.has(trial.number);
    const excluded = kept.showsExcluded ? all.filter((trial) => !matches(trial)) : [];
    return [...all.filter(matches), ...excluded];
  }, [results, columns, sorting, kept]);
  const body = useRef<HTMLTableSectionElement>(null);
  const chosen = selected?.[1] ?? null;
  const at = rows.findIndex((trial) => trial.number === chosen);
  // the first of the rows drawn, and how high each is
  const [first, setFirst] = useState(0);
  const high = useRef(32);
  const isPart = rows.length > WHOLE;
  const from = isPart ? Math.max(0, Math.min(first, rows.length - DRAWN)) : 0;
  const drawn = isPart ? rows.slice(from, from + DRAWN) : rows;
  const widest = useMemo(
    () =>
      results.trials.length > WHOLE
        ? columns.map((column) =>
            results.trials.reduce((widest, trial) =>
              column.text(trial).length > column.text(widest).length ? trial : widest,
            ),
          )
        : null,
    [results, columns],
  );
  const used = above?.selected?.[1];
  const tag = used === undefined ? null : `best, used for trial ${above?.number}`;
  const isDrawn = at >= from && at < from + drawn.length;
  // whether the row that is chosen next is to have the keyboard
  const follows = useRef(false);

  // bring the selected row into view within the table, below its heading, when it is chosen and when
  // the rows are sorted; never by moving the page
  // biome-ignore lint/correctness/useExhaustiveDependencies: sorting moves the row, which is looked up here
  useEffect(() => {
    const view = body.current?.closest("section");
    const some = body.current?.querySelector<HTMLElement>("[data-trial]");
    if (some) high.current = some.offsetHeight;
    if (!view || at < 0) return;
    const heading = body.current?.closest("table")?.tHead?.offsetHeight ?? 0;
    const top = (body.current?.offsetTop ?? 0) + at * high.current; // drawn or not
    const covered = Number.parseFloat(getComputedStyle(view).paddingBottom); // by the footer
    const [highest, lowest] = [top - heading, top + high.current + covered - view.clientHeight];
    view.scrollTop = Math.max(lowest, Math.min(view.scrollTop, highest));
  }, [chosen, rows]);
  useEffect(() => {
    const row = body.current?.querySelector<HTMLElement>(`[data-trial="${chosen}"]`);
    if (!follows.current || !row) return; // not drawn yet: once it is scrolled to
    follows.current = false;
    row.focus();
  });

  // which rows are in sight, whether the table scrolls or, in a narrow window, the page. Looked up with
  // other rows as well, which move what is in sight without any scrolling
  useEffect(() => {
    if (!isPart) return;
    const scrolled = () => {
      const view = body.current?.closest("section");
      if (!body.current || !view) return;
      const seen = Math.max(0, view.getBoundingClientRect().top);
      const top = Math.floor((seen - body.current.getBoundingClientRect().top) / high.current);
      const next = Math.max(0, Math.min(top - AROUND, rows.length - DRAWN));
      // in steps, but to the first and the last row at once
      const isEnd = next === 0 || next === rows.length - DRAWN;
      if (next === from || (!isEnd && Math.abs(next - from) < AROUND / 2)) return;
      // a row that has the keyboard gives it to the table before it goes, and keeps it if it stays
      const active = document.activeElement; // the row, or the button in it
      const held = active?.closest("[data-trial]")?.getAttribute("data-trial");
      const stays = rows.slice(next, next + DRAWN).some((trial) => String(trial.number) === held);
      if (body.current.contains(active) && !stays) view.focus({ preventScroll: true });
      setFirst(next);
    };
    scrolled();
    document.addEventListener("scroll", scrolled, { capture: true, passive: true });
    return () => document.removeEventListener("scroll", scrolled, { capture: true });
  }, [isPart, from, rows]);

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
    // with none selected, from the row that has the keyboard
    const held = (event.target as Element).closest("[data-trial]")?.getAttribute("data-trial");
    const here = at < 0 ? rows.findIndex((trial) => String(trial.number) === held) : at;
    const to = { ArrowDown: here + 1, ArrowUp: here - 1, Home: 0, End: rows.length - 1 }[event.key];
    const next = to === undefined ? undefined : rows[Math.max(0, Math.min(to, rows.length - 1))];
    if (next === undefined) return;
    event.preventDefault();
    onSelect([results.id, next.number]);
    follows.current = true;
    const place = rows.indexOf(next);
    if (place < from || place >= from + drawn.length) setFirst(place - DRAWN / 2);
  };

  return (
    <section className="trials" aria-label="Trials" tabIndex={-1} onKeyDown={move}>
      {/* biome-ignore lint/a11y/noNoninteractiveElementToInteractiveRole: its rows are selected */}
      <table role="grid" aria-label="Trials" aria-rowcount={rows.length + 1}>
        <thead>
          <tr>
            {columns.map((column) => (
              <Heading key={column.key} column={column} sorting={sorting} onSort={onSort} />
            ))}
          </tr>
        </thead>
        <tbody ref={body} onMouseLeave={() => onHover(null)}>
          {isPart && <Rest rows={from} high={high.current} columns={columns.length} />}
          {drawn.map((trial, index) => (
            <TrialRow
              key={trial.number}
              study={results.id}
              trial={trial}
              columns={columns}
              selected={trial.number === chosen}
              hovered={trial.number === hovered?.[1]}
              index={from + index}
              reachable={trial.number === chosen || (index === 0 && !isDrawn)}
              tag={trial.number === used ? tag : null}
              excluded={kept !== null && !kept.matching.has(trial.number)}
              onSelect={onSelect}
              onHover={onHover}
              onGo={onGo}
            />
          ))}
          {isPart && (
            <Rest
              rows={rows.length - from - drawn.length}
              high={high.current}
              columns={columns.length}
            />
          )}
        </tbody>
        {widest && (
          <tfoot aria-hidden="true">
            <tr className="widths">
              {columns.map((column, index) => (
                <td key={column.key}>{contentOf(column, widest[index] as Trial, tag)}</td>
              ))}
            </tr>
          </tfoot>
        )}
      </table>
    </section>
  );
}

/** What a cell shows; beside the outcome of the trial the optimization selected, a `tag` that says so. */
function contentOf(column: Column, trial: Trial, tag: string | null) {
  if (column.key !== "outcome") return column.text(trial);
  return (
    <>
      <Outcome trial={trial} />
      {tag && <span className="tag">{tag}</span>}
    </>
  );
}

/** How many settings were tried for a trial, and the way to them. */
function Tried(props: {
  trial: Trial;
  inner: Results;
  reachable: boolean;
  onOpen: (inner: Results) => void;
}) {
  const { trial, inner, reachable, onOpen } = props;
  return (
    <button
      type="button"
      className="button quiet tried"
      tabIndex={reachable ? 0 : -1} // one row at a time, as the rows themselves
      aria-label={`See the ${count(inner.trials.length, "setting")} tried for trial ${trial.number}`}
      title="See them"
      onClick={(event) => {
        event.stopPropagation();
        onOpen(inner);
      }}
    >
      {inner.trials.length}
      <Icon name="next" />
    </button>
  );
}

/** The room of the rows that are not drawn. */
function Rest({ rows, high, columns }: { rows: number; high: number; columns: number }) {
  return (
    // biome-ignore lint/a11y/noAriaHiddenOnFocusable: an empty row, which takes no focus
    <tr className="rest" aria-hidden="true">
      <td colSpan={columns} style={{ height: rows * high }} />
    </tr>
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
  /** Its place among all rows, drawn or not. */
  index: number;
  reachable: boolean;
  tag: string | null;
  excluded: boolean;
  onSelect: (ref: TrialRef | null) => void;
  onHover: (ref: TrialRef | null) => void;
  onGo: Props["onGo"];
}

// a selection changes two rows of any number of them: the others are not drawn again
const TrialRow = memo(function TrialRow(props: RowProps) {
  const { study, trial, columns, selected, hovered, index, reachable, tag, excluded } = props;
  const { onSelect, onHover, onGo } = props;
  const pick = () => onSelect(selected ? null : [study, trial.number]);
  return (
    <tr
      data-trial={trial.number}
      aria-rowindex={index + 2}
      data-hovered={hovered}
      data-excluded={excluded}
      aria-selected={selected}
      tabIndex={reachable ? 0 : -1}
      onClick={pick}
      onKeyDown={(event) => event.key === "Enter" && event.target === event.currentTarget && pick()}
      onMouseEnter={() => onHover([study, trial.number])}
    >
      {columns.map((column) => (
        <td key={column.key} data-numeric={column.numeric}>
          {column.key === "tried" && trial.inner ? (
            <Tried
              trial={trial}
              inner={trial.inner}
              reachable={reachable}
              onOpen={(inner) => {
                onSelect([study, trial.number]); // which is where the way back leads
                onGo(inner.id, null);
              }}
            />
          ) : (
            contentOf(column, trial, tag)
          )}
        </td>
      ))}
    </tr>
  );
});
