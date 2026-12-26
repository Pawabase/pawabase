import { queryOptions } from "@tanstack/react-query";
import { get, patch, post, remove, part, PER_PAGE, type Page, type Query } from "./http";

export type Minute = { minute: string; count: number; errors: number; ms: number };
export type Overview = {
  version: string; database: { bytes: number; connections: number; tables: number }; users: number; functions: number;
  files: { count: number; bytes: number }; jobs: { waiting: number; running: number; failed_today: number }; requests: Minute[];
};
export type Log = { id: string; at: string; method: string; path: string; status: number; ms: number; ip: string | null; actor: string | null; error: string | null; service: string; request?: string; agent?: string | null };
/** `shown` is the whole key when it is publishable, else how it starts. */
export type Key = { id: string; name: string; kind: "publishable" | "secret"; shown: string; created_at: string; created_by: string | null };
export type AuditEntry = { id: string | number; at: string; actor: string | null; action: string; target: string; details: Record<string, unknown>; ip: string | null };
export type ProjectSettings = { public_url?: string; name?: string; allowed_origins?: string[]; [name: string]: unknown };

export const overview = queryOptions({ queryKey: ["overview"], queryFn: ({ signal }) => get<Overview>("/control/v1/overview", undefined, signal), refetchInterval: 30_000 });
export const logs = (query: Query) => get<{ data: Log[]; next: string | null }>("/control/v1/logs", query);
export const keys = queryOptions({ queryKey: ["keys"], queryFn: () => get<{ data: Key[] }>("/control/v1/keys").then((answer) => answer.data) });
export const makeKey = (body: { name: string; kind: Key["kind"] }) => post<Key & { key: string }>("/control/v1/keys", body);
export const removeKey = (id: string) => remove(`/control/v1/keys/${part(id)}`);
export const audit = (query: Query) => queryOptions({ queryKey: ["audit", query], queryFn: () => get<Page<AuditEntry>>("/control/v1/audit", { per_page: PER_PAGE, ...query }) });
export const settings = queryOptions({ queryKey: ["settings"], queryFn: () => get<ProjectSettings>("/control/v1/settings") });
export const saveSettings = (body: ProjectSettings) => patch<ProjectSettings>("/control/v1/settings", body);
