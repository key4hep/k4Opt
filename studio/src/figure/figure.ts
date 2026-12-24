// A drawn figure (draw.ts) as Plotly shows it on the page, with the selected trial marked, and as an
// image that stands alone.

import { type TrialRef, trialRef } from "../results/read";
import { type Attributes, escaped, type Figure } from "./draw";

export type Theme = "light" | "dark";
type Color = (name: string) => string;

/** The trials a trace draws, point by point; none of a line, which draws no trial. */
function trialsOf(trace: Attributes): (TrialRef | null)[] {
  return Array.isArray(trace.customdata) ? trace.customdata.map(trialRef) : [];
}

/** Where `selected` is drawn: the place of its trace and of its point in it. */
export function pointOf(
  data: Attributes[],
  selected: TrialRef | null,
): { curveNumber: number; pointNumber: number } | null {
  if (selected === null) return null;
  for (const [curveNumber, trace] of data.entries()) {
    const pointNumber = trialsOf(trace).findIndex(
      (ref) => ref?.[0] === selected[0] && ref[1] === selected[1],
    );
    if (pointNumber >= 0) return { curveNumber, pointNumber };
  }
  return null;
}

/** `data` and the mark of `selected`, also if it is one of those `excluded`, on top, outlined. It is no
 * larger than the mark under it, so that the axes, whose range depends on every mark, stay where they
 * are. */
export function withSelection(
  data: Attributes[],
  selected: TrialRef | null,
  outline: string,
  excluded: Attributes[] = [],
): Attributes[] {
  const drawn = [...data, ...excluded];
  const point = pointOf(drawn, selected);
  const trace = point && drawn[point.curveNumber];
  if (!point || !trace) return data;
  const at = (values: unknown) => [(values as unknown[])[point.pointNumber]];
  const marker = trace.marker as Attributes;
  const isOpen = String(marker.symbol).endsWith("-open"); // drawn in its color alone
  const shaded = Array.isArray(marker.color) ? at(marker.color) : marker.color;
  // a trial the filter leaves out is still the selected one: its mark is as strong as any
  return [
    ...data,
    {
      type: "scatter",
      mode: "markers",
      uid: "selected",
      x: at(trace.x),
      y: at(trace.y),
      marker: {
        ...marker,
        opacity: 1,
        color: isOpen ? outline : shaded,
        line: { width: 3, color: outline },
      },
      // the mark under it answers, or itself where there is none
      ...(point.curveNumber < data.length
        ? { hoverinfo: "skip" }
        : {
            customdata: at(trace.customdata),
            hovertext: at(trace.hovertext),
            hoverinfo: "text",
          }),
      showlegend: false,
    },
  ];
}

/** The colors of the page, by the names of its style sheet (styles/tokens.css). */
export function pageColors(): Color {
  const style = getComputedStyle(document.documentElement);
  return (name) => style.getPropertyValue(`--${name}`).trim();
}

function axisOf(color: Color): Attributes {
  return {
    gridcolor: color("grid"),
    linecolor: color("border-strong"),
    zeroline: false,
    ticks: "outside",
    ticklen: 5,
    tickcolor: "transparent",
    tickfont: { color: color("muted"), size: 12 },
    automargin: true,
  };
}

/** What the figure on the page and its image have in common. */
function shared(figure: Figure, color: Color): Attributes {
  const ramp = [1, 2, 3, 4, 5, 6].map((step) => color(`ramp-${step}`));
  return {
    paper_bgcolor: color("surface"),
    plot_bgcolor: color("surface"),
    font: { family: color("font"), color: color("text"), size: 13 },
    ...(figure.titles.color !== null && {
      coloraxis: {
        ...(figure.shades && { cmin: figure.shades[0], cmax: figure.shades[1] }),
        colorscale: ramp.map((step, index) => [index / (ramp.length - 1), step]),
        colorbar: {
          title: { text: escaped(figure.titles.color), side: "right" },
          thickness: 10,
          outlinewidth: 0,
          tickfont: { color: color("muted"), size: 12 },
        },
      },
    }),
  };
}

/** The layout of `figure` on the page, which names the axes and the trials beside the plot. Plotly
 * keeps the zoom as long as `revision` stays the same. */
export function layoutOf(
  figure: Figure,
  { color, dragmode, revision }: { color: Color; dragmode: string; revision: string },
): Attributes {
  const axis = {
    ...axisOf(color),
    // the values of the point under the pointer, read off both axes
    showspikes: true,
    spikemode: "toaxis",
    spikesnap: "hovered data",
    spikethickness: 1,
    spikedash: "dot",
    spikecolor: color("muted"),
  };
  return {
    ...shared(figure, color),
    xaxis: { ...axis, showgrid: false, showline: true, ...figure.axes.x },
    yaxis: { ...axis, ...figure.axes.y },
    showlegend: false,
    autosize: true,
    dragmode,
    uirevision: revision,
    margin: { l: 16, r: 20, t: 10, b: 28 },
    hovermode: "closest",
    hoverdistance: 24,
    hoverlabel: {
      bgcolor: color("raised"),
      bordercolor: color("border-strong"),
      font: { family: color("font"), color: color("text"), size: 13 },
      align: "left",
    },
  };
}

/** `data` for an image, whose key shows every mark in full: Plotly takes it from the first trial of a
 * trace, which may be a faint one. */
export function imageDataOf(data: Attributes[]): Attributes[] {
  return data.flatMap((trace) => {
    const marker = trace.marker as Attributes | undefined;
    if (!Array.isArray(marker?.opacity)) return [trace];
    const { error_x: _, error_y: __, ...plain } = trace;
    const key = { ...plain, uid: `${trace.uid}-key`, x: [null], y: [null], hovertext: [""] };
    return [
      { ...trace, showlegend: false },
      { ...key, customdata: [null], marker: { ...marker, opacity: 1 } },
    ];
  });
}

/** `text` in lines that `fits` says have room: broken between words, and within one only where it is
 * longer than a line itself. */
export function linesOf(text: string, fits: (line: string) => boolean): string[] {
  const lines: string[] = [];
  let line = "";
  for (const word of text.split(" ")) {
    const longer = line === "" ? word : `${line} ${word}`;
    if (fits(longer)) {
      line = longer;
      continue;
    }
    if (line !== "") lines.push(line);
    line = "";
    for (const letter of word) {
      if (line !== "" && !fits(line + letter)) {
        lines.push(line);
        line = "";
      }
      line += letter;
    }
  }
  return [...lines, line];
}

/** The fonts of the page without its own, which an image cannot have. */
export function systemFonts(color: Color): string {
  return color("font").split(",").slice(1).join(",").trim();
}

/** The size of the notes below an image, and the room of one of their lines. */
export const NOTE = { size: 12, height: 16 };

/** The layout of `figure` as an image, which says itself what its axes and marks are. Its notes are
 * the lines they are to be written in. */
export function imageLayoutOf(figure: Figure, page: Color): Attributes {
  // an image is drawn without the fonts of the page: what is measured in them would be cut off
  const color: Color = (name) => (name === "font" ? systemFonts(page) : page(name));
  const rows = figure.titles.y.split("\n").length;
  const below = 18 * (figure.titles.x.split("\n").length - 1);
  const axis = { ...axisOf(color), showline: true };
  const title = (text: string) => ({ text: escaped(text).replaceAll("\n", "<br>"), standoff: 12 });
  return {
    ...shared(figure, color),
    xaxis: { ...axis, showgrid: false, title: title(figure.titles.x), ...figure.axes.x },
    yaxis: { ...axis, title: title(figure.titles.y), ...figure.axes.y },
    legend: { orientation: "h", x: 0, y: 1.02, yanchor: "bottom" },
    showlegend: true,
    margin: {
      l: 70 + 18 * (rows - 1),
      r: 30,
      t: 50,
      b: 70 + below + NOTE.height * figure.notes.length,
    },
    annotations: figure.notes.map((note, line) => ({
      text: escaped(note),
      xref: "paper",
      yref: "paper",
      x: 0,
      y: 0,
      yshift: -58 - below - NOTE.height * line,
      xanchor: "left",
      yanchor: "top",
      align: "left",
      showarrow: false,
      font: { size: NOTE.size, color: color("muted") },
    })),
  };
}

/** The hover texts of `data` with room at their sides, which Plotly leaves none. */
export function withRoom(data: Attributes[]): Attributes[] {
  const room = "\u00a0\u00a0";
  return data.map((trace) =>
    Array.isArray(trace.hovertext)
      ? {
          ...trace,
          hovertext: trace.hovertext.map((text: string) =>
            text
              .split("<br>")
              .map((line) => room + line + room)
              .join("<br>"),
          ),
        }
      : trace,
  );
}
