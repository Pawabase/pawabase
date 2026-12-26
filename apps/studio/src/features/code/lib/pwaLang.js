// .pwa in CodeMirror: highlighting and indentation here, completions from the server.

import { StreamLanguage, HighlightStyle, syntaxHighlighting, indentUnit } from "@codemirror/language";
import { tags as t } from "@lezer/highlight";
import { EditorView, keymap } from "@codemirror/view";
import { autocompletion, snippet, startCompletion } from "@codemirror/autocomplete";
import { post } from "@/app/core/api";
import { pwaFolding } from "@/features/code/lib/pwaFold";

const KEYWORDS = new Set([
  "project", "variable", "seed", "resource", "schema", "policy", "flow", "route", "bucket", "mail_template", "subscription", "webhook", "inbound_hook", "schedule",
  "role", "org_role", "org_permission", "realtime_channel", "alarm",
  "machine", "dashboard", "secret", "settings", "auth", "status_page", "mail_kit", "fields", "connect", "start",
  "on", "if", "else", "each", "while", "return", "fail", "emit", "set", "and", "or", "not", "in", "is", "empty", "exists", "contains",
]);
const ATOMS = new Set(["true", "false", "null"]);
const TYPES = new Set(["string", "text", "integer", "number", "boolean", "uuid", "ulid", "email", "url", "date", "datetime", "json", "array", "object", "ref", "vector"]);
const OPENERS = "({[";
const CLOSERS = ")}]";

export const pwaLanguage = StreamLanguage.define({
  name: "pwa",
  startState: () => ({ depth: 0, afterDot: false, afterColon: false, long: false }),
  copyState: (s) => ({ ...s }),
  token(stream, state) {
    // Past a few thousand characters colouring a line costs more than it helps.
    if (stream.pos > 4000) {
      stream.skipToEnd();
      return null;
    }
    if (stream.eatSpace()) return null;
    if (stream.peek() === "#") {
      stream.skipToEnd();
      return "comment";
    }
    if (state.long || stream.match('"""')) {
      // A long string runs until the next """, however many lines that is.
      state.long = !stream.skipTo('"""');
      if (state.long) stream.skipToEnd();
      else stream.match('"""');
      return "string";
    }
    if (stream.match(/^"[^"\\]*(?:\\.[^"\\]*)*"?/)) {
      state.afterDot = false;
      return "string";
    }
    if (stream.match(/^\d[\d_]*(\.\d[\d_]*)?(ms|s|m|h|d|kb|mb|gb|b)?\b/)) {
      state.afterDot = false;
      return "number";
    }
    const word = stream.match(/^[A-Za-z_]\w*/);
    if (word) {
      const w = word[0];
      const wasDot = state.afterDot;
      const wasColon = state.afterColon;
      state.afterDot = false;
      state.afterColon = false;
      if (wasDot) return stream.match(/^\s*\(/, false) ? "function" : "propertyName";
      if (KEYWORDS.has(w)) return "keyword";
      if (ATOMS.has(w)) return "atom";
      if (TYPES.has(w) || /^[A-Z]/.test(w)) return "typeName";
      if (stream.match(/^\s*\(/, false)) return "function";
      if (stream.match(/^\s*:(?!:)/, false) && !wasColon) return "propertyName";
      return "variableName";
    }
    if (stream.match(/^(\?\.|\.)/)) {
      state.afterDot = true;
      return "punctuation";
    }
    if (stream.match(/^(->|\?\?|==|!=|<=|>=|\.\.\.|[+\-*/%<>=|])/)) return "operator";
    const ch = stream.next();
    if (OPENERS.includes(ch)) state.depth++;
    else if (CLOSERS.includes(ch)) state.depth = Math.max(0, state.depth - 1);
    if (ch === ":") state.afterColon = true;
    return "punctuation";
  },
  indent(state, textAfter) {
    const closing = /^\s*[)}\]]/.test(textAfter) ? 1 : 0;
    return Math.max(0, state.depth - closing) * 4;
  },
  languageData: {
    commentTokens: { line: "#" },
    indentOnInput: /^\s*[)}\]]$/,
    closeBrackets: { brackets: ["(", "[", "{", '"'] },
  },
});

export const highlight = HighlightStyle.define([
  { tag: t.keyword, color: "var(--color-brand-fg)", fontWeight: "500" },
  { tag: t.string, color: "var(--color-ok)" },
  { tag: t.number, color: "var(--color-info)" },
  { tag: t.atom, color: "var(--color-info)" },
  { tag: t.comment, color: "var(--color-faint)", fontStyle: "italic" },
  { tag: t.typeName, color: "var(--color-warn)" },
  { tag: t.function(t.variableName), color: "var(--color-fg)", fontWeight: "500" },
  { tag: t.propertyName, color: "var(--color-muted)" },
  { tag: t.operator, color: "var(--color-muted)" },
  { tag: t.punctuation, color: "var(--color-faint)" },
  { tag: t.variableName, color: "var(--color-fg)" },
]);

export const pwaTheme = EditorView.theme({
  "&": { height: "100%", fontSize: "13px", backgroundColor: "var(--color-screen)", color: "var(--color-fg)" },
  "&.cm-focused": { outline: "none" },
  ".cm-scroller": { fontFamily: "var(--font-mono)", lineHeight: "1.6" },
  ".cm-content": { caretColor: "var(--color-brand)", padding: "10px 0" },
  ".cm-cursor, .cm-dropCursor": { borderLeftColor: "var(--color-brand)", borderLeftWidth: "2px" },
  "&.cm-focused .cm-selectionBackground, .cm-selectionBackground, ::selection": { backgroundColor: "var(--color-brand-soft) !important" },
  ".cm-gutters": { backgroundColor: "var(--color-screen)", color: "var(--color-faint)", border: "none", paddingRight: "6px" },
  ".cm-activeLine": { backgroundColor: "var(--color-hover)" },
  ".cm-activeLineGutter": { backgroundColor: "transparent", color: "var(--color-muted)" },
  ".cm-foldPlaceholder": { backgroundColor: "var(--color-control)", border: "none", color: "var(--color-muted)" },
  ".cm-matchingBracket": { backgroundColor: "var(--color-control)", outline: "1px solid var(--color-line-strong)" },
  ".cm-tooltip": { backgroundColor: "var(--color-float)", border: "1px solid var(--color-line-strong)", borderRadius: "8px", color: "var(--color-fg)", overflow: "hidden" },
  ".cm-tooltip-autocomplete > ul": { fontFamily: "var(--font-mono)", fontSize: "12.5px", maxHeight: "18em" },
  ".cm-tooltip-autocomplete > ul > li": { padding: "3px 8px" },
  ".cm-tooltip-autocomplete > ul > li[aria-selected]": { backgroundColor: "var(--color-brand-soft)", color: "var(--color-fg)" },
  ".cm-completionDetail": { color: "var(--color-faint)", fontStyle: "normal", marginLeft: "12px" },
  ".cm-completionMatchedText": { textDecoration: "none", color: "var(--color-brand-fg)" },
  ".cm-completionInfo": { padding: "6px 10px", fontFamily: "var(--font-mono)", fontSize: "12px" },
  ".cm-diagnostic": { padding: "6px 10px", fontSize: "12.5px", borderLeftWidth: "3px" },
  ".cm-diagnostic-error": { borderLeftColor: "var(--color-danger)" },
  ".cm-diagnostic-warning": { borderLeftColor: "var(--color-warn)" },
  ".cm-diagnosticAction": { backgroundColor: "var(--color-brand)", color: "var(--color-on-brand)", borderRadius: "6px", padding: "2px 8px", marginLeft: "8px", fontSize: "12px" },
  ".cm-lintRange-error": { backgroundImage: "none", textDecoration: "underline wavy var(--color-danger)", textUnderlineOffset: "3px" },
  ".cm-lintRange-warning": { backgroundImage: "none", textDecoration: "underline wavy var(--color-warn)", textUnderlineOffset: "3px" },
  ".cm-hover": { padding: "6px 10px", fontFamily: "var(--font-mono)", fontSize: "12.5px", whiteSpace: "pre-wrap", maxWidth: "560px" },
  ".cm-panels": { backgroundColor: "var(--color-chrome)", color: "var(--color-fg)" },
  ".cm-searchMatch": { backgroundColor: "var(--color-warn-soft)" },
});

/** A (line, ch) position from the service as a document offset. */
export function toOffset(doc, { line, ch }) {
  const l = doc.line(Math.max(1, Math.min(line, doc.lines)));
  return Math.min(l.from + ch, l.to);
}

export function fromOffset(doc, pos) {
  const line = doc.lineAt(pos);
  return { line: line.number, ch: pos - line.from };
}

const KIND_TYPE = {
  variable: "variable", field: "property", property: "property", action: "function", function: "function", resource: "class",
  module: "namespace", keyword: "keyword", type: "type", value: "constant", event: "enum", operator: "keyword", snippet: "text",
};

/**
 * What completion needs to read. A small project is sent whole; a large one sends the declaration the
 * cursor is in (its header and the lines nearest the cursor), so a keystroke never uploads megabytes.
 */
export function around(files, file, doc, pos, limit = 300_000) {
  const at = doc.lineAt(pos);
  const total = Object.values(files).reduce((sum, text) => sum + text.length, 0);
  if (total <= limit) return { files, line: at.number, ch: pos - at.from, offset: 0 };
  let head = at.number;
  while (head > 1 && !/^[a-z_]+\b/.test(doc.line(head).text)) head -= 1;
  const tail = Math.max(head + 1, at.number - 300);
  const lines = [doc.line(head).text];
  for (let n = tail; n <= at.number; n += 1) lines.push(doc.line(n).text.slice(0, 2000));
  const sent = { [file]: `${lines.join("\n")}\n` };
  let room = limit / 3;
  for (const [name, text] of Object.entries(files)) {
    if (name !== file && text.length < 20_000 && text.length < room) {
      sent[name] = text;
      room -= text.length;
    }
  }
  const line = head === at.number ? 1 : lines.length;
  return { files: sent, line, ch: pos - at.from, offset: at.number - line };
}

function completionSource(ctx) {
  return async (context) => {
    const before = context.state.sliceDoc(Math.max(0, context.pos - 1), context.pos);
    const word = context.matchBefore(/\w*/);
    const trigger = /[.("{,:=\s-]/.test(before);
    if (!context.explicit && (!word || word.from === word.to) && !trigger) return null;
    // A space asks only where something specific comes next.
    const lead = context.state.sliceDoc(context.state.doc.lineAt(context.pos).from, context.pos);
    if (!context.explicit && before === " " && !/(:|,|\(|\{|==|!=|<|>|=|\b(on|if|else|and|or|not|return|fail|emit|each|while))\s$/.test(lead)) return null;
    let reply;
    try {
      const part = around(ctx.files(), ctx.file(), context.state.doc, context.pos);
      reply = await post(`${ctx.base}/code/assist`, { action: "complete", files: part.files, file: ctx.file(), line: part.line, ch: part.ch });
      if (reply?.completions?.from) reply.completions.from.line += part.offset;
    } catch {
      return null;
    }
    if (context.aborted) return null;
    const result = reply?.completions;
    if (!result || !result.items?.length) return null;
    ctx.onSignature?.(result.signature || null);
    return {
      from: toOffset(context.state.doc, result.from),
      validFor: /^[\w.]*$/,
      options: result.items.map((item) => ({
        label: item.label,
        type: KIND_TYPE[item.kind] || "text",
        detail: item.detail,
        boost: item.boost,
        apply: item.insert ? (item.insert.includes("${") ? snippet(item.insert) : item.insert) : undefined,
      })),
    };
  };
}

/** Everything the editor needs for one environment. */
export function pwaExtensions(ctx) {
  return [
    pwaFolding,
    pwaLanguage,
    indentUnit.of("    "),
    syntaxHighlighting(highlight),
    pwaTheme,
    autocompletion({ override: [completionSource(ctx)], activateOnTyping: true, icons: true, maxRenderedOptions: 100 }),
    keymap.of([
      { key: "Mod-s", preventDefault: true, run: () => (ctx.onDeploy?.(), true) },
      { key: "Mod-Space", run: startCompletion },
    ]),
    EditorView.updateListener.of((update) => {
      if (update.docChanged) ctx.onChange?.(update.state.doc.toString());
      if (update.selectionSet || update.docChanged) ctx.onCursor?.(update.state.selection.main.head, update.view);
    }),
  ];
}
