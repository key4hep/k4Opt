import {
  type PointerEvent,
  type ReactNode,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { type Cut, type Filter, withCut } from "../filter";
import { exact, type Scalar } from "../results/format";
import { type Results, type TrialRef, toggled } from "../results/read";
import { factsOf, isSeen, type Kept, type Quantity } from "./draw";
import { pageColors, type Theme } from "./figure";
import type { PlotActions } from "./Plot";
import {
  ALONE,
  type Axis,
  everyOf,
  heightAt,
  isMarkAt,
  type Line,
  nearest,
  type Parallel,
  type Places,
  paint,
  parted,
  placesOf,
  sharpnessOf,
  tickRoom,
  titleRoom,
  valueAt,
  wayOf,
} from "./parallel";
import { imageOf, rangeOf } from "./parallelImage";

interface Props {
  results: Results;
  quantities: Quantity[];
  parallel: Parallel;
  filter: Filter;
  kept: Kept | null;
  /** What the image says below the lines. */
  notes: string[];
  theme: Theme;
  label: string;
  selected: TrialRef | null;
  hovered: TrialRef | null;
  onFilter: (filter: Filter) => void;
  onSelect: (ref: TrialRef | null) => void;
  onHover: (ref: TrialRef | null) => void;
  onReady: (actions: PlotActions | null) => void;
}

/** The trials as lines. A range is drawn along an axis, and changed or moved where it is; a name to
 * choose from is clicked. All of it can be done in the form of a cut as well, without a pointer. */
export function ParallelPlot(props: Props) {
  const { results, parallel, filter, kept, theme, label, selected, hovered } = props;
  const { onFilter, onSelect, onHover } = props;
  const node = useRef<HTMLDivElement>(null);
  const inner = useRef<HTMLDivElement>(null);
  const [back, front] = [useRef<HTMLCanvasElement>(null), useRef<HTMLCanvasElement>(null)];
  const [size, setSize] = useState({ width: 0, height: 0 });
  const [pointed, setPointed] = useState<{ line: Line; x: number; y: number } | null>(null);
  const latest = useRef(props);
  latest.current = props;

  useLayoutEffect(() => {
    const element = node.current;
    if (!element) return;
    const measure = () => setSize({ width: element.clientWidth, height: element.clientHeight });
    const resized = new ResizeObserver(measure);
    resized.observe(element);
    measure();
    return () => resized.disconnect();
  }, []);

  const { axes, lines } = parallel;
  const at = useMemo(
    () => placesOf(axes, size.width, size.height),
    [axes, size.width, size.height],
  );
  const { strong } = useMemo(() => parted(lines, kept), [lines, kept]);
  // the faint ones are all lines, below those kept: they stay as they are while a range is drawn
  const hasFaint = kept?.showsExcluded === true;
  // biome-ignore lint/correctness/useExhaustiveDependencies: the theme changes the page's colors
  useEffect(() => {
    const context = prepared(back.current, at);
    if (context && hasFaint) paint(context, lines, at, pageColors(), true);
  }, [lines, at, hasFaint, theme]);
  // biome-ignore lint/correctness/useExhaustiveDependencies: the theme changes the page's colors
  useEffect(() => {
    const context = prepared(front.current, at);
    if (context) paint(context, strong, at, pageColors(), false);
  }, [strong, at, theme]);

  useEffect(() => {
    latest.current.onReady({
      reset: () => {},
      download: (name) => {
        const { parallel, ...shown } = latest.current;
        const { clientWidth: width, clientHeight: height } = node.current ?? document.body;
        const image = imageOf(parallel, { ...shown, color: pageColors(), width, height });
        save(image, name);
      },
    });
    return () => latest.current.onReady(null);
  }, []);

  /** The line at the pointer: what is said of it and what a click selects are always of the same one. On
   * an axis with a cut it is a mark alone, as a click there takes the cut away. */
  const find = (event: PointerEvent, isCut: boolean) => {
    const box = (inner.current ?? event.currentTarget).getBoundingClientRect();
    const point: [number, number] = [event.clientX - box.left, event.clientY - box.top];
    const line = nearest(parallel, at, point, kept, selected?.[1]);
    return line && isCut && !isMarkAt(line, at, point) ? null : line;
  };
  const point = (event: PointerEvent, isCut: boolean) => {
    if (event.buttons > 0 || event.pointerType === "touch") return;
    const line = find(event, isCut);
    setPointed(line && { line, x: event.clientX, y: event.clientY });
    if ((line?.trial.number ?? null) !== (hovered?.[1] ?? null))
      onHover(line && [results.id, line.trial.number]);
  };
  const pick = (event: PointerEvent, isCut: boolean) => {
    const line = find(event, isCut);
    if (line) onSelect(toggled(selected, [results.id, line.trial.number]));
    return line !== null;
  };
  const leave = () => {
    setPointed(null);
    onHover(null);
  };
  const of = (ref: TrialRef | null) =>
    ref?.[0] === results.id ? lines.find((line) => line.trial.number === ref[1]) : undefined;
  const [chosen, shown] = [of(selected), of(hovered)];
  return (
    // biome-ignore lint/a11y/useSemanticElements: no set of fields
    <div className="plot parallel" ref={node} role="group" aria-label={label}>
      <div className="lines" ref={inner} style={{ width: at.width, height: at.height }}>
        <canvas ref={back} />
        <canvas ref={front} />
        <svg width={at.width} height={at.height} aria-hidden="true">
          {chosen && <Way line={chosen} at={at} kind="selected" />}
          {shown && <Way line={shown} at={at} kind="hovered" />}
        </svg>
        <div
          className="catch"
          onPointerMove={(event) => point(event, false)}
          onPointerLeave={leave}
          onClick={(event) => pick(event as unknown as PointerEvent, false)}
          aria-hidden="true"
        />
        {axes.map((axis, index) => (
          <AxisOf
            key={axis.key}
            axis={axis}
            x={at.xs[index] ?? 0}
            room={titleRoom(at, index)}
            written={tickRoom(at, index)}
            at={at}
            cut={filter.cuts.get(axis.key)}
            onCut={(cut) => onFilter(withCut(filter, axis.key, cut))}
            onPoint={point}
            onLeave={leave}
            onPick={pick}
          />
        ))}
        {pointed && isSeen(kept, pointed.line.trial.number, selected?.[1]) && (
          <Facts x={pointed.x} y={pointed.y}>
            {factsOf(results, pointed.line.trial).map((fact, row) => (
              // biome-ignore lint/suspicious/noArrayIndexKey: two lines may read alike
              <span key={row}>
                {row === 0 && <strong>trial {pointed.line.trial.number}: </strong>}
                {fact}
              </span>
            ))}
          </Facts>
        )}
      </div>
    </div>
  );
}

/** Hand `image` to the reader as a file. */
export function save(image: HTMLCanvasElement, name: string): void {
  image.toBlob((blob) => {
    if (!blob) return;
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = `${name}.png`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 10_000);
  });
}

/** The context of `canvas`, cleared, as sharp as the screen: less so where a figure is wide enough to
 * reach what a browser allows a canvas. */
export function prepared(
  canvas: HTMLCanvasElement | null,
  at: Pick<Places, "width" | "height">,
): CanvasRenderingContext2D | null {
  const context = canvas?.getContext("2d") ?? null;
  if (!canvas || !context || at.width === 0 || at.height === 0) return null;
  const sharp = sharpnessOf(at.width, at.height, window.devicePixelRatio || 1);
  canvas.width = Math.round(at.width * sharp);
  canvas.height = Math.round(at.height * sharp);
  context.scale(sharp, sharp);
  return context;
}

function Way({ line, at, kind }: { line: Line; at: Places; kind: "selected" | "hovered" }) {
  const { pieces, alone } = wayOf(line, at);
  const way = pieces
    .map((piece) => `M${piece.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join("L")}`)
    .join("");
  return (
    <g data-kind={kind} data-trial={line.trial.number}>
      <path className="ground" d={way} />
      <path d={way} />
      {alone.map(([x, y]) => (
        <circle key={x} cx={x} cy={y} r={ALONE + 1} />
      ))}
    </g>
  );
}

/** What there is to know of the line pointed at, beside the pointer and within the window, whichever
 * part of the figure is in sight. */
export function Facts({ x, y, children }: { x: number; y: number; children: ReactNode }) {
  const tip = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (!tip.current) return;
    const { width, height } = tip.current.getBoundingClientRect();
    const left = x + 14 + width <= window.innerWidth - 8 ? x + 14 : x - 14 - width;
    const top = Math.min(y + 8, window.innerHeight - height - 8);
    tip.current.style.left = `${Math.max(8, left)}px`;
    tip.current.style.top = `${Math.max(8, top)}px`;
  });
  return (
    <div className="tip" role="tooltip" ref={tip}>
      {children}
    </div>
  );
}

const BEYOND = 8; // pixels an axis can be taken hold of beyond its ends
const GRIP = 7; // pixels: so near to an end of a range it is that end that is moved

/** An end of a range: where it is, and its value, unless it is still to be found for that place. */
interface End {
  place: number;
  value?: number | null;
}

interface Drag {
  from: number;
  /** What moves: one end, the other staying as it is, or the range as a whole. */
  rest: End | null;
  range: [number, number] | null;
  hasMoved: boolean;
}

/** One axis: its title, its values and what is kept of them. */
function AxisOf(props: {
  axis: Axis;
  x: number;
  /** How wide its title may be, and what is written beside it. */
  room: number;
  written: number;
  at: Places;
  cut: Cut | undefined;
  onCut: (cut: Cut | null) => void;
  onPoint: (event: PointerEvent, isCut: boolean) => void;
  onLeave: () => void;
  /** Select what is at a click, if there is something to select. */
  onPick: (event: PointerEvent, isCut: boolean) => boolean;
}) {
  const { axis, x, room, written, at, cut, onCut, onPoint, onLeave, onPick } = props;
  const drag = useRef<Drag | null>(null);
  const height = at.bottom - at.top;
  const range = rangeOf(axis, cut);
  const canBrush = axis.choices === null && axis.low < axis.high;

  const placed = (event: PointerEvent) => {
    const box = event.currentTarget.getBoundingClientRect();
    const place = (box.bottom - BEYOND - event.clientY) / height;
    const end = 1.5 / height; // within a pixel of an end is at it
    return place < end ? 0 : place > 1 - end ? 1 : place;
  };
  /** Keep what is between two places; an end at the end of the axis is open. */
  const keep = (...ends: [End, End]) => {
    const [lower, upper] = ends.sort((a, b) => a.place - b.place);
    // an end that is not moved keeps its value, to every digit it was written with
    const endOf = ({ place, value }: End, open: boolean) =>
      value !== undefined ? value : open ? null : valueAt(axis, place, height);
    const [low, high] = [endOf(lower, lower.place <= 0), endOf(upper, upper.place >= 1)];
    if (low === null && high === null) return onCut(null);
    // one that comes within a pixel of the other may be rounded past it
    const isTurned = low !== null && high !== null && low > high;
    onCut(isTurned ? { low: high, high: low } : { low, high });
  };
  const start = (event: PointerEvent) => {
    if (event.button !== 0) return;
    event.preventDefault(); // no text is selected meanwhile
    event.currentTarget.setPointerCapture(event.pointerId);
    const from = placed(event);
    const near = GRIP / height;
    const [low, high] = range ?? [Number.NaN, Number.NaN];
    const held = cut && !("choices" in cut) ? cut : { low: null, high: null };
    const [lower, upper] = [
      { place: low, value: held.low },
      { place: high, value: held.high },
    ];
    let rest: End | null = { place: from }; // a new range, from here
    let isNew = false;
    const [toHigh, toLow] = [Math.abs(from - high), Math.abs(from - low)];
    if (toHigh <= near && toHigh <= toLow) rest = lower;
    else if (toLow <= near) rest = upper;
    else if (from > low && from < high) rest = null;
    else isNew = true;
    drag.current = { from, rest, range: isNew ? null : range, hasMoved: false };
    onLeave();
  };
  const move = (event: PointerEvent) => {
    const held = drag.current;
    if (!held) return onPoint(event, cut !== undefined);
    const to = placed(event);
    if (!held.hasMoved && Math.abs(to - held.from) * height < 4) return;
    held.hasMoved = true;
    if (held.rest !== null) return keep(held.rest, { place: to });
    const [low, high] = held.range ?? [0, 1];
    const by = Math.min(1 - high, Math.max(-low, to - held.from));
    keep({ place: low + by }, { place: high + by });
  };
  const end = (event: PointerEvent) => {
    const held = drag.current;
    drag.current = null;
    if (!held || held.hasMoved || event.type === "pointercancel") return;
    // a click selects, as beside the axis; but beside a range it keeps everything on the axis
    if (!onPick(event, cut !== undefined) && cut && held.range === null) onCut(null);
  };
  const choose = (choice: Scalar) => {
    const held = new Set(cut && "choices" in cut ? cut.choices : []);
    if (held.has(choice)) held.delete(choice);
    else held.add(choice);
    onCut(held.size === 0 || held.size === axis.choices?.length ? null : { choices: held });
  };
  // of many names, as many as there is room for: all of them are in the form of a cut
  const every = everyOf(axis, at);
  return (
    <div className="axis-of" style={{ left: x }} data-axis={axis.key}>
      <div className="title" style={{ width: room }} title={`${axis.called} ${axis.detail}`}>
        <b>{axis.called}</b>
        <small>{axis.detail}</small>
      </div>
      <i className="stem" style={{ top: at.top, height }} />
      {axis.ticks.map(({ at: place, text }, tick) => {
        if (tick % every !== 0) return null;
        const top = heightAt(at, place);
        const choice = axis.choices?.[tick];
        if (choice === undefined)
          return (
            <span key={place} className="tick" style={{ top, maxWidth: written }}>
              {text}
            </span>
          );
        const isKept = !cut || !("choices" in cut) || cut.choices.has(choice);
        return (
          <button
            key={exact(choice)}
            type="button"
            className="tick"
            style={{ top, maxWidth: written }}
            aria-pressed={isKept}
            aria-label={`${axis.called}: ${text}`}
            title={
              !cut
                ? `Keep only the trials with ${text}`
                : isKept
                  ? `Leave out ${text}`
                  : `Keep ${text}, too`
            }
            onClick={() => choose(choice)}
          >
            {text}
          </button>
        );
      })}
      {canBrush && (
        <div
          className="strip"
          style={{ top: at.top - BEYOND, height: height + 2 * BEYOND }}
          onPointerDown={start}
          onPointerMove={move}
          onPointerUp={end}
          onPointerCancel={end}
          onPointerLeave={onLeave}
          aria-hidden="true"
        >
          {range && (
            <i
              className="brush"
              style={{
                bottom: BEYOND + range[0] * height,
                height: Math.max(2, (range[1] - range[0]) * height),
              }}
            />
          )}
        </div>
      )}
    </div>
  );
}
