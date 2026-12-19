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

/** The layout of `figure` in Studio's surroundings. Plotly keeps the zoom as long as `revision`
 * stays the same. */
export function surroundings(
  figure: Figure,
  color: (name: string) => string,
  dragmode: string,
  revision: string,
): Attributes {
  const axis = {
    gridcolor: color("grid"),
    linecolor: color("border-strong"),
    zeroline: false,
    ticks: "outside",
    ticklen: 5,
    tickcolor: "transparent",
    tickfont: { color: color("muted"), size: 12 },
    title: { font: { color: color("text"), size: 13 }, standoff: 12 },
    automargin: true,
    // the values of the point under the pointer, read off both axes
    showspikes: true,
    spikemode: "toaxis",
    spikesnap: "hovered data",
    spikethickness: 1,
    spikedash: "dot",
    spikecolor: color("muted"),
  };
  const { title: _, margin, xaxis, yaxis, ...layout } = figure.layout; // the page names the study
  const bottom = (margin as { b?: number } | undefined)?.b ?? 70;
  return {
    ...layout,
    xaxis: quieter(xaxis as Attributes, color("muted")),
    yaxis: quieter(yaxis as Attributes, color("muted")),
    autosize: true,
    dragmode,
    uirevision: revision,
    margin: { l: 56, r: 20, t: 40, b: bottom },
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
          font: { family: color("font"), color: color("text"), size: 12.5 },
          align: "left",
        },
        annotationdefaults: { font: { color: color("muted") } },
        newshape: { line: { color: color("accent") } },
      },
    },
  };
}

/** `axis` with the second line of its title, which names the metric in full, in `color`. */
function quieter(axis: Attributes, color: string): Attributes {
  const title = axis.title as { text?: string } | undefined;
  const text = title?.text?.replace(
    /<sup>(.*)<\/sup>/,
    `<sup><span style="color:${color}">$1</span></sup>`,
  );
  return { ...axis, title: { ...title, text } };
}
