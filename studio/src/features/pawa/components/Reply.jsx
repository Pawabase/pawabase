/**
 * Pawa's replies, laid out. Models answer in Markdown, often with headings, lists, code and tables (sometimes with <br>
 * inside a cell), in a narrow panel. Tables use Studio's tray and raised panel; a table too wide or wordy for the panel is
 * shown as one block per row, each other column under its own name. Nothing is ever injected as HTML.
 */
import { useState } from "react";
import { Button, cn, copyToClipboard } from "@/shared/ui";
import { highlight } from "@/shared/ui/code";

const BREAK = /<br\s*\/?>/gi;

export function inline(text) {
  return String(text).split(/(\*\*[^*]+\*\*|`[^`]+`|\*[^*\s][^*]*\*|\[[^\]]+\]\([^)\s]+\))/g).filter(Boolean).map((bit, i) => {
    if (bit.startsWith("**") && bit.endsWith("**") && bit.length > 4) return <b key={i} className="font-semibold text-fg">{inline(bit.slice(2, -2))}</b>;
    if (bit.startsWith("`") && bit.endsWith("`") && bit.length > 2) return <code key={i} className="rounded-hair bg-control px-1 py-px font-mono text-[0.88em] break-words text-fg">{bit.slice(1, -1)}</code>;
    const link = bit.match(/^\[([^\]]+)\]\(([^)\s]+)\)$/);
    if (link) return /^https?:\/\//.test(link[2]) ? <a key={i} href={link[2]} target="_blank" rel="noreferrer" className="text-brand-fg hover:underline">{link[1]}</a> : <span key={i}>{link[1]}</span>;
    if (bit.startsWith("*") && bit.endsWith("*") && bit.length > 2) return <i key={i}>{bit.slice(1, -1)}</i>;
    return bit;
  });
}

/** The cells of a table row, split on `|` but not inside `code`. */
function cells(line) {
  const parts = [""];
  let code = false;
  for (const char of line.trim().replace(/^\|/, "").replace(/\|$/, "")) {
    if (char === "`") code = !code;
    if (char === "|" && !code) parts.push("");
    else parts[parts.length - 1] += char;
  }
  return parts.map((p) => p.trim());
}

const isRule = (line) => /^\s*\|?(\s*:?-{3,}:?\s*\|)+\s*(:?-{3,}:?)?\s*$/.test(line);
const ITEM = /^(\s*)([-*•]|\d+[.)])\s+(.*)$/;

/** Markdown into blocks: heading, para, list, table, code. */
export function blocks(text) {
  const lines = String(text || "").replace(/\r/g, "").split("\n");
  const out = [];
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (!line.trim() || /^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(line)) continue;
    if (line.trim().startsWith("```")) {
      const body = [];
      const language = line.trim().slice(3).trim().toLowerCase();
      for (i++; i < lines.length && !lines[i].trim().startsWith("```"); i++) body.push(lines[i]);
      out.push({ type: "code", language, text: body.join("\n") });
      continue;
    }
    if (line.includes("|") && i + 1 < lines.length && isRule(lines[i + 1])) {
      const head = cells(line);
      const rows = [];
      for (i += 2; i < lines.length && lines[i].trim().startsWith("|"); i++) rows.push(cells(lines[i]));
      i--;
      out.push({ type: "table", head, rows });
      continue;
    }
    const heading = line.match(/^\s*#{1,6}\s+(.*)$/) || line.match(/^\s*\*\*([^*]+)\*\*:?\s*$/) || line.match(/^\s*\*([^*]+)\*\s*$/);
    if (heading) {
      out.push({ type: "heading", text: heading[1].replace(/\*\*/g, "").trim() });
      continue;
    }
    const item = line.match(ITEM);
    if (item) {
      const entry = { depth: item[1].length >= 2 ? 1 : 0, mark: /\d/.test(item[2]) ? item[2].replace(")", ".") : "", text: item[3] };
      if (out[out.length - 1]?.type === "list") out[out.length - 1].items.push(entry);
      else out.push({ type: "list", items: [entry] });
      continue;
    }
    for (const part of line.split(BREAK)) if (part.trim()) out.push({ type: "para", text: part.trim() });
  }
  return out;
}

const lines = (cell) => String(cell || "").split(BREAK).map((l) => l.trim()).filter(Boolean);
const Cell = ({ value }) => lines(value).map((l, i) => <span key={i} className="block">{inline(l)}</span>);

/** A table fits the panel as a table when it is narrow and its cells are short. */
export const fits = ({ head, rows }) => head.length <= 3 && rows.every((r) => r.every((c) => lines(c).length <= 1 && c.replace(/[*`]/g, "").length <= 26));

const tray = "shrink-0 overflow-hidden rounded-card border border-edge bg-surface p-[3px]";
const panel = "rounded-control bg-panel shadow-panel";

function Table({ table }) {
  const { head, rows } = table;
  if (fits(table)) {
    return (
      <div className={tray}>
        <div className="grid px-3 py-1.5 text-xs font-medium-plus text-muted" style={{ gridTemplateColumns: `repeat(${head.length}, minmax(0, 1fr))` }}>
          {head.map((h, i) => <span key={i} className="pr-2">{inline(h)}</span>)}
        </div>
        <div className={cn(panel, "divide-y divide-line")}>
          {rows.map((row, r) => (
            <div key={r} className="grid px-3 py-2 text-ui-sm text-fg" style={{ gridTemplateColumns: `repeat(${head.length}, minmax(0, 1fr))` }}>
              {head.map((_, i) => <span key={i} className="min-w-0 pr-2 break-words"><Cell value={row[i]} /></span>)}
            </div>
          ))}
        </div>
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-2">
      {rows.map((row, r) => (
        <div key={r} className={tray}>
          <div className="flex items-baseline gap-2 px-3 py-1.5">
            <span className="text-xs text-faint">{inline(head[0])}</span>
            <span className="min-w-0 text-ui-sm font-semibold break-words text-fg"><Cell value={row[0]} /></span>
          </div>
          <dl className={cn(panel, "m-0 divide-y divide-line")}>
            {head.slice(1).map((name, i) => (
              <div key={i} className="px-3 py-2">
                {head.length > 2 && <dt className="mb-0.5 text-xs text-faint">{inline(name)}</dt>}
                <dd className="m-0 flex flex-col gap-1.5 text-ui-sm leading-[1.5] break-words text-fg/90"><Cell value={row[i + 1]} /></dd>
              </div>
            ))}
          </dl>
        </div>
      ))}
    </div>
  );
}

const LANGUAGES = { typescript: "ts", javascript: "js", shell: "bash" };

function CodeBlock({ language, text }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => { if (await copyToClipboard(text)) { setCopied(true); window.setTimeout(() => setCopied(false), 1500); } };
  return (
    <div className="group/code relative">
      <pre className="m-0 overflow-x-auto rounded-control border border-line bg-sunken px-3 py-2.5 font-mono text-xs leading-relaxed text-fg"><code>{highlight(LANGUAGES[language] || language, text)}</code></pre>
      <Button size="sm" className="absolute top-1.5 right-1.5 opacity-0 group-hover/code:opacity-100 focus-visible:opacity-100" onClick={copy}>{copied ? "Copied" : "Copy"}</Button>
    </div>
  );
}

export function Reply({ text }) {
  return (
    <div className="flex min-w-0 flex-col gap-2.5 text-ui leading-[1.6] text-fg/90">
      {blocks(text).map((block, i) => {
        if (block.type === "heading") return <p key={i} className="m-0 mt-1 text-body font-semibold text-fg first:mt-0">{inline(block.text)}</p>;
        if (block.type === "table") return <Table key={i} table={block} />;
        if (block.type === "code") return <CodeBlock key={i} {...block} />;
        if (block.type === "list") {
          return (
            <ul key={i} className="m-0 flex list-none flex-col gap-1 p-0">
              {block.items.map((item, j) => (
                <li key={j} className={cn("flex gap-2", item.depth && "pl-5")}>
                  <span aria-hidden="true" className={cn("shrink-0 text-faint", item.mark ? "tabular-nums" : "mt-[0.62em] size-1 rounded-full bg-faint")}>{item.mark}</span>
                  <span className="min-w-0 break-words">{inline(item.text)}</span>
                </li>
              ))}
            </ul>
          );
        }
        return <p key={i} className="m-0 break-words">{inline(block.text)}</p>;
      })}
    </div>
  );
}
