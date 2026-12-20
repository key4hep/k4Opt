import { duration, number, parameterText, type Scalar, shownUnit } from "./format";
import type { Results, Trial } from "./read";

/** A column of the table of trials: what it is sorted by, and how that reads. */
export interface Column {
  key: string;
  heading: string;
  unit: string | null;
  /** What it shows in full, as the study names it. */
  source?: string;
  numeric: boolean;
  value: (trial: Trial) => Scalar | null;
  /** What sets values apart that are not to be compared: their unit, where a column has several. */
  group?: (trial: Trial) => string;
  text: (trial: Trial) => string;
}

export interface Sorting {
  key: string;
  descending: boolean;
}

/** The columns of the trials of `results`: each parameter and objective as Studio calls it. */
export function columnsOf(results: Results): Column[] {
  const { trials } = results;
  return [
    {
      key: "number",
      heading: "Trial",
      unit: null,
      numeric: true,
      value: (trial) => trial.number,
      text: (trial) => String(trial.number),
    },
    {
      key: "outcome",
      heading: "Outcome",
      unit: null,
      numeric: false,
      value: (trial) => (trial.pareto ? "Pareto front" : trial.outcome),
      text: (trial) => (trial.pareto ? "Pareto front" : trial.outcome),
    },
    ...(results.scope.isNested
      ? [
          {
            key: "tried",
            heading: "Settings tried",
            unit: null,
            source: "for each trial, of which the best is used",
            numeric: true,
            value: (trial: Trial) => trial.inner?.trials.length ?? null,
            text: (trial: Trial) => String(trial.inner?.trials.length ?? "—"),
          },
        ]
      : []),
    ...results.parameters.map((p): Column => {
      const held = (trial: Trial) => trial.candidate.get(p.name) ?? null;
      return {
        key: `parameter:${p.name}`,
        heading: p.called,
        unit: shownUnit(p.unit),
        source: `parameter ${p.name}`,
        numeric: trials.every((trial) => typeof (held(trial) ?? 0) === "number"),
        value: held,
        text: (trial) => {
          const value = held(trial);
          return value === null ? "—" : without(parameterText(p, value), p.unit);
        },
      };
    }),
    ...results.objectives.map((o): Column => {
      const unitOf = (trial: Trial) => shownUnit(trial.objectives.get(o.label)?.unit ?? null);
      const units = new Set(trials.filter((t) => t.objectives.has(o.label)).map(unitOf));
      const unit = units.size === 1 ? ([...units][0] ?? null) : null; // of several, in each cell
      return {
        key: `objective:${o.label}`,
        heading: o.called,
        unit,
        source: `${o.label}, to ${o.direction}`,
        numeric: true,
        value: (trial) => trial.objectives.get(o.label)?.value ?? null,
        ...(units.size > 1 && { group: (trial) => unitOf(trial) ?? "" }),
        text: (trial) => {
          const held = trial.objectives.get(o.label);
          return held ? without(number(held.value, held.unit, held.uncertainty), unit) : "—";
        },
      };
    }),
    {
      key: "seconds",
      heading: "Time",
      unit: null,
      numeric: true,
      value: (trial) => trial.seconds,
      text: (trial) => (trial.seconds === null ? "—" : duration(trial.seconds)),
    },
  ];
}

/** `text` without `unit` at its end, which the heading of its column says. */
function without(text: string, unit: string | null): string {
  const shown = shownUnit(unit);
  return shown !== null && text.endsWith(` ${shown}`) ? text.slice(0, -shown.length - 1) : text;
}

/** `trials` in the order of `column`: equal ones by number, those without a value last, and values in
 * several units unit by unit. */
export function sorted(trials: Trial[], column: Column, descending: boolean): Trial[] {
  const sign = descending ? -1 : 1;
  return [...trials].sort((a, b) => {
    const [x, y] = [column.value(a), column.value(b)];
    if (x === null || y === null)
      return Number(x === null) - Number(y === null) || a.number - b.number;
    const apart = column.group?.(a).localeCompare(column.group(b));
    if (apart) return apart;
    const order =
      typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y));
    return sign * order || a.number - b.number;
  });
}
