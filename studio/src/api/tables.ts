import { queryOptions } from "@tanstack/react-query";
import { get, patch, post, remove, part, type Page, type Query } from "./http";
import type { Condition } from "@/lib/policy";

export type Column = { name: string; type: string; nullable: boolean; default: string | null; generated: boolean; unique: boolean; comment: string | null };
export type Link = { column: string; table: string; to: string };
export const OPERATIONS = ["list", "get", "create", "update", "delete"] as const;
export type Operation = (typeof OPERATIONS)[number];
export type TableSettings = { operations: Partial<Record<Operation, Condition>>; owner_field: string | null; events: boolean; search: string[]; hidden: string[]; readonly: string[] };
export type Table = { name: string; columns: Column[]; primary_key: string | null; links: Link[]; rows: number; bytes: number; exposed: boolean; settings: TableSettings };
export type Index = { name: string; columns: string[]; unique: boolean; bytes?: number };
export type NewColumn = { name: string; type: string; nullable: boolean; default?: string | null; unique: boolean; references?: { table: string; column: string; on_delete: string } | null };
export type Row = Record<string, unknown>;

const at = (table: string) => `/rest/v1/manage/tables/${part(table)}`;
export const tables = queryOptions({ queryKey: ["tables"], queryFn: () => get<{ data: Table[] }>("/rest/v1/manage/tables", { per_page: 200 }).then((answer) => answer.data) });
export const createTable = (body: { name: string; columns: NewColumn[]; settings?: Partial<TableSettings> }) => post<Table>("/rest/v1/manage/tables", body);
export const changeTable = (table: string, body: { rename?: string; settings?: Partial<TableSettings>; exposed?: boolean }) => patch<Table>(at(table), body);
export const dropTable = (table: string) => remove(at(table));
export const addColumn = (table: string, body: NewColumn) => post(`${at(table)}/columns`, body);
export const changeColumn = (table: string, column: string, body: Partial<NewColumn> & { rename?: string }) => patch(`${at(table)}/columns/${part(column)}`, body);
export const dropColumn = (table: string, column: string) => remove(`${at(table)}/columns/${part(column)}`);
export const indexes = (table: string) => queryOptions({ queryKey: ["indexes", table], queryFn: () => get<{ data: Index[] }>(`${at(table)}/indexes`).then((answer) => answer.data) });
export const addIndex = (table: string, body: { columns: string[]; unique: boolean }) => post(`${at(table)}/indexes`, body);
export const dropIndex = (table: string, index: string) => remove(`${at(table)}/indexes/${part(index)}`);

export const rows = (table: string, query: Query) => get<Page<Row>>(`/rest/v1/${part(table)}`, query);
export const createRow = (table: string, row: Row) => post<Row>(`/rest/v1/${part(table)}`, row);
export const changeRow = (table: string, id: unknown, row: Row) => patch<Row>(`/rest/v1/${part(table)}/${part(String(id))}`, row);
/** All of them, or none. */
export const deleteRows = (table: string, ids: unknown[]) => post("/rest/v1/batch", ids.map((id) => ({ method: "DELETE", table, id })));
export const openapi = queryOptions({ queryKey: ["openapi"], queryFn: () => get<Record<string, unknown>>("/rest/v1/manage/openapi"), staleTime: 60_000 });
export const typescript = () => get<string>("/rest/v1/manage/types");
