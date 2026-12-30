import { memo, type ReactNode } from "react";
import { count, exact, number, shownUnit } from "../results/format";
import type { Entry } from "./entry";
import { type Axis, type Marks, type Preview, positions } from "./preview";
import { arrow, spoken, unplotted } from "./words";

const percent = (share: number) => `${(share * 100).toFixed(2)}%`;
/** Where a share of an axis is: a little in from the edges, so that no mark is cut. */
const across = (share: number) => percent(0.02 + share * 0.96);
const up = (share: number) => percent(0.955 - share * 0.91);

const CLASSES = ["infeasible", "feasible", "front"] as const; // the last is drawn on top

interface Props {
  entry: Entry;
  /** Without any words, where there is no room for them. */
  isBare?: boolean;
}

/** The results of a study as a small plot: what is in it, and what is best, k4opt decided. */
export const MiniPlot = memo(function MiniPlot({ entry, isBare = false }: Props) {
  const { preview } = entry;
  return (
    <figure
      className="mini"
      role="img"
      aria-label={spoken(entry)}
      data-kind={preview?.kind}
      data-bare={isBare}
    >
      {preview === null ? (
        <p>{unplotted(entry)}</p>
      ) : preview.kind === "strips" ? (
        <Strips entry={entry} preview={preview} />
      ) : preview.kind === "dots" ? (
        <Dots entry={entry} preview={preview} />
      ) : (
        <Plane entry={entry} preview={preview} />
      )}
    </figure>
  );
});

interface Plotted {
  entry: Entry;
  preview: Preview;
}

/** One quantity against another: two objectives, or one against its parameter or the trials. */
function Plane({ entry, preview: { kind, axes, points, line } }: Plotted) {
  const [x, y] = axes;
  if (x === undefined || y === undefined) return null;
  const marks = points[0] as Marks;
  const drawn = CLASSES.map((of) => [of, positions(marks[of], 2)] as const);
  const size = drawn.reduce((n, [, found]) => n + found.length, 0);
  let stairs: number[][] = [];
  if (kind === "front") {
    const way = x.direction === "maximize" ? -1 : 1;
    stairs = positions(marks.front, 2).sort((a, b) => way * ((a[0] ?? 0) - (b[0] ?? 0)));
  } else if (line !== null) {
    stairs = positions(line, 2);
    const [x, y] = stairs.at(-1) ?? [];
    if (x !== undefined && y !== undefined && x < 1) stairs.push([1, y]); // it holds to the last trial
  }
  const isConstant = y.ends !== null && y.ends[0] === y.ends[1];
  return (
    <>
      <Top said={<Named axis={y} />} entry={entry} />
      <div className="mini-side">
        {isConstant ? (
          <span style={{ top: "50%" }}>{end(y, 0)}</span>
        ) : (
          <>
            <span style={{ top: up(1) }}>{end(y, 1)}</span>
            <span style={{ top: up(0) }}>{end(y, 0)}</span>
          </>
        )}
      </div>
      <Area>
        <line className="rule" x1="0" x2="0" y1="0" y2="100%" />
        <line className="rule" x1="0" x2="100%" y1="100%" y2="100%" />
        {x.choices?.slice(1).map((choice, i) => {
          const at = across((i + 1) / (x.choices?.length ?? 1));
          return (
            <line key={exact(choice)} className="rule faint" x1={at} x2={at} y1="0" y2="100%" />
          );
        })}
        <Stairs points={stairs} isBold={line !== null} />
        {drawn.map(([of, found]) =>
          found.map(([a = 0, b = 0]) => (
            <Mark
              key={`${of} ${a} ${b}`}
              of={of}
              x={across(a)}
              y={up(b)}
              size={size > 400 ? 0.62 : size > 100 ? 0.8 : 1}
              isBehind={line !== null}
            />
          )),
        )}
      </Area>
      {x.choices === null ? (
        <Foot axis={x} />
      ) : (
        <div className="mini-foot" data-even="true">
          {x.choices.map((choice) => (
            <span key={exact(choice)}>{exact(choice)}</span>
          ))}
        </div>
      )}
    </>
  );
}

/** The values of one objective, each trial a dot; those alike are stacked, so that all are seen. */
function Dots({ entry, preview: { axes, points } }: Plotted) {
  const axis = axes[0];
  if (axis === undefined) return null;
  const marks = [...CLASSES]
    .reverse() // the best at the bottom of its stack
    .flatMap((of) => positions(points[0]?.[of] ?? "", 1).map(([at = 0]) => ({ of, at })));
  const columns = marks.length < 40 ? 32 : 52;
  const heights = new Map<number, number>();
  const placed = marks.map(({ of, at }) => {
    const column = Math.round(at * columns);
    const height = heights.get(column) ?? 0;
    heights.set(column, height + 1);
    return { of, column, height };
  });
  const highest = Math.max(...heights.values());
  return (
    <>
      <Top said="Each dot a trial" entry={entry} />
      <Area>
        <line className="rule" x1="0" x2="100%" y1="100%" y2="100%" />
        {placed.map(({ of, column, height }) => (
          <Mark
            key={`${column} ${height}`}
            of={of}
            x={across(column / columns)}
            // a dot above another, or closer where the highest stack would not fit
            y={`calc(100% - 8px - ${height} * min(11px, (100% - 16px) / ${highest}))`}
            size={1.25}
          />
        ))}
      </Area>
      <Foot axis={axis} />
    </>
  );
}

/** The values of each objective by itself, a tick for a trial. */
function Strips({ entry, preview: { axes, points } }: Plotted) {
  const all = entry.objectives.filter((o) => o.level === 0).length;
  const said = axes.length < all ? `${axes.length} of ${all} objectives` : count(all, "objective");
  return (
    <>
      <Top said={said} entry={entry} />
      {axes.map((axis, i) => (
        <div className="mini-strip" key={axis.title}>
          <div className="mini-foot">
            <Named axis={{ ...axis, unit: null }} />
            <span>
              {end(axis, 0)} to {end(axis, 1)} {shownUnit(axis.unit)}
            </span>
          </div>
          <svg viewBox="0 0 1000 1" preserveAspectRatio="none" aria-hidden="true">
            {CLASSES.map((of) => (
              <path
                key={of}
                className={of}
                d={positions(points[i]?.[of] ?? "", 1)
                  .map(([at = 0]) => `M${(20 + at * 960).toFixed(1)} .12V.88`)
                  .join("")}
              />
            ))}
          </svg>
        </div>
      ))}
    </>
  );
}

const Area = ({ children }: { children: ReactNode }) => (
  <div className="mini-area">
    <svg aria-hidden="true">{children}</svg>
  </div>
);

interface MarkProps {
  of: keyof Marks;
  x: string;
  y: string;
  size: number;
  isBehind?: boolean;
}
function Mark({ of, x, y, size, isBehind }: MarkProps) {
  if (of === "infeasible")
    return (
      <path
        className="cross"
        d="M-2.6-2.6 2.6 2.6M-2.6 2.6 2.6-2.6"
        style={{ transform: `translate(${x}, ${y})` }}
      />
    );
  const style = { cx: x, cy: y, r: `${(of === "front" ? 3.6 : 2.6) * size}px` };
  return <circle className={of} data-behind={isBehind} style={style} />;
}

/** From each of `points` to the next: across first, then up or down, as nothing between is known. */
function Stairs({ points, isBold }: { points: number[][]; isBold: boolean }) {
  return points.slice(1).map(([x = 0, y = 0], i) => {
    const [a = 0, b = 0] = points[i] ?? [];
    return (
      <g key={`${x} ${y}`} className="stair" data-bold={isBold}>
        <line x1={across(a)} x2={across(x)} y1={up(b)} y2={up(b)} />
        <line x1={across(x)} x2={across(x)} y1={up(b)} y2={up(y)} />
      </g>
    );
  });
}

/** An end of an axis, to three digits, as it tells the scale and not a result; a count of a few thousand
 * in whole. */
function end({ ends, unit }: Axis, which: 0 | 1): string {
  if (ends === null) return "";
  const value = ends[which];
  const isCount = Number.isInteger(value) && Math.abs(value) < 1e4;
  const text = number(isCount ? value : Number(value.toPrecision(3)), unit);
  const shown = shownUnit(unit); // it stands beside the name of the axis
  return shown === null ? text : text.slice(0, -shown.length - 1);
}

function Named({ axis }: { axis: Axis }) {
  const unit = shownUnit(axis.unit);
  return (
    <span className="mini-name" title={axis.title}>
      {axis.title}
      {arrow(axis.direction)}
      {unit !== null && axis.ends !== null && <i> {unit}</i>}
    </span>
  );
}

function Foot({ axis }: { axis: Axis }) {
  const isConstant = axis.ends !== null && axis.ends[0] === axis.ends[1];
  return (
    <div className="mini-foot">
      <span>{isConstant ? "" : end(axis, 0)}</span>
      <Named axis={axis} />
      <span>{end(axis, 1)}</span>
    </div>
  );
}

/** What is plotted, and how the trials ended. */
const Top = ({ said, entry }: { said: ReactNode; entry: Entry }) => (
  <div className="mini-top">
    {typeof said === "string" ? <span className="mini-name">{said}</span> : said}
    <Outcome entry={entry} />
  </div>
);

/** How the trials ended, which is the key to the marks as well; `isNamed` where a label says that it
 * is trials. */
export function Outcome({ entry, isNamed = false }: { entry: Entry; isNamed?: boolean }) {
  const { trials, infeasible, preview } = entry;
  const { front = 0, outside = 0, kind, axes = [] } = preview ?? {};
  const isFront = kind === "front" || (kind === "strips" && axes.length > 1);
  const of = isNamed || infeasible > 0 ? String(trials) : count(trials, "trial"); // where it is tight
  return (
    <span className="mini-key">
      {(preview === null || (front === 0 && infeasible === 0)) && ( // a scan has no best
        <span>{isNamed ? trials : count(trials, "trial")}</span>
      )}
      {front > 0 && (
        <span>
          <svg viewBox="-5 -5 10 10" aria-hidden="true">
            <circle className="front" r="3.8" />
          </svg>
          {isFront
            ? `${front} of ${of} on the front`
            : front > 1
              ? `${front} of ${of} equally good`
              : `best of ${of}`}
        </span>
      )}
      {preview !== null && infeasible > 0 && (
        <span>
          <svg viewBox="-5 -5 10 10" aria-hidden="true">
            <path className="cross" d="M-2.8-2.8 2.8 2.8M-2.8 2.8 2.8-2.8" />
          </svg>
          {front === 0
            ? `no feasible trial of ${trials}`
            : `${infeasible} infeasible${outside > 0 ? `, ${outside} outside` : ""}`}
        </span>
      )}
    </span>
  );
}
