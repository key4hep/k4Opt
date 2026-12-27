import { DUST } from "./dust";

/** What is behind the map, for the list: a page of the Hub looks the same in every view. */
export const Sky = () => (
  <svg className="hub-sky" aria-hidden="true">
    {DUST.map(({ x, y, r, shown }) => (
      <circle key={x} {...{ cx: `${x * 100}%`, cy: `${y * 100}%`, r, opacity: shown }} />
    ))}
  </svg>
);
