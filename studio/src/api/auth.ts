import { queryOptions } from "@tanstack/react-query";
import { get, patch, post, put, remove, part, keep, PER_PAGE, type Page, type Query, type TokenAnswer } from "./http";

export type User = {
  id: string; email: string; name: string | null; roles: string[]; identities?: { provider: string }[]; has_password?: boolean; app_metadata: Record<string, unknown>; user_metadata: Record<string, unknown>;
  blocked: boolean; email_verified: boolean; mfa_enabled?: boolean; created_at: string; last_sign_in_at: string | null; avatar_url?: string | null;
};
export type UserSession = { id: string; method: string; aal: string; ip: string | null; user_agent: string | null; created_at: string; last_refreshed_at: string | null };
export type Role = { key: string; name: string; permissions: string[]; users?: number };
export type SignIn = { id?: string; user_id?: string | null; email?: string | null; kind: string; method: string; success: boolean; reason: string | null; ip: string | null; user_agent: string | null; at: string };
export type Org = { id: string; slug: string; name: string; suspended?: boolean; require_mfa?: boolean; max_members?: number | null; members?: number; people?: { user_id: string; email: string | null; name?: string | null; role: string; joined_at?: string }[]; created_at: string; app_metadata?: Record<string, unknown> };
export type Provider = { name: string; enabled: boolean; client_id: string | null; has_secret?: boolean; scopes: string[]; callback_url?: string; configured?: boolean } & ProviderOptions;
/** Microsoft's directory, Apple's ids, and whose accounts they are for any other OpenID Connect provider. */
export type ProviderOptions = { tenant?: string | null; team_id?: string | null; key_id?: string | null; issuer?: string | null };
export type Template = { name: string; subject: string; html: string; text: string; variables?: string[]; changed?: boolean };
export type AuthSettings = {
  signup_enabled: boolean;
  methods: { password: boolean; magic_link: boolean; email_code: boolean; passkeys: boolean; anonymous: boolean };
  password_policy: { min_length: number; upper: boolean; lower: boolean; digit: boolean; symbol: boolean };
  mfa: { enabled: boolean; email: boolean; required: boolean };
  /** `null` is: when the project can send email. */
  email_verification_required: boolean | null; email_ready?: boolean;
  access_token_seconds: number; session_days: number; site_url: string; redirect_urls: string[];
  hooks: { before_signup: string | null; before_token: string | null };
};
export type StudioAdmin = { id: string; email: string; created_at: string; last_sign_in_at: string | null };

export const studioState = queryOptions({ queryKey: ["studio-state"], queryFn: () => get<{ ready: boolean }>("/auth/v1/studio/state"), staleTime: Infinity });
export const signIn = (email: string, password: string) => post<TokenAnswer>("/auth/v1/studio/token", { email, password }).then(keep);
export const setUp = (code: string, email: string, password: string) => post<TokenAnswer | undefined>("/auth/v1/studio/first", { code, email, password }).then((answer) => (answer?.access_token ? keep(answer) : signIn(email, password)));
export const admins = queryOptions({ queryKey: ["admins"], queryFn: () => get<{ data: StudioAdmin[] }>("/auth/v1/manage/admins").then((answer) => answer.data) });
export const addAdmin = (body: { email: string; password: string }) => post("/auth/v1/manage/admins", body);
export const removeAdmin = (id: string) => remove(`/auth/v1/manage/admins/${part(id)}`);

export const users = (query: Query) => queryOptions({ queryKey: ["users", query], queryFn: ({ signal }) => get<Page<User>>("/auth/v1/manage/users", { per_page: PER_PAGE, ...query }, signal) });
export const user = (id: string) => queryOptions({ queryKey: ["user", id], queryFn: () => get<User>(`/auth/v1/manage/users/${part(id)}`) });
export const createUser = (body: { email: string; password?: string; name?: string; roles: string[]; email_verified: boolean }) => post<User>("/auth/v1/manage/users", body);
export const changeUser = (id: string, body: Partial<Pick<User, "email" | "roles" | "app_metadata" | "user_metadata" | "blocked" | "email_verified">> & { name?: string; password?: string }) => patch<User>(`/auth/v1/manage/users/${part(id)}`, body);
export const deleteUser = (id: string) => remove(`/auth/v1/manage/users/${part(id)}`);
export const removeMfa = (id: string) => remove(`/auth/v1/manage/users/${part(id)}/mfa`);
export const signOutUser = (id: string) => post(`/auth/v1/manage/users/${part(id)}/sign-out`);
export const userSessions = (id: string) => queryOptions({ queryKey: ["user", id, "sessions"], queryFn: () => get<{ data: UserSession[] }>(`/auth/v1/manage/users/${part(id)}/sessions`).then((answer) => answer.data) });
export const history = (query: Query) => queryOptions({ queryKey: ["sign-ins", query], queryFn: () => get<Page<SignIn>>("/auth/v1/manage/history", { per_page: PER_PAGE, ...query }) });

export const roles = queryOptions({ queryKey: ["roles"], queryFn: () => get<{ data: Role[] }>("/auth/v1/manage/roles", { per_page: 200 }).then((answer) => answer.data) });
export const createRole = (body: Role) => post("/auth/v1/manage/roles", body);
export const changeRole = (key: string, body: Partial<Role>) => patch(`/auth/v1/manage/roles/${part(key)}`, body);
export const deleteRole = (key: string) => remove(`/auth/v1/manage/roles/${part(key)}`);

export const orgs = (query: Query) => queryOptions({ queryKey: ["orgs", query], queryFn: () => get<Page<Org>>("/auth/v1/manage/orgs", { per_page: PER_PAGE, ...query }) });
export const org = (id: string) => queryOptions({ queryKey: ["org", id], queryFn: () => get<Org>(`/auth/v1/manage/orgs/${part(id)}`) });
export const changeOrg = (id: string, body: Partial<Org>) => patch(`/auth/v1/manage/orgs/${part(id)}`, body);
export const deleteOrg = (id: string) => remove(`/auth/v1/manage/orgs/${part(id)}`);

export const authSettings = queryOptions({ queryKey: ["auth-settings"], queryFn: () => get<AuthSettings>("/auth/v1/manage/settings") });
export const saveAuthSettings = (body: Partial<AuthSettings>) => patch<AuthSettings>("/auth/v1/manage/settings", body);
export const providers = queryOptions({ queryKey: ["providers"], queryFn: () => get<{ data: Provider[] }>("/auth/v1/manage/providers").then((answer) => answer.data) });
export const saveProvider = (name: string, body: { client_id: string; client_secret?: string; enabled: boolean; scopes: string[] } & ProviderOptions) => put(`/auth/v1/manage/providers/${part(name)}`, body);
export const templates = queryOptions({ queryKey: ["templates"], queryFn: () => get<{ data: Template[] }>("/auth/v1/manage/templates").then((answer) => answer.data) });
export const template = (name: string) => queryOptions({ queryKey: ["templates", name], queryFn: () => get<Template>(`/auth/v1/manage/templates/${part(name)}`) });
export const saveTemplate = (name: string, body: Pick<Template, "subject" | "html" | "text">) => put(`/auth/v1/manage/templates/${part(name)}`, body);
/** Back to the one it came with. */
export const resetTemplate = (name: string) => remove(`/auth/v1/manage/templates/${part(name)}`);
export const testEmail = (body: { to: string }) => post("/auth/v1/manage/email/test", body);
