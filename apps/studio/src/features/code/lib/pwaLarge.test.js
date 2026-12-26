import { EditorState, Text } from "@codemirror/state";
import { describe, expect, it } from "vitest";
import { EditorView } from "@codemirror/view";
import { LONG_LINE, pwaFolding } from "@/features/code/lib/pwaFold";
import { around } from "@/features/code/lib/pwaLang";

const doc = (text) => Text.of(text.split("\n"));
const folded = (state) => state.facet(EditorView.decorations).map((d) => (typeof d === "function" ? null : d)).filter(Boolean).reduce((n, set) => n + set.size, 0);

describe("large projects", () => {
  it("folds only very long lines, and keeps the text whole", () => {
    const text = `a\n${"y".repeat(LONG_LINE * 3)}\nb`;
    const state = EditorState.create({ doc: text, extensions: pwaFolding });
    expect(folded(state)).toBe(1);
    expect(state.doc.toString()).toBe(text);
    const next = state.update({ changes: { from: 0, insert: `${"z".repeat(LONG_LINE * 2)}\n` } }).state;
    expect(folded(next)).toBe(2);
  });

  it("sends a small project whole", () => {
    const files = { "a.pwa": "policy f {\n    condition: true\n    \n}\n" };
    const part = around(files, "a.pwa", doc(files["a.pwa"]), files["a.pwa"].indexOf("    \n") + 4);
    expect(part.files).toBe(files);
    expect([part.line, part.offset]).toEqual([3, 0]);
  });

  it("sends only the declaration around the cursor when the project is large", () => {
    const other = `policy other {\n${"    a: true\n".repeat(500)}}\n`;
    const mine = "policy mine {\n    condition: true\n    x\n}\n";
    const text = `${other}${mine}`;
    const pos = text.indexOf("    x") + 5;
    const part = around({ "a.pwa": text, "big.pwa": "y".repeat(400_000) }, "a.pwa", doc(text), pos, 300_000);
    expect(Object.keys(part.files)).toEqual(["a.pwa"]);
    expect(part.files["a.pwa"]).toBe("policy mine {\n    condition: true\n    x\n");
    expect(part.line).toBe(3);
    expect(part.offset + part.line).toBe(doc(text).lineAt(pos).number);
  });

  it("keeps a huge declaration's header and the lines nearest the cursor", () => {
    const text = `policy huge {\n${"    a: true\n".repeat(5000)}    x`;
    const part = around({ "a.pwa": text }, "a.pwa", doc(text), text.length, 1000);
    expect(part.files["a.pwa"].split("\n").length).toBeLessThan(320);
    expect(part.files["a.pwa"].startsWith("policy huge {")).toBe(true);
    expect(part.offset + part.line).toBe(doc(text).lines);
  });
});
