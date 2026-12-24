import { type ReactNode, useEffect, useRef, useState } from "react";

const SETTLED = 600; // ms after which the map stands still: starting 3D would make it stutter
const settled = () => new Promise((done) => setTimeout(done, SETTLED));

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
  children: ReactNode;
}) {
  const { load, title, children } = props;
  const canvas = useRef<HTMLCanvasElement>(null);
  const [state, setState] = useState<"loading" | "shown" | "failed">("loading");
  useEffect(() => {
    let end: (() => void) | undefined;
    const gone = new AbortController();
    async function start(node: HTMLCanvasElement) {
      await settled();
      await seen(node, gone.signal);
      const [url, { show }] = await Promise.all([load(), import("./scene")]);
      if (gone.signal.aborted) return;
      end = await show(node, url);
      if (gone.signal.aborted) end();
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
  }, [load]);
  if (state === "failed") return children;
  return (
    <div
      className="picture nopan"
      data-real="true"
      data-state={state}
      title={state === "shown" ? "Drag to turn · nominal dimensions" : undefined}
    >
      <canvas ref={canvas} role="img" aria-label={`${title}, cut open`} />
    </div>
  );
}
