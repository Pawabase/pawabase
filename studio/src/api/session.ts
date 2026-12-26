/** Who is signed in to Studio. The token lives in memory and in this tab's sessionStorage, never in an address. */
import { useSyncExternalStore } from "react";

export type Admin = { id: string; email: string };
export type StudioSession = { token: string; made: number; ends: number; admin: Admin };

const KEY = "pb_studio";
const listeners = new Set<() => void>();
let current: StudioSession | null = read();

function read(): StudioSession | null {
  try {
    const found = JSON.parse(sessionStorage.getItem(KEY) ?? "null") as StudioSession | null;
    return found && found.ends > Date.now() ? found : null;
  } catch {
    return null;
  }
}
export function session(): StudioSession | null {
  return current;
}
export function setSession(next: StudioSession | null) {
  current = next;
  try {
    if (next) sessionStorage.setItem(KEY, JSON.stringify(next));
    else sessionStorage.removeItem(KEY);
  } catch { /* kept in memory only */ }
  for (const listener of listeners) listener();
}
export function useSession() {
  return useSyncExternalStore((notify) => { listeners.add(notify); return () => listeners.delete(notify); }, session);
}
