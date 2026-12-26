// SQL in Studio: colouring it for the SQL editor.

/** Colours of the highlighting: keywords, strings, numbers, quoted names and comments. */
export const SYNTAX = {
  k: "font-semibold text-brand-fg",
  s: "text-ok",
  n: "text-info",
  i: "text-[color-mix(in_srgb,var(--color-fg)_80%,var(--color-info))]",
  c: "italic text-faint",
  p: "rounded-hair bg-info-soft text-info",
  t: "rounded-hair bg-warn-soft text-warn",
};

export const SQL_WORDS = new Set(("select from where group by order limit offset join left right inner outer full cross on and or not as distinct " +
  "in like ilike is null between having case when then else end insert into update set delete values desc asc union all exists " +
  "drop table returning with recursive explain analyze query plan true false " +
  "count sum avg min max coalesce cast extract now interval date timestamp lower upper trim length").split(" "));

const TOKEN = /(--[^\n]*)|('(?:[^']|'')*'?)|("(?:[^"]|"")*"?)|(\b\d+(?:\.\d+)?\b)|([A-Za-z_][\w$]*)|([^A-Za-z_\d'"-]+|-)/g;

/** The text as coloured spans, for a layer under a transparent textarea. */
export function highlight(text) {
  const out = [];
  let match;
  let i = 0;
  TOKEN.lastIndex = 0;
  while ((match = TOKEN.exec(text)) !== null) {
    const [, comment, str, ident, num, word] = match;
    const kind = comment ? "c" : str ? "s" : ident ? "i" : num ? "n" : word && SQL_WORDS.has(word.toLowerCase()) ? "k" : null;
    out.push(kind ? <span key={i++} className={SYNTAX[kind]}>{match[0]}</span> : match[0]);
    if (match.index === TOKEN.lastIndex) TOKEN.lastIndex++;
  }
  // a trailing newline needs a character after it, or the layer is one line shorter than the textarea
  out.push("\n");
  return out;
}
