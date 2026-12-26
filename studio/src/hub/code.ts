// The parts of Python and YAML that are colored when a file is shown. It tells apart what a reader
// looks for, no more: a text it does not know stays as it is.

export type Part = "comment" | "text" | "key" | "word" | "name" | "number" | "blank";
type Token = { part: Part | null; text: string };

// a text on lines of its own describes the code, as a comment does
const PYTHON =
  /(?<comment>#.*|(?<=^[ ]*)"""[\s\S]*?""")|(?<text>\b[rbfuRBFU]{0,2}(?:"""[\s\S]*?"""|'''[\s\S]*?''')|\b[rbfuRBFU]{0,2}(?:"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')|"""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')|(?<name>(?<=\b(?:def|class)[ ]+)\w+|(?<=^[ ]*)@[\w.]+)|(?<word>(?<!\.)\b(?:and|as|assert|async|await|break|class|continue|def|del|elif|else|except|finally|for|from|global|if|import|in|is|lambda|nonlocal|not|or|pass|raise|return|try|while|with|yield|None|True|False|self|cls)\b)|(?<number>(?<![\w.])(?:0[xX][\da-fA-F_]+|\d[\d_]*(?:\.\d*)?(?:[eE][+-]?\d+)?)(?!\w))/gm;

const YAML =
  /(?<comment>(?<=^|\s)#.*)|(?<blank><[a-z][\w ]*>)|(?<text>"(?:\\.|[^"\\\n])*"|'[^'\n]*')|(?<key>(?<=^\s*(?:- +)?|[{,] *)[\w.[\]/-]+(?=:(?:\s|$)))|(?<word>(?<=[\s[{])(?:![\w]+|[&*][\w-]+)|(?<=[:[,-] +|\[)(?:true|false|null)(?=\s*(?:[,\]}#]|$)))|(?<number>(?<=[:,-] +|\[ *)[+-]?\d+(?:\.\d*)?(?:e[+-]?\d+)?(?=\s*(?:[,\]}#]|$)))/gim;

/** The text of a `.py` or a YAML file in parts, which together are the whole text again. */
export function tokensOf(text: string, language: "python" | "yaml"): Token[] {
  const tokens: Token[] = [];
  let end = 0;
  for (const found of text.matchAll(language === "python" ? PYTHON : YAML)) {
    if (found.index > end) tokens.push({ part: null, text: text.slice(end, found.index) });
    const [part] =
      Object.entries(found.groups ?? {}).find(([, value]) => value !== undefined) ?? [];
    tokens.push({ part: (part as Part) ?? null, text: found[0] });
    end = found.index + found[0].length;
  }
  if (end < text.length) tokens.push({ part: null, text: text.slice(end) });
  return tokens;
}
