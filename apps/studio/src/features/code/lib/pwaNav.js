// Finding your way around .pwa code in the editor: marks for what each thing is, reference counts,
// hover cards, go to definition, references and rename.

import { Prec, StateEffect } from "@codemirror/state";
import { Decoration, EditorView, ViewPlugin, WidgetType, hoverTooltip, keymap } from "@codemirror/view";
import { blockGlyph, glyphSvg, kindGlyph } from "@/features/code/lib/pwaGlyphs";
import { canRename, definition, index, references, symbolAt } from "@/features/code/lib/pwaIndex";

/** Send to the view when other files change, so counts and links stay true. */
export const reindex = StateEffect.define();

const cache = new WeakMap();

/** The index of the project as this view sees it (its own text is the newest copy of its file). */
export function projectIndex(view, ctx) {
  let entry = cache.get(view.state.doc);
  if (!entry || entry.files !== ctx.files()) {
    entry = { files: ctx.files(), idx: index({ ...ctx.files(), [ctx.file()]: view.state.doc.toString() }) };
    cache.set(view.state.doc, entry);
  }
  return entry.idx;
}

class Mark extends WidgetType {
  constructor(glyph, title, tone) {
    super();
    this.glyph = glyph;
    this.title = title;
    this.tone = tone;
  }

  eq(other) {
    return other.glyph === this.glyph && other.title === this.title;
  }

  toDOM() {
    const dom = document.createElement("span");
    dom.className = `cm-pwa-mark${this.tone ? ` cm-pwa-mark-${this.tone}` : ""}`;
    dom.title = this.title;
    dom.innerHTML = glyphSvg(this.glyph, 13);
    return dom;
  }
}

class Lens extends WidgetType {
  constructor(key, count, ctx) {
    super();
    this.key = key;
    this.count = count;
    this.ctx = ctx;
  }

  eq(other) {
    return other.key === this.key && other.count === this.count;
  }

  toDOM() {
    const dom = document.createElement("button");
    dom.type = "button";
    dom.className = "cm-pwa-lens";
    dom.textContent = `${this.count} ${this.count === 1 ? "use" : "uses"}`;
    dom.onmousedown = (event) => {
      event.preventDefault();
      this.ctx.onReferences?.(this.key);
    };
    return dom;
  }

  ignoreEvent() {
    return true;
  }
}

function decorate(view, ctx) {
  const file = ctx.file();
  if (!file) return Decoration.none;
  const idx = projectIndex(view, ctx);
  const doc = view.state.doc;
  const uses = new Map();
  for (const r of idx.refs) uses.set(r.key, (uses.get(r.key) || 0) + 1);
  const out = [];
  // Only what is on screen (and a little around it) is marked: a large file has tens of thousands of names.
  const ranges = view.visibleRanges;
  const visible = (pos) => ranges.some((r) => pos >= r.from - 2000 && pos <= r.to + 2000);
  const mark = (pos, widget) => out.push(Decoration.widget({ widget, side: -1 }).range(pos));
  const lens = (pos, key) => {
    if (uses.get(key)) out.push(Decoration.widget({ widget: new Lens(key, uses.get(key), ctx), side: 1 }).range(doc.lineAt(pos).to));
  };
  for (const decl of idx.decls) {
    if (decl.file !== file || decl.from >= doc.length) continue;
    if (visible(decl.from)) {
      mark(decl.from, new Mark(kindGlyph(decl.kind), decl.kind, decl.kind === "flow" ? "strong" : ""));
      lens(decl.from, decl.key);
    }
    for (const step of decl.steps) {
      if (step.from >= doc.length || !visible(step.from)) continue;
      mark(step.from, new Mark(blockGlyph(step.block), step.block, step.block.startsWith("trigger.") ? "start" : ""));
      if (!step.auto) lens(step.from, step.key);
    }
  }
  for (const r of idx.refs) {
    if (r.file === file && r.to > r.from && r.to <= doc.length && visible(r.from)) out.push(Decoration.mark({ class: "cm-pwa-ref" }).range(r.from, r.to));
  }
  return Decoration.set(out, true);
}

/** Indexing a large file takes a moment: it waits until typing pauses, and the marks move with the text meanwhile. */
const LARGE = 60_000;
const marks = (ctx) => ViewPlugin.fromClass(
  class {
    constructor(view) {
      this.view = view;
      this.timer = null;
      this.decorations = decorate(view, ctx);
    }

    update(update) {
      const asked = update.transactions.some((t) => t.effects.some((e) => e.is(reindex)));
      if (update.docChanged && update.state.doc.length > LARGE) {
        this.decorations = this.decorations.map(update.changes);
        this.later();
      } else if (update.docChanged || asked) {
        this.decorations = decorate(update.view, ctx);
      } else if (update.viewportChanged && !this.timer) {
        this.decorations = decorate(update.view, ctx);
      }
    }

    later() {
      clearTimeout(this.timer);
      this.timer = setTimeout(() => {
        this.timer = null;
        this.view.dispatch({ effects: reindex.of(null) });
      }, 400);
    }

    destroy() {
      clearTimeout(this.timer);
    }
  },
  { decorations: (plugin) => plugin.decorations },
);

export function goToDefinition(view, ctx, pos = view.state.selection.main.head) {
  const idx = projectIndex(view, ctx);
  const symbol = symbolAt(idx, ctx.file(), pos);
  if (!symbol) return false;
  const target = definition(idx, symbol.key);
  // On the definition itself, show where it is used instead.
  if (target.file === ctx.file() && pos >= target.from && pos <= target.to) ctx.onReferences?.(symbol.key);
  else ctx.onOpen?.(target.file, target.from, target.to);
  return true;
}

function showReferences(view, ctx) {
  const symbol = symbolAt(projectIndex(view, ctx), ctx.file(), view.state.selection.main.head);
  if (symbol) ctx.onReferences?.(symbol.key);
  return Boolean(symbol);
}

function startRename(view, ctx) {
  const symbol = symbolAt(projectIndex(view, ctx), ctx.file(), view.state.selection.main.head);
  if (symbol) ctx.onRename?.(symbol.key, canRename(symbol.key));
  return Boolean(symbol);
}

function card(title, glyph, body, foot) {
  const dom = document.createElement("div");
  dom.className = "cm-pwa-card";
  const head = dom.appendChild(document.createElement("div"));
  head.className = "cm-pwa-card-head";
  head.innerHTML = glyphSvg(glyph, 13);
  head.appendChild(document.createElement("span")).textContent = title;
  if (body) dom.appendChild(document.createElement("pre")).textContent = body;
  if (foot) {
    const line = dom.appendChild(document.createElement("div"));
    line.className = "cm-pwa-card-foot";
    line.textContent = foot;
  }
  return dom;
}

/** Hovering a name shows what declares it. */
function hover(ctx) {
  return hoverTooltip((view, pos) => {
    const idx = projectIndex(view, ctx);
    const symbol = symbolAt(idx, ctx.file(), pos);
    if (!symbol) return null;
    const target = definition(idx, symbol.key);
    const source = idx.files[target.file];
    const start = source.lastIndexOf("\n", (target.step?.from ?? target.decl.from) - 1) + 1;
    const next = target.step ? source.indexOf("\n", start) : target.decl.to;
    const lines = source.slice(start, next < 0 ? source.length : next).split("\n");
    const indent = lines[0].length - lines[0].trimStart().length;
    const preview = lines.slice(0, 9).map((l) => l.slice(indent)).join("\n") + (lines.length > 9 ? "\n…" : "");
    const used = references(idx, symbol.key).filter((r) => !r.declaration).length;
    const title = symbol.key.replace(":", " ").replace(/^step (.*)\/(.*)$/, "step $2 of $1");
    const glyph = target.step ? blockGlyph(target.step.block) : kindGlyph(target.decl.kind);
    return {
      pos: symbol.from,
      end: symbol.to,
      above: true,
      create: () => ({ dom: card(title, glyph, preview, `${target.file}:${target.line} · ${used} ${used === 1 ? "use" : "uses"} · ⌘click to open`) }),
    };
  }, { hoverTime: 300 });
}

const theme = EditorView.theme({
  ".cm-pwa-mark": { display: "inline-flex", verticalAlign: "-2px", marginRight: "6px", color: "var(--color-faint)" },
  ".cm-pwa-mark-strong": { color: "var(--color-brand-fg)" },
  ".cm-pwa-mark-start": { color: "var(--color-ok)" },
  ".cm-pwa-lens": {
    marginLeft: "14px", padding: "0 6px", border: "0", borderRadius: "6px", background: "transparent",
    color: "var(--color-faint)", font: "11px var(--font-sans, inherit)", cursor: "pointer", verticalAlign: "1px",
  },
  ".cm-pwa-lens:hover": { color: "var(--color-fg)", background: "var(--color-hover)" },
  ".cm-pwa-ref": { textDecoration: "underline dotted transparent", textUnderlineOffset: "3px" },
  ".cm-pwa-ref:hover": { textDecorationColor: "var(--color-brand)" },
  "&.cm-pwa-follow .cm-pwa-ref": { textDecorationColor: "var(--color-brand)", cursor: "pointer" },
  ".cm-pwa-card": { padding: "8px 10px", maxWidth: "620px", fontSize: "12px" },
  ".cm-pwa-card-head": { display: "flex", alignItems: "center", gap: "6px", fontFamily: "var(--font-mono)", fontWeight: "600" },
  ".cm-pwa-card pre": { margin: "6px 0 0", padding: "6px 8px", borderRadius: "6px", background: "var(--color-screen)", fontFamily: "var(--font-mono)", whiteSpace: "pre-wrap" },
  ".cm-pwa-card-foot": { marginTop: "6px", color: "var(--color-faint)" },
});

export function pwaNavigation(ctx) {
  // Holding ⌘/Ctrl underlines everything that can be followed.
  const follow = (on, view) => view.dom.classList.toggle("cm-pwa-follow", on);
  return [
    marks(ctx),
    hover(ctx),
    theme,
    Prec.high(keymap.of([
      { key: "F12", run: (view) => goToDefinition(view, ctx) },
      { key: "Mod-b", preventDefault: true, run: (view) => goToDefinition(view, ctx) },
      { key: "Shift-F12", run: (view) => showReferences(view, ctx) },
      { key: "F2", run: (view) => startRename(view, ctx) },
      { key: "Mod-p", preventDefault: true, run: () => (ctx.onPalette?.(), true) },
    ])),
    EditorView.domEventHandlers({
      mousedown(event, view) {
        if (!(event.metaKey || event.ctrlKey)) return false;
        const pos = view.posAtCoords({ x: event.clientX, y: event.clientY });
        if (pos == null || !goToDefinition(view, ctx, pos)) return false;
        event.preventDefault();
        return true;
      },
      keydown: (event, view) => (follow(event.metaKey || event.ctrlKey, view), false),
      keyup: (event, view) => (follow(event.metaKey || event.ctrlKey, view), false),
      mousemove: (event, view) => (follow(event.metaKey || event.ctrlKey, view), false),
      blur: (event, view) => (follow(false, view), false),
    }),
  ];
}
