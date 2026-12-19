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
import type { Results, TrialRef } from "../results/read";
import { factsOf, type Kept, type Quantity } from "./draw";
import { pageColors, type Theme } from "./figure";
import type { PlotActions } from "./Plot";
import {
  ALONE,
  type Axis,
  heightAt,
  type Line,
  nearest,
  type Parallel,
  type Places,
  paint,
  parted,
  placesOf,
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
  onSelect: (ref: TrialRef) => void;
  onHover: (ref: TrialRef | null) => void;
  onReady: (actions: PlotActions | null) => void;
}

/** The trials as lines. A range is drawn along an axis, and changed or moved where it is; a name to
 * choose from is clicked. All of it can be done in the form of a cut as well, without a pointer. */
export function ParallelPlot(props: Props) {
  const { results, parallel, filter, kept, theme, label, selected, hovered } = props;
  const { onFilter, onSelect, onHover } = props;
  const node = useRef<HTMLDivElement>(null);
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
    () => placesOf(axes.length, size.width, size.height),
    [axes.length, size.width, size.height],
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
        image.toBlob((blob) => {
          if (!blob) return;
          const link = document.createElement("a");
          link.href = URL.createObjectURL(blob);
          link.download = `${name}.png`;
          link.click();
          setTimeout(() => URL.revokeObjectURL(link.href), 10_000);
        });
      },
    });
    return () => latest.current.onReady(null);
  }, []);

  const find = (event: PointerEvent) => {
    const box = event.currentTarget.getBoundingClientRect();
    const [x, y] = [event.clientX - box.left, event.clientY - box.top];
    return { line: nearest(parallel, at, [x, y], kept), x, y };
  };
  const point = (event: PointerEvent) => {
    if (event.buttons > 0 || event.pointerType === "touch") return;
    const { line, x, y } = find(event);
    setPointed(line && { line, x, y });
    if ((line?.trial.number ?? null) !== (hovered?.[1] ?? null))
      onHover(line && [results.id, line.trial.number]);
  };
  const leave = () => {
    setPointed(null);
    onHover(null);
  };
  const of = (ref: TrialRef | null) =>
    ref === null ? undefined : lines.find((line) => line.trial.number === ref[1]);
  const [chosen, shown] = [of(selected), of(hovered)];
  return (
    // biome-ignore lint/a11y/useSemanticElements: no set of fields
    <div className="plot parallel" ref={node} role="group" aria-label={label}>
      <div className="lines" style={{ width: at.width, height: at.height }}>
        <canvas ref={back} />
        <canvas ref={front} />
        <svg width={at.width} height={at.height} aria-hidden="true">
          {chosen && <Way line={chosen} at={at} kind="selected" />}
          {shown && <Way line={shown} at={at} kind="hovered" />}
        </svg>
        <div
          className="catch"
          onPointerMove={point}
          onPointerLeave={leave}
          onClick={(event) => {
            const { line } = find(event as unknown as PointerEvent);
            if (line) onSelect([results.id, line.trial.number]);
          }}
          aria-hidden="true"
        />
        {axes.map((axis, index) => (
          <AxisOf
            key={axis.key}
            axis={axis}
            x={at.xs[index] ?? 0}
            room={(at.xs[1] ?? at.width) - (at.xs[0] ?? 0) - 12}
            at={at}
            cut={filter.cuts.get(axis.key)}
            onCut={(cut) => onFilter(withCut(filter, axis.key, cut))}
          />
        ))}
        {pointed && (
          <Facts x={pointed.x} y={pointed.y} at={at}>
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

/** The context of `canvas`, cleared, as sharp as the screen: less so where a figure is wide enough to
 * reach what a browser allows a canvas. */
function prepared(canvas: HTMLCanvasElement | null, at: Places): CanvasRenderingContext2D | null {
  const context = canvas?.getContext("2d") ?? null;
  if (!canvas || !context || at.width === 0 || at.height === 0) return null;
  const most = Math.min(16_000 / at.width, Math.sqrt(16_000_000 / (at.width * at.height)));
  const sharp = Math.min(window.devicePixelRatio || 1, most);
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

/** What there is to know of the line pointed at, beside the pointer and within the figure. */
function Facts(props: { x: number; y: number; at: Places; children: ReactNode }) {
  const { x, y, at, children } = props;
  const isRight = x > at.width / 2;
  return (
    <div
      className="tip"
      role="tooltip"
      style={{
        [isRight ? "right" : "left"]: (isRight ? at.width - x : x) + 14,
        [y > at.height / 2 ? "bottom" : "top"]: y > at.height / 2 ? at.height - y : y,
      }}
    >
      {children}
    </div>
  );
}

const BEYOND = 8; // pixels an axis can be taken hold of beyond its ends
const GRIP = 7; // pixels: so near to an end of a range it is that end that is moved

interface Drag {
  from: number;
  /** What moves: one end, the other staying at `rest`, or the range as a whole. */
  rest: number | null;
  range: [number, number] | null;
  hasMoved: boolean;
}

/** One axis: its title, its values and what is kept of them. */
function AxisOf(props: {
  axis: Axis;
  x: number;
  room: number;
  at: Places;
  cut: Cut | undefined;
  onCut: (cut: Cut | null) => void;
}) {
  const { axis, x, room, at, cut, onCut } = props;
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
  const keep = (a: number, b: number) => {
    const [low, high] = [Math.min(a, b), Math.max(a, b)];
    if (low <= 0 && high >= 1) return onCut(null);
    onCut({
      low: low <= 0 ? null : valueAt(axis, low, height),
      high: high >= 1 ? null : valueAt(axis, high, height),
    });
  };
  const start = (event: PointerEvent) => {
    if (event.button !== 0) return;
    event.preventDefault(); // no text is selected meanwhile
    event.currentTarget.setPointerCapture(event.pointerId);
    const from = placed(event);
    const near = GRIP / height;
    const [low, high] = range ?? [Number.NaN, Number.NaN];
    if (Math.abs(from - high) <= near) drag.current = { from, rest: low, range, hasMoved: false };
    else if (Math.abs(from - low) <= near)
      drag.current = { from, rest: high, range, hasMoved: false };
    else if (from > low && from < high) drag.current = { from, rest: null, range, hasMoved: false };
    else drag.current = { from, rest: from, range: null, hasMoved: false };
  };
  const move = (event: PointerEvent) => {
    const held = drag.current;
    if (!held) return;
    const to = placed(event);
    if (!held.hasMoved && Math.abs(to - held.from) * height < 4) return;
    held.hasMoved = true;
    if (held.rest !== null) return keep(held.rest, to);
    const [low, high] = held.range ?? [0, 1];
    const by = Math.min(1 - high, Math.max(-low, to - held.from));
    keep(low + by, high + by);
  };
  const end = () => {
    // a click beside the range, or on an axis without one, keeps everything on it
    if (drag.current && !drag.current.hasMoved && drag.current.range === null && cut) onCut(null);
    drag.current = null;
  };
  const choose = (choice: Scalar) => {
    const held = new Set(cut && "choices" in cut ? cut.choices : []);
    if (held.has(choice)) held.delete(choice);
    else held.add(choice);
    onCut(held.size === 0 || held.size === axis.choices?.length ? null : { choices: held });
  };
  // of many names, as many as there is room for: all of them are in the form of a cut
  const every = Math.max(1, Math.ceil((axis.ticks.length * 15) / Math.max(height, 1)));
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
            <span key={text} className="tick" style={{ top }}>
              {text}
            </span>
          );
        const isKept = !cut || !("choices" in cut) || cut.choices.has(choice);
        return (
          <button
            key={exact(choice)}
            type="button"
            className="tick"
            style={{ top }}
            aria-pressed={isKept}
            aria-label={`${axis.called}: ${text}`}
            title={`Keep the trials with ${text}`}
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
          title={range ? undefined : "Drag to keep a range"}
          onPointerDown={start}
          onPointerMove={move}
          onPointerUp={end}
          onPointerCancel={end}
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
