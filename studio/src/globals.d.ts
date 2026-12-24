/** The commit Studio was built from (vite.config.ts). */
declare const __REVISION__: string;

/** What Studio uses of Plotly.js; the minified bundle comes without types. */
declare module "plotly.js-basic-dist-min" {
  export interface PlotElement extends HTMLElement {
    on(
      event: "plotly_click" | "plotly_hover" | "plotly_unhover",
      handler: (event: { points: { customdata?: unknown }[]; event: MouseEvent }) => void,
    ): void;
    /** Before Plotly looks for a mark, which it does not if the answer is `false`. */
    on(event: "plotly_beforehover", handler: (event: MouseEvent) => boolean): void;
  }
  type Attributes = Record<string, unknown>;
  const Plotly: {
    react(
      node: HTMLElement,
      data: Attributes[],
      layout: Attributes,
      config: Attributes,
    ): Promise<PlotElement>;
    relayout(node: HTMLElement, update: Attributes): Promise<PlotElement>;
    purge(node: HTMLElement): void;
    downloadImage(
      figure: { data: Attributes[]; layout: Attributes },
      options: Attributes,
    ): Promise<string>;
    Plots: { resize(node: HTMLElement): Promise<void> };
    Fx: {
      hover(node: HTMLElement, points: { curveNumber: number; pointNumber: number }[]): void;
      unhover(node: HTMLElement): void;
    };
  };
  export default Plotly;
}
