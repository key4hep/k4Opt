// The figures k4opt draws (k4opt.visualization), as Studio shows them. Their data, colors, axes,
// units and hover texts are Python's; Studio gives them its own surroundings and marks the
// selected trial.

import { type Results, type TrialRef, trialOf, trialRef } from "../results/read";

export type Theme = "light" | "dark";
type Attributes = Record<string, unknown>;
export interface Figure {
  data: Attributes[];
  layout: Attributes;
}
export interface View {
  title: string;
  light: Figure;
  dark: Figure;
}

/** The trials a trace draws, point by point; none of a line, which draws no trial. */
function trialsOf(trace: Attributes): (TrialRef | null)[] {
  return Array.isArray(trace.customdata) ? trace.customdata.map(trialRef) : [];
}

/** Whether every point of `views` names a trial of `results`: a figure of another study, or of
 * trials these results do not have, is never shown beside them. */
export function belongs(views: View[], results: Results): boolean {
  return views.every((view) =>
    [view.light, view.dark].every((figure) =>
      figure.data.flatMap(trialsOf).every((ref) => trialOf(results, ref) !== null),
    ),
  );
}

/** Where `selected` is drawn: the place of its trace and of its point in it. */
export function pointOf(
  figure: Figure,
  selected: TrialRef | null,
): { curveNumber: number; pointNumber: number } | null {
  if (selected === null) return null;
  for (const [curveNumber, trace] of figure.data.entries()) {
    const pointNumber = trialsOf(trace).findIndex(
      (ref) => ref?.[0] === selected[0] && ref[1] === selected[1],
    );
    if (pointNumber >= 0) return { curveNumber, pointNumber };
  }
  return null;
}

/** The data of `figure` and the mark of `selected` once more on top, outlined. It is no larger than
 * the mark under it, so that the axes, whose range depends on every mark, stay where they are. */
export function withSelection(
  figure: Figure,
  selected: TrialRef | null,
  outline: string,
): Attributes[] {
  const point = pointOf(figure, selected);
  const trace = point && figure.data[point.curveNumber];
  if (!point || !trace) return figure.data;
  const at = (values: unknown) => [(values as unknown[])[point.pointNumber]];
  const { symbol, size, color } = trace.marker as Attributes;
  const isOpen = String(symbol).endsWith("-open"); // drawn in its color alone
  const group = { legendgroup: "selected" }; // hidden with the trials it is one of
  return [
    ...figure.data.map((each) => (each === trace ? { ...each, ...group } : each)),
    {
      type: "scatter",
      mode: "markers",
      x: at(trace.x),
      y: at(trace.y),
      marker: {
        symbol,
        size,
        color: isOpen ? outline : color,
        line: { width: 3, color: outline },
      },
      hoverinfo: "skip", // the mark under it answers
      showlegend: false,
      ...group,
    },
  ];
}

/** The colors of the page, by the names of its style sheet (styles/tokens.css). */
export function pageColors(): (name: string) => string {
  const style = getComputedStyle(document.documentElement);
  return (name) => style.getPropertyValue(`--${name}`).trim();
}

/** How the page wants a figure drawn. */
export interface Drawing {
  color: (name: string) => string;
  dragmode: string;
  /** Plotly keeps the zoom as long as this stays the same. */
  revision: string;
  /** Whether the legend needs a line of its own, above the title of the vertical axis. */
  isNarrow: boolean;
}

/** The layout of `figure` in Studio's surroundings. The title of the vertical axis stands upright
 * above it: it is read without turning the head, and no plot is too low for it. */
export function surroundings(figure: Figure, drawing: Drawing): Attributes {
  const { color, dragmode, revision, isNarrow } = drawing;
  const axis = {
    gridcolor: color("grid"),
    linecolor: color("border-strong"),
    zeroline: false,
    ticks: "outside",
    ticklen: 5,
    tickcolor: "transparent",
    tickfont: { color: color("muted"), size: 12 },
    title: { font: { color: color("text"), size: 13 }, standoff: 10 },
    automargin: true,
    // the values of the point under the pointer, read off both axes
    showspikes: true,
    spikemode: "toaxis",
    spikesnap: "hovered data",
    spikethickness: 1,
    spikedash: "dot",
    spikecolor: color("muted"),
  };
  const { title: _, xaxis, yaxis, annotations, legend, ...layout } = figure.layout;
  const notes = (annotations ?? []) as { text?: string }[];
  const lines = notes.flatMap((note) => note.text?.split("<br>") ?? []).length;
  return {
    ...layout,
    xaxis: { ...(xaxis as Attributes), title: { text: calledOf(xaxis) } },
    yaxis: { ...(yaxis as Attributes), title: { text: "" } },
    annotations: [
      ...notes,
      {
        text: calledOf(yaxis),
        font: { color: color("text"), size: 13 },
        xref: "paper",
        yref: "paper",
        x: 0,
        y: 1,
        yshift: isNarrow ? 8 : 17, // in line with the legend, or under it
        xanchor: "left",
        yanchor: "bottom",
        showarrow: false,
      },
    ],
    legend: {
      ...(legend as Attributes),
      yref: "container",
      y: 1,
      yanchor: "top",
      x: isNarrow ? 0 : 1,
      xanchor: isNarrow ? "left" : "right",
    },
    autosize: true,
    dragmode,
    uirevision: revision,
    margin: { l: 16, r: 20, t: isNarrow ? 58 : 40, b: lines > 0 ? 64 + 16 * lines : 52 },
    paper_bgcolor: color("surface"),
    plot_bgcolor: color("surface"),
    hoverdistance: 24,
    template: {
      layout: {
        font: { family: color("font"), color: color("text"), size: 13 },
        xaxis: { ...axis, showgrid: false, showline: true },
        yaxis: axis,
        legend: { font: { color: color("muted"), size: 12 }, bgcolor: "transparent" },
        hoverlabel: {
          bgcolor: color("raised"),
          bordercolor: color("border-strong"),
          font: { family: color("font"), color: color("text"), size: 13 },
          align: "left",
        },
        annotationdefaults: { font: { color: color("muted") } },
      },
    },
  };
}

/** What `axis` shows, with its unit and direction: the first line of its title. The second names the
 * metric in full, which the table and the selected trial say, too. */
function calledOf(axis: unknown): string {
  const { title } = axis as { title?: { text?: string } };
  return title?.text?.split("<br>")[0] ?? "";
}

/** The hover texts of `data` with room at their sides, which Plotly leaves none. */
export function withRoom(data: Attributes[]): Attributes[] {
  return data.map((trace) =>
    Array.isArray(trace.hovertext)
      ? {
          ...trace,
          hovertext: trace.hovertext.map((text: string) => text.replace(/^|$|<br>/g, room)),
        }
      : trace,
  );
}

const room = (edge: string) => (edge === "" ? "\u00a0\u00a0" : `\u00a0\u00a0${edge}\u00a0\u00a0`);
