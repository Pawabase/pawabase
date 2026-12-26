import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { html } from "@codemirror/lang-html";
import { javascript } from "@codemirror/lang-javascript";
import { json } from "@codemirror/lang-json";
import { PostgreSQL, sql } from "@codemirror/lang-sql";
import { bracketMatching, HighlightStyle, indentOnInput, syntaxHighlighting } from "@codemirror/language";
import { setDiagnostics } from "@codemirror/lint";
import { Compartment, EditorState } from "@codemirror/state";
import { drawSelection, EditorView, highlightActiveLine, keymap, lineNumbers, placeholder } from "@codemirror/view";
import { autocompletion, closeBrackets, closeBracketsKeymap, completionKeymap } from "@codemirror/autocomplete";
import { tags as t } from "@lezer/highlight";
import clsx from "clsx";
import { useEffect, useRef } from "react";

export type EditorProps = {
  value: string; onChange?: (value: string) => void; language: "typescript" | "sql" | "json" | "html"; onRun?: () => void; schema?: Record<string, string[]>;
  problems?: { line?: number; column?: number; message: string }[]; readOnly?: boolean; className?: string; label: string; hint?: string;
};
const look = EditorView.theme({
  "&": { height: "100%", fontSize: "13px", backgroundColor: "transparent", color: "var(--color-fg)" },
  ".cm-scroller": { fontFamily: "var(--font-mono)", lineHeight: "1.65" },
  ".cm-gutters": { backgroundColor: "transparent", color: "var(--color-faint)", border: "0" },
  ".cm-lineNumbers .cm-gutterElement": { padding: "0 10px 0 14px" },
  ".cm-activeLine": { backgroundColor: "var(--color-hover)" },
  ".cm-activeLineGutter": { backgroundColor: "transparent", color: "var(--color-fg)" },
  ".cm-cursor": { borderLeftColor: "var(--color-fg)" },
  "&.cm-focused": { outline: "none" },
  "&.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground, .cm-selectionBackground": { backgroundColor: "color-mix(in srgb, var(--color-info) 22%, transparent) !important" },
  ".cm-tooltip": { backgroundColor: "var(--color-float)", border: "1px solid var(--color-line-strong)", borderRadius: "8px", overflow: "hidden" },
  ".cm-tooltip-autocomplete ul li[aria-selected]": { backgroundColor: "var(--color-press)", color: "var(--color-fg)" },
  ".cm-placeholder": { color: "var(--color-faint)" },
});
const colours = HighlightStyle.define([
  { tag: [t.keyword, t.operatorKeyword, t.modifier], color: "var(--color-code-1)" },
  { tag: [t.string, t.special(t.string), t.attributeValue], color: "var(--color-ok)" },
  { tag: [t.number, t.bool, t.null], color: "var(--color-code-2)" },
  { tag: [t.comment, t.meta], color: "var(--color-faint)" },
  { tag: [t.function(t.variableName), t.function(t.propertyName), t.typeName, t.tagName], color: "var(--color-info)" },
]);

export default function Editor({ value, onChange, language, onRun, schema, problems, readOnly, className, label, hint }: EditorProps) {
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView>(null);
  const latest = useRef({ onChange, onRun });
  latest.current = { onChange, onRun };
  const lang = useRef(new Compartment());
  const speak = () => (language === "sql" ? sql({ dialect: PostgreSQL, schema, upperCaseKeywords: false }) : language === "json" ? json() : language === "html" ? html() : javascript({ typescript: true }));

  useEffect(() => {
    if (!host.current) return;
    const run = () => { latest.current.onRun?.(); return !!latest.current.onRun; };
    const made = new EditorView({
      parent: host.current,
      state: EditorState.create({
        doc: value,
        extensions: [
          lineNumbers(), history(), drawSelection(), indentOnInput(), bracketMatching(), closeBrackets(), autocompletion(), highlightActiveLine(), syntaxHighlighting(colours), look, lang.current.of(speak()),
          keymap.of([{ key: "Mod-Enter", run }, { key: "Mod-s", run: () => { run(); return true; } }, ...closeBracketsKeymap, ...completionKeymap, ...defaultKeymap, ...historyKeymap, indentWithTab]),
          EditorView.contentAttributes.of({ "aria-label": label }), EditorState.readOnly.of(!!readOnly), hint ? placeholder(hint) : [],
          EditorView.updateListener.of((update) => { if (update.docChanged) latest.current.onChange?.(update.state.doc.toString()); }),
        ],
      }),
    });
    view.current = made;
    return () => made.destroy();
    // made once; what changes later is sent to it below
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    const v = view.current;
    if (v && v.state.doc.toString() !== value) v.dispatch({ changes: { from: 0, to: v.state.doc.length, insert: value } });
  }, [value]);
  useEffect(() => { view.current?.dispatch({ effects: lang.current.reconfigure(speak()) }); // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [language, schema]);
  useEffect(() => {
    const v = view.current;
    if (!v) return;
    const { doc } = v.state;
    v.dispatch(setDiagnostics(v.state, (problems ?? []).filter((p) => p.line && p.line <= doc.lines).map((p) => {
      const line = doc.line(p.line!);
      const from = Math.min(line.from + Math.max(0, (p.column ?? 1) - 1), line.to);
      return { from, to: line.to, severity: "error" as const, message: p.message };
    })));
  }, [problems]);
  return <div ref={host} className={clsx("min-h-0 overflow-hidden", className)} />;
}
