import clsx from "clsx";
import { Check, Copy, type LucideIcon } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { ApiError } from "@/api/http";
import { moment, when } from "@/lib/format";
import { Button, IconButton } from "./button";

/** A page: its name, its tabs, what can be done on it. `fill` gives the content the whole height. */
export function Page({ title, actions, tabs, children, fill, narrow }: { title: ReactNode; actions?: ReactNode; tabs?: ReactNode; children: ReactNode; fill?: boolean; narrow?: boolean }) {
  return (
    <div className="flex h-full min-w-0 flex-col">
      <header className="flex min-h-15 shrink-0 flex-wrap items-center gap-x-3 gap-y-2 px-6 pt-4 pb-3 max-sm:px-4">
        <h1 className="mr-auto min-w-0 truncate text-title">{title}</h1>{actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </header>
      {tabs}
      {fill ? children : <main className={clsx("flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-6 pt-2 pb-10 max-sm:px-4", tabs && "pt-4")}>{narrow ? <div className="flex w-full max-w-[720px] flex-col gap-4">{children}</div> : children}</main>}
    </div>
  );
}
export function Tabs<T extends string>({ value, onChange, tabs }: { value: T; onChange: (value: T) => void; tabs: { value: T; label: string }[] }) {
  return (
    <div role="tablist" className="flex shrink-0 gap-1 overflow-x-auto border-b border-line px-4 [scrollbar-width:none] max-sm:px-2">
      {tabs.map((tab) => (
        <button key={tab.value} type="button" role="tab" aria-selected={tab.value === value} onClick={() => onChange(tab.value)} className="relative h-9 shrink-0 px-2 text-ui font-medium text-faint hover:text-fg aria-selected:text-fg aria-selected:after:absolute aria-selected:after:inset-x-2 aria-selected:after:bottom-0 aria-selected:after:h-0.5 aria-selected:after:bg-fg">{tab.label}</button>
      ))}
    </div>
  );
}
export const Toolbar = ({ children }: { children: ReactNode }) => <div className="flex flex-wrap items-center gap-2">{children}</div>;
export function Card({ title, actions, children, flush, footer, className }: { title?: ReactNode; actions?: ReactNode; children?: ReactNode; flush?: boolean; footer?: ReactNode; className?: string }) {
  return (
    <section className={clsx("min-w-0 shrink-0 overflow-hidden rounded-card border border-line", className)}>
      {(title || actions) && <header className={clsx("flex min-h-12 flex-wrap items-center gap-2 px-4 py-2", (flush || !children) ? children && "border-b border-line" : "-mb-2")}><h2 className="mr-auto text-body">{title}</h2>{actions}</header>}
      {children && <div className={flush ? "" : "flex flex-col gap-4 p-4"}>{children}</div>}
      {footer && <footer className="flex items-center justify-end gap-2 border-t border-line bg-chrome px-4 py-2.5">{footer}</footer>}
    </section>
  );
}
export function Empty({ icon: Icon, title, text, children }: { icon?: LucideIcon; title: string; text?: ReactNode; children?: ReactNode }) {
  return (
    <div className="flex flex-1 flex-col items-center justify-center gap-1 px-6 py-14 text-center">
      {Icon && <Icon size={22} strokeWidth={1.5} className="mb-2 text-faint" />}
      <p className="text-body font-medium">{title}</p>{text && <p className="max-w-sm text-ui text-faint">{text}</p>}{children && <div className="mt-3 flex gap-2">{children}</div>}
    </div>
  );
}
export function ErrorNote({ error, retry }: { error: unknown; retry?: () => void }) {
  return (
    <div role="alert" className="flex items-center gap-3 rounded-control bg-danger/[0.08] px-3.5 py-2.5 text-ui text-danger">
      <span className="min-w-0 flex-1 break-words">{error instanceof ApiError || error instanceof Error ? error.message : "Something went wrong."}</span>{retry && <Button small onClick={retry}>Try again</Button>}
    </div>
  );
}
export function Loading({ rows = 6 }: { rows?: number }) {
  return <div aria-busy="true" aria-label="Loading" className="flex animate-fade flex-col gap-3 p-4">{Array.from({ length: rows }, (_, i) => <div key={i} className="h-4 animate-pulse rounded-chip bg-fg/[0.06]" style={{ width: `${92 - ((i * 17) % 40)}%` }} />)}</div>;
}
export type Tone = "ok" | "warn" | "danger" | "info" | "quiet";
const DOT: Record<Tone, string> = { ok: "bg-ok", warn: "bg-warn", danger: "bg-danger", info: "bg-info", quiet: "bg-faint/50" };
/** A state in a word, with a dot in the colour that means it. */
export const State = ({ tone, children }: { tone: Tone; children: ReactNode }) => <span className="inline-flex items-center gap-2 whitespace-nowrap"><span className={clsx("size-1.5 shrink-0 rounded-full", DOT[tone])} />{children}</span>;
export const Time = ({ at }: { at: string | null | undefined }) => (at ? <time dateTime={at} title={moment(at)} className="whitespace-nowrap">{when(at)}</time> : <span className="text-faint">–</span>);

export function useCopied(): [boolean, (text: string) => void] {
  const [copied, setCopied] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  return [copied, (text) => { void navigator.clipboard.writeText(text).then(() => { setCopied(true); clearTimeout(timer.current); timer.current = setTimeout(() => setCopied(false), 1500); }, () => undefined); }];
}
export function CopyButton({ text, label = "Copy" }: { text: string; label?: string }) {
  const [copied, copy] = useCopied();
  return <IconButton small icon={copied ? Check : Copy} label={copied ? "Copied" : label} onClick={() => copy(text)} />;
}
export function Copyable({ text, shown }: { text: string; shown?: ReactNode }) {
  return <div className="flex h-control min-w-0 items-center gap-1 rounded-control border border-line bg-chrome pr-0.5 pl-2.5"><code className="min-w-0 flex-1 truncate text-xs">{shown ?? text}</code><CopyButton text={text} /></div>;
}
/** Names and values, one under the other. */
export function Facts({ items }: { items: [string, ReactNode][] }) {
  return <dl className="grid grid-cols-[minmax(96px,auto)_minmax(0,1fr)] gap-x-6 gap-y-2.5 text-ui">{items.map(([name, value]) => <div key={name} className="contents"><dt className="text-faint">{name}</dt><dd className="min-w-0 break-words">{value ?? "–"}</dd></div>)}</dl>;
}
