import { useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "../../components/Icon";
import { follow, isPlain } from "../../links";
import { count } from "../../results/format";
import { useEscape } from "../../useEscape";
import { useSlash } from "../../useSlash";
import { linkToHub } from "../link";
import { KindMark } from "../parts";
import { type Found, type Indexed, marked, search } from "../search";
import { KINDS } from "../words";
import type { Network } from "./network";

/** How many entries the search field offers: of one kind, and of each of several. */
const OFFERED = 8;
const OF_EACH = 4;

interface Props {
  entries: Indexed[];
  /** The entries that are there on the day that is shown. */
  present: Network;
  query: string;
  onQuery: (query: string) => void;
  linkOf: (key: string) => string;
  onChoose: (key: string) => void;
  /** Point an entry out on the map. */
  onHint: (key: string | null) => void;
  onList: (address: string) => void;
}

/** Finds an entry by words. The keys go through what is found, and the map points it out. */
export function Find(props: Props) {
  const { entries, present, query, onQuery, linkOf, onChoose, onHint, onList } = props;
  const field = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const root = useRef<HTMLDivElement>(null);
  /** The entry the keys or the pointer went to: it stays the one while entries come and go. */
  const [picked, setPicked] = useState<string | null>(null);
  const isAsked = query.trim() !== "";
  /** Of today, as in the list. */
  const all = useMemo(() => (isAsked ? search(entries, query) : []), [entries, query, isAsked]);
  const found = useMemo(
    () => all.filter(({ entry }) => present.byKey.has(entry.key)),
    [all, present],
  );
  const groups = useMemo(() => groupsOf(found), [found]);
  const rows = groups.flatMap(({ rows }) => rows);
  const order = rows.map(({ entry }) => entry.key);
  const at = Math.max(0, picked === null ? 0 : order.indexOf(picked));
  const active = order[at] ?? null;
  const hint = useRef(onHint);
  hint.current = onHint;
  useEffect(() => hint.current(active), [active]);
  useSlash(field);
  useEscape("document", root, isAsked ? () => close() : null);

  const close = () => {
    if (root.current?.contains(document.activeElement)) field.current?.focus();
    onQuery("");
  };

  const go = (by: number) => {
    const to = (at + by + rows.length) % rows.length;
    setPicked(order[to] ?? null);
    list.current?.querySelectorAll("a[data-key]")[to]?.scrollIntoView({ block: "nearest" });
  };
  const address = linkToHub({ query, kind: null });
  return (
    <div ref={root} className="atlas-find" data-over data-asked={isAsked}>
      <label>
        <Icon name="search" />
        <input
          ref={field}
          type="search"
          className="shown"
          value={query}
          placeholder="Find an entry"
          aria-label="Find an entry"
          aria-controls={isAsked ? "atlas-found" : undefined}
          aria-activedescendant={active === null ? undefined : `found ${active}`}
          autoComplete="off"
          onChange={(event) => {
            onQuery(event.target.value);
            setPicked(null);
          }}
          onKeyDown={(event) => {
            const { key } = event;
            if (key === "Enter" && active !== null) onChoose(active);
            else if (key === "ArrowDown" && rows.length > 0) go(1);
            else if (key === "ArrowUp" && rows.length > 0) go(-1);
            else return;
            event.preventDefault();
          }}
        />
        <kbd>/</kbd>
      </label>
      <span className="hidden" role="status">
        {isAsked && count(found.length, "match", "matches")}
      </span>
      {isAsked && (
        <div ref={list} id="atlas-found" className="atlas-found">
          {found.length === 0 && <p>Nothing found</p>}
          {groups.map(({ kind, total, rows }) => (
            <section key={kind} aria-label={KINDS[kind].many}>
              <h2>
                {KINDS[kind].many} <span>{total}</span>
              </h2>
              <ul>
                {rows.map(({ entry, why }) => {
                  const mark = present.byKey.get(entry.key);
                  const said = why ?? mark?.line;
                  return (
                    <li key={entry.key}>
                      <a
                        id={`found ${entry.key}`}
                        href={linkOf(entry.key)}
                        data-key={entry.key}
                        data-active={entry.key === active}
                        onPointerMove={() => {
                          setPicked(entry.key);
                          onHint(entry.key); // also if it was the active one before
                        }}
                        onClick={(event) => {
                          if (isPlain(event)) follow(event, () => onChoose(entry.key));
                        }}
                      >
                        <KindMark kind={kind} />
                        <span>
                          <strong>
                            {marked(entry.title, query).map(({ text, isFound, from }) =>
                              isFound ? <mark key={from}>{text}</mark> : text,
                            )}
                          </strong>
                          {said && <span>{said}</span>}
                        </span>
                        {mark?.detector && <em>{mark.detector}</em>}
                      </a>
                    </li>
                  );
                })}
              </ul>
            </section>
          ))}
          {all.length > rows.length && (
            <a
              className="atlas-all"
              href={address}
              onClick={(event) => {
                if (isPlain(event)) follow(event, () => onList(address));
              }}
            >
              All {all.length} matches
              <Icon name="next" />
            </a>
          )}
        </div>
      )}
    </div>
  );
}

/** What is found, by kind: that of the best match first. */
function groupsOf(found: Found[]) {
  const kinds = [...new Set(found.map(({ entry }) => entry.kind))];
  return kinds.map((kind) => {
    const of = found.filter(({ entry }) => entry.kind === kind);
    return { kind, total: of.length, rows: of.slice(0, kinds.length === 1 ? OFFERED : OF_EACH) };
  });
}
