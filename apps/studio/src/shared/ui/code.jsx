import { cn } from "@/shared/ui/cn";

/*
 * Code, coloured. A small tokenizer for the JavaScript and TypeScript Studio shows (snippets, not whole programs): comments, strings
 * and template strings, keywords, numbers, property names, function calls, and punctuation. Colours come from the chart series and
 * status tokens, so they hold in light and dark.
 */

const STYLE = {
  comment: "italic text-faint",
  string: "text-ok",
  keyword: "text-series-1",
  number: "text-series-2",
  property: "text-series-6",
  call: "text-info",
  literal: "text-brand-fg",
  punct: "text-muted",
};

const KEYWORDS = new Set(("import from export default const let var await async function return new if else for of in while " +
  "try catch finally throw class extends type interface as typeof").split(" "));
const LITERALS = new Set(["true", "false", "null", "undefined", "this"]);
const TOKEN = /(\/\/[^\n]*)|(`(?:[^`\\]|\\.)*`?|"(?:[^"\\]|\\.)*"?|'(?:[^'\\]|\\.)*'?)|(\b\d+(?:\.\d+)?\b)|([A-Za-z_$][\w$]*)|([{}()[\];,.:=<>+\-*/!?&|]+)|(\s+|.)/g;

/** The text as React nodes, each token in its colour. */
export function highlightJs(text) {
  const out = [];
  let match;
  let i = 0;
  TOKEN.lastIndex = 0;
  while ((match = TOKEN.exec(text)) !== null) {
    const [whole, comment, string, number, word, punct] = match;
    let kind = null;
    if (comment) kind = "comment";
    else if (string) kind = "string";
    else if (number) kind = "number";
    else if (punct) kind = "punct";
    else if (word) {
      const rest = text.slice(TOKEN.lastIndex);
      if (KEYWORDS.has(word)) kind = "keyword";
      else if (LITERALS.has(word)) kind = "literal";
      else if (/^\s*\(/.test(rest)) kind = "call";
      else if (/^\s*:/.test(rest) && !/\?\s*$/.test(text.slice(0, match.index))) kind = "property";
    }
    out.push(kind ? <span key={i++} className={STYLE[kind]}>{whole}</span> : whole);
    if (match.index === TOKEN.lastIndex) TOKEN.lastIndex++;
  }
  return out;
}

const SHELL = /(#[^\n]*)|("(?:[^"\\]|\\.)*"?|'[^']*'?)|(\S+)|(\s+)/g;
const COMMANDS = new Set(["curl", "http", "npm", "npx", "pnpm", "bun", "git", "pip", "python"]);

/** A shell command (a curl call, say): comments, quoted strings, variables, flags, the command itself. */
export function highlightShell(text) {
  const out = [];
  let i = 0;
  let atStart = true; // the next word is a command: the start, or after a line that does not end in a backslash
  for (const match of text.matchAll(SHELL)) {
    const [whole, comment, string, word, space] = match;
    let kind = null;
    if (comment) kind = "comment";
    else if (string) kind = whole.includes("$") ? "variable" : "string";
    else if (word) {
      if (word === "\\") kind = "punct";
      else if (atStart && COMMANDS.has(word)) kind = "keyword";
      else if (/^-{1,2}[A-Za-z][\w-]*$/.test(word)) kind = "property";
      else if (word.includes("$")) kind = "variable";
      else if (/^https?:\/\//.test(word)) kind = "string";
      atStart = false;
    } else if (space?.includes("\n")) {
      atStart = !text.slice(0, match.index).trimEnd().endsWith("\\");
    }
    out.push(kind ? <span key={i++} className={STYLE[kind]}>{whole}</span> : whole);
  }
  return out;
}

const JSON_TOKEN = /("(?:[^"\\]|\\.)*")(\s*:)?|(-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b)|(\btrue\b|\bfalse\b|\bnull\b)|([{}[\],])|(\s+|.)/g;

/** JSON: keys, strings, numbers, true/false/null, punctuation. */
export function highlightJson(text) {
  const out = [];
  let i = 0;
  for (const match of text.matchAll(JSON_TOKEN)) {
    const [whole, string, colon, number, literal, punct] = match;
    if (string) {
      out.push(<span key={i++} className={colon ? STYLE.property : STYLE.string}>{string}</span>);
      if (colon) out.push(<span key={i++} className={STYLE.punct}>{colon}</span>);
    } else {
      const kind = number ? "number" : literal ? "literal" : punct ? "punct" : null;
      out.push(kind ? <span key={i++} className={STYLE[kind]}>{whole}</span> : whole);
    }
  }
  return out;
}

STYLE.variable = "text-series-4";

/** The text coloured for its language: ``ts``/``js``, ``bash``, ``json``. Anything else is left as it is. */
export function highlight(language, text) {
  if (language === "ts" || language === "js" || language === "tsx" || language === "jsx") return highlightJs(text);
  if (language === "bash" || language === "sh" || language === "shell") return highlightShell(text);
  if (language === "json") return highlightJson(text);
  return text;
}

/** A coloured, read-only piece of code that keeps its line breaks and scrolls sideways. */
export function Code({ code, className }) {
  return (
    <pre className={cn("m-0 overflow-x-auto rounded-control bg-sunken px-3 py-2.5 font-mono text-xs leading-relaxed whitespace-pre text-fg", className)}>
      <code>{highlightJs(code)}</code>
    </pre>
  );
}
