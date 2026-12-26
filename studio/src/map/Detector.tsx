import { type ReactNode, useEffect, useRef, useState } from "react";

const SETTLED = 600; // ms after which the map stands still: starting 3D would make it stutter

/** Until `element` is on the screen: no work for a map behind the results. */
const seen = (element: Element, signal: AbortSignal) =>
  new Promise<void>((done) => {
    const watch = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) {
        watch.disconnect();
        done();
      }
    });
    watch.observe(element);
    signal.addEventListener("abort", () => watch.disconnect());
  });

/** A detector in 3D, to turn with the pointer; `children` where the browser cannot show it. */
export function Detector(props: {
  load: () => Promise<string>;
  title: string;
  /** Milliseconds to wait before it starts. */
  delay?: number;
  children: ReactNode;
}) {
  const { load, title, delay = SETTLED, children } = props;
  const canvas = useRef<HTMLCanvasElement>(null);
  const [state, setState] = useState<"loading" | "shown" | "failed">("loading");
  useEffect(() => {
    let end: (() => void) | undefined;
    const gone = new AbortController();
    async function start(node: HTMLCanvasElement) {
      await new Promise((done) => setTimeout(done, delay));
      await seen(node, gone.signal);
      const [url, { show }] = await Promise.all([load(), import("./scene")]);
      if (gone.signal.aborted) return;
      const ended = await show(node, url, () => {
        if (!gone.signal.aborted) setState("failed");
      });
      end = ended;
      if (gone.signal.aborted) ended();
      else setState("shown");
    }
    setState("loading");
    if (canvas.current)
      start(canvas.current).catch(() => {
        if (!gone.signal.aborted) setState("failed");
      });
    return () => {
      gone.abort();
      end?.();
    };
  }, [load, delay]);
  if (state === "failed") return children;
  return (
    <div
      className="picture nopan"
      data-real="true"
      data-state={state}
      title={state === "shown" ? "Drag to turn · nominal dimensions" : undefined}
    >
      <canvas key={title} ref={canvas} role="img" aria-label={`${title}, cut open`} />
    </div>
  );
}
