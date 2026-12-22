// Very long lines (a page template kept as text inside a step) are folded into a chip. The editor
// then never draws or measures them, which is what froze the page; the text itself is untouched.

import { RangeSet, StateEffect, StateField } from "@codemirror/state";
import { Decoration, EditorView, WidgetType } from "@codemirror/view";

export const LONG_LINE = 1500;
const SHOWN = 70; // characters kept after the indentation, so the chip is on screen
const open = StateEffect.define();

class Chip extends WidgetType {
  constructor(chars, at) {
    super();
    this.chars = chars;
    this.at = at;
  }

  eq(other) {
    return other.chars === this.chars && other.at === this.at;
  }

  toDOM(view) {
    const dom = document.createElement("button");
    dom.type = "button";
    dom.className = "cm-pwa-fold";
    dom.textContent = `⋯ ${this.chars >= 10000 ? `${Math.round(this.chars / 1024)} KB` : `${this.chars.toLocaleString()} characters`} more`;
    dom.title = "Show the whole line (a very long one can be slow)";
    dom.onmousedown = (event) => {
      event.preventDefault();
      view.dispatch({ effects: open.of(this.at) });
    };
    return dom;
  }

  ignoreEvent() {
    return true;
  }
}

const fold = (line) => {
  const keep = (line.text.length - line.text.trimStart().length) + SHOWN;
  return Decoration.replace({ widget: new Chip(line.length - keep, line.from) }).range(line.from + keep, line.to);
};

/** The folds for the lines between two positions. */
function foldsIn(doc, from, to, opened) {
  const found = [];
  for (let pos = from; pos <= to; ) {
    const line = doc.lineAt(pos);
    if (line.length > LONG_LINE && !opened.has(line.from)) found.push(fold(line));
    pos = line.to + 1;
  }
  return found;
}

const folds = StateField.define({
  create(state) {
    const found = [];
    let pos = 0;
    // Lines are walked with an iterator: asking for each by position is far slower on a large file.
    for (const lines = state.doc.iterLines(); !lines.next().done; pos += lines.value.length + 1) {
      if (lines.value.length > LONG_LINE) found.push(fold({ from: pos, to: pos + lines.value.length, length: lines.value.length, text: lines.value }));
    }
    return { opened: new Set(), set: RangeSet.of(found) };
  },
  update(value, tr) {
    let { opened, set } = value;
    if (tr.docChanged) {
      opened = new Set([...opened].map((at) => tr.changes.mapPos(at)));
      set = set.map(tr.changes);
      // Only the lines that changed are looked at again.
      tr.changes.iterChangedRanges((_a, _b, from, to) => {
        const start = tr.state.doc.lineAt(from).from;
        const end = tr.state.doc.lineAt(to).to;
        set = set.update({ filterFrom: start, filterTo: end, filter: () => false, add: foldsIn(tr.state.doc, start, end, opened) });
      });
    }
    for (const effect of tr.effects) {
      if (!effect.is(open)) continue;
      opened = new Set(opened).add(effect.value);
      const line = tr.state.doc.lineAt(effect.value);
      set = set.update({ filterFrom: line.from, filterTo: line.to, filter: () => false });
    }
    return opened === value.opened && set === value.set ? value : { opened, set };
  },
  provide: (field) => [
    EditorView.decorations.from(field, (value) => value.set),
    EditorView.atomicRanges.of((view) => view.state.field(field).set),
  ],
});

export const pwaFolding = [
  folds,
  EditorView.theme({
    ".cm-pwa-fold": { marginLeft: "4px", padding: "0 8px", border: "1px solid var(--color-line)", borderRadius: "6px", background: "var(--color-control)", color: "var(--color-muted)", font: "11px var(--font-sans, inherit)", cursor: "pointer" },
  }),
];
