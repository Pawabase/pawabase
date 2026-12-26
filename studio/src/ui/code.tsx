import clsx from "clsx";
import { lazy, Suspense, useState, type ReactNode } from "react";
import type { EditorProps } from "./editor";
import { CopyButton } from "./layout";

const Editor = lazy(() => import("./editor"));
/** The code editor, fetched the first time a page needs one. */
export const CodeEditor = (props: EditorProps) => <Suspense fallback={<div className={clsx("bg-canvas", props.className)} />}><Editor {...props} /></Suspense>;

const TOKEN = /(\/\/[^\n]*|(?<=^|\s)#[^\n]*)|("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\]|\\.)*`)|\b(import|from|const|await|async|new|function|return|export|default|for|in|of|if|with|as|def|print|true|false|null|None|True|False)\b|\b(\d+(?:\.\d+)?)\b/gm;
function colour(code: string): ReactNode[] {
  const out: ReactNode[] = [];
  let at = 0;
  for (const found of code.matchAll(TOKEN)) {
    if (found.index > at) out.push(code.slice(at, found.index));
    out.push(<span key={found.index} className={found[1] ? "text-faint" : found[2] ? "text-ok" : found[3] ? "text-code-1" : "text-code-2"}>{found[0]}</span>);
    at = found.index + found[0].length;
  }
  out.push(code.slice(at));
  return out;
}
export function Code({ children, className, copy = true, plain }: { children: string; className?: string; copy?: boolean; plain?: boolean }) {
  return (
    <div className={clsx("group relative min-w-0 rounded-control border border-line bg-chrome", className)}>
      <pre className="max-h-[inherit] overflow-auto px-3.5 py-3 text-xs leading-[1.65]">{plain ? children : colour(children)}</pre>
      {copy && <div className="absolute top-1.5 right-1.5 rounded-chip bg-chrome"><CopyButton text={children} /></div>}
    </div>
  );
}
export function Snippets({ items }: { items: { name: string; code: string }[] }) {
  const [chosen, setChosen] = useState(() => { try { return localStorage.getItem("pb_language") ?? ""; } catch { return ""; } });
  const now = items.find((item) => item.name === chosen) ?? items[0]!;
  const choose = (name: string) => { setChosen(name); try { localStorage.setItem("pb_language", name); } catch { /* not kept */ } };
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <div className="flex gap-3">{items.map((item) => <button key={item.name} type="button" aria-pressed={item === now} onClick={() => choose(item.name)} className="text-ui font-medium text-faint hover:text-fg aria-pressed:text-fg">{item.name}</button>)}</div>
      <Code className="max-h-96">{now.code}</Code>
    </div>
  );
}
