import { type ReactNode, useState } from "react";
import { Icon } from "../components/Icon";
import { useMenu } from "../useMenu";
import type { Entry } from "./entry";
import {
  type Chosen,
  type Counts,
  FACETS,
  type Facet,
  type Indexed,
  plain,
  shownAs,
} from "./search";
import { toneOf } from "./words";

/** From how many choices on a menu has a field to find one, and how many it shows at first. */
const LONG = 10;
const SHOWN = 8;
const SHOWN_OF_SEVERAL = 4;

interface Props {
  name: string;
  /** What is chosen in it: one facet, or several that have a heading each. */
  facets: Facet[];
  studies: Indexed[];
  chosen: Chosen;
  counts: Counts;
  onToggle: (facet: Facet, value: string) => void;
}

/** A menu of what to filter the studies by, each choice with the number of studies that have it. */
export function Filter(props: Props) {
  const { name, facets, chosen } = props;
  const { panel, open } = useMenu();
  const [isOpen, setOpen] = useState(false);
  const active = facets.reduce((n, facet) => n + (chosen[facet]?.length ?? 0), 0);
  return (
    <>
      <button
        type="button"
        className="button filter"
        data-on={active > 0}
        aria-expanded={isOpen}
        onClick={(event) => open(event.currentTarget)}
      >
        {name}
        {active > 0 && <b>{active}</b>}
        <Icon name="down" />
      </button>
      <div
        ref={panel}
        popover="auto"
        className="sheet offers"
        role="dialog"
        aria-label={name}
        // there for the first key, and until the button has the keyboard again
        onBeforeToggle={(event) => event.newState === "open" && setOpen(true)}
        onToggle={(event) => event.newState === "closed" && setOpen(false)}
      >
        {isOpen && <Choices {...props} />}
      </div>
    </>
  );
}

function Choices({ name, facets, studies, chosen, counts, onToggle }: Props) {
  const [query, setQuery] = useState("");
  const [whole, setWhole] = useState<Facet[]>([]);
  const all = facets.map((facet) => [facet, [...counts(facet)]] as const);
  const isLong = all.reduce((n, [, choices]) => n + choices.length, 0) > LONG;
  const asked = plain(query).trim();
  const most = facets.length > 1 ? SHOWN_OF_SEVERAL : SHOWN;
  const found = all
    .map(([facet, choices]) => ({
      facet,
      choices,
      matching: choices.filter(([value]) =>
        [shownAs(facet, value), value].some((text) => plain(text).includes(asked)),
      ),
    }))
    .filter(({ matching }) => matching.length > 0);
  return (
    <>
      {isLong && (
        <input
          type="search"
          className="narrow shown"
          placeholder="Find"
          aria-label={`Find in ${name}`}
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
      )}
      {found.map(({ facet, choices, matching }) => {
        const groups = groupsOf(
          facet,
          matching,
          new Map(choices),
          studies.map((s) => s.entry),
        );
        const isWhole = whole.includes(facet) || asked !== "";
        const isNested = facet === "detector";
        const limit = isWhole || isNested || facet === "key4hep" ? Number.POSITIVE_INFINITY : most;
        const kept = groups.map(({ called, of }) => ({
          called,
          // what is chosen is there, however rare
          of: of.filter(({ value }, i) => i < limit || chosen[facet]?.includes(value)),
        }));
        const hidden = matching.length - kept.reduce((n, { of }) => n + of.length, 0);
        return (
          <section key={facet} aria-label={FACETS[facet].called}>
            {facets.length > 1 && <h3>{FACETS[facet].called}</h3>}
            {kept.map(({ called, of }) => (
              <Group key={called} called={called}>
                {of.map(({ value, n, isInner = false, reads = shownAs(facet, value) }) => (
                  <label key={value} className="offer" data-inner={isInner} data-none={n === 0}>
                    <input
                      type="checkbox"
                      checked={chosen[facet]?.includes(value) ?? false}
                      onChange={() => onToggle(facet, value)}
                    />
                    <span className="box">
                      <Icon name="done" />
                    </span>
                    <span>
                      {isNested && !isInner && (
                        <i className="tone" data-tone={toneOf(conceptOf(value, studies))} />
                      )}
                      {reads}
                    </span>
                    <span className="n">{n}</span>
                  </label>
                ))}
              </Group>
            ))}
            {hidden > 0 && (
              <button type="button" className="rest" onClick={() => setWhole([...whole, facet])}>
                Show all {matching.length} {FACETS[facet].all}
              </button>
            )}
          </section>
        );
      })}
      {found.length === 0 && (
        <p className="none">{asked === "" ? "Nothing to choose" : "Nothing matches"}</p>
      )}
    </>
  );
}

function Group({ called, children }: { called: string | null; children: ReactNode }) {
  return (
    <>
      {called !== null && <h3>{called}</h3>}
      {children}
    </>
  );
}

const conceptOf = (value: string, studies: Indexed[]) =>
  studies.some(({ entry }) => entry.detector.concept === value) ? value : null;

interface Choice {
  value: string;
  n: number;
  isInner?: boolean;
  reads?: string;
}

/** The choices of a facet in the order they are shown: the most common first, the models of a detector
 * below its concept, builds by day, particle guns apart from other samples. */
function groupsOf(
  facet: Facet,
  choices: [string, number][],
  counts: Map<string, number>,
  entries: Entry[],
): { called: string | null; of: Choice[] }[] {
  const common = choices
    .map(([value, n]) => ({ value, n }))
    .sort((a, b) => b.n - a.n || a.value.localeCompare(b.value, "en", { numeric: true }));
  if (facet === "detector") {
    const concepts = new Map(entries.map(({ detector: d }) => [d.model, d.concept]));
    const tops = common.filter(({ value }) => (concepts.get(value) ?? null) === null);
    // a model found by its name brings its concept
    for (const { value } of common) {
      const concept = concepts.get(value);
      if (concept && !tops.some((top) => top.value === concept))
        tops.push({ value: concept, n: counts.get(concept) ?? 0 });
    }
    return [
      {
        called: null,
        of: tops.flatMap((top) => [
          top,
          ...common
            .filter(({ value }) => value !== top.value && concepts.get(value) === top.value)
            .sort((a, b) => a.value.localeCompare(b.value, "en", { numeric: true }))
            .map((each) => ({ ...each, isInner: true })),
        ]),
      },
    ];
  }
  if (facet === "key4hep") {
    const kinds = [
      ["Releases", "Release "],
      ["Nightlies", "Nightly "],
    ] as const;
    const byDay = [...common].sort((a, b) => b.value.localeCompare(a.value));
    const isOf = (value: string, start: string) =>
      value.startsWith(start) && /^\d{4}-\d\d-\d\d$/.test(value.slice(start.length));
    return [
      ...kinds.map(([called, start]) => ({
        called,
        of: byDay
          .filter(({ value }) => isOf(value, start))
          .map((each) => ({ ...each, reads: each.value.slice(start.length) })),
      })),
      { called: "Other", of: byDay.filter(({ value }) => !kinds.some(([, s]) => isOf(value, s))) },
    ].filter(({ of }) => of.length > 0);
  }
  if (facet === "sample") {
    const fired = new Set(entries.flatMap((e) => e.samples.map((s) => s.particle)));
    const guns = common.filter(({ value }) => fired.has(value));
    const others = common.filter(({ value }) => !fired.has(value));
    if (guns.length > 0 && others.length > 0)
      return [
        { called: "Particle gun", of: guns },
        { called: "Other samples", of: others },
      ];
  }
  return [{ called: null, of: common }];
}
