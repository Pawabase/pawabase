import type { UseQueryResult } from "@tanstack/react-query";
import clsx from "clsx";
import { ChevronLeft, ChevronRight } from "lucide-react";
import type { ReactNode } from "react";
import { PER_PAGE, type Page } from "@/api/http";
import { count } from "@/lib/format";
import { useUrl } from "@/lib/url";
import { Button, IconButton } from "./button";
import { Empty, ErrorNote, Loading } from "./layout";

export type Col<T> = { head: string; cell: (row: T) => ReactNode; className?: string; right?: boolean };
type Props<T> = { columns: Col<T>[]; rows: T[]; id: (row: T) => string; onOpen?: (row: T) => void };

export function Table<T>({ columns, rows, id, onOpen }: Props<T>) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-separate border-spacing-0 text-ui">
        <thead><tr>{columns.map((column, i) => <th key={column.head || i} className={clsx("h-9 border-b border-line bg-chrome px-4 text-left font-medium whitespace-nowrap text-faint", column.right && "text-right")}>{column.head}</th>)}</tr></thead>
        <tbody>
          {rows.map((row) => (
            <tr
              key={id(row)} tabIndex={onOpen ? 0 : undefined} className={clsx("[&:last-child>td]:border-0", onOpen && "cursor-pointer hover:bg-hover focus-visible:bg-hover focus-visible:outline-none")}
              onClick={onOpen && ((event) => { if (!(event.target as Element).closest("button,a,input,label,[popover]") && !getSelection()?.toString()) onOpen(row); })}
              onKeyDown={onOpen && ((event) => { if (event.key === "Enter" && event.target === event.currentTarget) onOpen(row); })}
            >
              {columns.map((column, i) => <td key={column.head || i} className={clsx("h-11 max-w-90 truncate border-b border-line px-4 tabular-nums", column.right && "text-right", column.className)}>{column.cell(row)}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
export function Pager({ page, perPage = PER_PAGE, shown, total, onPage }: { page: number; perPage?: number; shown: number; total: number | null; onPage: (page: number) => void }) {
  const from = (page - 1) * perPage + 1;
  const more = total === null ? shown === perPage : from + shown - 1 < total;
  return (
    <div className="flex h-11 shrink-0 items-center justify-between gap-3 border-t border-line px-4 text-ui text-faint tabular-nums">
      <span>{shown === 0 ? "Nothing on this page" : `${count(from)}–${count(from + shown - 1)}${total === null ? "" : ` of ${count(total)}`}`}</span>
      <span className="flex gap-1"><IconButton small icon={ChevronLeft} label="Previous page" disabled={page <= 1} onClick={() => onPage(page - 1)} /><IconButton small icon={ChevronRight} label="Next page" disabled={!more} onClick={() => onPage(page + 1)} /></span>
    </div>
  );
}
/** A page's list: loading, errors, nothing yet, nothing found, rows, paging. `filtered` names the filters in the address. */
export function List<T>({ query, columns, id, onOpen, empty, filters = [], pageKey = "page" }: Omit<Props<T>, "rows"> & { query: UseQueryResult<Page<T>>; empty: ReactNode; filters?: string[]; pageKey?: string }) {
  const url = useUrl();
  const { data, error } = query;
  const filtered = filters.some((name) => url.get(name));
  return (
    <div className={clsx("shrink-0 overflow-hidden rounded-card border border-line transition-opacity", query.isPlaceholderData && "opacity-60")}>
      {error ? <div className="p-4"><ErrorNote error={error} retry={() => void query.refetch()} /></div>
        : !data ? <Loading />
        : data.data.length === 0 && url.page === 1 ? (filtered ? <Empty title="Nothing matches"><Button small onClick={() => url.set(Object.fromEntries(filters.map((name) => [name, null])))}>Clear filters</Button></Empty> : empty)
        : <><Table columns={columns} rows={data.data} id={id} onOpen={onOpen} /><Pager page={Number(url.get(pageKey)) || 1} perPage={data.per_page || PER_PAGE} shown={data.data.length} total={data.total} onPage={(page) => url.set({ [pageKey]: page > 1 ? page : null })} /></>}
    </div>
  );
}
/** A whole list already here, shown a page at a time. */
export function paged<T>(query: UseQueryResult<T[]>, page: number, match?: (row: T) => boolean): UseQueryResult<Page<T>> {
  const rows = query.data?.filter((row) => !match || match(row));
  return { ...query, data: rows && { data: rows.slice((page - 1) * PER_PAGE, page * PER_PAGE), page, per_page: PER_PAGE, total: rows.length } } as unknown as UseQueryResult<Page<T>>;
}
