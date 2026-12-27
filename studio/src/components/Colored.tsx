import { type Language, type Token, tokensOf } from "../code";

/** Code in colors: exactly `text`, so that it can be marked and copied. */
export function Colored({ text, language }: { text: string; language: Language }) {
  return <Tokens tokens={tokensOf(text, language)} />;
}

export function Tokens({ tokens }: { tokens: Token[] }) {
  return tokens.map(({ part, text }, i) =>
    part === null ? (
      text
    ) : (
      // biome-ignore lint/suspicious/noArrayIndexKey: the parts of a text never move
      <span key={i} data-part={part}>
        {text}
      </span>
    ),
  );
}
