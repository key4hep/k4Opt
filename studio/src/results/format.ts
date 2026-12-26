// How a value reads: the rules of k4opt/visualization/text.py, which tests/expected.json checks
// these against. Change both together.

export type Scalar = string | number | boolean;

const PREFIXES: [number, string][] = [
  [1e12, "T"],
  [1e9, "G"],
  [1e6, "M"],
  [1e3, "k"],
];

/** `name` as a unit is shown: none for a number of no unit (`1`). */
export function shownUnit(name: string | null): string | null {
  return name === null || name === "" || name === "1" ? null : name;
}

/** `value` to `digits` significant digits, as Python's `g` format writes it but for the padding
 * of its exponent. */
function digitsOf(value: number, digits: number): string {
  let rounded = value.toExponential(digits - 1);
  // a tie goes to the even digit in Python, and away from zero in JavaScript
  const tie = new RegExp(`^(-?\\d\\.?\\d{${digits - 1}})50*e(.+)$`).exec(value.toExponential(60));
  if (tie?.[1] && Number(tie[1].at(-1)) % 2 === 0) rounded = `${tie[1]}e${tie[2]}`;
  const [mantissa = "", power = ""] = rounded.split("e");
  const exponent = Number(power);
  if (exponent >= -4 && exponent < digits)
    return withoutZeros(Number(rounded).toFixed(digits - 1 - exponent));
  return `${withoutZeros(mantissa)}e${exponent}`;
}

function withoutZeros(text: string): string {
  return text.includes(".") ? text.replace(/\.?0+$/, "") : text;
}

/** How many significant digits of `value` are shown: four, or down to the second one of its
 * `uncertainty`, as many as a number holds. */
function digitsShown(value: number, uncertainty: number | null): number {
  if (!uncertainty) return 4;
  const [first = 0, last = 0] = [value, uncertainty].map((each) =>
    Number(each.toExponential(1).split("e")[1]),
  );
  return Math.max(4, Math.min(first - last + 2, 15));
}

/** `value` in `unit`, with its uncertainty if it has one: four significant digits, or as many as the
 * uncertainty resolves (a whole number below a million exactly), a value of no unit from 10 000 on
 * by its SI prefix. */
export function number(
  value: Scalar,
  unit: string | null = null,
  uncertainty: number | null = null,
): string {
  const shown = shownUnit(unit);
  const digits = typeof value === "number" ? digitsShown(value, uncertainty) : 4;
  // 999 950 reads as 1 M, not as 1000 k, and 9999.6 as 10 k, but with an uncertainty of 12 as
  // 999.95 k and 9999.6
  const rounded = typeof value === "number" ? Math.abs(Number(digitsOf(value, digits))) : 0;
  let text: string;
  if (typeof value === "boolean") text = value ? "True" : "False";
  else if (typeof value === "string") text = value;
  else if (shown === null && rounded >= 1e4) {
    const [factor, prefix] = PREFIXES.find(([size]) => rounded >= size) ?? [1, ""];
    const spread = uncertainty === null ? "" : ` ± ${digitsOf(uncertainty / factor, 2)}`;
    return `${digitsOf(value / factor, digits)}${spread} ${prefix}`;
  } else if (Math.abs(value) < 1e6 && Number.isInteger(value)) text = String(value);
  else text = digitsOf(value, digits);
  if (uncertainty !== null) text += ` ± ${digitsOf(uncertainty, 2)}`;
  return shown === null ? text : `${text} ${shown}`;
}

/** A value as it is, with every digit. */
export function exact(value: Scalar): string {
  if (typeof value === "boolean") return value ? "True" : "False";
  return String(value);
}

/** The value of a parameter: a number rounded, but a choice as it is, a name among others, which
 * rounding could make another's. */
export function parameterText(
  { isCategorical, unit }: { isCategorical: boolean; unit: string | null },
  value: Scalar,
): string {
  if (!isCategorical) return number(value, unit);
  const shown = shownUnit(unit);
  return shown === null ? exact(value) : `${exact(value)} ${shown}`;
}

function roundedToEven(value: number): number {
  const below = Math.floor(value);
  return value - below === 0.5 ? below + (below % 2) : Math.round(value);
}

/** `seconds` as a duration reads: `0.2 ms`, `4.1 s`, `29 min 16 s`, `2 h 05 min`. */
export function duration(seconds: number): string {
  const milliseconds = Number(digitsOf(seconds * 1000, 2));
  // 0.996 s reads as 1 s, not as 1e3 ms; 170 ms, not 1.7e2 ms
  if (milliseconds < 1000)
    return `${milliseconds < 100 ? digitsOf(seconds * 1000, 2) : milliseconds} ms`;
  if (seconds < 60) return `${digitsOf(seconds, 2)} s`;
  const whole = roundedToEven(seconds);
  if (whole < 3600) return `${Math.floor(whole / 60)} min ${whole % 60} s`;
  const minutes = Math.floor((whole % 3600) / 60);
  return `${Math.floor(whole / 3600)} h ${String(minutes).padStart(2, "0")} min`;
}

const MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ");

/** The time `iso` names, in UTC as a date reads; as it is if it reads as no time. A time without an
 * offset is one in UTC, as k4opt takes it: a browser would take it in the reader's own zone. */
export function when(iso: string): string {
  const isLocal = /^\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d(\.\d+)?)?$/.test(iso);
  const moment = new Date(isLocal ? `${iso}Z` : iso);
  if (Number.isNaN(moment.getTime())) return iso;
  const [hours, minutes] = [moment.getUTCHours(), moment.getUTCMinutes()].map((part) =>
    String(part).padStart(2, "0"),
  );
  const month = MONTHS[moment.getUTCMonth()];
  return `${moment.getUTCDate()} ${month} ${moment.getUTCFullYear()}, ${hours}:${minutes} UTC`;
}

/** The day `iso` is on, as `when` has it. */
export const day = (iso: string) => when(iso).split(",")[0] ?? iso;

/** `1 trial`, `2 trials`. */
export function count(n: number, word: string, words = `${word}s`): string {
  return `${n} ${n === 1 ? word : words}`;
}
