import { useEffect, useRef, useState } from "react";
import { type TrialRef, toggled, trialRef } from "../results/read";
import type { Figure } from "./draw";
import {
  imageDataOf,
  imageLayoutOf,
  layoutOf,
  linesOf,
  NOTE,
  pageColors,
  pointOf,
  systemFonts,
  type Theme,
  withRoom,
  withSelection,
} from "./figure";

// asked for as the page starts, beside the study, so that neither waits for the other
const loading = Promise.all([
  import("plotly.js-basic-dist-min"),
  document.fonts.ready, // Plotly measures its texts as it draws them
]).then(([module]) => module.default);
type Plotly = Awaited<typeof loading>;

/** What the controls of a plot do; given once Plotly is there. */
export interface PlotActions {
  reset: () => void;
  download: (name: string) => void;
}

interface Props {
  figure: Figure;
  /** What the image says besides the notes of the figure; the page says it beside the plot. */
  said: string[];
  theme: Theme;
  /** The zoom is kept while this stays the same. */
  revision: string;
  dragmode: "zoom" | "pan";
  label: string;
  selected: TrialRef | null;
  hovered: TrialRef | null;
  onSelect: (ref: TrialRef | null) => void;
  onHover: (ref: TrialRef | null) => void;
  /** What the controls do once Plotly has drawn the figure; `null` once it is gone. */
  onReady: (actions: PlotActions | null) => void;
}

/** A figure, drawn by Plotly: the one place Studio calls it. */
export function Plot(props: Props) {
  const { figure, theme, revision, dragmode, label, selected, hovered } = props;
  const node = useRef<HTMLDivElement>(null);
  const latest = useRef(props);
  latest.current = props; // what Plotly's handlers, attached once, call
  const [plotly, setPlotly] = useState<Plotly | null>(null);
  const [problem, setProblem] = useState(false);

  useEffect(() => {
    let wanted = true;
    loading.then(
      (loaded) => wanted && setPlotly(() => loaded),
      () => wanted && setProblem(true),
    );
    return () => {
      wanted = false;
    };
  }, []);

  // biome-ignore lint/correctness/useExhaustiveDependencies: the theme changes the page's colors, which are read here
  useEffect(() => {
    const plot = node.current;
    if (plotly === null || plot === null) return;
    const color = pageColors();
    plotly
      .react(
        plot,
        withRoom(withSelection(figure.data, selected, color("text"), figure.excluded)),
        layoutOf(figure, { color, dragmode, revision }),
        { displayModeBar: false, scrollZoom: true, doubleClick: "reset", showTips: false },
      )
      .catch((error: unknown) => {
        if (plot.isConnected) throw error; // else purged before Plotly was done, which it fails on
      });
  }, [plotly, figure, selected, theme, dragmode, revision]);

  // after the first drawing: what the user does in the plot, its size, and its end
  useEffect(() => {
    const plot = node.current;
    if (plotly === null || plot === null) return;
    const element = plot as unknown as import("plotly.js-basic-dist-min").PlotElement;
    element.on("plotly_click", (event) => {
      const { selected } = latest.current;
      const ref = isOnSelected(plot, event.event)
        ? selected
        : trialRef(event.points[0]?.customdata);
      if (ref) latest.current.onSelect(toggled(latest.current.selected, ref));
    });
    element.on("plotly_beforehover", (event) => {
      if (event.type === "mouseout" || !isOnSelected(plot, event)) return true;
      const { figure, selected, hovered } = latest.current;
      // the mark on top (withSelection): asked for so, Plotly tells nobody. Only once Plotly is done
      // here: it loses a timer started within its own, which would then go off after the purge
      queueMicrotask(() =>
        plotly.Fx.hover(plot, [{ curveNumber: figure.data.length, pointNumber: 0 }]),
      );
      if (hovered?.[1] !== selected?.[1]) latest.current.onHover(selected);
      return false;
    });
    element.on("plotly_hover", (event) =>
      latest.current.onHover(trialRef(event.points[0]?.customdata)),
    );
    element.on("plotly_unhover", () => latest.current.onHover(null));
    latest.current.onReady({
      reset: () => void plotly.relayout(plot, { "xaxis.autorange": true, "yaxis.autorange": true }),
      download: (filename) => {
        const { figure: drawn, said } = latest.current;
        const { width, height } = sizeOf(plot);
        // beside the margins, of which the left one grows with the numbers on it
        const notes = [...said, ...drawn.notes].flatMap((note) =>
          linesOf(note, fitting(NOTE.size, width - 130)),
        );
        const { titles } = drawn;
        const [x, y] = [
          linesOf(titles.x, fitting(16, width - 130)).join("\n"),
          linesOf(titles.y, fitting(16, height - 60)).join("\n"),
        ];
        const shown = { ...drawn, titles: { ...titles, x, y }, notes };
        const image = { data: imageDataOf(shown.data), layout: imageLayoutOf(shown, pageColors()) };
        void plotly.downloadImage(image, {
          format: "png",
          scale: 2,
          filename,
          width,
          height: height + NOTE.height * notes.length + 18 * (x.split("\n").length - 1),
        });
      },
    });
    const resized = new ResizeObserver(() => {
      if (plot.clientWidth > 0) plotly.Plots.resize(plot).catch(() => {}); // not drawn yet, or gone
    });
    resized.observe(plot);
    return () => {
      latest.current.onReady(null);
      resized.disconnect();
      plotly.purge(plot);
    };
  }, [plotly]);

  // a trial pointed at in the table is pointed at here
  useEffect(() => {
    if (plotly === null || node.current === null) return;
    // the selected one by the mark on top, which the pointer finds as well
    const [outline] = withSelection(figure.data, selected, "", figure.excluded).slice(
      figure.data.length,
    );
    const isOutlined = outline !== undefined && pointOf([outline], hovered) !== null;
    const point = isOutlined
      ? { curveNumber: figure.data.length, pointNumber: 0 }
      : pointOf(figure.data, hovered);
    if (point) plotly.Fx.hover(node.current, [point]);
    else plotly.Fx.unhover(node.current);
  }, [plotly, figure, selected, hovered]);

  if (problem) return <p className="notice">The plot could not be loaded. Reload the page.</p>;
  return <div className="plot" ref={node} role="img" aria-label={label} />;
}

/** Whether the pointer is on the outline of the selected trial, and no other mark is nearer. Plotly
 * would take the smallest of several marks at one place. */
function isOnSelected(plot: HTMLElement, { clientX, clientY }: MouseEvent): boolean {
  const outline = plot.querySelector(".traceselected .point");
  if (!outline) return false;
  const farFrom = (mark: Element) => {
    const { x, y, width, height } = mark.getBoundingClientRect();
    return Math.hypot(x + width / 2 - clientX, y + height / 2 - clientY);
  };
  const far = farFrom(outline);
  if (far > outline.getBoundingClientRect().width / 2) return false;
  const others = plot.querySelectorAll(".trace:not(.traceselected, [class*='-room']) .point");
  return [...others].every((mark) => farFrom(mark) > far - 0.5); // half a pixel: the same place
}

/** Whether a line has `room` in an image, in letters of `size`. */
function fitting(size: number, room: number): (line: string) => boolean {
  const context = document.createElement("canvas").getContext("2d");
  if (context) context.font = `${size}px ${systemFonts(pageColors())}`;
  return (line) => (context?.measureText(line).width ?? 0.6 * size * line.length) <= room;
}

function sizeOf(plot: HTMLElement): { width: number; height: number } {
  return { width: plot.clientWidth, height: plot.clientHeight };
}
