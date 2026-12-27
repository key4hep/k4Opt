import { hash } from "./network";

/** Specks behind the map, which show that it moves. */
export const DUST = Array.from({ length: 130 }, (_, i) => ({
  x: hash(`x${i}`),
  y: hash(`y${i}`),
  depth: 0.04 + 0.1 * hash(`d${i}`),
  r: 0.4 + 0.8 * hash(`r${i}`),
  shown: 0.1 + 0.3 * hash(`a${i}`),
}));
