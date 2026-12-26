import { queryOptions } from "@tanstack/react-query";
import { get, patch, post, remove, part, PER_PAGE, type Page, type Query } from "./http";

export const KINDS = { none: "No check", standard: "Standard Webhooks", stripe: "Stripe", github: "GitHub", paystack: "Paystack", shopify: "Shopify", slack: "Slack" } as const;
export type Kind = keyof typeof KINDS;
export type Endpoint = { id: string; url: string; events: string[]; description: string; enabled: boolean; created_at: string; failing_since?: string | null };
export type Source = { name: string; kind: Kind; function: string | null; url?: string; created_at?: string; last_at?: string | null };
export type Received = { id: string; source: string; event?: string | null; state: string; error?: string | null; ip?: string | null; at: string; body?: unknown; headers?: Record<string, string> };
export type Delivery = { id: string; endpoint: string; url?: string; event: string; state: string; status: number | null; attempts: number; error: string | null; ms: number | null; created_at: string; due_at?: string };
export type DeliveryDetail = Delivery & { payload: unknown; response: string | null };

const at = "/webhooks/v1/manage";
export const outgoing = (query: Query) => queryOptions({ queryKey: ["webhooks", "outgoing", query], queryFn: () => get<Page<Endpoint>>(`${at}/outgoing`, { per_page: PER_PAGE, ...query }) });
export const createEndpoint = (body: Pick<Endpoint, "url" | "events" | "description" | "enabled">) => post<Endpoint & { secret: string }>(`${at}/outgoing`, body);
export const changeEndpoint = (id: string, body: Partial<Endpoint>) => patch(`${at}/outgoing/${part(id)}`, body);
export const deleteEndpoint = (id: string) => remove(`${at}/outgoing/${part(id)}`);
export const testEndpoint = (id: string) => post(`${at}/outgoing/${part(id)}/test`);
export const rotateEndpoint = (id: string) => post<{ secret: string }>(`${at}/outgoing/${part(id)}/rotate`);
export const deliveries = (query: Query) => queryOptions({ queryKey: ["webhooks", "deliveries", query], queryFn: () => get<Page<Delivery>>(`${at}/deliveries`, { per_page: PER_PAGE, ...query }), refetchInterval: 15_000 });
export const delivery = (id: string) => queryOptions({ queryKey: ["webhooks", "delivery", id], queryFn: () => get<DeliveryDetail>(`${at}/deliveries/${part(id)}`) });
export const replayDelivery = (id: string) => post(`${at}/deliveries/${part(id)}/replay`);
export const incoming = (query: Query) => queryOptions({ queryKey: ["webhooks", "incoming", query], queryFn: () => get<Page<Source>>(`${at}/incoming`, { per_page: PER_PAGE, ...query }) });
export const createSource = (body: { name: string; kind: Kind; secret?: string; function?: string | null }) => post(`${at}/incoming`, body);
export const changeSource = (name: string, body: { kind?: Kind; secret?: string; function?: string | null }) => patch(`${at}/incoming/${part(name)}`, body);
export const deleteSource = (name: string) => remove(`${at}/incoming/${part(name)}`);
export const received = (query: Query) => queryOptions({ queryKey: ["webhooks", "received", query], queryFn: () => get<Page<Received>>(`${at}/received`, { per_page: PER_PAGE, ...query }), refetchInterval: 15_000 });
/** With its headers and body, which a list leaves out. */
export const message = (id: string) => queryOptions({ queryKey: ["webhooks", "message", id], queryFn: () => get<Received>(`${at}/received/${part(id)}`) });
export const replayReceived = (id: string) => post(`${at}/received/${part(id)}/replay`);
