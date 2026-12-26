/** Every request Studio makes goes through here: the token, one shape for errors, and refreshing. */
import { session, setSession, type Admin } from "./session";

export type Page<T> = { data: T[]; page: number; per_page: number; total: number | null };
export type Query = Record<string, string | number | boolean | null | undefined>;
export type Options = { query?: Query; body?: unknown; headers?: Record<string, string>; signal?: AbortSignal };
export type TokenAnswer = { access_token: string; expires_in: number; admin: Admin };

export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string, message: string, readonly details?: unknown) { super(message); }
}
export const PER_PAGE = 25;

export function keep(answer: TokenAnswer) {
  setSession({ token: answer.access_token, made: Date.now(), ends: Date.now() + answer.expires_in * 1000, admin: answer.admin });
}
export function address(path: string, query?: Query) {
  const params = new URLSearchParams();
  for (const [name, value] of Object.entries(query ?? {})) if (value !== undefined && value !== null && value !== "") params.set(name, String(value));
  const text = params.toString();
  return text ? `${path}?${text}` : path;
}
async function failure(response: Response): Promise<ApiError> {
  const body = (await response.json().catch(() => null)) as { error?: string; message?: string; details?: unknown } | null;
  return new ApiError(response.status, body?.error ?? "unknown", body?.message ?? `The server answered ${response.status}.`, body?.details);
}

let refreshing: Promise<void> | null = null;
/** Past half its life the token is swapped for a new one, by the next request that needs it. */
async function fresh(): Promise<string | null> {
  const now = session();
  if (!now) return null;
  if (now.ends <= Date.now()) { setSession(null); return null; }
  if (Date.now() - now.made > (now.ends - now.made) / 2) {
    refreshing ??= fetch("/auth/v1/studio/refresh", { method: "POST", headers: { authorization: `Bearer ${now.token}` } })
      .then(async (response) => { if (response.ok) keep((await response.json()) as TokenAnswer); else if (response.status === 401) setSession(null); }, () => undefined)
      .finally(() => { refreshing = null; });
    await refreshing;
  }
  return session()?.token ?? null;
}

/** A request whose answer is read by the caller: files, functions, streams. */
export async function send(method: string, path: string, { query, body, headers, signal }: Options = {}): Promise<Response> {
  const token = await fresh();
  const raw = body === undefined || body instanceof Blob || typeof body === "string";
  let response: Response;
  try {
    response = await fetch(address(path, query), {
      method, signal,
      headers: { ...(token ? { authorization: `Bearer ${token}` } : {}), ...(raw ? {} : { "content-type": "application/json" }), ...headers },
      body: raw ? (body as BodyInit | undefined) : JSON.stringify(body),
    });
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new ApiError(0, "unreachable", "The server cannot be reached.");
  }
  // the token stopped working, unless someone signed in again meanwhile
  if (response.status === 401 && token && session()?.token === token) setSession(null);
  return response;
}
async function call<T>(method: string, path: string, options?: Options): Promise<T> {
  const response = await send(method, path, options);
  if (!response.ok) throw await failure(response);
  if (response.status === 204) return undefined as T;
  const text = await response.text();
  if (!text) return undefined as T;
  return (response.headers.get("content-type")?.includes("json") ? JSON.parse(text) : text) as T;
}
export const get = <T>(path: string, query?: Query, signal?: AbortSignal) => call<T>("GET", path, { query, signal });
export const post = <T = void>(path: string, body: unknown = {}, query?: Query) => call<T>("POST", path, { body, query });
export const patch = <T = void>(path: string, body: unknown) => call<T>("PATCH", path, { body });
export const put = <T = void>(path: string, body: unknown = {}) => call<T>("PUT", path, { body });
export const remove = <T = void>(path: string) => call<T>("DELETE", path);
export const part = encodeURIComponent;
export { failure };
