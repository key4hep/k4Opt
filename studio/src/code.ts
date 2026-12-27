// The parts of Python, YAML and shell commands that are colored when they are shown. It tells apart
// what a reader looks for, no more: a text it does not know stays as it is.

export type Part = "comment" | "text" | "key" | "word" | "name" | "number" | "blank";
export type Language = "python" | "yaml" | "shell";
export type Token = { part: Part | null; text: string };

// a text on lines of its own describes the code, as a comment does
const PYTHON =
  /(?<comment>#.*|(?<=^[ ]*)"""[\s\S]*?""")|(?<text>\b[rbfuRBFU]{0,2}(?:"""[\s\S]*?"""|'''[\s\S]*?''')|\b[rbfuRBFU]{0,2}(?:"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')|"""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')|(?<name>(?<=\b(?:def|class)[ ]+)\w+|(?<=^[ ]*)@[\w.]+)|(?<word>(?<!\.)\b(?:and|as|assert|async|await|break|class|continue|def|del|elif|else|except|finally|for|from|global|if|import|in|is|lambda|nonlocal|not|or|pass|raise|return|try|while|with|yield|None|True|False|self|cls)\b)|(?<number>(?<![\w.])(?:0[xX][\da-fA-F_]+|\d[\d_]*(?:\.\d*)?(?:[eE][+-]?\d+)?)(?!\w))/gm;

const YAML =
  /(?<comment>(?<=^|\s)#.*)|(?<blank><[a-z][\w ]*>)|(?<text>"(?:\\.|[^"\\\n])*"|'[^'\n]*')|(?<key>(?<=^\s*(?:- +)?|[{,] *)[\w.[\]/-]+(?=:(?:\s|$)))|(?<word>(?<=[\s[{])(?:![\w]+|[&*][\w-]+)|(?<=[:[,-] +|\[)(?:true|false|null)(?=\s*(?:[,\]}#]|$)))|(?<number>(?<=[:,-] +|\[ *)[+-]?\d+(?:\.\d*)?(?:e[+-]?\d+)?(?=\s*(?:[,\]}#]|$)))/gim;

// of the commands Studio shows: programs, options, variables, and as comments what only joins them (a
// list of checksums, too)
const SHELL =
  /(?<comment>\\$|&&|\||<<'END'|^END$|(?<=^|\s)[\da-f]{64}(?!\w))|(?<blank><[a-z][\w ]*>)|(?<word>"\$(?:\w+|\{[^"}]*\})")|(?<text>(?:'[^']*'|\\')+|"[^"]*")|(?<name>(?<=^|&& |; |\(|\|\n {2})[a-z]\w*(?= ))|(?<key>(?<=\s)--?[a-z][\w.-]*)|(?<number>(?<=[ =])[+-]?\d+(?:\.\d*)?(?:e[+-]?\d+)?(?=\s|$))/gim;

const PATTERNS = { python: PYTHON, yaml: YAML, shell: SHELL };

/** The text of a `.py` or a YAML file, or a command, in parts, which together are the whole text again. */
export function tokensOf(text: string, language: Language): Token[] {
  const tokens: Token[] = [];
  let end = 0;
  for (const found of text.matchAll(PATTERNS[language])) {
    if (found.index > end) tokens.push({ part: null, text: text.slice(end, found.index) });
    const [part] =
      Object.entries(found.groups ?? {}).find(([, value]) => value !== undefined) ?? [];
    tokens.push({ part: (part as Part) ?? null, text: found[0] });
    end = found.index + found[0].length;
  }
  if (end < text.length) tokens.push({ part: null, text: text.slice(end) });
  return tokens;
}

/** The words of a command, each in its colored parts: a line may break between them. What is in quotes
 * or to be filled in stays whole. */
export function wordsOf(command: string): Token[][] {
  const words: Token[][] = [[]];
  for (const token of tokensOf(command, "shell"))
    for (const [i, text] of (token.part === null
      ? token.text.split(" ")
      : [token.text]
    ).entries()) {
      if (i > 0) words.push([]);
      if (text) words.at(-1)?.push({ part: token.part, text });
    }
  return words;
}
