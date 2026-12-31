import { useEffect, useRef, useState } from "react";
import { autocompletion, closeBrackets, closeBracketsKeymap, completionKeymap } from "@codemirror/autocomplete";
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { javascript } from "@codemirror/lang-javascript";
import { bracketMatching, foldGutter, foldKeymap, indentOnInput } from "@codemirror/language";
import { lintGutter, setDiagnostics } from "@codemirror/lint";
import { highlightSelectionMatches, searchKeymap } from "@codemirror/search";
import { EditorState } from "@codemirror/state";
import { drawSelection, EditorView, highlightActiveLine, highlightActiveLineGutter, keymap, lineNumbers } from "@codemirror/view";
import { useTheme } from "@/app/core/theme";
import { formatted } from "@/features/functions/format";
import { find } from "@/features/functions/find";
import { vsColours, vscode } from "@/features/functions/vscode";

/** Where the builder says *problem* is, inside *doc*. */
function placed(doc, problem) {
  if (!problem.line || problem.line > doc.lines) return { from: 0, to: 0 };
  const line = doc.line(problem.line);
  const from = Math.min(line.from + (problem.column || 0), line.to);
  return { from, to: Math.max(from, line.to) };
}

/** Lay the code out, keeping the cursor where it was. What was typed meanwhile wins. Gives the code as it now stands. */
async function tidy(editor) {
  const before = editor.state.doc.toString();
  const made = await formatted(before, editor.state.selection.main.head);
  if (made && made.code !== before && editor.state.doc.toString() === before) {
    editor.dispatch({ changes: { from: 0, to: before.length, insert: made.code }, selection: { anchor: Math.min(made.cursor, made.code.length) }, scrollIntoView: true });
  }
  return editor.state.doc.toString();
}

/** A function's code, one file at a time: `path` names it, and each keeps its own cursor and undo history. `problems` are what stopped the last deploy, each naming its file unless it is the main one; ⌘S calls `onSave`. `tools` is given `format()`, `selection()` and `put(files)`. */
export default function Editor({ path, paths, value, onChange, onSave, problems, tools }) {
  const host = useRef(null);
  const view = useRef(null);
  const said = useRef({});
  const open = useRef(path);
  const states = useRef(new Map()); // of the files not open now
  const make = useRef(null);
  const [at, setAt] = useState({ line: 1, column: 1, picked: 0 });
  said.current = { onChange, onSave };
  const json = path.endsWith(".json"); // Prettier's TypeScript reading would break it

  useEffect(() => {
    make.current = (doc) => EditorState.create({
      doc,
      extensions: [
        lineNumbers(), foldGutter(), lintGutter(), history(), drawSelection(), indentOnInput(), bracketMatching(), closeBrackets(), autocompletion(),
        highlightActiveLine(), highlightActiveLineGutter(), highlightSelectionMatches(), find, EditorState.tabSize.of(2),
        javascript({ typescript: true }), vscode,
        keymap.of([
          { key: "Shift-Alt-f", preventDefault: true, run: (editor) => { if (!open.current.endsWith(".json")) tidy(editor); return true; } },
          { key: "Mod-s", preventDefault: true, run: () => { said.current.onSave(); return true; } },
          ...closeBracketsKeymap, ...defaultKeymap, ...searchKeymap, ...historyKeymap, ...foldKeymap, ...completionKeymap, indentWithTab,
        ]),
        EditorView.contentAttributes.of({ "aria-label": "Function code" }),
        EditorView.updateListener.of((update) => {
          if (update.docChanged) said.current.onChange(open.current, update.state.doc.toString());
          if (update.docChanged || update.selectionSet) {
            const { head, from, to } = update.state.selection.main;
            const line = update.state.doc.lineAt(head);
            setAt({ line: line.number, column: head - line.from + 1, picked: to - from });
          }
        }),
      ],
    });
    view.current = new EditorView({ parent: host.current, state: make.current(value) });
    tools.current = { format: async () => (open.current.endsWith(".json") ? view.current.state.doc.toString() : tidy(view.current)), open: () => open.current,
      selection: () => { const { from, to } = view.current.state.selection.main; return view.current.state.sliceDoc(from, to); },
      // Other text for these files, from outside the editor: the open one changes in place, so it can be undone
      put: (files) => {
        for (const file of Object.keys(files)) states.current.delete(file);
        const now = view.current.state.doc.toString();
        const next = files[open.current];
        if (next !== undefined && next !== now) view.current.dispatch({ changes: { from: 0, to: now.length, insert: next } });
      } };
    return () => view.current.destroy();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps -- the editor owns the text once it is open

  useEffect(() => {
    if (open.current !== path) {
      states.current.set(open.current, view.current.state);
      open.current = path;
      view.current.setState(states.current.get(path) ?? make.current(value));
      setAt({ line: 1, column: 1, picked: 0 });
    }
    for (const kept of states.current.keys()) if (!paths.includes(kept)) states.current.delete(kept);
  }, [path, paths.join("\n")]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const editor = view.current;
    editor.dispatch(setDiagnostics(editor.state, (problems || []).filter((p) => (p.file ?? "index.ts") === path).map((problem) => ({ ...placed(editor.state.doc, problem), severity: "error", message: problem.message }))));
  }, [problems, path]);

  const here = problems?.filter((p) => (p.file ?? "index.ts") === path).length;

  return (
    <div className="absolute inset-0 flex flex-col" style={vsColours[useTheme()]}>
      <div ref={host} className="relative min-h-0 flex-1 overflow-hidden bg-(--vs-page)" />
      <div className="flex h-[22px] flex-none items-center justify-end gap-4 border-t border-(--vs-barEdge) bg-(--vs-bar) px-3 text-2xs text-(--vs-text) tabular-nums">
        {here > 0 && <span className="mr-auto">{here} {here === 1 ? "problem" : "problems"}</span>}
        <span>Ln {at.line}, Col {at.column}{at.picked > 0 && ` (${at.picked} selected)`}</span>
        {!json && <button type="button" title="Format (⇧⌥F)" className="cursor-pointer border-0 bg-transparent p-0 text-inherit hover:underline" onClick={() => tidy(view.current)}>Format</button>}
        <span>Spaces: 2</span>
        <span>{json ? "JSON" : /\.[mc]?js$/.test(path) ? "JavaScript" : "TypeScript"}</span>
      </div>
    </div>
  );
}
