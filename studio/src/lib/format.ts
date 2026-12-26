const RELATIVE = new Intl.RelativeTimeFormat("en", { numeric: "auto", style: "short" });
const STEPS: [Intl.RelativeTimeFormatUnit, number][] = [["day", 86_400], ["hour", 3_600], ["minute", 60], ["second", 1]];

export function when(iso: string | null | undefined): string {
  if (!iso) return "Never";
  const seconds = (Date.parse(iso) - Date.now()) / 1000;
  if (Math.abs(seconds) < 5) return "now";
  if (Math.abs(seconds) > 86_400 * 14) return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
  const [unit, size] = STEPS.find(([, s]) => Math.abs(seconds) >= s) ?? STEPS[3]!;
  return RELATIVE.format(Math.trunc(seconds / size), unit);
}
export const moment = (iso: string) => new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" });
export function bytes(n: number | null | undefined): string {
  if (n === null || n === undefined) return "–";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const step = n > 0 ? Math.min(Math.floor(Math.log(n) / Math.log(1024)), 4) : 0;
  return `${(n / 1024 ** step).toFixed(step > 1 && n / 1024 ** step < 10 ? 1 : 0)} ${units[step]}`;
}
export const count = (n: number | null | undefined) => (n === null || n === undefined ? "–" : n.toLocaleString());
export const plural = (n: number, one: string, many = `${one}s`) => `${count(n)} ${n === 1 ? one : many}`;
export function took(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "–";
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(ms < 10_000 ? 1 : 0)} s`;
}
/** A cell's value as text. */
export function plain(value: unknown): string {
  return value === null || value === undefined ? "" : typeof value === "object" ? JSON.stringify(value) : String(value);
}
export const pretty = (value: unknown) => (typeof value === "string" ? value : JSON.stringify(value, null, 2));
