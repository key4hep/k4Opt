import { useEffect, useMemo, useRef, useState } from "react";
import { count } from "../../results/format";
import { ORDER } from "../link";
import type { Hub } from "../read";
import { barsOf, dateText, type Period, ticksOf } from "./time";

/** How many bars there are, on a phone and on a wider screen. */
const BARS = [48, 96] as const;
/** How long the whole period plays, in ms. */
const LENGTH = 14_000;

interface Props {
  hub: Hub;
  period: Period;
  /** The day that is shown, and how many entries there were. */
  day: number;
  entries: number;
  onDay: (day: number) => void;
}

/** When the entries of the Hub were added, and a way to see it on any day. */
export function Timeline({ hub, period, day, entries, onDay }: Props) {
  const { days } = period;
  const [isPlaying, setPlaying] = useState(false);
  const strip = useRef<HTMLDivElement>(null);
  const slider = useRef<HTMLInputElement>(null);
  const latest = useRef({ day, onDay });
  latest.current = { day, onDay };
  useEffect(() => {
    if (!isPlaying) return;
    let at = latest.current.day;
    let last = performance.now();
    let frame = 0;
    const step = (now: number) => {
      at = Math.min(days, at + (Math.min(100, Math.max(0, now - last)) / LENGTH) * days);
      last = now;
      latest.current.onDay(Math.floor(at));
      if (at < days) frame = requestAnimationFrame(step);
      else setPlaying(false);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [isPlaying, days]);
  // the wheel over the strip moves through time; React would not let it keep the page still
  useEffect(() => {
    const element = strip.current;
    let rest = 0; // a touchpad sends many small steps, which add up to a day
    const turn = (event: WheelEvent) => {
      event.preventDefault();
      setPlaying(false);
      const by = Math.abs(event.deltaX) > Math.abs(event.deltaY) ? event.deltaX : event.deltaY;
      const lines = event.deltaMode === 1 ? 40 : 1; // Firefox may count in lines
      rest += by * lines * Math.max(0.01, days * 0.00025);
      const whole = Math.trunc(rest);
      if (whole === 0) return;
      rest -= whole;
      const { day, onDay } = latest.current;
      onDay(Math.min(days, Math.max(0, day + whole)));
    };
    element?.addEventListener("wheel", turn, { passive: false });
    return () => element?.removeEventListener("wheel", turn);
  }, [days]);
  const [n] = useState(() => BARS[window.innerWidth > 760 ? 1 : 0]);
  const bars = useMemo(() => barsOf(hub, period, n), [hub, period, n]);
  const most = Math.max(...bars.map((bar) => ORDER.reduce((sum, kind) => sum + bar[kind], 0)));
  const ticks = useMemo(() => ticksOf(period), [period]);
  const date = dateText(period, day);
  const said = count(entries, "entry", "entries");
  return (
    // biome-ignore lint/a11y/useSemanticElements: no fields of a form
    <div
      ref={strip}
      className="atlas-time glass"
      role="group"
      aria-label="The Hub over time"
      data-over
      style={{ "--at": `${(day / days) * 100}%` } as React.CSSProperties}
    >
      <button
        type="button"
        className="atlas-play"
        aria-label={isPlaying ? "Pause" : "Play"}
        title={isPlaying ? "Pause" : "Play"}
        onClick={() => {
          if (!isPlaying && day === days) onDay(0);
          latest.current.day = day === days ? 0 : day;
          setPlaying(!isPlaying);
        }}
      >
        <svg viewBox="0 0 16 16" aria-hidden="true">
          <path d={isPlaying ? "M4.5 3h2.5v10H4.5zM9 3h2.5v10H9z" : "M5 3v10l8-5z"} />
        </svg>
      </button>
      <p>
        <strong>{date}</strong>
        <span>{said}</span>
      </p>
      <div>
        <svg viewBox={`0 0 ${n} ${most}`} preserveAspectRatio="none" aria-hidden="true">
          {bars.flatMap((bar, i) => {
            let top = most;
            return ORDER.map((kind) => {
              top -= bar[kind];
              return bar[kind] === 0 ? null : (
                <rect
                  // biome-ignore lint/suspicious/noArrayIndexKey: a bar is its place
                  key={`${i}${kind}`}
                  {...{ x: i + 0.17, y: top, width: 0.66, height: bar[kind] }}
                  fill={`var(--${kind})`}
                />
              );
            });
          })}
        </svg>
        {ticks.map(({ day, name, isYear }) => (
          <i key={day} data-year={isYear} style={{ left: `${(day / days) * 100}%` }}>
            {name}
          </i>
        ))}
        <input
          ref={slider}
          type="range"
          min={0}
          max={days}
          value={day}
          aria-label="Day"
          aria-valuetext={`${date}, ${said}`}
          onChange={(event) => {
            setPlaying(false);
            onDay(event.target.valueAsNumber);
          }}
        />
      </div>
      <button
        type="button"
        className="atlas-now"
        disabled={day === days}
        onClick={() => {
          setPlaying(false);
          onDay(days);
          slider.current?.focus(); // this button can do no more
        }}
      >
        Now
      </button>
    </div>
  );
}
