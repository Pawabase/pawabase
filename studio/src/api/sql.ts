import { queryOptions } from "@tanstack/react-query";
import { get, post, remove, part } from "./http";

export type Result = { columns: { name: string; type?: string }[]; rows: unknown[][]; count: number; more?: boolean; ms: number };
export type SavedQuery = { id: string; name: string; sql: string; updated_at?: string };

/** Columns and rows are the same to us whether they come by name or by place. */
export async function runSql(sql: string, write = false): Promise<Result> {
  const answer = await post<{ columns: (string | { name: string; type?: string })[]; rows: (unknown[] | Record<string, unknown>)[]; count: number; more?: boolean; ms: number }>("/rest/v1/manage/sql", { sql, write });
  const columns = (answer.columns ?? []).map((column) => (typeof column === "string" ? { name: column } : column));
  return { ...answer, columns, rows: (answer.rows ?? []).map((row) => (Array.isArray(row) ? row : columns.map((column) => row[column.name]))) };
}
export const saved = queryOptions({ queryKey: ["saved-sql"], queryFn: () => get<{ data: SavedQuery[] }>("/rest/v1/manage/sql/saved").then((answer) => answer.data) });
export const saveQuery = (body: { id?: string; name: string; sql: string }) => post<SavedQuery>("/rest/v1/manage/sql/saved", body);
export const deleteQuery = (id: string) => remove(`/rest/v1/manage/sql/saved/${part(id)}`);
/** A name inside SQL. */
export const ident = (name: string) => `"${name.replaceAll('"', '""')}"`;
