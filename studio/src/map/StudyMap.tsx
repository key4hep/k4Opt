// The Study view: a map of what the study does, on a canvas that can be moved and zoomed, with the
// details of what is selected beside it. On a phone the same cards stand one below the other.

import {
  type Node,
  type NodeProps,
  ReactFlow,
  ReactFlowProvider,
  useOnViewportChange,
  useReactFlow,
} from "@xyflow/react";
import "@xyflow/react/dist/base.css";
import "../styles/map.css";
import {
  type CSSProperties,
  type KeyboardEvent,
  type ReactNode,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import type { Theme } from "../figure/figure";
import { useEscape } from "../useEscape";
import {
  EndCard,
  EndsCard,
  FoldedPass,
  GeometryCard,
  type Live,
  LiveContext,
  LoopFrame,
  LoopName,
  MapIcon,
  MeasurementPart,
  ParamCard,
  PassFrame,
  PipelineCard,
  Uses,
  useLive,
  ValueCard,
} from "./Cards";
import { Details, type Way } from "./Details";
import {
  type Box,
  canFold,
  type Deck,
  decidersOf,
  type Folds,
  firstFolds,
  idsOfBox,
  layDeck,
  NO_FOLDS,
  setBeside,
} from "./layout";
import {
  eventsOf,
  idsOfStrip,
  type Model,
  type Pass,
  type Strip,
  thingsOf,
  traceOf,
} from "./model";
import type { Reader } from "./trials";

const phone = window.matchMedia("(max-width: 760px)");
// within a page, also where the canvas would be too small to read, or a swipe on it held the page
const small = window.matchMedia("(max-width: 1000px), (pointer: coarse)");
const still = window.matchMedia("(prefers-reduced-motion: reduce)");
const HEADER = 100; // what the header of a page covers of it, and some room
const DETAILS = 366; // what the details cover of the canvas, from its right

/** How long a move of the canvas takes: none for a reader who asks for less motion. */
const duration = (ms: number) => (still.matches ? 0 : ms);

function useMatch(query: MediaQueryList): boolean {
  return useSyncExternalStore(
    (changed) => {
      query.addEventListener("change", changed);
      return () => query.removeEventListener("change", changed);
    },
    () => query.matches,
  );
}

interface Props {
  model: Model;
  theme: Theme;
  /** Whether the view is on screen: a hidden one keeps its place and is not fitted again. */
  isShown: boolean;
  /** Within a page that scrolls: as high as the study needs, and the wheel moves the page. */
  isInPage?: boolean;
  /** The trials of the study, and which are selected; none of a study that did not run. */
  reader?: Reader;
}

/** The map of a study, and the details of what is selected on it. */
export function StudyMap({ model, theme, isShown, isInPage = false, reader }: Props) {
  const isPhone = useMatch(isInPage ? small : phone);
  const [selected, setSelected] = useState<string | null>(null);
  const [way, setWay] = useState<Way>("both");
  const things = useMemo(() => thingsOf(model), [model]);
  const thing = selected === null ? null : (things.get(selected) ?? null);
  const lit = useMemo(() => (thing ? traceOf(model, thing, way) : null), [model, thing, way]);
  const select = useCallback((key: string | null) => {
    setSelected(key);
    setWay("both");
  }, []);
  const map = useRef<HTMLElement>(null);
  /** The card of what is selected. */
  const cardOf = (key: string) =>
    map.current?.querySelector<HTMLElement>(
      `[data-key="${CSS.escape(key)}"], .stack [aria-pressed="true"]`,
    );
  const close = () => {
    const card = selected === null ? null : cardOf(selected);
    select(null);
    card?.focus({ preventScroll: true });
  };
  useEscape("window", map, isInPage && selected !== null ? () => select(null) : null);
  // the details over the cards of a page do not cover the one selected
  // biome-ignore lint/correctness/useExhaustiveDependencies: once for each that is selected
  useEffect(() => {
    if (!isInPage || !isPhone || selected === null) return;
    const card = cardOf(selected)?.getBoundingClientRect();
    const details = map.current?.querySelector(".details");
    if (!card || !details) return;
    // they rise with the map as the page scrolls, up to their place in the window
    const { top: now, height } = details.getBoundingClientRect();
    const pinned =
      window.innerHeight - Number.parseFloat(getComputedStyle(details).bottom) - height;
    const top = card.top - HEADER;
    const by = top < 0 ? top : Math.min(top, Math.max(0, card.bottom + 10 - Math.min(now, pinned)));
    if (by !== 0) window.scrollBy({ top: by, behavior: still.matches ? "auto" : "smooth" });
  }, [selected, isInPage, isPhone]);
  return (
    // Escape lets go of what is selected in it
    <section
      ref={map}
      className="map"
      data-in-page={isInPage || undefined}
      aria-label="Map of the study"
      onKeyDown={(event) => {
        if (event.key === "Escape") select(null);
      }}
    >
      {isPhone ? (
        <Stack model={model} lit={lit} selected={selected} onSelect={select} />
      ) : (
        <ReactFlowProvider>
          <Canvas
            model={model}
            lit={lit}
            selected={selected}
            onSelect={select}
            theme={theme}
            isShown={isShown}
            isInPage={isInPage}
          />
        </ReactFlowProvider>
      )}
      {thing && (
        <Details
          model={model}
          thing={thing}
          things={things}
          onSelect={select}
          onClose={close}
          way={way}
          onWay={setWay}
          reader={reader}
        />
      )}
    </section>
  );
}

interface Selection {
  model: Model;
  lit: ReadonlySet<string> | null;
  selected: string | null;
  onSelect: (key: string | null) => void;
}

/** `set` with `key` taken out if it is in, put in if it is not. */
function toggle(set: ReadonlySet<string | number>, key: string | number) {
  const next = new Set(set);
  if (!next.delete(key)) next.add(key);
  return next;
}

function useFolds(initial: () => Folds) {
  const [folds, setFolds] = useState<Folds>(initial);
  const fold = useCallback(
    (kind: keyof Folds, key: string | number) =>
      setFolds((f) => ({ ...f, [kind]: toggle(f[kind], key) })),
    [],
  );
  return [folds, setFolds, fold] as const;
}

/** On a phone: the same cards, one below the other in the order they are read. */
function Stack({ model, lit, selected, onSelect }: Selection) {
  const [folds, , fold] = useFolds(() => NO_FOLDS);
  const live = useMemo<Live>(
    () => ({ model, lit, selected, onSelect, folds, fold, hover: () => {}, hasArrows: false }),
    [model, lit, selected, onSelect, folds, fold],
  );
  const step = (pass: Pass) => {
    const isOpen = !folds.passes.has(pass.level);
    return (
      <section key={pass.level} data-level={pass.level}>
        {model.passes.length > 1 && (
          <header>
            <span className="number">{pass.index}</span>
            <div>
              <h2>{pass.title}</h2>
              <p>{pass.why}</p>
            </div>
            <button
              type="button"
              className="fold"
              data-open={isOpen}
              aria-expanded={isOpen}
              aria-label={`${isOpen ? "Collapse" : "Open"} step ${pass.index}`}
              onClick={() => fold("passes", pass.level)}
            >
              <MapIcon name="fold" size={18} />
            </button>
          </header>
        )}
        {isOpen && (
          <>
            {pass.values.map((value) => (
              <ValueCard key={value.key} value={value} />
            ))}
            {pass.params.map((param) => (
              <ParamCard key={param.key} param={param} />
            ))}
            {pass.strips.length > 0 && <h3>Run</h3>}
            {pass.strips.map((strip) => (
              <FlatPipeline key={strip.key} strip={strip} />
            ))}
            {pass.measurements.length > 0 && <h3>Measure</h3>}
            {pass.measurements.map((measurement) => (
              <MeasurementPart key={measurement.key} measurement={measurement} className="card" />
            ))}
            {pass.ends.length > 0 && <h3>Decide</h3>}
            {decidersOf(pass, folds).map((item) =>
              "ends" in item ? (
                <EndsCard key={item.key} group={item} />
              ) : (
                <EndCard key={item.key} end={item} />
              ),
            )}
          </>
        )}
      </section>
    );
  };
  const varied = (
    <>
      {model.outer.length > 0 && <h3>Vary</h3>}
      {model.outer.map((param) => (
        <ParamCard key={param.key} param={param} />
      ))}
      <h3>Build</h3>
      <GeometryCard />
    </>
  );
  /** What is repeated for each candidate of `level`, with the loops of the levels below in it. */
  const round = (level: number): ReactNode => {
    const pass = model.passes.find((p) => p.level === level);
    const loop = model.loops.find((l) => l.level === level);
    if (!loop)
      return (
        <>
          {level === 0 && varied}
          {pass && step(pass)}
        </>
      );
    return (
      <div className="round" data-level={level}>
        <LoopName loop={loop} />
        {level === 0 && varied}
        {round(level + 1)}
        {pass && step(pass)}
      </div>
    );
  };
  return (
    <LiveContext.Provider value={live}>
      <div className="stack">{round(0)}</div>
    </LiveContext.Provider>
  );
}

/** A pipeline on a phone: its stages and measurements one below the other. */
function FlatPipeline({ strip }: { strip: Strip }) {
  const live = useLive();
  const isShut = live.folds.pipes.has(strip.key);
  const ids = idsOfStrip(strip);
  const pass = live.model.passes.find((p) => p.strips.includes(strip));
  return (
    <div
      className="card pipeline flat"
      data-dim={live.lit !== null && !ids.some((id) => live.lit?.has(id))}
    >
      <header>
        <button
          type="button"
          className="part name"
          aria-pressed={live.selected === strip.key}
          onClick={() => live.onSelect(live.selected === strip.key ? null : strip.key)}
        >
          <span className="glyph">{strip.glyph}</span>
          <b>{strip.title}</b>
          {eventsOf(strip.events) !== null && <small>{eventsOf(strip.events)}</small>}
        </button>
        <button
          type="button"
          className="fold"
          data-open={!isShut}
          aria-expanded={!isShut}
          aria-label={`${isShut ? "Open" : "Collapse"} ${strip.title}`}
          onClick={() => live.fold("pipes", strip.key)}
        >
          <MapIcon name="fold" size={18} />
        </button>
      </header>
      {!isShut && (
        <>
          {strip.members.length > 1 && (
            <p>
              {strip.labels.join(" · ")} {strip.unit}
            </p>
          )}
          {strip.stages.map((stage) => (
            <button
              key={stage.key}
              type="button"
              className="part tile"
              aria-pressed={live.selected === stage.key}
              data-dim={live.lit !== null && !stage.ids.some((id) => live.lit?.has(id))}
              onClick={() => live.onSelect(live.selected === stage.key ? null : stage.key)}
            >
              <div>
                <span>
                  <MapIcon name={stage.title} size={15} />
                  <b>{stage.title}</b>
                </span>
                <Uses params={pass ? setBeside(live.model, pass, stage, live.hasArrows) : []} />
              </div>
              {stage.planned && <mark data-level={stage.fresh ?? "none"}>{stage.planned}</mark>}
            </button>
          ))}
          {strip.measurements.map((measurement) => (
            <MeasurementPart key={measurement.key} measurement={measurement} />
          ))}
        </>
      )}
    </div>
  );
}

/** One card of the canvas. */
function CardNode({ data }: NodeProps<Node<{ box: Box }>>) {
  const { box } = data;
  let inside: ReactNode;
  switch (box.kind) {
    case "param":
      inside = <ParamCard param={box.param} />;
      break;
    case "value":
      inside = <ValueCard value={box.value} />;
      break;
    case "geometry":
      inside = <GeometryCard />;
      break;
    case "pipeline":
      inside = <PipelineCard strip={box.strip} />;
      break;
    case "measurement":
      inside = <MeasurementPart measurement={box.measurement} className="card" />;
      break;
    case "end":
      inside = <EndCard end={box.end} />;
      break;
    case "ends":
      inside = <EndsCard group={box.group} />;
      break;
    case "pass":
      inside = <PassFrame pass={box.pass} />;
      break;
    case "folded":
      inside = <FoldedPass pass={box.pass} />;
      break;
    case "loop":
      inside = <LoopFrame loop={box.loop} />;
      break;
  }
  const delay = Math.min(420, (box.x / 1500) * 320 + (box.y / 900) * 60);
  return (
    <div
      className="node"
      data-kind={box.kind}
      style={{ width: box.w, height: box.h, animationDelay: `${delay}ms` }}
    >
      {inside}
    </div>
  );
}

function WiresNode({ data }: NodeProps<Node<{ svg: ReactNode }>>) {
  return data.svg;
}

function HeadNode({ data }: NodeProps<Node<{ text: string }>>) {
  return <span className="column">{data.text}</span>;
}

const NODE_TYPES = { card: CardNode, wires: WiresNode, head: HeadNode };

/** The keys of the parts drawn on the canvas: its cards, the stages, measurements and samples of the
 * pipelines that are open, and the objectives and constraints of the open cards several share. */
function partsOf(deck: Deck, folds: Folds): Set<string> {
  const keys = new Set<string>();
  for (const box of deck.boxes) {
    keys.add(box.key);
    if (box.kind === "ends" && !folds.ends.has(box.key))
      for (const end of box.group.ends) keys.add(end.key);
    if (box.kind !== "pipeline" || folds.pipes.has(box.key)) continue;
    for (const part of [...box.strip.stages, ...box.strip.measurements]) keys.add(part.key);
    if (box.strip.members.length > 1)
      for (const member of box.strip.members) keys.add(`${box.key}/${member}`);
  }
  return keys;
}

/** The wires, under the cards and, from a parameter to the stage under it, over them. */
function wiresOf(deck: Deck, lit: ReadonlySet<string> | null, near: ReadonlySet<string> | null) {
  const draw = (isOver: boolean) => (
    <svg className="wires" data-over={isOver} aria-hidden="true">
      {deck.wires
        .filter((w) => w.isOver === isOver)
        .map((w) => {
          const isOn = lit
            ? w.pairs.some(([a, b]) => lit.has(a) && lit.has(b))
            : near !== null && w.pairs.some(([a, b]) => near.has(a) || near.has(b));
          const color =
            w.tone === "plain"
              ? isOn
                ? "var(--map-hot)"
                : "var(--map-wire)"
              : `var(--level-${w.tone}, var(--level-none))`;
          const [x, y, angle] = w.end;
          return (
            <g
              key={w.key}
              className="wire"
              data-kind={w.kind}
              data-state={isOn ? "on" : lit ? "off" : "rest"}
              style={{ "--c": color } as CSSProperties}
            >
              <path d={w.d} className="base" />
              {isOn && <path d={w.d} className="run" pathLength={1} />}
              <path
                d="M-8 -4.5L0 0L-8 4.5"
                className="tip"
                transform={`translate(${x} ${y}) rotate(${angle})`}
              />
            </g>
          );
        })}
      {!isOver && deck.again && (
        <g className="wire again" style={{ "--c": "var(--level-0)" } as CSSProperties}>
          <path d={deck.again.d} className="base" />
          <path
            d="M-8 -4.5L0 0L-8 4.5"
            className="tip"
            transform={`translate(${deck.again.end[0]} ${deck.again.end[1]}) rotate(${deck.again.end[2]})`}
          />
          <text x={deck.again.x} y={deck.again.y + 4.5}>
            {deck.again.text}
          </text>
        </g>
      )}
    </svg>
  );
  return { under: draw(false), over: draw(true) };
}

interface Frame {
  x: number;
  y: number;
  w: number;
  h: number;
}

interface CanvasProps extends Selection {
  theme: Theme;
  isShown: boolean;
  isInPage: boolean;
}

/** Above and below what the canvas shows: its columns' names, and its tools. */
const MARGIN = { top: 56, bottom: 76 };
/** How high the canvas is within a page. */
const IN_PAGE = { least: 330, most: 640 };

function Canvas({ model, lit, selected, onSelect, theme, isShown, isInPage }: CanvasProps) {
  const flow = useReactFlow();
  const frame = useRef<HTMLDivElement>(null);
  const [folds, setFolds, toggle] = useFolds(() => NO_FOLDS);
  const [isFirst, setFirst] = useState(true);
  const [hovered, setHovered] = useState<string | null>(null);
  // the part of the study in sight: all of it, a pass, or wherever the reader moved
  const [at, setAt] = useState<"all" | number | null>("all");
  const [zoom, setZoom] = useState(1);
  const [isReady, setReady] = useState(false);

  // the folds a study starts with, once the canvas is on screen and measured
  useLayoutEffect(() => {
    const r = frame.current?.getBoundingClientRect();
    if (!r || r.width === 0 || !isFirst || !isShown) return;
    const first = firstFolds(model, r.width, isInPage ? IN_PAGE.most : r.height);
    if (isInPage && frame.current) {
      const { x, y, w, h } = layDeck(model, first);
      const zoom = Math.min(1, (r.width - 56) / (w - x));
      const high = (h - y + 10) * zoom + MARGIN.top + MARGIN.bottom;
      frame.current.style.height = `${Math.min(IN_PAGE.most, Math.max(IN_PAGE.least, high))}px`;
    }
    setFolds(first);
    setFirst(false);
  }, [model, isFirst, isShown, isInPage, setFolds]);
  const deck = useMemo(() => (isFirst ? null : layDeck(model, folds)), [model, folds, isFirst]);

  const show = useCallback(
    (b: Frame, ms: number, most = isInPage ? 1 : 1.3, right = 0) => {
      const r = frame.current?.getBoundingClientRect();
      if (!r || r.width === 0) return;
      const { top, bottom } = MARGIN;
      const W = r.width - 56 - right;
      const H = r.height - top - bottom;
      const z = Math.max(0.3, Math.min(most, W / b.w, H / b.h));
      void flow.setViewport(
        {
          zoom: z,
          x: 28 + (W - b.w * z) / 2 - b.x * z,
          y: top + Math.max(0, (H - b.h * z) / 2) - b.y * z,
        },
        { duration: duration(ms) },
      );
    },
    [flow, isInPage],
  );
  const whole = useCallback(
    (d: Deck, ms: number) => show({ x: d.x, y: d.y - 10, w: d.w - d.x, h: d.h - d.y + 10 }, ms),
    [show],
  );

  // the first drawing shows the whole study; after a fold, what was clicked stays where it was
  const hold = useRef<{ key: string; x: number; y: number } | null>(null);
  const isFitted = useRef(false);
  useLayoutEffect(() => {
    if (!deck || !isReady) return;
    if (!isFitted.current) {
      isFitted.current = true;
      whole(deck, 0);
      return;
    }
    const held = hold.current;
    hold.current = null;
    const b = held && deck.boxes.find((box) => box.key === held.key);
    if (!held || !b) return;
    const v = flow.getViewport();
    void flow.setViewport(
      { ...v, x: v.x + (held.x - b.x) * v.zoom, y: v.y + (held.y - b.y) * v.zoom },
      { duration: duration(260) },
    );
  }, [deck, flow, whole, isReady]);

  // another size of the canvas fits the study again, unless the reader moved it; folding never does
  const latest = useRef({ deck, at, whole, isShown });
  latest.current = { deck, at, whole, isShown };
  useEffect(() => {
    let size = "";
    const watched = new ResizeObserver(([entry]) => {
      if (!entry || entry.contentRect.width === 0) return; // hidden
      const now = `${Math.round(entry.contentRect.width)}x${Math.round(entry.contentRect.height)}`;
      const was = size;
      size = now;
      const l = latest.current;
      if (was && was !== now && l.deck && l.at === "all") l.whole(l.deck, 0);
    });
    if (frame.current) watched.observe(frame.current);
    return () => watched.disconnect();
  }, []);
  useOnViewportChange({ onChange: (v) => setZoom(v.zoom) });

  const fold = useCallback(
    (kind: keyof Folds, key: string | number) => {
      const k = kind === "passes" ? `pass/${key}` : String(key);
      const b = deck?.boxes.find((box) => box.key === k);
      hold.current = b ? { key: k, x: b.x, y: b.y } : null;
      toggle(kind, key);
    },
    [deck, toggle],
  );
  const pipes = model.passes.flatMap((pass) => pass.strips.map((strip) => strip.key));
  // the one pass of a study that is not nested has no frame to fold
  const passes = model.passes.length > 1 ? model.passes.map((pass) => pass.level) : [];
  const ends = model.passes.flatMap((pass) =>
    [...pass.ends, ...pass.groups].filter((item) => canFold(model, item)).map((item) => item.key),
  );
  // of what decides, only the cards that are drawn: those of alike samples share one
  const shown = model.passes.flatMap((pass) =>
    decidersOf(pass, folds).flatMap((item) => (canFold(model, item) ? [item.key] : [])),
  );
  // samples and steps alone say which way the button goes, where there are any: a study may start with
  // them folded and what decides open, and one click then opens it
  const isAnyOpen =
    pipes.length > 0 || passes.length > 0
      ? pipes.some((k) => !folds.pipes.has(k)) || passes.some((level) => !folds.passes.has(level))
      : shown.some((k) => !folds.ends.has(k));
  const all = (close: boolean) => {
    const next = {
      pipes: new Set(close ? pipes : []),
      passes: new Set(close ? passes : []),
      ends: new Set(close ? ends : []),
      stacks: new Set<string>(),
    };
    setFolds(next);
    setAt("all");
    requestAnimationFrame(() => whole(layDeck(model, next), 420));
  };
  const go = (to: "all" | number) => {
    if (!deck) return;
    setAt(to);
    if (to === "all") return whole(deck, 520);
    if (folds.passes.has(to)) {
      const passes = new Set(folds.passes);
      passes.delete(to);
      const next = { ...folds, passes };
      setFolds(next);
      const b = layDeck(model, next).boxes.find((box) => box.key === `pass/${to}`);
      if (b) requestAnimationFrame(() => show(b, 520, 1.5));
      return;
    }
    const b = deck.boxes.find((box) => box.key === `pass/${to}`);
    if (b) show(b, 520, 1.5);
  };

  // what is traced from a selection is brought beside the details, and put back after
  const before = useRef<{ x: number; y: number; zoom: number } | null>(null);
  const followed = useRef<string | null>(null);
  useEffect(() => {
    if (!deck || !isReady || !isShown) return;
    const r = frame.current?.getBoundingClientRect();
    if (!r) return;
    if (!selected || !lit) {
      followed.current = null;
      if (before.current) void flow.setViewport(before.current, { duration: duration(380) });
      before.current = null;
      return;
    }
    if (followed.current === selected) return;
    followed.current = selected;
    const v = flow.getViewport();
    const free = r.width - DETAILS;
    const traced = deck.boxes.filter(
      (b) => b.kind !== "pass" && b.kind !== "folded" && idsOfBox(b).some((id) => lit.has(id)),
    );
    if (!traced.length || Math.max(...traced.map((b) => (b.x + b.w) * v.zoom + v.x)) <= free + 8)
      return;
    const x = Math.min(...traced.map((b) => b.x));
    const y = Math.min(...traced.map((b) => b.y));
    const w = Math.max(...traced.map((b) => b.x + b.w)) - x;
    const h = Math.max(...traced.map((b) => b.y + b.h)) - y;
    before.current ??= v;
    // all of it, where it stays readable; else only as far as the selection is in sight
    if ((free - 40) / w >= v.zoom * 0.9) {
      show({ x, y, w, h }, 420, v.zoom, DETAILS - 16);
      return;
    }
    const own = frame.current
      ?.querySelector(`[data-key="${CSS.escape(selected)}"]`)
      ?.getBoundingClientRect();
    const over = own ? own.right - r.left - (free - 24) : 0;
    if (over > 0) void flow.setViewport({ ...v, x: v.x - over }, { duration: duration(380) });
    else before.current = null;
  }, [selected, lit, deck, flow, show, isReady, isShown]);

  const near = useMemo(() => {
    if (!hovered || lit || !deck) return null;
    const box = deck.boxes.find((b) => b.key === hovered);
    if (box) return new Set(idsOfBox(box));
    if (model.map.nodes.has(hovered)) return new Set([hovered]);
    for (const pass of model.passes)
      for (const strip of pass.strips) {
        for (const part of [...strip.stages, ...strip.measurements])
          if (part.key === hovered) return new Set(part.ids);
        if (hovered.startsWith(`${strip.key}/`)) {
          const member = hovered.slice(strip.key.length + 1);
          return new Set(idsOfStrip(strip).filter((id) => id.split("/")[1] === member));
        }
      }
    return null;
  }, [hovered, lit, deck, model]);

  const live = useMemo<Live | null>(
    () =>
      deck && {
        model,
        lit,
        selected,
        onSelect,
        folds,
        fold,
        hover: setHovered,
        hasArrows: true,
        // the Tab key enters at the selection where it is drawn, else at the geometry
        onlyTab: selected !== null && partsOf(deck, folds).has(selected) ? selected : "geometry",
      },
    [deck, model, lit, selected, onSelect, folds, fold],
  );

  /** The arrow keys go to the nearest part that way; the canvas follows. */
  const move = (event: KeyboardEvent) => {
    const way = (
      { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] } as Record<
        string,
        [number, number]
      >
    )[event.key];
    const area = frame.current;
    if (!way || !area) return;
    event.preventDefault();
    const parts = [...area.querySelectorAll<HTMLElement>("[data-key]")].map((element) => {
      const r = element.getBoundingClientRect();
      return { element, x: r.left + r.width / 2, y: r.top + r.height / 2 };
    });
    const here = parts.find((p) => p.element === document.activeElement);
    if (!here) return parts[0]?.element.focus();
    const [dx, dy] = way;
    const far = (p: (typeof parts)[number]) =>
      dx
        ? Math.abs(p.x - here.x) + 2 * Math.abs(p.y - here.y)
        : Math.abs(p.y - here.y) + 1.5 * Math.abs(p.x - here.x);
    parts
      .filter((p) => p !== here && (dx ? (p.x - here.x) * dx > 20 : (p.y - here.y) * dy > 10))
      .sort((p, q) => far(p) - far(q))[0]
      ?.element.focus({ preventScroll: true });
    const f = document.activeElement?.getBoundingClientRect();
    const o = area.getBoundingClientRect();
    if (!f) return;
    const right = o.right - (selected ? DETAILS : 20);
    const shiftX =
      f.left < o.left + 20 ? o.left + 60 - f.left : f.right > right ? right - 40 - f.right : 0;
    const shiftY =
      f.top < o.top + 50
        ? o.top + 90 - f.top
        : f.bottom > o.bottom - 70
          ? o.bottom - 110 - f.bottom
          : 0;
    if (shiftX || shiftY) {
      const v = flow.getViewport();
      void flow.setViewport(
        { ...v, x: v.x + shiftX, y: v.y + shiftY },
        { duration: duration(220) },
      );
    }
  };

  const nodes = useMemo(() => {
    if (!deck) return [];
    const wires = wiresOf(deck, lit, near);
    const fixed = { draggable: false, selectable: false, focusable: false };
    return [
      {
        ...fixed,
        id: "wires",
        type: "wires",
        position: { x: 0, y: 0 },
        data: { svg: wires.under },
        width: 1,
        height: 1,
        zIndex: 1,
      },
      {
        ...fixed,
        id: "wires-over",
        type: "wires",
        position: { x: 0, y: 0 },
        data: { svg: wires.over },
        width: 1,
        height: 1,
        zIndex: 3,
      },
      ...deck.heads.map((head) => ({
        ...fixed,
        id: `head ${head.text}`,
        type: "head",
        position: { x: head.x + 2, y: -38 },
        data: { text: head.text },
        width: 80,
        height: 20,
        zIndex: 1,
      })),
      ...deck.boxes.map((box) => ({
        ...fixed,
        id: box.key,
        type: "card",
        position: { x: box.x, y: box.y },
        data: { box },
        width: box.w,
        height: box.h,
        zIndex: ["loop", "pass", "folded"].includes(box.kind) ? 0 : 2,
      })),
    ] as Node[];
  }, [deck, lit, near]);

  return (
    // biome-ignore lint/a11y/noStaticElementInteractions: the arrow keys move between its parts
    <div className="canvas" ref={frame} onKeyDown={move}>
      {live && (
        <LiveContext.Provider value={live}>
          <ReactFlow
            nodes={nodes}
            edges={[]}
            nodeTypes={NODE_TYPES}
            minZoom={0.25}
            maxZoom={2.5}
            nodesDraggable={false}
            nodesConnectable={false}
            nodesFocusable={false}
            elementsSelectable={false}
            zoomOnDoubleClick={false}
            preventScrolling={!isInPage}
            panOnScroll={!isInPage}
            zoomOnScroll={!isInPage}
            disableKeyboardA11y
            forceColorMode={theme}
            proOptions={{ hideAttribution: true }}
            onPaneClick={() => onSelect(null)}
            onInit={() => setReady(true)}
            onMoveStart={(event) => {
              if (event) {
                before.current = null;
                setAt(null);
              }
            }}
          />
        </LiveContext.Provider>
      )}
      <div className="tools">
        {model.passes.length > 1 && (
          <>
            <nav aria-label="Parts of the study">
              <button type="button" aria-pressed={at === "all"} onClick={() => go("all")}>
                Whole study
              </button>
              {model.passes.map((pass) => (
                <button
                  type="button"
                  key={pass.level}
                  data-level={pass.level}
                  title={pass.title}
                  aria-label={`Step ${pass.index}: ${pass.title}`}
                  aria-pressed={at === pass.level}
                  onClick={() => go(pass.level)}
                >
                  <span className="number">{pass.index}</span>
                </button>
              ))}
            </nav>
            <hr />
          </>
        )}
        <button
          type="button"
          aria-label="Zoom out"
          onClick={() => void flow.zoomOut({ duration: 160 })}
        >
          −
        </button>
        <button
          type="button"
          className="zoom"
          title="Show the whole study"
          onClick={() => go("all")}
        >
          {Math.round(zoom * 100)} %
        </button>
        <button
          type="button"
          aria-label="Zoom in"
          onClick={() => void flow.zoomIn({ duration: 160 })}
        >
          +
        </button>
        {(pipes.length > 0 || passes.length > 0 || ends.length > 0) && (
          <>
            <hr />
            <button type="button" onClick={() => all(isAnyOpen)}>
              {isAnyOpen ? "Collapse all" : "Open all"}
            </button>
          </>
        )}
      </div>
      <div className="legend">
        <span>
          <i data-kind="sets" />
          parameter sets
        </span>
        <span>
          <i />
          is used by
        </span>
      </div>
    </div>
  );
}
