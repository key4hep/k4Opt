import { useEffect, useRef, useState } from "react";
import { type TrialRef, trialRef } from "../results/read";
import type { Figure } from "./draw";
import {
  imageDataOf,
  imageLayoutOf,
  layoutOf,
  linesOf,
  NOTE,
  pageColors,
  pointOf,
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
  /** What the reader keeps of the trials, which the image says; the page says it beside the plot. */
  filtered: string | null;
  theme: Theme;
  /** The zoom is kept while this stays the same. */
  revision: string;
  dragmode: "zoom" | "pan";
  label: string;
  selected: TrialRef | null;
  hovered: TrialRef | null;
  onSelect: (ref: TrialRef) => void;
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
    if (plotly === null || node.current === null) return;
    const color = pageColors();
    void plotly.react(
      node.current,
      withRoom(withSelection(figure.data, selected, color("text"), figure.excluded)),
      layoutOf(figure, { color, dragmode, revision }),
      { displayModeBar: false, scrollZoom: true, doubleClick: "reset", showTips: false },
    );
  }, [plotly, figure, selected, theme, dragmode, revision]);

  // after the first drawing: what the user does in the plot, its size, and its end
  useEffect(() => {
    const plot = node.current;
    if (plotly === null || plot === null) return;
    const element = plot as unknown as import("plotly.js-basic-dist-min").PlotElement;
    element.on("plotly_click", (event) => {
      const ref = trialRef(event.points[0]?.customdata);
      if (ref) latest.current.onSelect(ref);
    });
    element.on("plotly_hover", (event) =>
      latest.current.onHover(trialRef(event.points[0]?.customdata)),
    );
    element.on("plotly_unhover", () => latest.current.onHover(null));
    latest.current.onReady({
      reset: () => void plotly.relayout(plot, { "xaxis.autorange": true, "yaxis.autorange": true }),
      download: (filename) => {
        const { figure: drawn, filtered } = latest.current;
        const { width, height } = sizeOf(plot);
        const said = filtered ? [filtered, ...drawn.notes] : drawn.notes;
        const notes = said.flatMap((note) => linesOf(note, fitting(width)));
        const shown = { ...drawn, notes };
        const image = { data: imageDataOf(shown.data), layout: imageLayoutOf(shown, pageColors()) };
        void plotly.downloadImage(image, {
          format: "png",
          scale: 2,
          filename,
          width,
          height: height + NOTE.height * notes.length,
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
    const point = pointOf(figure.data, hovered);
    if (point) plotly.Fx.hover(node.current, [point]);
    else plotly.Fx.unhover(node.current);
  }, [plotly, figure, hovered]);

  if (problem) return <p className="notice">The plot could not be loaded. Reload the page.</p>;
  return <div className="plot" ref={node} role="img" aria-label={label} />;
}

/** Whether a line of a note has room in an image of `width`. An image is drawn in the fonts of the
 * system, which are wider than the page's own. */
function fitting(width: number): (line: string) => boolean {
  const context = document.createElement("canvas").getContext("2d");
  const [, ...fonts] = pageColors()("font").split(",");
  if (context) context.font = `${NOTE.size}px ${fonts.join(",")}`;
  const room = width - 130; // beside the margins, of which the left one grows with the numbers on it
  return (line) => (context?.measureText(line).width ?? 7 * line.length) <= room;
}

function sizeOf(plot: HTMLElement): { width: number; height: number } {
  return { width: plot.clientWidth, height: plot.clientHeight };
}
