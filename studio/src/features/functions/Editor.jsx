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

/** A function's code. `problems` are what stopped the last deploy; ⌘S calls `onSave`. `tools` is given `format()`. */
export default function Editor({ value, onChange, onSave, problems, tools }) {
  const host = useRef(null);
  const view = useRef(null);
  const said = useRef({});
  const [at, setAt] = useState({ line: 1, column: 1, picked: 0 });
  said.current = { onChange, onSave };

  useEffect(() => {
    view.current = new EditorView({
      parent: host.current,
      state: EditorState.create({
        doc: value,
        extensions: [
          lineNumbers(), foldGutter(), lintGutter(), history(), drawSelection(), indentOnInput(), bracketMatching(), closeBrackets(), autocompletion(),
          highlightActiveLine(), highlightActiveLineGutter(), highlightSelectionMatches(), find, EditorState.tabSize.of(2),
          javascript({ typescript: true }), vscode,
          keymap.of([
            { key: "Shift-Alt-f", preventDefault: true, run: (editor) => { tidy(editor); return true; } },
            { key: "Mod-s", preventDefault: true, run: () => { said.current.onSave(); return true; } },
            ...closeBracketsKeymap, ...defaultKeymap, ...searchKeymap, ...historyKeymap, ...foldKeymap, ...completionKeymap, indentWithTab,
          ]),
          EditorView.contentAttributes.of({ "aria-label": "Function code" }),
          EditorView.updateListener.of((update) => {
            if (update.docChanged) said.current.onChange(update.state.doc.toString());
            if (update.docChanged || update.selectionSet) {
              const { head, from, to } = update.state.selection.main;
              const line = update.state.doc.lineAt(head);
              setAt({ line: line.number, column: head - line.from + 1, picked: to - from });
            }
          }),
        ],
      }),
    });
    tools.current = { format: () => tidy(view.current) };
    return () => view.current.destroy();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps -- the editor owns the text once it is open

  useEffect(() => {
    const editor = view.current;
    editor.dispatch(setDiagnostics(editor.state, (problems || []).map((problem) => ({ ...placed(editor.state.doc, problem), severity: "error", message: problem.message }))));
  }, [problems]);

  return (
    <div className="absolute inset-0 flex flex-col" style={vsColours[useTheme()]}>
      <div ref={host} className="relative min-h-0 flex-1 overflow-hidden bg-(--vs-page)" />
      <div className="flex h-[22px] flex-none items-center justify-end gap-4 border-t border-(--vs-barEdge) bg-(--vs-bar) px-3 text-2xs text-(--vs-text) tabular-nums">
        {problems?.length > 0 && <span className="mr-auto">{problems.length} {problems.length === 1 ? "problem" : "problems"}</span>}
        <span>Ln {at.line}, Col {at.column}{at.picked > 0 && ` (${at.picked} selected)`}</span>
        <button type="button" title="Format (⇧⌥F)" className="cursor-pointer border-0 bg-transparent p-0 text-inherit hover:underline" onClick={() => tidy(view.current)}>Format</button>
        <span>Spaces: 2</span>
        <span>TypeScript</span>
      </div>
    </div>
  );
}
