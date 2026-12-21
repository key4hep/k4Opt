// How wide a text is drawn, to know how many lines it takes before it is drawn.

const FONT = '"Inter Variable", ui-sans-serif, system-ui, sans-serif';
let pen: CanvasRenderingContext2D | null | undefined;

/** How wide `text` is drawn at `size` px, in pixels; an estimate where nothing can measure it. */
export function widthOf(text: string, size: number, weight = 500): number {
  if (pen === undefined)
    pen =
      typeof document === "undefined" ? null : document.createElement("canvas").getContext("2d");
  if (!pen) return text.length * size * 0.55;
  pen.font = `${weight} ${size}px ${FONT}`;
  return pen.measureText(text).width;
}

/** How many lines `text` takes in `width` px, broken between words, and within one too long for a line. */
export function linesOf(text: string, size: number, weight: number, width: number): number {
  let lines = 1;
  let used = 0;
  for (const word of text.split(" ")) {
    const w = widthOf(`${word} `, size, weight);
    if (used > 0 && used + w > width) {
      lines += 1;
      used = 0;
    }
    lines += Math.max(0, Math.ceil(w / width) - 1);
    used += w > width ? w % width : w;
  }
  return lines;
}
