import { useSyncExternalStore } from "react";

export type Theme = "light" | "dark" | "system";
const KEY = "pb_theme";
const dark = matchMedia("(prefers-color-scheme: dark)");
const listeners = new Set<() => void>();

export function theme(): Theme {
  try { const kept = localStorage.getItem(KEY); return kept === "light" || kept === "dark" ? kept : "system"; } catch { return "system"; }
}
export function applyTheme() {
  const now = theme();
  document.documentElement.dataset.theme = now === "system" ? (dark.matches ? "dark" : "light") : now;
  for (const listener of listeners) listener();
}
export function setTheme(next: Theme) {
  try { if (next === "system") localStorage.removeItem(KEY); else localStorage.setItem(KEY, next); } catch { /* for this visit only */ }
  applyTheme();
}
export const useTheme = () => useSyncExternalStore((notify) => { listeners.add(notify); return () => listeners.delete(notify); }, theme);
dark.addEventListener("change", applyTheme);
