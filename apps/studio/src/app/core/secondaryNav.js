import { useSyncExternalStore } from "react";

// Whether the Database table list (the second sidebar) is folded away. Remembered in this browser.
const KEY = "pawabase.tableList.hidden";
const listeners = new Set();

function read() {
  try { return localStorage.getItem(KEY) === "1"; } catch { return false; }
}

let hidden = read();

export function toggleTableList() {
  hidden = !hidden;
  try { localStorage.setItem(KEY, hidden ? "1" : "0"); } catch { /* lasts for this page only */ }
  listeners.forEach((listener) => listener());
}

export function useTableListHidden() {
  return useSyncExternalStore(
    (listener) => { listeners.add(listener); return () => listeners.delete(listener); },
    () => hidden,
    () => false,
  );
}
