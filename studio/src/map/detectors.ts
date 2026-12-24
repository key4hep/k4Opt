// The detectors Studio has a model of: their solids, simplified and cut open, made from the geometry
// in k4geo. Each is a part of the page's code, loaded when it is wanted: a study from the reader's
// disk asks no server for its detector.
const models = import.meta.glob<string>("../../assets/detectors/*.glb", {
  import: "default",
  query: "?inline",
});

/** How to load the model of the detector whose compact file is `file`, if there is one: with its own
 * dimensions, not those of a trial. */
export function modelOf(file: string): (() => Promise<string>) | undefined {
  const [, detector, name] = /(?:^|\/)compact\/([^/]+)\/([^/]+)\.xml$/.exec(file) ?? [];
  return detector === name ? models[`../../assets/detectors/${name}.glb`] : undefined;
}
