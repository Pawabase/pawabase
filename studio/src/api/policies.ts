import { queryOptions } from "@tanstack/react-query";
import { get, patch, post, remove, part } from "./http";
import type { Condition } from "@/lib/policy";
import type { Row } from "./tables";

/** `used_by` names what depends on it: `orders.list`, `files:avatars.read`. */
export type Policy = { name: string; condition: Condition; description: string; used_by: string[]; updated_at?: string };
export type PolicyCaller = { authenticated: boolean; user_id?: string; email?: string; roles?: string[]; org_id?: string; org_role?: string };
export type Tried = { allowed: boolean; sql?: string; params?: unknown[] };

export const policies = queryOptions({ queryKey: ["policies"], queryFn: () => get<{ data: Policy[] }>("/rest/v1/manage/policies", { per_page: 200 }).then((answer) => answer.data) });
export const createPolicy = (body: Pick<Policy, "name" | "condition" | "description">) => post("/rest/v1/manage/policies", body);
export const changePolicy = (name: string, body: Partial<Pick<Policy, "name" | "condition" | "description">>) => patch(`/rest/v1/manage/policies/${part(name)}`, body);
export const deletePolicy = (name: string) => remove(`/rest/v1/manage/policies/${part(name)}`);
export const tryPolicy = (body: { policy: Condition; table?: string; record?: Row; caller: PolicyCaller }) => post<Tried>("/rest/v1/manage/policies/try", body);
