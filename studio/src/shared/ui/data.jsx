import { Fragment, useEffect, useId, useMemo, useRef, useState } from "react";
import { Icon } from "@/shared/components/icons";
import { buildCsv, countOf, filterOptions, filterRows, sortRows, sortable } from "@/shared/lib/tableData";
import { cn } from "@/shared/ui/cn";
import { highlight } from "@/shared/ui/code";
import { dateText, kindOf as detailKind, labelOf, orderedEntries, unitOf } from "@/shared/ui/details";
import { Button, SearchInput, Select } from "@/shared/ui/controls";
import { MenuEntry, MenuList, Popover, useToast } from "@/shared/ui/overlays";
import { Empty, EmptyState, ErrorNote, Skeleton } from "@/shared/ui/surfaces";

/* ── table ────────────────────────────────────────────────────────────────────────────────────────────────────────── */

/** The cells every table shares, for pages that draw their own <table>. */
export const th = "h-9 border-b border-line bg-transparent px-4 text-left align-middle text-ui-sm font-medium whitespace-nowrap text-muted max-phone:px-3";
// On a phone a table scrolls sideways: each cell stays on one line (cut short with an ellipsis past 260px) instead of
// folding a description or an id into a tall, narrow column.
export const td = "h-11 border-b border-line px-4 py-1.5 align-middle text-ui tabular-nums text-fg max-phone:max-w-[260px] max-phone:truncate max-phone:px-3";
export const tr = "transition-colors duration-150 hover:[&>td]:bg-hover";
/** A table's rows fade in, the first screenful one after another. */
export const rowEnter = "animate-fade [&:nth-child(n+2)]:[animation-delay:20ms] [&:nth-child(n+4)]:[animation-delay:45ms] [&:nth-child(n+7)]:[animation-delay:70ms] [&:nth-child(n+11)]:[animation-delay:90ms]";
/** A bordered, rounded container for a list that runs edge to edge (`bleed`). */
export const tableFrame = "overflow-hidden rounded-lg border border-line bg-surface [&_tbody_tr:last-child>td]:border-b-0";
/** Download *rows* as a CSV file named after *name* and today's date; a column's `csv(row)` overrides its cell. */
export function downloadCsv(name, columns, rows) {
  const url = URL.createObjectURL(new Blob([buildCsv(columns, rows)], { type: "text/csv;charset=utf-8" }));
  const link = Object.assign(document.createElement("a"), { href: url, download: `${name}-${new Date().toISOString().slice(0, 10)}.csv` });
  document.body.append(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

function downloadText(filename, text, type) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const link = Object.assign(document.createElement("a"), { href: url, download: filename });
  document.body.append(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

const EXPORT_FORMATS = [
  ["csv", "CSV", "For spreadsheets: the columns as shown"],
  ["json", "JSON", "Every field of every row, for code"],
];

/**
 * Export, opening a menu of formats. It belongs at the top of a list, with the list's other actions, never in its footer.
 * Give `columns` and `rows` and it downloads them itself (CSV from the columns, JSON from the rows); or give `onExport(format)` when
 * the rows have to be fetched first.
 */
export function ExportMenu({ name, columns, rows, onExport, busy = false, size = "md", label = "Export", className }) {
  const toast = useToast();
  const empty = !onExport && !rows?.length;
  const run = (format) => {
    if (onExport) return onExport(format);
    const day = new Date().toISOString().slice(0, 10);
    if (format === "csv") downloadCsv(name, columns, rows);
    else downloadText(`${name}-${day}.json`, JSON.stringify(rows, null, 2), "application/json");
    toast(`Exported ${rows.length.toLocaleString()} ${rows.length === 1 ? "row" : "rows"} as ${format.toUpperCase()}`);
  };
  return (
    <Popover
      label="Export"
      width={300}
      align="end"
      trigger={(props) => (
        <Button size={size} className={className} disabled={busy || empty} title={empty ? "Nothing to export" : undefined} {...props}>
          {busy ? "Exporting…" : label}<Icon name="chevronDown" size={13} className="text-faint" />
        </Button>
      )}
    >
      {({ close }) => (
        <MenuList className="pt-1.5">
          {EXPORT_FORMATS.map(([format, title, sub]) => (
            <MenuEntry key={format} icon="document" title={title} sub={sub} onClick={() => { close(false); run(format); }} />
          ))}
        </MenuList>
      )}
    </Popover>
  );
}

/** The older name. */
export const ExportButton = ExportMenu;

/** Column headers read as sentence case, whatever the page passed ("created_at" → "Created at"). */
function headerLabel(label) {
  if (typeof label !== "string" || !label) return label;
  const text = label.replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Which way a column is sorted. Shown only on the sorted column, and faintly on the one under the pointer. */
function SortMark({ direction }) {
  return <Icon name={direction === "desc" ? "chevronDown" : "chevronUp"} size={12} className={cn("shrink-0", direction ? "text-fg" : "text-faint opacity-0 group-hover/sort:opacity-100 group-focus-visible/sort:opacity-100")} />;
}

/** The line of filters over a list: search, a menu for each thing worth narrowing by, then the list's own buttons on the right. */
function ListBar({ noun, query, onQuery, filters, rows, picked, onPick, tools, actions, inset }) {
  const narrowed = query || Object.values(picked).some(Boolean);
  return (
    <div className={cn("flex flex-wrap items-center gap-2", inset && "border-b border-line px-4 py-2.5")}>
      <SearchInput className="w-[min(280px,100%)]" value={query} onChange={(e) => onQuery(e.target.value)} placeholder={`Search ${noun}`} aria-label={`Search ${noun}`} />
      {filters.map((filter, i) => {
        const options = filterOptions(filter, rows);
        return (
          <div key={filter.any} className="w-[150px]">
            <Select aria-label={filter.any} menuWidth={200} value={picked[i] || ""} onChange={(e) => onPick(i, e.target.value)}>
              <option value="">{filter.any}</option>{options.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </Select>
          </div>
        );
      })}
      {tools}
      {narrowed && <Button size="sm" variant="ghost" onClick={() => onQuery("", true)}>Clear</Button>}
      {actions && <div className="ml-auto flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

const NO_FILTERS = [];

/**
 * Rows a page at a time (Previous / Next), never every row at once. Headers sort (ascending, descending, off) for columns with a `key`
 * and no `render`, or a `sort(row)` function. `framed` puts it in its own bordered container, for a page's main list; otherwise it
 * fills the Card it is in.
 *
 * `search="functions"` (what the rows are, in the plural) puts the filters over it: a search box, a menu per `filters` entry
 * (`{ any: "Any status", of: (row) => value or values, options? }`), `tools` (filters the server applies) and `actions` on the right.
 * They stay when the list is empty. `text(row)` narrows what the search looks through. `state` (a useApi result) shows loading and
 * errors under the filters. `empty` is a line, or an <EmptyState>.
 *
 * `groups` puts the rows under headings: `{ of: (row) => key, options: [[key, heading]] }`, in the order of `options`.
 *
 * `exportAs="users"` adds an export; a column's `csv(row)` overrides its cell, `align: "right"` right-aligns it and `width` gives its
 * cells a class.
 */
export function Table({ columns, rows, state, onRowClick, empty = "Nothing here yet.", framed, bleed, pageSize = 25, exportAs, search, filters = NO_FILTERS, text, tools, actions, groups, className }) {
  const [page, setPage] = useState(0);
  const [order, setOrder] = useState(null); // { label, direction }
  const [query, setQuery] = useState("");
  const [picked, setPicked] = useState({});
  const frame = framed || bleed;
  const all = rows || [];
  const matching = search ? filterRows(all, { query, text, filters, picked }) : all;
  const clear = () => { setQuery(""); setPicked({}); setPage(0); };
  const bar = search && (
    <ListBar
      noun={search} query={query} filters={filters} rows={all} picked={picked} tools={tools} actions={actions} inset={!frame}
      onQuery={(value, everything) => (everything ? clear() : (setQuery(value), setPage(0)))}
      onPick={(i, value) => { setPicked((now) => ({ ...now, [i]: value })); setPage(0); }}
    />
  );
  const around = (body) => (bar ? <div className={cn("flex min-w-0 flex-col", frame && "gap-3", className)}>{bar}{body}</div> : body);
  const own = bar ? undefined : className;
  if (state?.error) return around(<div className={cn(!frame && "p-4", own)}><ErrorNote error={state.error} /></div>);
  if (state?.loading && !state.data) return around(<Skeleton className={own} />);
  if (all.length === 0) {
    if (typeof empty !== "string") return around(<div className={own}>{empty}</div>);
    return around(frame ? <EmptyState className={own}>{empty}</EmptyState> : <Empty className={own}>{empty}</Empty>);
  }
  if (matching.length === 0) return around(<div className={cn(frame && tableFrame)}><Empty>No {search} match. <Button size="sm" variant="ghost" onClick={clear}>Clear filters</Button></Empty></div>);
  const column = order && columns.find((c) => (c.key || c.label) === order.label);
  let sorted = column ? sortRows(matching, column, order.direction) : matching;
  if (groups) {
    const place = Object.fromEntries(groups.options.map(([key], i) => [key, i]));
    sorted = sorted.toSorted((a, b) => place[groups.of(a)] - place[groups.of(b)]);
  }
  const pages = Math.ceil(sorted.length / pageSize);
  const current = Math.min(page, pages - 1);
  const shown = sorted.slice(current * pageSize, (current + 1) * pageSize);
  const from = current * pageSize + 1;
  const to = current * pageSize + shown.length;
  const cycle = (c) => {
    const id = c.key || c.label;
    setPage(0);
    setOrder((o) => (!o || o.label !== id ? { label: id, direction: "asc" } : o.direction === "asc" ? { label: id, direction: "desc" } : null));
  };
  const total = search ? countOf(sorted.length, search) : sorted.length.toLocaleString();
  return around(
    <div className={cn("flex min-w-0 flex-col", frame && tableFrame, own)}>
      {exportAs && (
        <div className="flex items-center justify-between gap-3 border-b border-line px-4 py-2 text-ui-sm text-muted">
          <span className="tabular-nums">{countOf(sorted.length, "rows")}</span>
          <ExportMenu size="sm" name={exportAs} columns={columns} rows={sorted} />
        </div>
      )}
      <div className="overflow-auto">
        <table className="w-full border-separate border-spacing-0">
          <thead>
            <tr>
              {columns.map((c) => {
                const id = c.key || c.label;
                const on = order?.label === id;
                return sortable(c) ? (
                  <th key={id} aria-sort={on ? (order.direction === "asc" ? "ascending" : "descending") : "none"} className={cn(th, "p-0 max-phone:p-0")}>
                    <button type="button" onClick={() => cycle(c)} title={`Sort by ${c.label}`} className={cn("group/sort inline-flex h-9 w-full cursor-pointer items-center gap-1 border-0 bg-transparent px-4 text-left font-medium text-inherit hover:text-fg max-phone:px-3", c.align === "right" && "justify-end text-right")}>
                      {headerLabel(c.label)}<SortMark direction={on ? order.direction : null} />
                    </button>
                  </th>
                ) : <th key={id} className={cn(th, c.align === "right" && "text-right")}>{headerLabel(c.label)}</th>;
              })}
            </tr>
          </thead>
          <tbody>
            {shown.map((row, i) => (
              <Fragment key={row.id ?? row.name ?? i}>
              {groups && (i === 0 || groups.of(row) !== groups.of(shown[i - 1])) && (
                <tr>
                  <th colSpan={columns.length} scope="colgroup" className="border-b border-line bg-sunken px-4 py-2 text-left text-ui-sm font-medium-plus text-fg max-phone:px-3">
                    {groups.options.find(([key]) => key === groups.of(row))[1]}<span className="ml-2 font-normal text-faint tabular-nums">{sorted.filter((one) => groups.of(one) === groups.of(row)).length}</span>
                  </th>
                </tr>
              )}
              <tr
                className={cn(tr, rowEnter, onRowClick && "cursor-pointer focus-visible:-outline-offset-2")}
                onClick={onRowClick ? () => onRowClick(row) : undefined}
                tabIndex={onRowClick ? 0 : undefined}
                onKeyDown={onRowClick ? (e) => { if (e.key === "Enter" && e.target === e.currentTarget) onRowClick(row); } : undefined}
              >
                {columns.map((c) => (
                  <td key={c.key || c.label} className={cn(td, c.align === "right" && "text-right", c.width)}>{c.render ? c.render(row) : formatCell(row[c.key])}</td>
                ))}
              </tr>
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
      {(pages > 1 || search) && (
        <div className="flex min-h-9 flex-wrap items-center justify-between gap-3 border-t border-line px-4 py-1.5 text-ui-sm text-muted">
          <span className="tabular-nums">{pages > 1 ? `${from}–${to} of ${total}` : total}</span>
          {pages > 1 && (
            <div className="flex items-center gap-2">
              <Button size="sm" disabled={current === 0} onClick={() => setPage(current - 1)}>Previous</Button>
              <Button size="sm" disabled={current >= pages - 1} onClick={() => setPage(current + 1)}>Next</Button>
            </div>
          )}
        </div>
      )}
    </div>,
  );
}

export function formatCell(value) {
  if (value === null || value === undefined || value === "") return <span className="text-faint">—</span>;
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "object") return <code>{truncate(JSON.stringify(value), 80)}</code>;
  return String(value);
}

export function truncate(text, n) {
  return text.length > n ? text.slice(0, n - 1) + "…" : text;
}

/** A time as people say it: "just now", "5m ago", "3h ago", then the date. */
export function when(iso) {
  if (!iso) return "—";
  const date = new Date(iso);
  const seconds = Math.round((Date.now() - date.getTime()) / 1000);
  if (Math.abs(seconds) < 60) return "just now";
  if (Math.abs(seconds) < 3600) return `${Math.round(seconds / 60)}m ago`;
  if (Math.abs(seconds) < 86400) return `${Math.round(seconds / 3600)}h ago`;
  const year = date.getFullYear() === new Date().getFullYear() ? undefined : "numeric";
  return date.toLocaleString(undefined, { year, month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }).replace(/ /g, "\u00a0"); // one line in a table
}

/** A moment still to come, as "in 4 min"; one already past as "due now". */
export function until(iso) {
  if (!iso) return "—";
  const date = new Date(iso);
  const seconds = Math.round((date.getTime() - Date.now()) / 1000);
  if (seconds < 45) return "due now";
  if (seconds < 3600) return `in ${Math.max(1, Math.round(seconds / 60))} min`;
  if (seconds < 86400) return `in ${Math.round(seconds / 3600)} h`;
  return date.toLocaleString();
}

/* ── copying ──────────────────────────────────────────────────────────────────────────────────────────────────────── */

/** Copy text to the clipboard. The async API needs a secure context and a focused page; fall back to a hidden textarea so a copy
 *  button never silently does nothing. */
export async function copyToClipboard(text) {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch { /* fall through to the legacy path */ }
  const holder = document.activeElement?.closest?.("[role=dialog], dialog") || document.body;
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.cssText = "position:fixed;top:0;left:0;opacity:0;";
  holder.appendChild(area);
  const previous = document.activeElement;
  area.select();
  area.setSelectionRange(0, text.length);
  let ok = false;
  try { ok = document.execCommand("copy"); } catch { ok = false; }
  holder.removeChild(area);
  previous?.focus?.();
  return ok;
}

function useCopy(text) {
  const [copied, setCopied] = useState(false);
  const toast = useToast();
  const copy = async () => {
    if (await copyToClipboard(text)) {
      setCopied(true);
      setTimeout(() => setCopied(false), 1200);
    } else {
      toast("Could not copy. Select the text and copy it manually.", "error");
    }
  };
  return [copied, copy];
}

/** The copy button's icon: the check settles in once copied. */
function CopyIcon({ copied }) {
  return copied ? <Icon key="check" name="check" className="animate-settle text-ok" /> : <Icon key="copy" name="copy" />;
}

/** A value with a copy button after it. */
export function CopyText({ text, label, className }) {
  const [copied, copy] = useCopy(text);
  return (
    <span className={cn("inline-flex min-w-0 items-center gap-1.5", className)}>
      <code className="wrap-anywhere">{text}</code>
      <Button size="icon-sm" variant="ghost" onClick={copy} aria-label={label ? `Copy ${label}` : "Copy"} title={copied ? "Copied" : "Copy"}>
        <CopyIcon copied={copied} />
      </Button>
    </span>
  );
}

/** Code meant to be copied: it keeps its line breaks and scrolls sideways, with the copy button in its corner. ``language`` (``ts``, ``bash``, ``json``) colours it. */
export function CodeBlock({ code, label = "code", className, language }) {
  const [copied, copy] = useCopy(code);
  return (
    <div className={cn("relative rounded-control border border-line bg-sunken", className)}>
      <Button size="icon-sm" variant="ghost" className="absolute top-1.5 right-1.5" onClick={copy} aria-label={`Copy ${label}`} title={copied ? "Copied" : "Copy"}>
        <CopyIcon copied={copied} />
      </Button>
      <pre className="m-0 overflow-x-auto py-3.5 pr-12 pl-3.5 font-mono text-ui-sm leading-[1.65] whitespace-pre text-fg"><code>{language ? highlight(language, code) : code}</code></pre>
    </div>
  );
}

/** A value shown as formatted JSON. */
export function Json({ value, className }) {
  return <pre className={cn("max-h-[420px] overflow-auto rounded-control border border-line bg-sunken px-3.5 py-3 text-ui-sm", className)}>{JSON.stringify(value, null, 2)}</pre>;
}

/** How deep <Details> lays records out before it falls back to JSON for what is nested further. */
const DETAILS_DEPTH = 4;

function DetailValue({ name, value, depth }) {
  const kind = detailKind(value);
  if (kind === "empty") return <span className="text-faint">—</span>;
  if (kind === "yes-no") return <span>{value ? "Yes" : "No"}</span>;
  if (kind === "number") return <span className="tabular-nums">{Number(value).toLocaleString()}{unitOf(name) ? ` ${unitOf(name)}` : ""}</span>;
  if (kind === "date") return <span title={String(value)}>{dateText(value)} <span className="text-faint">· {when(value)}</span></span>;
  if (kind === "link") return <a href={value} target="_blank" rel="noreferrer" className="break-all text-fg underline decoration-line-strong underline-offset-2">{value}</a>;
  if (kind === "code") return <code className="font-mono text-ui-sm break-all text-fg">{value}</code>;
  if (kind === "text") return <span className="break-words">{String(value)}</span>;
  if (kind === "long") return <p className="m-0 max-h-60 overflow-auto rounded-control border border-line bg-sunken px-2.5 py-2 font-mono text-ui-sm leading-[1.55] whitespace-pre-wrap break-words text-fg">{value}</p>;
  if (kind === "list") return <span className="flex flex-wrap gap-1">{value.map((item, index) => <span key={index} className="rounded-chip border border-line px-1.5 py-px text-ui-sm text-fg">{item === null ? "—" : String(item)}</span>)}</span>;
  if (depth >= DETAILS_DEPTH) return <Json value={value} />;
  if (kind === "records") {
    return (
      <div className="flex flex-col gap-2">
        {value.map((item, index) => (
          <div key={index} className="rounded-control border border-line px-3 py-2">
            <div className="mb-1 text-2xs font-medium text-faint">{index + 1} of {value.length}</div>
            {item !== null && typeof item === "object" && !Array.isArray(item) ? <DetailRows record={item} depth={depth + 1} /> : <DetailValue name={name} value={item} depth={depth + 1} />}
          </div>
        ))}
      </div>
    );
  }
  return <div className="border-l border-line-strong pl-3"><DetailRows record={value} depth={depth + 1} /></div>;
}

function DetailRows({ record, depth = 0, hide }) {
  return (
    <dl className="m-0 grid grid-cols-[minmax(90px,max-content)_minmax(0,1fr)] gap-x-5 gap-y-2 text-ui max-phone:grid-cols-1 max-phone:gap-y-0.5">
      {orderedEntries(record, hide).map(([key, value]) => {
        const stacked = ["record", "records", "long"].includes(detailKind(value));
        return (
          <div key={key} className={cn("contents", stacked && "[&>dd]:col-span-2 [&>dt]:col-span-2 [&>dt]:mt-1")}>
            <dt className="text-ui-sm whitespace-nowrap text-muted max-phone:mt-1.5" title={key}>{labelOf(key)}</dt>
            <dd className="m-0 min-w-0 text-fg"><DetailValue name={key} value={value} depth={depth} /></dd>
          </div>
        );
      })}
    </dl>
  );
}

/**
 * A record laid out for reading instead of as JSON: a plain label for each field, dates in the reader's time, yes/no, lists as
 * chips, nested records indented. A small switch shows the raw JSON (with a copy button) for anyone who wants it. ``hide`` leaves
 * fields out of the readable view (the raw view always has everything). A value that is not a record is shown on its own.
 */
export function Details({ value, hide, className }) {
  const [raw, setRaw] = useState(false);
  const text = useMemo(() => JSON.stringify(value, null, 2), [value]);
  const [copied, copy] = useCopy(text || "");
  const record = value !== null && typeof value === "object" && !Array.isArray(value);
  if (detailKind(value) === "empty") return <p className={cn("m-0 text-ui-sm text-faint", className)}>Nothing here.</p>;
  return (
    <div className={cn("relative rounded-control border border-line px-3.5 py-3", className)}>
      <div className="float-right -mt-1 -mr-1.5 ml-3 flex items-center gap-0.5">
        <button type="button" aria-pressed={raw} onClick={() => setRaw(!raw)} title={raw ? "Show as fields" : "Show as JSON"} className="inline-flex h-6 cursor-pointer items-center gap-1 rounded-chip border-0 bg-transparent px-1.5 text-2xs text-faint transition-colors hover:bg-hover hover:text-fg aria-pressed:text-fg">
          <Icon name="code" size={12} />{raw ? "Fields" : "JSON"}
        </button>
        <button type="button" onClick={copy} aria-label="Copy as JSON" title={copied ? "Copied" : "Copy as JSON"} className="grid size-6 cursor-pointer place-items-center rounded-chip border-0 bg-transparent text-faint transition-colors hover:bg-hover hover:text-fg"><CopyIcon copied={copied} /></button>
      </div>
      {raw ? <pre className="m-0 max-h-[420px] overflow-auto font-mono text-ui-sm leading-[1.6] text-fg">{text}</pre> : record ? <DetailRows record={value} hide={hide} /> : <DetailValue name="" value={value} depth={0} />}
    </div>
  );
}

/** A value worth copying (an ID, a URL), truncated in a bordered chip with a copy button. */
export function IdChip({ value, label, title }) {
  const toast = useToast();
  if (!value) return null;
  const copy = async () => toast((await copyToClipboard(value)) ? `${label || "Value"} copied` : "Could not copy. Select it and copy by hand.", "ok");
  return (
    <span className="inline-flex h-control-sm max-w-[min(300px,100%)] items-center overflow-hidden rounded-control border border-line-strong text-xs" title={title || `${label ? `${label}: ` : ""}${value}`}>
      {label && <span className="inline-flex h-full items-center border-r border-line-strong px-2 font-medium whitespace-nowrap text-muted">{label}</span>}
      <code className="min-w-0 truncate px-2 text-xs text-fg">{value}</code>
      <button type="button" className="grid h-full w-7 shrink-0 place-items-center border-l border-line-strong text-muted transition-colors hover:bg-hover hover:text-fg" onClick={copy} aria-label={`Copy ${label || "value"}`}><Icon name="copy" size={13} /></button>
    </span>
  );
}

/**
 * A small trend under a figure, drawn in real pixels: a smooth line over a dotted area in the same colour, with a dot on the
 * latest value. With nothing to show it draws a faint flat line, so a quiet figure keeps its shape.
 */
export function Sparkline({ values = [], color = "var(--color-brand)", height = 40, className }) {
  const ref = useRef(null);
  const [width, setWidth] = useState(0);
  const id = useId().replace(/[^a-zA-Z0-9]/g, "");
  useEffect(() => {
    if (!ref.current) return undefined;
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, []);
  const points = values.map((v) => Number(v) || 0);
  const peak = Math.max(0, ...points);
  const quiet = points.length < 2 || peak === 0;
  const xy = quiet ? [] : points.map((v, i) => [(i / (points.length - 1)) * (width - 4) + 2, height - 2 - (v / peak) * (height - 8)]);
  let line = "";
  xy.forEach(([x, y], i) => {
    if (!i) line = `M${x},${y}`;
    else {
      const [x0, y0] = xy[i - 1];
      const mx = (x0 + x) / 2;
      line += ` C${mx},${y0} ${mx},${y} ${x},${y}`;
    }
  });
  const last = xy[xy.length - 1];
  return (
    <div ref={ref} className={cn("w-full", className)} style={{ height }} aria-hidden="true">
      {width > 0 && (
        <svg width={width} height={height} className="block overflow-visible">
          {quiet ? (
            <line x1="2" x2={width - 2} y1={height - 2} y2={height - 2} className="stroke-line-strong" strokeWidth="1.5" strokeDasharray="2 4" strokeLinecap="round" />
          ) : (
            <>
              <defs>
                <pattern id={id} width="4" height="4" patternUnits="userSpaceOnUse">
                  <circle cx="2" cy="2" r="0.85" style={{ fill: color }} fillOpacity="0.55" />
                </pattern>
              </defs>
              <path d={`${line} L${last[0]},${height} L${xy[0][0]},${height} Z`} fill={`url(#${id})`} />
              <path d={line} fill="none" style={{ stroke: color }} strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" />
              <circle cx={last[0]} cy={last[1]} r="2.75" className="fill-surface" style={{ stroke: color }} strokeWidth="1.75" />
            </>
          )}
        </svg>
      )}
    </div>
  );
}
