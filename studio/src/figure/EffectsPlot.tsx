import {
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { Icon } from "../components/Icon";
import { Mark as Shape } from "../components/Outcome";
import { type Results, type TrialRef, toggled } from "../results/read";
import { useEscape } from "../useEscape";
import { factsOf, isSeen, type Kept } from "./draw";
import {
  type Box,
  type Cell,
  cellAt,
  cellsOf,
  type Mark,
  type Matrix,
  markAt,
  moved,
  type Panel,
  type Places,
  paint,
  placesOf,
  pointOf,
  type Reading,
  readingOf,
  xOf,
  yOf,
} from "./effects";
import { imageOf, KEY, keyOf, rampEnds } from "./effectsImage";
import { pageColors, type Theme } from "./figure";
import { Facts, prepared, save } from "./ParallelPlot";
import type { PlotActions } from "./Plot";
import { shadeAt } from "./parallel";

interface Props {
  results: Results;
  matrix: Matrix;
  kept: Kept | null;
  /** What is said of the averages, beside the panels where there is room. */
  notes: string[];
  /** What an image says above the panels, and below them before the notes. */
  title: string;
  said: string[];
  theme: Theme;
  label: string;
  selected: TrialRef | null;
  hovered: TrialRef | null;
  onSelect: (ref: TrialRef | null) => void;
  onHover: (ref: TrialRef | null) => void;
  onReady: (actions: PlotActions | null) => void;
}

type Pointed = { x: number; y: number } & ({ mark: Mark } | { reading: Reading });

const FREE = { width: 240, height: 84 }; // pixels the key needs beside the curves

/** The panels of an objective. A click on a trial selects it, or lets go of it; one on an average says
 * what it is and which trials are near, and selects none. A panel fills the figure with its button,
 * until Escape. */
export function EffectsPlot(props: Props) {
  const { results, matrix, kept, theme, label, selected, hovered } = props;
  const { onSelect, onHover } = props;
  const node = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [size, setSize] = useState({ width: 0, height: 0 });
  const [filling, setFilling] = useState<string | null>(null);
  const [cell, setCell] = useState<Cell | null>(null);
  const [pointed, setPointed] = useState<Pointed | null>(null);
  const opener = useRef<string | null>(null);

  useLayoutEffect(() => {
    const element = node.current;
    if (!element) return;
    const measure = () => setSize({ width: element.clientWidth, height: element.clientHeight });
    const resized = new ResizeObserver(measure);
    resized.observe(element);
    measure();
    return () => resized.disconnect();
  }, []);

  const at = useMemo(
    () => placesOf(matrix, size.width, size.height, filling),
    [matrix, size, filling],
  );
  // a panel of parameters that were put away since fills nothing any more and is not read, also once
  // they are back
  if (filling !== null && !matrix.panels.some(({ key }) => key === filling)) setFilling(null);
  if (cell !== null && !matrix.panels.some(({ key }) => key === cell.panel)) setCell(null);
  // a trial selected in the figure or the table takes the place of what was read, which is of another
  // point; one of the trials listed there does not, so that they can be gone through
  const number = selected?.[1] ?? null;
  const [known, setKnown] = useState(number);
  if (number !== known) {
    setKnown(number);
    if (number !== null) setCell(null);
  }
  const filled = at.isSingle && matrix.panels.length > 1 ? filling : null;
  // biome-ignore lint/correctness/useExhaustiveDependencies: the theme changes the page's colors
  useEffect(() => {
    const context = prepared(canvas.current, at);
    if (context) paint(context, matrix, at, pageColors(), kept);
  }, [matrix, at, kept, theme]);

  const latest = useRef({ ...props, filling: filled });
  latest.current = { ...props, filling: filled };
  useEffect(() => {
    latest.current.onReady({
      reset: () => {},
      download: (name) => {
        const { matrix, said, notes, ...rest } = latest.current;
        const shown = { ...rest, notes: [...said, ...notes] };
        const { clientWidth: width, clientHeight: height } = node.current ?? document.body;
        save(imageOf(matrix, { ...shown, color: pageColors(), width, height }), name);
      },
    });
    return () => latest.current.onReady(null);
  }, []);

  const fill = (key: string | null) => {
    const isHere = node.current?.contains(document.activeElement) ?? false;
    opener.current = key === null && isHere ? filled : null;
    setFilling(key);
    setPointed(null);
    onHover(null);
  };
  // the keyboard goes with the panel, and back to its button
  useEffect(() => {
    const find = (selector: string) => node.current?.querySelector<HTMLElement>(selector);
    if (filled !== null) find(".panel")?.focus();
    else if (opener.current !== null)
      find(`[data-panel="${CSS.escape(opener.current)}"] button`)?.focus();
  }, [filled]);

  const find = (event: PointerEvent, place: Places["boxes"][number]) => {
    const box = event.currentTarget.getBoundingClientRect();
    const point: [number, number] = [
      place.box.x + event.clientX - box.left,
      place.box.y + event.clientY - box.top,
    ];
    const mark = markAt(matrix, place, point, kept, selected?.[1]);
    return { mark, cell: mark ? null : cellAt(matrix, place, point) };
  };
  const point = (event: PointerEvent, place: Places["boxes"][number]) => {
    if (event.pointerType === "touch") return;
    const { mark, cell } = find(event, place);
    const reading = cell && readingOf(matrix, cell);
    const where = { x: event.clientX, y: event.clientY };
    setPointed(mark ? { ...where, mark } : reading ? { ...where, reading } : null);
    if ((mark?.trial.number ?? null) !== (hovered?.[1] ?? null))
      onHover(mark && [results.id, mark.trial.number]);
  };
  const pick = (event: PointerEvent, place: Places["boxes"][number]) => {
    const { mark, cell } = find(event, place);
    if (mark) onSelect(toggled(selected, [results.id, mark.trial.number]));
    else setCell(cell);
  };
  const leave = () => {
    setPointed(null);
    onHover(null);
  };
  const press = (event: KeyboardEvent, panel: Panel) => {
    const step = { ArrowRight: [1, 0], ArrowLeft: [-1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] }[
      event.key
    ];
    if (!step || !panel.average || event.target !== event.currentTarget) return;
    event.preventDefault();
    const [across = 0, up = 0] = step;
    const from = cell?.panel === panel.key ? cell : { panel: panel.key, across: 0, up: 0 };
    setCell(cell?.panel === panel.key ? moved(panel, from, across, up) : from);
  };

  const of = (ref: TrialRef | null) =>
    ref?.[0] === results.id ? matrix.marks.find((m) => m.trial.number === ref[1]) : undefined;
  const reading = cell && readingOf(matrix, cell);
  // first the panel, then the reading; with neither, the key is left to the page
  useEscape(
    "document",
    node,
    filled !== null ? () => fill(null) : reading ? () => setCell(null) : null,
  );
  const isPointed =
    pointed !== null &&
    (!("mark" in pointed) || isSeen(kept, pointed.mark.trial.number, selected?.[1]));
  const beside = (
    <>
      <Key matrix={matrix} at={at} kept={kept} />
      {reading && (
        <ReadingOf
          reading={reading}
          isExact={matrix.isExact}
          onSelect={(mark) => {
            setKnown(mark.trial.number);
            onSelect([results.id, mark.trial.number]);
          }}
          onClose={() => setCell(null)}
        />
      )}
      {props.notes.map((note) => (
        <p key={note} className="note">
          {note}
        </p>
      ))}
    </>
  );
  // the highest of the free places that are wide enough
  const corner = at.corners.filter((box) => box.width >= FREE.width).at(-1);
  const hasRoom = corner !== undefined && corner.height >= FREE.height;
  return (
    <>
      {/* biome-ignore lint/a11y/useSemanticElements: no set of fields */}
      <div className="plot effects" ref={node} role="group" aria-label={label}>
        <div
          className="matrix"
          data-many={matrix.panels.length > 1}
          style={{ width: at.width, height: at.height }}
        >
          <canvas ref={canvas} />
          <svg width={at.width} height={at.height} aria-hidden="true">
            {at.boxes.map((place) => (
              <g key={place.panel.key}>
                <Outline matrix={matrix} place={place} cell={reading ? cell : null} />
                {(["selected", "hovered"] as const).map((kind) => {
                  const mark = of(kind === "selected" ? selected : hovered);
                  const to = mark && pointOf(matrix, place.panel, place.box, mark);
                  return (
                    to && (
                      <g key={kind} data-kind={kind} data-trial={mark.trial.number}>
                        <circle className="ground" cx={to[0]} cy={to[1]} r={8} />
                        <circle cx={to[0]} cy={to[1]} r={8} />
                      </g>
                    )
                  );
                })}
              </g>
            ))}
          </svg>
          {at.boxes.map((place) => {
            const { panel, box } = place;
            const names = [...new Set([panel.across, panel.up])]
              .map((axis) => matrix.axes[axis]?.parameter.called)
              .join(" and ");
            return (
              // biome-ignore lint/a11y/useSemanticElements: no set of fields
              <div
                key={panel.key}
                className="panel"
                data-panel={panel.key}
                style={{ left: box.x, top: box.y, width: box.width, height: box.height }}
                role="group"
                aria-label={names}
                tabIndex={at.isSingle && panel.average ? 0 : -1}
                onPointerMove={(event) => point(event, place)}
                onPointerLeave={leave}
                onClick={(event) => pick(event as unknown as PointerEvent, place)}
                onKeyDown={(event) => press(event, panel)}
              >
                {matrix.panels.length > 1 && (
                  <button
                    type="button"
                    className="button square quiet"
                    data-filled={filled !== null}
                    aria-label={filled ? "Show all panels" : `Enlarge ${names}`}
                    title={filled ? "Show all panels (Esc)" : "Enlarge"}
                    onClick={(event) => {
                      event.stopPropagation();
                      fill(filled ? null : panel.key);
                    }}
                    onPointerMove={(event) => {
                      event.stopPropagation();
                      leave();
                    }}
                  >
                    <Icon name={filled ? "shrink" : "expand"} />
                  </button>
                )}
              </div>
            );
          })}
          {hasRoom && (
            <div
              className="beside"
              style={{
                left: corner.x,
                top: corner.y,
                width: corner.width,
                maxHeight: corner.height,
              }}
            >
              {beside}
            </div>
          )}
          {pointed && isPointed && (
            <Facts x={pointed.x} y={pointed.y}>
              {"mark" in pointed
                ? factsOf(results, pointed.mark.trial).map((fact, row) => (
                    // biome-ignore lint/suspicious/noArrayIndexKey: two lines may read alike
                    <span key={row}>
                      {row === 0 && <strong>trial {pointed.mark.trial.number}: </strong>}
                      {fact}
                    </span>
                  ))
                : [
                    ...pointed.reading.at,
                    ...(pointed.reading.mean === null
                      ? []
                      : [
                          `${matrix.isExact ? "average" : "predicted average"} ${pointed.reading.mean}`,
                        ]),
                    ...(pointed.reading.band === null ? [] : [pointed.reading.band]),
                    pointed.reading.state,
                  ].map((line) => <span key={line}>{line}</span>)}
            </Facts>
          )}
        </div>
      </div>
      {!hasRoom && <div className="beside below">{beside}</div>}
    </>
  );
}

/** The frame of the average that is read, or the place in a surface. */
function Outline(props: { matrix: Matrix; place: Places["boxes"][number]; cell: Cell | null }) {
  const { matrix, cell } = props;
  const { panel, box } = props.place;
  const [across, up] = [matrix.axes[panel.across], matrix.axes[panel.up]];
  if (!cell || cell.panel !== panel.key || !panel.average || !across || !up) return null;
  if (cell.at) {
    const [x, y] = [xOf(box, cell.at[0]), yOf(box, cell.at[1])];
    const cross = `M${x - 7} ${y}h14M${x} ${y - 7}v14`;
    return (
      <>
        <path className="ground" d={cross} />
        <path d={cross} />
      </>
    );
  }
  const [columns = [], rows] = panel.average.grids;
  const [left, right] = cellsOf(across, columns)[cell.across] ?? [0, 0];
  const [bottom, top] = rows ? (cellsOf(up, rows)[cell.up] ?? [0, 0]) : [0, 1];
  const frame: Box = {
    x: xOf(box, left),
    y: yOf(box, top),
    width: xOf(box, right) - xOf(box, left),
    height: yOf(box, bottom) - yOf(box, top),
  };
  return (
    <>
      <rect className="ground" {...frame} />
      <rect {...frame} />
    </>
  );
}

const NAMED = 6;

/** What an average is, and the trials near it to go to. */
function ReadingOf(props: {
  reading: Reading;
  isExact: boolean;
  onSelect: (mark: Mark) => void;
  onClose: () => void;
}) {
  const { reading, isExact, onSelect, onClose } = props;
  const { at, mean, band, state, nearby } = reading;
  return (
    <div className="reading">
      <p aria-live="polite">
        {at.join(", ")}
        {mean !== null && (
          <>
            : {isExact ? "average" : "predicted average"} <strong>{mean}</strong>
          </>
        )}
        {band !== null && `, ${band}`}. {/* what most designs with this value reach */}
        <span>{state}</span>
      </p>
      {nearby.length > 0 && (
        <div className="near">
          Trials nearest to this point
          {nearby.slice(0, NAMED).map((mark) => (
            <button
              key={mark.trial.number}
              type="button"
              className="button small"
              aria-label={`Select trial ${mark.trial.number}`}
              onClick={() => onSelect(mark)}
            >
              {mark.trial.number}
            </button>
          ))}
          {nearby.length > NAMED && <small>and {nearby.length - NAMED} more</small>}
        </div>
      )}
      <button type="button" className="button square quiet" aria-label="Close" onClick={onClose}>
        <Icon name="close" />
      </button>
    </div>
  );
}

/** What the colors, marks and patterns say. */
function Key({ matrix, at, kept }: { matrix: Matrix; at: Places; kept: Kept | null }) {
  const key = keyOf(matrix, at, kept);
  const { shades } = matrix;
  const color = pageColors();
  const [low, high] = shades ? rampEnds(shades) : [];
  const steps = [0, 0.2, 0.4, 0.6, 0.8, 1].map((place) => shadeAt(place, color)).join(", ");
  const entry = (called: string, mark: ReactNode) => (
    <li key={called}>
      {mark}
      {called}
    </li>
  );
  return (
    <ul className="legend" aria-label="Key">
      {shades && key.colors && (
        <li>
          {key.colors}
          <small>{low}</small>
          <i
            className="ramp"
            style={{
              background: `linear-gradient(to ${shades.wanted === "low" ? "left" : "right"}, ${steps})`,
            }}
          />
          <small>{high}</small>
        </li>
      )}
      {key.lines && entry(key.lines, <i className="swatch" data-of="line" />)}
      {key.groups
        .filter(({ group }) => group === "none")
        .map(({ called, mark: { trial } }) => {
          const isDrawn = ["invalid", "rejected"].includes(trial.outcome); // the others as a circle
          return entry(called, <Shape kind={isDrawn ? trial.outcome : "none"} />);
        })}
      {key.band && entry(key.band, <i className="swatch" data-of="band" />)}
      {key.weak && entry(KEY.weak, <i className="swatch" data-state="weak" data-of={key.weak} />)}
      {key.isBlank && entry(KEY.blank, <i className="swatch" />)}
      {key.isInvalid && entry(KEY.invalid, <i className="swatch" data-state="invalid" />)}
    </ul>
  );
}
