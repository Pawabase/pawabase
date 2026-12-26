import { queryOptions } from "@tanstack/react-query";
import { failure, get, post, put, remove, send, part } from "./http";
import type { Condition } from "@/lib/policy";

/** `subscribe` and `publish` are policies; `false` is nobody without a secret key. For `presence` and `history`, `null` is whoever may subscribe. */
export type ChannelRule = { pattern: string; subscribe: Condition; publish: Condition; presence: Condition | null; history: Condition | null; keep: number; keep_seconds: number; description: string };
/** The channel a table's changes are told on, to those its own policies let read them. */
export const changesOf = (table: string) => `resource:${table}`;
export type RealtimeStats = { connections: number; channels: number; messages: number };
export type Frame = { type: string; id?: string; channel?: string; event?: string; payload?: unknown; from?: string | null; sent_at?: string; [name: string]: unknown };

const at = "/realtime/v1/manage";
export const rules = queryOptions({ queryKey: ["channels"], queryFn: () => get<{ data: ChannelRule[] }>(`${at}/channels`, { per_page: 200 }).then((answer) => answer.data) });
export const saveRule = ({ pattern, subscribe, publish, presence, history, keep, keep_seconds, description }: ChannelRule) => put(`${at}/channels/${part(pattern)}`, { subscribe, publish, presence, history, keep, keep_seconds, description });
export const deleteRule = (pattern: string) => remove(`${at}/channels/${part(pattern)}`);
export const realtimeStats = queryOptions({ queryKey: ["realtime-stats"], queryFn: () => get<RealtimeStats>(`${at}/stats`), refetchInterval: 15_000 });
export const publish = (body: { channel: string; event: string; payload: unknown }) => post("/realtime/v1/publish", body);

/** Listens over a plain request, so the token travels in a header and not in the address. */
export async function listen(channel: string, signal: AbortSignal, onFrame: (frame: Frame) => void) {
  const response = await send("GET", "/realtime/v1/sse", { query: { channels: channel }, headers: { accept: "text/event-stream" }, signal });
  if (!response.ok || !response.body) throw await failure(response);
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let waiting = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    const blocks = (waiting + value).replaceAll("\r\n", "\n").split("\n\n");
    waiting = blocks.pop() ?? "";
    for (const block of blocks) {
      const data = block.split("\n").filter((line) => line.startsWith("data:")).map((line) => line.slice(5).trimStart()).join("\n");
      if (!data) continue;
      try { onFrame(JSON.parse(data) as Frame); } catch { /* not one of ours */ }
    }
  }
}
