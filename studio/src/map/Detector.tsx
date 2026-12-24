import { type ReactNode, useEffect, useRef, useState } from "react";

const SETTLED = 600; // ms after which the map stands still: starting 3D would make it stutter
const settled = () => new Promise((done) => setTimeout(done, SETTLED));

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
    let isGone = false;
    setState("loading");
    Promise.all([load(), import("./scene"), settled()])
      .then(async ([url, { show }]) => {
        if (isGone || !canvas.current) return;
        end = await show(canvas.current, url);
        if (isGone) end();
        else setState("shown");
      })
      .catch(() => {
        if (!isGone) setState("failed");
      });
    return () => {
      isGone = true;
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
