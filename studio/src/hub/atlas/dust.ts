import { hash } from "./network";

/** Specks behind the map, which show that it moves: most faint, a few bright, as stars are. */
export const DUST = Array.from({ length: 210 }, (_, i) => ({
  x: hash(`x${i}`),
  y: hash(`y${i}`),
  depth: 0.04 + 0.1 * hash(`d${i}`),
  r: 0.4 + 1.1 * hash(`r${i}`) ** 5,
  shown: 0.08 + 0.22 * hash(`a${i}`) + 0.4 * hash(`r${i}`) ** 8,
}));
