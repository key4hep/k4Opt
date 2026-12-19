// Which trials of a study the reader keeps: by how they ended, and by cuts on what they have values
// of. One filter for the figure, the table and the counts. It judges no trial: which are feasible or
// on the Pareto front stays the study's own, whatever is left out.

import { type Group, groupOf, NAMES, type Quantity } from "./figure/draw";
import { exact, number, type Scalar } from "./results/format";
import type { Trial } from "./results/read";

/** The values of one quantity that are kept: a range, its ends among them and either of them open,
 * or some of the names to choose from. */
export type Cut = { low: number | null; high: number | null } | { choices: ReadonlySet<Scalar> };

export interface Filter {
  /** The outcomes left out. */
  without: ReadonlySet<Group>;
  /** The cuts, by the key of their quantity. A trial has to pass every one. */
  cuts: ReadonlyMap<string, Cut>;
  /** Whether the trials left out stay in sight, faint, or are not shown at all. */
  showsExcluded: boolean;
}

export const EVERYTHING: Filter = { without: new Set(), cuts: new Map(), showsExcluded: true };

/** Whether a trial's recorded `value`, every digit of it, passes `cut`; one it has none of does not. */
function passes(value: Scalar | null, cut: Cut): boolean {
  if (value === null) return false;
  if ("choices" in cut) return cut.choices.has(value);
  return (
    typeof value === "number" &&
    (cut.low === null || value >= cut.low) &&
    (cut.high === null || value <= cut.high)
  );
}

/** The numbers of the trials `filter` keeps; `null` where it leaves out none by asking nothing. */
export function matchingOf(
  trials: Trial[],
  quantities: Quantity[],
  { without, cuts }: Filter,
): ReadonlySet<number> | null {
  if (without.size === 0 && cuts.size === 0) return null;
  const asked = quantities.flatMap((quantity) => {
    const cut = cuts.get(quantity.key);
    return cut ? [{ quantity, cut }] : [];
  });
  return new Set(
    trials
      .filter(
        (trial) =>
          !without.has(groupOf(trial)) &&
          asked.every(({ quantity, cut }) => passes(quantity.value(trial), cut)),
      )
      .map((trial) => trial.number),
  );
}

/** `filter` with `cut` on the quantity `key`, or with none on it. */
export function withCut(filter: Filter, key: string, cut: Cut | null): Filter {
  const cuts = new Map(filter.cuts);
  if (cut === null) cuts.delete(key);
  else cuts.set(key, cut);
  return { ...filter, cuts };
}

/** The units `trials` have `quantity` in. A cut is on numbers of one unit only. */
export function unitsOf(quantity: Quantity, trials: Trial[]): (string | null)[] {
  return [...new Set(trials.filter((t) => quantity.value(t) !== null).map(quantity.unit))];
}

const POWERS: Record<string, number> = { k: 3, M: 6, G: 9, T: 12 };
const NUMBER = /^([+-]?(?:\d+\.?\d*|\.\d+))(?:e([+-]?\d+)| ?([kMGT]))?$/i;

/** The number `text` writes; `null` if it is none. One without a unit may have an SI prefix, as
 * Studio writes it (`150 M`); beside a unit it would be read as part of the unit. */
export function parsed(text: string, unit: string | null): number | null {
  const [, digits, power, prefix] = NUMBER.exec(text.trim()) ?? [];
  if (digits === undefined) return null;
  const size = prefix === undefined ? Number(power ?? 0) : POWERS[prefix];
  if (size === undefined || (prefix !== undefined && unit !== null)) return null;
  const value = Number(`${digits}e${size}`);
  // one too large or too small for a number is none, rather than infinite or zero
  const isLost = value === 0 && /[1-9]/.test(digits);
  return Number.isFinite(value) && !isLost ? value : null;
}

/** `value` in the few digits Studio gives a number, where they are all of it, and in full where not:
 * a cut reads as it applies. With an SI prefix only if it is of no `unit`. */
function digits(value: number, unit: string | null): string {
  const short = number(value);
  return unit === null && parsed(short, null) === value ? short : exact(value);
}

/** The same with its unit. */
export function precisely(value: number, unit: string | null): string {
  return unit === null ? digits(value, unit) : `${digits(value, unit)} ${unit}`;
}

/** What `cut` asks of `quantity`: `Readout channels ≤ 150 M`. */
export function cutText(quantity: Quantity, cut: Cut, unit: string | null): string {
  if ("choices" in cut) {
    const names = [...cut.choices].map(exact).join(", ");
    return `${quantity.apart}: ${names === "" ? "none" : unit === null ? names : `${names} ${unit}`}`;
  }
  const { low, high } = cut;
  if (low !== null && low === high) return `${quantity.apart} = ${precisely(low, unit)}`;
  if (low !== null && high !== null)
    return `${quantity.apart} ${digits(low, unit)} to ${precisely(high, unit)}`;
  return low === null
    ? `${quantity.apart} ≤ ${precisely(high ?? Number.POSITIVE_INFINITY, unit)}`
    : `${quantity.apart} ≥ ${precisely(low, unit)}`;
}

/** How many trials `matching` holds, and what it was asked, for an image, which stands alone. */
export function filterText(
  filter: Filter,
  quantities: Quantity[],
  trials: Trial[],
  matching: ReadonlySet<number>,
): string {
  const asked = quantities.flatMap((quantity) => {
    const cut = filter.cuts.get(quantity.key);
    return cut ? [cutText(quantity, cut, unitsOf(quantity, trials)[0] ?? null)] : [];
  });
  const left = (Object.keys(NAMES) as Group[])
    .filter((group) => filter.without.has(group))
    .map((group) => NAMES[group]);
  if (left.length > 0) asked.push(`without ${left.join(", ")}`);
  return `${matching.size} of ${trials.length} trials match: ${asked.join("; ")}`;
}
