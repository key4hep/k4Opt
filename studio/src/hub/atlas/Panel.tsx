import {
  type MouseEvent,
  type PointerEvent,
  type ReactNode,
  type RefObject,
  useMemo,
  useRef,
  useState,
} from "react";
import { listed } from "../../catalog/words";
import { Icon } from "../../components/Icon";
import { follow, isPlain } from "../../links";
import { includedIn, type Named, partsOf, problemsNamed, studiesOf, usesOf } from "../connections";
import { linkToHub } from "../link";
import { KindMark } from "../parts";
import type { Entry, Hub, Kind } from "../read";
import { KINDS } from "../words";
import type { Network } from "./network";
import { Picture } from "./Picture";

/** How many entries of a group are listed at first. */
const FIRST = 5;

interface Props {
  ref: RefObject<HTMLElement | null>;
  title: RefObject<HTMLHeadingElement | null>;
  hub: Hub;
  network: Network;
  entry: Entry;
  canGoBack: boolean;
  linkOf: (key: string) => string;
  onBack: () => void;
  onClear: () => void;
  onChoose: (key: string) => void;
  /** Point an entry out on the map. */
  onHint: (key: string | null) => void;
  onOpen: () => void;
}

/** The chosen entry: what it is, a picture of its connections, and all of them as links. */
export function Panel(props: Props) {
  const { ref, title, hub, network, entry, canGoBack, linkOf } = props;
  const { onBack, onClear, onChoose, onHint, onOpen } = props;
  const mark = network.byKey.get(entry.key);
  const groups = useMemo(() => groupsOf(hub, entry), [hub, entry]);
  const sheet = useSheet(ref, onClear);
  return (
    // biome-ignore lint/a11y/useKeyWithClickEvents: Enter on a link is a click
    <aside
      ref={ref}
      className="atlas-panel glass"
      aria-label="Chosen entry"
      data-over
      data-size={sheet.size}
      onClick={(event: MouseEvent) => {
        const key = keyAt(event);
        if (key !== null && isPlain(event)) follow(event, () => onChoose(key));
      }}
      onPointerMove={(event) => onHint(keyAt(event))}
      onPointerLeave={() => onHint(null)}
    >
      <header onPointerDown={sheet.onDrag} onClickCapture={sheet.onClick}>
        <button
          type="button"
          className="atlas-grab"
          aria-label={sheet.size === "full" ? "Make smaller" : "Make larger"}
          onClick={sheet.onNext}
        />
        {canGoBack && (
          <button
            type="button"
            className="button square quiet"
            data-back
            aria-label="Back to the entry before"
            title="Back to the entry before"
            onClick={onBack}
          >
            <Icon name="next" />
          </button>
        )}
        <KindMark kind={entry.kind} />
        <span>{KINDS[entry.kind].one}</span>
        {mark?.detector && <em>{mark.detector}</em>}
        <button
          type="button"
          className="button square quiet"
          aria-label="Clear the choice"
          title="Clear the choice"
          onClick={onClear}
        >
          <Icon name="close" />
        </button>
      </header>
      <h2 ref={title} tabIndex={-1}>
        {entry.title}
      </h2>
      {mark?.line && <p>{mark.line}</p>}
      <a
        className="button primary"
        href={linkToHub({ key: entry.key })}
        onClick={(event) => {
          if (isPlain(event)) follow(event, onOpen);
        }}
      >
        Open page
        <Icon name="next" />
      </a>
      <Picture network={network} chosen={entry.key} />
      {groups.map((group) => (
        <Links key={`${entry.key} ${group.name}`} group={group} linkOf={linkOf} />
      ))}
    </aside>
  );
}

const keyAt = ({ target }: { target: EventTarget }) =>
  (target as Element).closest<HTMLElement>("[data-key]")?.dataset.key ?? null;

interface Row {
  key: string;
  /** `null` for what the Hub does not hold. */
  title: string | null;
  says: string[];
}
interface Group {
  kind: Kind;
  name: string;
  rows: Row[];
  /** What is said if there are none. */
  none?: string;
}

function Links({ group, linkOf }: { group: Group; linkOf: (key: string) => string }) {
  const { kind, name, rows, none } = group;
  const [isOpen, setOpen] = useState(false);
  const isFolded = !isOpen && rows.length > FIRST + 1;
  const said = (words: ReactNode, { says }: Row) => (
    <>
      <strong>{words}</strong>
      {says.length > 0 && <span>{says.join(" · ")}</span>}
    </>
  );
  return (
    <section>
      <h3>
        <KindMark kind={kind} />
        {name}
        {rows.length > 0 && <span>{rows.length}</span>}
      </h3>
      {rows.length === 0 && <p>{none}</p>}
      <ul>
        {(isFolded ? rows.slice(0, FIRST) : rows).map((row) => (
          <li key={row.key}>
            {row.title === null ? (
              <p>{said(<code>{row.key}</code>, row)}</p>
            ) : (
              <a href={linkOf(row.key)} data-key={row.key}>
                {said(row.title, row)}
              </a>
            )}
          </li>
        ))}
      </ul>
      {isFolded && (
        <button
          type="button"
          onClick={(event) => {
            // the button goes away: the keyboard goes on with the last that was there
            event.currentTarget.parentElement
              ?.querySelector<HTMLElement>("li:last-child a")
              ?.focus({ preventScroll: true });
            setOpen(true);
          }}
        >
          All {rows.length}
        </button>
      )}
    </section>
  );
}

const rowOf = ({ key, entry }: Named<Entry>, ...says: (string | false)[]): Row => ({
  key,
  title: entry?.title ?? null,
  says: [...(entry ? [] : ["Not in the Hub"]), ...says.filter((each) => each !== false)],
});
const titlesOf = (named: Named<Entry>[]) =>
  listed(named.map((each) => each.entry?.title ?? each.key));

/** All that is connected to an entry, by kind, the nearest first. */
function groupsOf(hub: Hub, entry: Entry): Group[] {
  const { kind, key } = entry;
  const made = (keys: string[]): Group[] => {
    const all = keys.map((problem) => partsOf(hub, problem));
    // several problems of a study may use the same, each in its own way
    const once = (rows: Row[]) =>
      [...new Map(rows.map((row) => [row.key, row])).values()].map((row) => {
        const alike = rows.filter(({ key }) => key === row.key);
        return { ...row, says: [...new Set(alike.flatMap(({ says }) => says))] };
      });
    const samples = all.flatMap(({ samples }) =>
      samples.map((each) =>
        rowOf(each, each.through.length > 0 && `through ${titlesOf(each.through)}`),
      ),
    );
    const evaluators = all.flatMap(({ evaluators, others }) => [
      ...evaluators.map((each) =>
        rowOf(
          each,
          each.bindings.length > 1 && `as ${listed(each.bindings)}`,
          each.reads.length > 0 && `reads ${listed(each.reads)}`,
        ),
      ),
      ...others.map((code) => ({ key: code, title: null, says: ["Not from the Hub"] })),
    ]);
    return [
      { kind: "samples" as const, name: "Samples", rows: once(samples) },
      { kind: "evaluator" as const, name: "Evaluators", rows: once(evaluators) },
    ].filter(({ rows }) => rows.length > 0);
  };
  if (kind === "study") {
    const problems = problemsNamed(hub, entry);
    const runs = (problem: string) =>
      entry.configurations.filter((each) => each.problem === problem).map(({ name }) => name);
    return [
      {
        kind: "problem",
        name: "Problems",
        rows: problems.map((each) => rowOf(each, runs(each.key).join(", "))),
        none: "It names no problem.",
      },
      ...made(problems.map((each) => each.key)),
    ];
  }
  if (kind === "problem") {
    const rows = studiesOf(hub, key).map(({ study, runs }) =>
      rowOf({ key: study.key, entry: study }, runs.join(", ")),
    );
    const none = "No study in the Hub uses it yet.";
    return [{ kind: "study", name: "Studies", rows, none }, ...made([key])];
  }
  const { problems, samples, studies } = usesOf(hub, key);
  const plain = (all: Entry[]) => all.map((each) => rowOf({ key: each.key, entry: each }));
  const others: Group[] = [
    { kind: "study", name: "Studies", rows: plain(studies) },
    { kind: "samples", name: "Included in", rows: plain(samples) },
    {
      kind: "samples",
      name: "Includes",
      rows: kind === "samples" ? includedIn(hub, entry).map((each) => rowOf(each)) : [],
    },
  ];
  return [
    {
      kind: "problem",
      name: "Problems",
      rows: problems.map(({ problem, through }) =>
        rowOf(
          { key: problem.key, entry: problem },
          through.length > 0 && `through ${titlesOf(through)}`,
        ),
      ),
      none: `No problem in the Hub uses ${kind === "samples" ? "them" : "it"} yet.`,
    },
    ...others.filter(({ rows }) => rows.length > 0),
  ];
}

const SIZES = ["peek", "half", "full"] as const;
/** How much of the map each size covers: styles/atlas.css. */
const SHARES = { peek: 0.22, half: 0.46, full: 0.9 };

/** On a phone the panel is a sheet, whose header is dragged to one of three sizes, or away. */
function useSheet(panel: RefObject<HTMLElement | null>, onClear: () => void) {
  const [size, setSize] = useState<(typeof SIZES)[number]>("half");
  const wasDragged = useRef(false);
  const settle = (element: HTMLElement, rest: number) => {
    const share = rest / (element.parentElement?.offsetHeight ?? 1);
    delete element.dataset.drag;
    element.style.height = "";
    if (share < SHARES.peek / 2) return onClear();
    const far = (each: keyof typeof SHARES) => Math.abs(SHARES[each] - share);
    const next = SIZES.reduce((best, each) => (far(each) < far(best) ? each : best));
    if (next === "peek") element.scrollTo(0, 0); // it shows the title, and does not scroll
    setSize(next);
  };
  return {
    size,
    onNext: () => setSize(size === "half" ? "full" : "half"),
    /** The click that ends a drag means no button; one of the keyboard does. */
    onClick: (event: MouseEvent) => {
      if (wasDragged.current && event.detail > 0) event.stopPropagation();
      wasDragged.current = false;
    },
    onDrag: ({ clientY, timeStamp }: PointerEvent) => {
      wasDragged.current = false;
      const { current: element } = panel;
      if (!element || !window.matchMedia("(max-width: 760px)").matches) return;
      const full = element.offsetHeight + clientY;
      let last = { y: clientY, at: timeStamp, speed: 0 };
      const listening = new AbortController();
      const { signal } = listening;
      const move = ({ clientY: y, timeStamp: at }: globalThis.PointerEvent) => {
        if (!wasDragged.current && Math.abs(y - clientY) < 5) return;
        wasDragged.current = true;
        element.dataset.drag = "true";
        element.style.height = `${full - y}px`;
        last = { y, at, speed: (y - last.y) / Math.max(1, at - last.at) };
      };
      const end = ({ timeStamp: at }: globalThis.PointerEvent) => {
        listening.abort();
        // where it would come to rest, unless it was held still before
        const on = at - last.at < 80 ? last.speed * 180 : 0;
        if (wasDragged.current && element.isConnected) settle(element, full - last.y - on);
      };
      window.addEventListener("pointermove", move, { signal });
      window.addEventListener("pointerup", end, { signal });
      window.addEventListener("pointercancel", end, { signal });
    },
  };
}
