import { useSyncExternalStore } from "react";

/*
 * The place in Studio's page header where the open page's own actions go (Create table, New function, Configure, …). The header
 * registers the element; a page's head (PageHead) puts its actions there when it exists, and keeps them in place when it does not
 * (the dashboard, a test).
 */
let slot = null;
const listeners = new Set();

export function setHeaderSlot(element) {
  if (slot === element) return;
  slot = element;
  listeners.forEach((listener) => listener());
}

export function useHeaderSlot() {
  return useSyncExternalStore((listener) => { listeners.add(listener); return () => listeners.delete(listener); }, () => slot, () => null);
}
