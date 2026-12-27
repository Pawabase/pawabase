// VS Code's look for CodeMirror: the colours of its Dark Modern and Light Modern themes, brackets coloured in pairs, and lines that show the
// indentation. Which of the two themes is used follows Studio's.
import { HighlightStyle, syntaxHighlighting, syntaxTree } from "@codemirror/language";
import { RangeSetBuilder } from "@codemirror/state";
import { Decoration, EditorView, ViewPlugin } from "@codemirror/view";
import { tags as t } from "@lezer/highlight";

const DARK = {
  page: "#1f1f1f", text: "#cccccc", number: "#6e7681", numberNow: "#cccccc", cursor: "#aeafad", selection: "#264f78", same: "rgb(173 214 255 / 0.15)", line: "#282828",
  guide: "#404040", float: "#202020", edge: "#454545", picked: "#04395e", bracket: "rgb(0 100 0 / 0.1)", bracketEdge: "#888888", match: "#9e6a03", matchOther: "rgb(234 92 0 / 0.33)",
  field: "#313131", fieldEdge: "#3c3c3c", focus: "#0078d4", hover: "rgb(90 93 94 / 0.31)", on: "rgb(36 137 219 / 0.32)", bar: "#181818", barEdge: "#2b2b2b", error: "#f14c4c",
  plain: "#d4d4d4", control: "#c586c0", keyword: "#569cd6", string: "#ce9178", escape: "#d7ba7d", regexp: "#d16969", digits: "#b5cea8", comment: "#6a9955", call: "#dcdcaa",
  name: "#9cdcfe", type: "#4ec9b0", b1: "#ffd700", b2: "#da70d6", b3: "#179fff",
};
const LIGHT = {
  page: "#ffffff", text: "#3b3b3b", number: "#6e7681", numberNow: "#171184", cursor: "#000000", selection: "#add6ff", same: "rgb(173 214 255 / 0.5)", line: "#eeeeee",
  guide: "#d3d3d3", float: "#f8f8f8", edge: "#c8c8c8", picked: "#e8e8e8", bracket: "rgb(0 100 0 / 0.1)", bracketEdge: "#b9b9b9", match: "#a8ac94", matchOther: "rgb(234 92 0 / 0.33)",
  field: "#ffffff", fieldEdge: "#cecece", focus: "#005fb8", hover: "rgb(184 184 184 / 0.31)", on: "#bed6ed", bar: "#f8f8f8", barEdge: "#e5e5e5", error: "#e51400",
  plain: "#3b3b3b", control: "#af00db", keyword: "#0000ff", string: "#a31515", escape: "#ee0000", regexp: "#811f3f", digits: "#098658", comment: "#008000", call: "#795e26",
  name: "#001080", type: "#267f99", b1: "#0431fa", b2: "#319331", b3: "#7b3814",
};
const named = (colours) => Object.fromEntries(Object.entries(colours).map(([name, value]) => [`--vs-${name}`, value]));
const vs = (name) => `var(--vs-${name})`;
const FONT = 'Menlo, Monaco, Consolas, "Courier New", monospace';

/** The same colours for what stands around the code, such as the status line. */
export const vsColours = { dark: named(DARK), light: named(LIGHT) };

const theme = EditorView.theme({
  "&": { height: "100%", fontSize: "13px", backgroundColor: vs("page"), color: vs("text") },
  "&.cm-focused": { outline: "none" },
  ".cm-scroller": { fontFamily: FONT, lineHeight: "20px" },
  ".cm-content": { caretColor: vs("cursor"), padding: "6px 0" },
  ".cm-line": { padding: "0 16px 0 6px" },
  ".cm-cursor, .cm-dropCursor": { borderLeftColor: vs("cursor"), borderLeftWidth: "2px" },
  "&.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground, .cm-selectionBackground, .cm-content ::selection": { backgroundColor: `${vs("selection")} !important` },
  ".cm-selectionMatch": { backgroundColor: vs("same") },
  ".cm-gutters": { backgroundColor: vs("page"), color: vs("number"), border: "none" },
  ".cm-lineNumbers .cm-gutterElement": { minWidth: "44px", padding: "0 10px 0 8px" },
  ".cm-foldGutter .cm-gutterElement": { width: "16px", padding: 0, textAlign: "center", opacity: 0, transition: "opacity 150ms" },
  ".cm-gutters:hover .cm-foldGutter .cm-gutterElement": { opacity: 1 },
  ".cm-gutter-lint": { width: "14px" },
  ".cm-activeLine": { backgroundColor: "transparent", boxShadow: `inset 0 1px ${vs("line")}, inset 0 -1px ${vs("line")}` },
  ".cm-activeLineGutter": { backgroundColor: "transparent", color: vs("numberNow") },
  ".cm-foldPlaceholder": { backgroundColor: "transparent", border: "none", color: vs("number"), padding: "0 4px" },
  "&.cm-focused .cm-matchingBracket, .cm-matchingBracket": { backgroundColor: vs("bracket"), outline: `1px solid ${vs("bracketEdge")}` },
  "&.cm-focused .cm-nonmatchingBracket, .cm-nonmatchingBracket": { backgroundColor: "transparent", color: vs("error") },
  ".cm-vs-guides": { backgroundImage: `repeating-linear-gradient(to right, ${vs("guide")} 0 1px, transparent 1px 2ch)`, backgroundPosition: "6px 0", backgroundRepeat: "no-repeat" },
  // the box of suggestions
  ".cm-tooltip": { backgroundColor: vs("float"), border: `1px solid ${vs("edge")}`, borderRadius: "3px", color: vs("text"), boxShadow: "0 2px 8px rgb(0 0 0 / 0.36)" },
  ".cm-tooltip-autocomplete > ul": { fontFamily: FONT, fontSize: "12.5px", maxHeight: "18em" },
  ".cm-tooltip-autocomplete > ul > li": { padding: "2px 8px", lineHeight: "18px" },
  ".cm-tooltip-autocomplete > ul > li[aria-selected]": { backgroundColor: vs("picked"), color: "inherit" },
  ".cm-completionMatchedText": { textDecoration: "none", color: vs("focus"), fontWeight: "600" },
  ".cm-completionDetail": { color: vs("number"), fontStyle: "normal", marginLeft: "12px" },
  // problems
  ".cm-diagnostic": { padding: "6px 10px", fontFamily: FONT, fontSize: "12.5px", border: "none" },
  ".cm-lintRange-error": { backgroundImage: "none", textDecoration: `underline wavy ${vs("error")}`, textUnderlineOffset: "3px" },
  // find: a box in the corner, over the code
  ".cm-panels": { backgroundColor: "transparent", color: vs("text"), border: "none", zIndex: 5 },
  ".cm-panels-top": { position: "absolute", insetInlineStart: "auto", insetInlineEnd: "18px", maxWidth: "calc(100% - 36px)", border: "none" },
  ".cm-find": { display: "flex", gap: "2px", padding: "4px 6px 4px 2px", backgroundColor: vs("float"), border: `1px solid ${vs("edge")}`, borderTop: "none", borderRadius: "0 0 4px 4px", boxShadow: "0 0 8px 2px rgb(0 0 0 / 0.2)", fontSize: "12px" },
  ".cm-find-row": { display: "flex", alignItems: "center", gap: "2px", height: "28px" },
  ".cm-find-row[hidden]": { display: "none" },
  ".cm-find-field": { display: "flex", alignItems: "center", width: "220px", height: "24px", padding: "0 2px", marginRight: "4px", backgroundColor: vs("field"), border: `1px solid ${vs("fieldEdge")}`, borderRadius: "3px" },
  ".cm-find-field:focus-within": { borderColor: vs("focus") },
  ".cm-find input": { flex: 1, minWidth: 0, height: "100%", padding: "0 4px", background: "transparent", border: "none", outline: "none", boxShadow: "none", color: "inherit", fontSize: "13px" },
  ".cm-find button": { display: "inline-flex", alignItems: "center", justifyContent: "center", minWidth: "22px", height: "22px", padding: "0 3px", background: "transparent", border: "1px solid transparent", borderRadius: "4px", color: "inherit", fontSize: "12px", cursor: "pointer" },
  ".cm-find-field button": { minWidth: "20px", height: "20px" },
  ".cm-find button:hover": { backgroundColor: vs("hover") },
  ".cm-find button:focus-visible": { outline: `1px solid ${vs("focus")}` },
  ".cm-find button[aria-pressed=true]": { borderColor: vs("focus"), backgroundColor: vs("on") },
  ".cm-find .cm-find-arrow": { height: "auto", minWidth: "18px", padding: 0 },
  ".cm-find-arrow[aria-expanded=true] svg": { transform: "rotate(90deg)" },
  ".cm-find-count": { minWidth: "72px", fontSize: "12px", whiteSpace: "nowrap" },
  ".cm-searchMatch": { backgroundColor: vs("matchOther") },
  ".cm-searchMatch-selected": { backgroundColor: vs("match") },
});

const colours = HighlightStyle.define([
  { tag: [t.keyword, t.controlKeyword, t.moduleKeyword], color: vs("control") },
  { tag: [t.definitionKeyword, t.operatorKeyword, t.modifier, t.self, t.bool, t.null, t.atom, t.function(t.punctuation)], color: vs("keyword") },
  { tag: [t.string, t.special(t.string)], color: vs("string") },
  { tag: t.special(t.brace), color: vs("keyword") },
  { tag: t.escape, color: vs("escape") },
  { tag: t.regexp, color: vs("regexp") },
  { tag: t.number, color: vs("digits") },
  { tag: t.comment, color: vs("comment") },
  { tag: [t.typeName, t.className, t.namespace, t.definition(t.typeName), t.standard(t.typeName)], color: vs("type") },
  { tag: [t.variableName, t.propertyName, t.definition(t.variableName), t.definition(t.propertyName), t.labelName], color: vs("name") },
  { tag: [t.function(t.variableName), t.function(t.propertyName), t.function(t.definition(t.variableName)), t.function(t.definition(t.propertyName))], color: vs("call") },
  { tag: [t.operator, t.punctuation, t.bracket, t.separator, t.derefOperator], color: vs("plain") },
]);

const PAIRS = [1, 2, 3].map((n) => Decoration.mark({ attributes: { style: `color: ${vs(`b${n}`)}` } }));
const OPEN = new Set(["(", "[", "{"]);
const CLOSE = new Set([")", "]", "}"]);

/** Brackets in three colours by how deep they are. Read from the syntax tree, so one inside a text or a comment does not count. */
const brackets = ViewPlugin.fromClass(class {
  constructor(view) { this.decorations = this.read(view); }
  update(update) {
    if (update.docChanged || update.viewportChanged || syntaxTree(update.startState) !== syntaxTree(update.state)) this.decorations = this.read(update.view);
  }
  read(view) {
    const made = new RangeSetBuilder();
    const { from, to } = view.viewport;
    let depth = 0;
    syntaxTree(view.state).iterate({ from: 0, to, enter: (node) => {
      if (OPEN.has(node.name)) { if (node.from >= from) made.add(node.from, node.to, PAIRS[depth % 3]); depth += 1; }
      else if (CLOSE.has(node.name)) { depth = Math.max(0, depth - 1); if (node.from >= from) made.add(node.from, node.to, PAIRS[depth % 3]); }
    } });
    return made.finish();
  }
}, { decorations: (plugin) => plugin.decorations });

/** A thin line for every level a line is indented by; an empty one goes on as the line before it. */
const guides = ViewPlugin.fromClass(class {
  constructor(view) { this.decorations = this.read(view); }
  update(update) { if (update.docChanged || update.viewportChanged) this.decorations = this.read(update.view); }
  read(view) {
    const made = new RangeSetBuilder();
    let last = 0;
    for (const { from, to } of view.visibleRanges) {
      for (let at = from; at <= to;) {
        const line = view.state.doc.lineAt(at);
        if (line.text.trim()) last = line.text.match(/^ */)[0].length;
        if (last >= 2) made.add(line.from, line.from, Decoration.line({ class: "cm-vs-guides", attributes: { style: `background-size: ${last}ch 100%` } }));
        at = line.to + 1;
      }
    }
    return made.finish();
  }
}, { decorations: (plugin) => plugin.decorations });

export const vscode = [theme, syntaxHighlighting(colours), brackets, guides];
