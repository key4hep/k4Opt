// The particles a study fires, as a person writes them: by a symbol, a name or what Geant4 calls them.

/** The symbol of each particle, by its name in Geant4, which a particle gun takes. */
const SYMBOLS: Record<string, string> = {
  gamma: "γ",
  "e-": "e⁻",
  "e+": "e⁺",
  "mu-": "μ⁻",
  "mu+": "μ⁺",
  "tau-": "τ⁻",
  "tau+": "τ⁺",
  pi0: "π⁰",
  "pi-": "π⁻",
  "pi+": "π⁺",
  "kaon-": "K⁻",
  "kaon+": "K⁺",
  kaon0L: "K⁰_L",
  kaon0S: "K⁰_S",
  proton: "p",
  neutron: "n",
};

const WORDS: [words: string, particles: string][] = [
  ["gamma photon photons", "gamma"],
  ["electron electrons", "e-"],
  ["positron positrons", "e+"],
  ["muon muons mu", "mu- mu+"],
  ["tau taus", "tau- tau+"],
  ["pion pions pi", "pi0 pi- pi+"],
  ["kaon kaons", "kaon- kaon+ kaon0L kaon0S"],
  ["kl k_l k0l k0_l klong", "kaon0L"],
  ["ks k_s k0s k0_s kshort", "kaon0S"],
  ["proton protons", "proton"],
  ["neutron neutrons", "neutron"],
];

/** `μ-` and `mu⁻` as `mu-`, so that one way of writing a particle finds the others. */
const spelled = (word: string) =>
  word
    .toLowerCase()
    .replaceAll("⁺", "+")
    .replace(/[⁻−]/g, "-")
    .replaceAll("⁰", "0")
    .replace(/[μµ]/g, "mu")
    .replaceAll("π", "pi")
    .replaceAll("τ", "tau")
    .replaceAll("γ", "gamma");

const named = new Map<string, string[]>();
for (const [particle, symbol] of Object.entries(SYMBOLS)) {
  named.set(spelled(particle), [particle]);
  if (symbol.length > 1) named.set(spelled(symbol), [particle]); // p and n are letters first
}
for (const [words, particles] of WORDS)
  for (const word of words.split(" ")) named.set(word, particles.split(" "));

/** The particles `word` stands for; none if it is another word. */
export function particlesOf(word: string): string[] {
  return named.get(spelled(word)) ?? [];
}

/** The names a particle is found by, also those it shares with others: `pion` for each of three. */
export const namesOf = (particle: string) =>
  [...named].flatMap(([word, particles]) => (particles.includes(particle) ? [word] : []));

/** Whether `word` says a charge, which is meant as it is written: `e+` is no `e-`. */
export const isCharged = (word: string) => /[+-]$/.test(spelled(word));

/** The particles a text names by their symbols or names: `Photons and π⁰`. One that names a family,
 * such as `pions`, does not say which of them it means. */
export function particlesIn(text: string): string[] {
  return text
    .split(/[\s,;:/()]+/)
    .map((word) => particlesOf(word.replace(/[.?!"']+$/, "")))
    .flatMap((particles) => (particles.length === 1 ? particles : []));
}

/** What a particle is called: its symbol, or its name where it has none here. */
export const symbolOf = (particle: string) => SYMBOLS[particle] ?? particle;
