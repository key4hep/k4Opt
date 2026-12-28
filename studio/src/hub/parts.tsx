// What the list and the pages of the Hub have in common.

import { Fragment, type ReactNode } from "react";
import { toneOf } from "../catalog/words";
import { MapIcon } from "../map/Cards";
import { linkToHub } from "./link";
import type { Entry, Evaluator, Kind, Sample } from "./read";
import { particlesOf } from "./words";

/** The sign of a kind of entry, that of the study map for what the map shows. */
export function Sign({ entry, size = 18 }: { entry: Entry; size?: number }) {
  const icon =
    entry.kind === "evaluator"
      ? combines(entry)
        ? "gather"
        : "evaluator"
      : entry.kind === "samples"
        ? "simulation"
        : entry.kind === "problem"
          ? "geometry"
          : "study";
  return <Tile kind={entry.kind} icon={icon} size={size} />;
}

const combines = (evaluator: Evaluator) => evaluator.roles.length > 0;

function Tile({ kind, icon, size }: { kind: string; icon: string; size: number }) {
  return (
    <span className="sign" data-kind={kind} aria-hidden="true">
      {icon === "study" ? (
        <svg
          aria-hidden="true"
          width={size}
          height={size}
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth={1.9}
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          <path d="M4 4v16h16" />
          <path d="M9 14.5h.01M13 10h.01M18 6.5h.01M17 14h.01" strokeWidth={3.4} />
        </svg>
      ) : (
        <MapIcon name={icon} size={size} />
      )}
    </span>
  );
}

/** The mark of a kind, as on the map. */
export const KindMark = ({ kind }: { kind: Kind }) => (
  <span className="sign" data-kind={kind} aria-hidden="true" />
);

/** The symbols of the first particles that samples fire. */
export function Particles({ of }: { of: Sample[] }) {
  return particlesOf(of)
    .slice(0, 2)
    .map((symbol, i) => {
      const [base, below] = symbol.split("_");
      return (
        <Fragment key={symbol}>
          {i > 0 && " "}
          <span>
            {base}
            {below && <sub>{below}</sub>}
          </span>
        </Fragment>
      );
    });
}

/** A text with symbols of particles in it: `K⁰_L` with its index below. */
export const Symbols = ({ text }: { text: string }) =>
  text.split(/_([LS])\b/).map((part, i) =>
    // biome-ignore lint/suspicious/noArrayIndexKey: the parts of a text never move
    i % 2 ? <sub key={i}>{part}</sub> : <Fragment key={i}>{part}</Fragment>,
  );

/** A detector in the color of its concept, as in Results. */
export function DetectorLabel({ of }: { of: { concept: string | null; model: string } }) {
  return (
    <span className="detector" data-tone={toneOf(of.concept)}>
      {of.model}
    </span>
  );
}

/** A text of k4OptHub's: its paragraphs, with the `code`, **words** and links in them. */
export function Prose(props: {
  text: string;
  isInline?: boolean;
  /** Whether it is in a link, which can hold no other. */
  isInLink?: boolean;
  /** The keys of the entries whose names in it lead to them. */
  names?: ReadonlyMap<string, string>;
}) {
  const { text, isInline = false, isInLink = false, names } = props;
  if (isInline) return <Inline text={text} names={names} isInLink={isInLink} />;
  return text.split("\n\n").map((paragraph) => (
    <p key={paragraph}>
      <Inline text={paragraph} names={names} />
    </p>
  ));
}

function Inline(props: { text: string; names?: ReadonlyMap<string, string>; isInLink?: boolean }) {
  const { text, names, isInLink } = props;
  const parts = text.split(/(`[^`]+`|\*\*[^*]+\*\*|\[[^\]]+\]\(https:\/\/[^)\s]+\))/);
  let at = 0;
  return parts.map((part): ReactNode => {
    at += part.length + 1;
    const [, words, href] = /^\[([^\]]+)\]\((.+)\)$/.exec(part) ?? [];
    if (href && isInLink) return words;
    if (href)
      return (
        <a key={at} href={href} target="_blank" rel="noreferrer">
          {words}
        </a>
      );
    if (part.startsWith("`")) {
      const name = part.slice(1, -1);
      const code = <code key={at}>{name}</code>;
      const key = names?.get(name);
      if (key === undefined) return code;
      return (
        <a key={at} href={linkToHub({ key })} data-key={key}>
          {code}
        </a>
      );
    }
    if (part.startsWith("**")) return <strong key={at}>{part.slice(2, -2)}</strong>;
    return <Fragment key={at}>{part}</Fragment>;
  });
}
