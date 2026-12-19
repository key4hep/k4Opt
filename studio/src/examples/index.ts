// The study bundled with Studio: a result and, apart from it, the figures k4opt drew of it
// (scripts/examples.py). The text is ours: an export does not hold the question a study asks.

import type { View } from "../figure/figure";

export const example = {
  title: "CLD ECAL cell size",
  question:
    "How does the cell size of the CLD electromagnetic calorimeter trade the measured photon direction against the number of cells that fire?",
  note: "Demonstration of the workflow: 50 photons per cell size are too few for a measurement.",
  async load(): Promise<{ result: unknown; views: View[] }> {
    const [result, figures] = await Promise.all([
      import("./quickstart.json"),
      import("./quickstart.figures.json"),
    ]);
    return { result: result.default, views: figures.default.views as unknown as View[] };
  },
};
