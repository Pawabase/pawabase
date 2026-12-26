import { queryOptions } from "@tanstack/react-query";
import { get, patch, post, put, remove, part, PER_PAGE, type Page, type Query } from "./http";

/** Who may call it: a word, or the roles that may. */
export type Access = "public" | "key" | "signed_in" | string[];
export type Fn = { name: string; description: string; access: Access; admin: boolean; sql: boolean; timeout: number; source?: string; version: number; updated_at: string; runs_today?: number; failed_today?: number };
export type Version = { version: number; created_at: string; created_by: string | null; size?: number; live?: boolean };
export type Problem = { line?: number; column?: number; message: string };
export type Checked = { ok: boolean; errors: Problem[]; packages: string[]; size: number };
export type LogLine = { level: string; message: string; at?: string };
export type Tried = { status: number; headers: Record<string, string>; body: unknown; logs: LogLine[]; error?: string | null; ms: number };
export type Trigger = { id: string; function?: string; kind: "event" | "schedule"; event?: string; cron?: string | null; every?: string | null; timezone?: string; enabled: boolean; next_at?: string | null; last_run?: { id: string; state: RunState; at: string } | null };
export type RunState = "waiting" | "running" | "done" | "failed" | "cancelled";
export type Run = { id: string; kind: string; target: string; state: RunState; started_by: string; attempts: number; max_attempts: number; duration_ms: number | null; error: string | null; created_at: string; due_at?: string; started_at?: string | null; finished_at?: string | null };
export type RunDetail = Run & { payload: unknown; result: unknown; logs: LogLine[] | null };
export type Stats = { waiting: number; running: number; failed_today: number; done_today: number };

const at = "/functions/v1/manage";
const one = (name: string) => `${at}/functions/${part(name)}`;
export const functions = (query: Query = {}) => queryOptions({ queryKey: ["functions", query], queryFn: () => get<Page<Fn>>(`${at}/functions`, { per_page: PER_PAGE, ...query }) });
export const fn = (name: string) => queryOptions({ queryKey: ["function", name], queryFn: () => get<Fn>(one(name)) });
export const createFunction = (body: Partial<Fn> & { name: string; source: string }) => post<Fn>(`${at}/functions`, body);
export const changeFunction = (name: string, body: Partial<Fn>) => patch<Fn>(one(name), body);
export const deleteFunction = (name: string) => remove(one(name));
export const versions = (name: string) => queryOptions({ queryKey: ["function", name, "versions"], queryFn: () => get<{ data: Version[] }>(`${one(name)}/versions`, { per_page: 100 }).then((answer) => answer.data) });
export const restoreVersion = (name: string, version: number) => post(`${one(name)}/versions/${version}/restore`);
export const checkSource = (source: string) => post<Checked>(`${at}/functions/check`, { source });
export const tryFunction = (name: string, body: { method: string; path: string; headers: Record<string, string>; body: unknown; as_user?: string; source?: string }) => post<Tried>(`${one(name)}/try`, body);
export const triggers = (name: string) => queryOptions({ queryKey: ["function", name, "triggers"], queryFn: () => get<{ data: Trigger[] }>(`${one(name)}/triggers`, { per_page: 100 }).then((answer) => answer.data) });
export const addTrigger = (name: string, body: Partial<Trigger>) => post(`${one(name)}/triggers`, body);
export const changeTrigger = (name: string, id: string, body: Partial<Trigger>) => patch(`${one(name)}/triggers/${part(id)}`, body);
export const removeTrigger = (name: string, id: string) => remove(`${one(name)}/triggers/${part(id)}`);
export const runTrigger = (name: string, id: string) => post(`${one(name)}/triggers/${part(id)}/run`);
export const schedules = queryOptions({ queryKey: ["schedules"], queryFn: () => get<{ data: Trigger[] }>(`${at}/schedules`, { per_page: 200 }).then((answer) => answer.data) });
export const values = queryOptions({ queryKey: ["values"], queryFn: () => get<{ data: { name: string; updated_at?: string }[] }>(`${at}/values`, { per_page: 200 }).then((answer) => answer.data) });
export const setValue = (name: string, value: string) => put(`${at}/values`, { [name]: value });
export const removeValue = (name: string) => remove(`${at}/values/${part(name)}`);

export const runs = (query: Query, live = true) => queryOptions({ queryKey: ["runs", query], queryFn: ({ signal }) => get<Page<Run>>(`${at}/runs`, { per_page: PER_PAGE, ...query }, signal), refetchInterval: live ? 10_000 : false });
export const run = (id: string) => queryOptions({ queryKey: ["run", id], queryFn: () => get<RunDetail>(`${at}/runs/${part(id)}`), refetchInterval: (query) => (query.state.data && ["waiting", "running"].includes(query.state.data.state) ? 3_000 : false) });
export const replayRun = (id: string) => post<{ id: string }>(`${at}/runs/${part(id)}/replay`);
export const cancelRun = (id: string) => post(`${at}/runs/${part(id)}/cancel`);
export const replayFailed = (body: { function?: string; since?: string }) => post<{ count: number }>(`${at}/runs/replay-failed`, body);
export const stats = queryOptions({ queryKey: ["job-stats"], queryFn: () => get<Stats>(`${at}/stats`), refetchInterval: 15_000 });
