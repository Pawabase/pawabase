import { queryOptions } from "@tanstack/react-query";
import { failure, get, patch, post, remove, send, part } from "./http";
import type { Condition } from "@/lib/policy";

export const FILE_ACTIONS = ["read", "write", "delete", "list"] as const;
export type FileAction = (typeof FILE_ACTIONS)[number];
export type Bucket = { name: string; public: boolean; policies: Partial<Record<FileAction, Condition>>; max_size: number | null; types: string[]; files?: number; bytes?: number };
export type FileEntry = { key: string; size: number; content_type: string; modified: string | number | null };
export type Listing = { files: FileEntry[]; prefixes: string[]; cursor: string };
export type FileStats = { count: number; bytes: number };

const path = (key: string) => key.split("/").map(part).join("/");
export const buckets = queryOptions({ queryKey: ["buckets"], queryFn: () => get<{ data: Bucket[] }>("/storage/v1/manage/buckets", { per_page: 200 }).then((answer) => answer.data) });
export const createBucket = (body: Bucket) => post("/storage/v1/manage/buckets", body);
export const changeBucket = (name: string, body: Partial<Bucket>) => patch(`/storage/v1/manage/buckets/${part(name)}`, body);
export const deleteBucket = (name: string) => remove(`/storage/v1/manage/buckets/${part(name)}?files=delete`);
export const listFiles = (bucket: string, prefix: string, cursor?: string) => get<Listing>(`/storage/v1/list/${part(bucket)}`, { prefix, cursor, limit: 100 });
export const upload = (bucket: string, key: string, file: File) => send("PUT", `/storage/v1/object/${part(bucket)}/${path(key)}`, { body: file, headers: { "content-type": file.type || "application/octet-stream" } }).then(async (response) => { if (!response.ok) throw await failure(response); });
export const download = (bucket: string, key: string) => send("GET", `/storage/v1/object/${part(bucket)}/${path(key)}`).then(async (response) => { if (!response.ok) throw await failure(response); return response.blob(); });
export const deleteFile = (bucket: string, key: string) => remove(`/storage/v1/object/${part(bucket)}/${path(key)}`);
export const signedLink = (bucket: string, key: string, seconds: number) => post<{ url: string; expires_at: number }>(`/storage/v1/sign/${part(bucket)}/${path(key)}`, { method: "GET", expires_in: seconds });
export const publicLink = (origin: string, bucket: string, key: string) => `${origin}/storage/v1/files/${part(bucket)}/${path(key)}`;
