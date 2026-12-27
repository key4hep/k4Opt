// What the details say, line by line, and how a value of the definition reads in one.

import type { ReactNode } from "react";
import { exact, type Scalar } from "../results/format";

/** A name and what is said of it, with a key of its own where another line may have that name. */
export type Row = [name: string, value: ReactNode, key?: string];

const isSaid = ([, value]: Row) => Boolean(value);

/** The lines that say something. */
export function Rows({ rows }: { rows: Row[] }) {
  const said = rows.filter(isSaid);
  if (said.length === 0) return null;
  return (
    <dl>
      {said.map(([name, value, key = name]) => (
        <div key={key}>
          <dt>{name}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** A part of the details, with its heading; nothing if none of its lines says anything. */
export function RowSection({ title, rows }: { title: string; rows: Row[] }) {
  if (!rows.some(isSaid)) return null;
  return (
    <section>
      <h3>{title}</h3>
      <Rows rows={rows} />
    </section>
  );
}

/** A value of the definition, in a line. */
export function shown(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (Array.isArray(value)) return value.map(shown).join(", ");
  if (typeof value === "object") {
    const held = value as Record<string, unknown>;
    if ("value" in held && "unit" in held) return `${shown(held.value)} ${shown(held.unit)}`;
    return Object.entries(held)
      .map(([name, each]) => `${name} ${shown(each)}`)
      .join("; ");
  }
  return exact(value as Scalar);
}
