import { useEffect, useRef } from "react";
import { autocompletion, closeBrackets, closeBracketsKeymap, completionKeymap } from "@codemirror/autocomplete";
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { javascript } from "@codemirror/lang-javascript";
import { bracketMatching, foldGutter, foldKeymap, indentOnInput, syntaxHighlighting } from "@codemirror/language";
import { lintGutter, setDiagnostics } from "@codemirror/lint";
import { highlightSelectionMatches, searchKeymap } from "@codemirror/search";
import { EditorState } from "@codemirror/state";
import { drawSelection, EditorView, highlightActiveLine, highlightActiveLineGutter, keymap, lineNumbers } from "@codemirror/view";
import { highlight, pwaTheme } from "@/features/code/lib/pwaLang";

/** Where the builder says *problem* is, inside *doc*. */
function placed(doc, problem) {
  if (!problem.line || problem.line > doc.lines) return { from: 0, to: 0 };
  const line = doc.line(problem.line);
  const from = Math.min(line.from + (problem.column || 0), line.to);
  return { from, to: Math.max(from, line.to) };
}

/** A function's code. `problems` are what stopped the last deploy; ⌘S calls `onSave`. */
export default function Editor({ value, onChange, onSave, problems }) {
  const host = useRef(null);
  const view = useRef(null);
  const said = useRef({});
  said.current = { onChange, onSave };

  useEffect(() => {
    view.current = new EditorView({
      parent: host.current,
      state: EditorState.create({
        doc: value,
        extensions: [
          lineNumbers(), foldGutter(), lintGutter(), history(), drawSelection(), indentOnInput(), bracketMatching(), closeBrackets(), autocompletion(),
          highlightActiveLine(), highlightActiveLineGutter(), highlightSelectionMatches(), EditorState.tabSize.of(2),
          javascript({ typescript: true }), syntaxHighlighting(highlight), pwaTheme,
          keymap.of([
            { key: "Mod-s", preventDefault: true, run: () => { said.current.onSave(); return true; } },
            ...closeBracketsKeymap, ...defaultKeymap, ...searchKeymap, ...historyKeymap, ...foldKeymap, ...completionKeymap, indentWithTab,
          ]),
          EditorView.contentAttributes.of({ "aria-label": "Function code" }),
          EditorView.updateListener.of((update) => { if (update.docChanged) said.current.onChange(update.state.doc.toString()); }),
        ],
      }),
    });
    return () => view.current.destroy();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps -- the editor owns the text once it is open

  useEffect(() => {
    const editor = view.current;
    editor.dispatch(setDiagnostics(editor.state, (problems || []).map((problem) => ({ ...placed(editor.state.doc, problem), severity: "error", message: problem.message }))));
  }, [problems]);

  return <div ref={host} className="absolute inset-0" />;
}
