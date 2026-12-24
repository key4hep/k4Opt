import { useEffect, useRef, useState } from "react";
import { Icon } from "../components/Icon";
import { count } from "../results/format";
import { Filter } from "./Filter";
import {
  type Asked,
  type Counts,
  FACET_NAMES,
  FACETS,
  type Facet,
  type Indexed,
  orderOf,
  SORTS,
  type Sort,
  shownAs,
  VIEWS,
  type View,
} from "./search";

/** The filters in their order; several facets that few look for share one. */
const FILTERS: [name: string, facets: Facet[]][] = [
  ["Detector", ["detector"]],
  ["Sample", ["sample"]],
  ["Parameter", ["parameter"]],
  ["Objective", ["objective"]],
  ["Building blocks", ["problem", "evaluator", "strategy", "file"]],
  ["Key4hep", ["key4hep"]],
  ["More", ["topic", "author", "nested"]],
];
const ALWAYS: Facet[] = ["detector", "key4hep"];

interface Props {
  studies: Indexed[];
  asked: Asked;
  onAsk: (asked: Asked) => void;
  counts: Counts;
  /** How many studies match. */
  found: number;
}

/** What the list of studies is searched, filtered and sorted by. */
export function Toolbar({ studies, asked, onAsk, counts, found }: Props) {
  const { query, chosen } = asked;
  const field = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const press = (event: KeyboardEvent) => {
      if (event.key !== "/" || event.ctrlKey || event.metaKey || event.altKey) return;
      if (event.target instanceof Element && event.target.closest("input, select, textarea"))
        return;
      event.preventDefault();
      field.current?.focus();
      field.current?.select();
    };
    window.addEventListener("keydown", press);
    return () => window.removeEventListener("keydown", press);
  }, []);
  const toggle = (facet: Facet, value: string) => {
    const held = chosen[facet] ?? [];
    const next = held.includes(value) ? held.filter((v) => v !== value) : [...held, value];
    onAsk({ ...asked, chosen: { ...chosen, [facet]: next } });
  };
  const active = FACET_NAMES.flatMap((facet) =>
    (chosen[facet] ?? []).map((value) => ({ facet, value })),
  );
  // a filter whose choices every study has filters nothing
  const isUseful = (facet: Facet) =>
    ALWAYS.includes(facet) ||
    new Set(studies.map(({ values }) => [...values[facet]].sort().join("\n"))).size > 1;
  const isNarrowed = active.length > 0 || query.trim() !== "";
  return (
    <search className="toolbar">
      <div className="toolbar-top">
        <h1>Detector studies</h1>
        <label className="search">
          <Icon name="search" />
          <span className="hidden">Search the studies</span>
          <input
            ref={field}
            type="search"
            className="shown"
            value={query}
            placeholder="Search detector, sample, evaluator, author …"
            onChange={(event) => onAsk({ ...asked, query: event.target.value })}
            onKeyDown={(event) => {
              if (event.key !== "Escape") return;
              event.preventDefault(); // some browsers clear the field themselves
              if (query === "") field.current?.blur();
              else onAsk({ ...asked, query: "" });
            }}
          />
          <kbd title="Press / to search">/</kbd>
        </label>
      </div>
      <div className="toolbar-row">
        <div className="filters">
          {FILTERS.map(([name, all]) => [name, all.filter(isUseful)] as const)
            .filter(([, facets]) => facets.length > 0)
            .map(([name, facets]) => (
              <Filter
                key={name}
                name={name}
                facets={facets}
                studies={studies}
                chosen={chosen}
                counts={counts}
                onToggle={toggle}
              />
            ))}
        </div>
        <div className="toolbar-end">
          <span role="status">
            {isNarrowed
              ? `${found} of ${count(studies.length, "study", "studies")}`
              : count(studies.length, "study", "studies")}
          </span>
          <CopyLink />
          <label className="order">
            <span className="hidden">Order</span>
            <select
              value={orderOf(asked)}
              onChange={(event) => {
                const sort = event.target.value as Sort;
                onAsk({ ...asked, sort: sort === "best" ? null : sort });
              }}
            >
              {query.trim() !== "" && <option value="best">Best match</option>}
              {Object.entries(SORTS).map(([sort, called]) => (
                <option key={sort} value={sort}>
                  {called}
                </option>
              ))}
            </select>
            <Icon name="down" />
          </label>
          <fieldset className="views" aria-label="Show the studies as">
            {(Object.keys(VIEWS) as View[]).map((view) => (
              <button
                key={view}
                type="button"
                aria-pressed={asked.as === view}
                title={`Show as ${VIEWS[view].toLowerCase()}`}
                onClick={() => onAsk({ ...asked, as: view })}
              >
                <Icon name={view} />
                <span>{VIEWS[view]}</span>
              </button>
            ))}
          </fieldset>
        </div>
      </div>
      {active.length > 0 && (
        <div className="active">
          {active.map(({ facet, value }) => (
            <button
              type="button"
              key={`${facet} ${value}`}
              onClick={() => toggle(facet, value)}
              aria-label={`Remove ${FACETS[facet].called}: ${shownAs(facet, value)}`}
            >
              <span>{FACETS[facet].called}</span> {shownAs(facet, value)}
              <Icon name="close" />
            </button>
          ))}
          <button type="button" onClick={() => onAsk({ ...asked, chosen: {} })}>
            Clear all
          </button>
        </div>
      )}
    </search>
  );
}

/** A button that copies the address, which holds the search, the filters and the order. */
function CopyLink() {
  const [isCopied, setCopied] = useState(false);
  const said = isCopied ? "Link copied" : "Copy the link to this list";
  return (
    <button
      type="button"
      className="button quiet square"
      title={said}
      aria-label={said}
      onClick={
        () =>
          void navigator.clipboard
            ?.writeText(location.href)
            .then(() => setCopied(true))
            .catch(() => {}) // the browser keeps it to itself: the address bar has it
      }
      onBlur={() => setCopied(false)}
      onPointerLeave={() => setCopied(false)}
    >
      <Icon name={isCopied ? "done" : "link"} />
    </button>
  );
}
