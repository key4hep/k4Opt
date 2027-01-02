// A Hub of many entries, made up from the one k4opt wrote: 100 problems of three detectors, 90 studies,
// 40 samples and 69 measurements, of which a third is not used.

import { hash } from "../src/hub/atlas/network";

// biome-ignore lint/suspicious/noExplicitAny: a catalog as it is written
type Any = any;
const DETECTORS = ["ALLEGRO_o1_v03", "CLD_o2_v07", "IDEA_o1_v03"];
const PARTS = ["ECAL barrel", "ECAL endcap", "HCAL barrel", "vertex detector", "muon system"];

export function manyOf(
  written: Any,
  n = { problems: 100, studies: 90, samples: 40, measurements: 69 },
): Any {
  const [study, problem, samples, measurement] = [
    written.studies[0],
    written.problems[0],
    written.samples[0],
    written.measurements[0],
  ];
  const list = (n: number, of: (i: number) => Any) => Array.from({ length: n }, (_, i) => of(i));
  /** A day within three years from the one the real entries came. */
  const dayOf = (key: string) => ({
    added: new Date(Date.parse("2026-12-05") + Math.floor(1095 * hash(`added ${key}`)) * 86_400_000)
      .toISOString()
      .slice(0, 10),
  });
  /** One of a list, the first more often; the last third never. */
  const pick = (from: Any[], seed: string) =>
    from[Math.floor(hash(seed) ** 2.2 * from.length * 0.66)].key;
  const all = {
    samples: list(n.samples, (i) => ({
      ...samples,
      key: `samples/set_${i}`,
      ...dayOf(`samples/set_${i}`),
      title: `Photons of set ${i}, 1–${10 + i} GeV`,
    })),
    measurements: list(n.measurements, (i) => ({
      ...measurement,
      key: `made.up_${i}`,
      ...dayOf(`made.up_${i}`),
      title: `Measurement ${i} of the energy in isolated showers`,
      inputs: [],
    })),
  };
  const problems = list(n.problems, (i) => {
    const model = DETECTORS[Math.floor(hash(`d${i}`) * 3)] as string;
    const used = new Set([
      all.measurements[0].key,
      ...["a", "b"].map((s) => pick(all.measurements, s + i)),
    ]);
    return {
      ...problem,
      key: `problems/made_up_${i}.yaml`,
      ...dayOf(`problems/made_up_${i}.yaml`),
      name: `made-up-${i}`,
      title: `Layer depths ${i} of the ${model.split("_")[0]} ${PARTS[i % PARTS.length]}`,
      geometry: `FCCee/x/compact/${model}/${model}.xml`,
      samples: [{ ...problem.samples[0], key: pick(all.samples, `s${i}`) }],
      measurements: [...used].map((key) => ({
        ...problem.measurements[0],
        name: key,
        measurement: key,
        reads: [],
      })),
    };
  });
  const studies = list(n.studies, (i) => ({
    ...study,
    key: `studies/made_up_${i}`,
    ...dayOf(`studies/made_up_${i}`),
    title: `Which layers are best? Study ${i} of a made-up detector`,
    configurations: [
      {
        ...study.configurations[0],
        problem: problems[Math.floor(hash(`p${i}`) ** 1.7 * problems.length)].key,
      },
    ],
  }));
  return { ...written, ...all, problems, studies };
}
