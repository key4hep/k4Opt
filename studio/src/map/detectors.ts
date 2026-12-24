// The detectors Studio has a picture of: a cut across the beam, drawn from the geometry in
// k4geo. They are part of the page's code: a study from the reader's disk asks no server for its
// detector.
const pictures = import.meta.glob<string>("../../assets/detectors/*.png", {
  eager: true,
  import: "default",
  query: "?inline",
});

/** The picture of the detector whose compact file is `file`, if there is one: with its own
 * dimensions, not those of a trial. */
export function pictureOf(file: string): string | undefined {
  const [, detector, name] = /(?:^|\/)compact\/([^/]+)\/([^/]+)\.xml$/.exec(file) ?? [];
  return detector === name ? pictures[`../../assets/detectors/${name}.png`] : undefined;
}
