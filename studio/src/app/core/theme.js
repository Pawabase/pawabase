// Dark (the landing page's near-black) is the default; light is chosen from the account menu and remembered. Applied before the first paint,
// so there is no flash.

import { useSyncExternalStore } from "react";

const KEY = "pb_theme";
const EVENT = "pb-theme";

export function theme() {
  try { return localStorage.getItem(KEY) === "light" ? "light" : "dark"; } catch { return "dark"; }
}

export function applyTheme(value = theme()) {
  document.documentElement.dataset.theme = value;
  window.dispatchEvent(new Event(EVENT));
}

/** The current theme as React state: pages that swap an image (the logo) follow the toggle. */
export function useTheme() {
  return useSyncExternalStore(
    (notify) => { window.addEventListener(EVENT, notify); return () => window.removeEventListener(EVENT, notify); },
    () => document.documentElement.dataset.theme || "dark",
    () => "dark",
  );
}

/** Where a reveal starts: the middle of a button, or the point of a click. */
function pointOf(from) {
  if (!from) return null;
  if (typeof from.clientX === "number" && (from.clientX || from.clientY)) return { x: from.clientX, y: from.clientY };
  const target = from.currentTarget || from;
  const box = target?.getBoundingClientRect?.();
  return box ? { x: box.left + box.width / 2, y: box.top + box.height / 2 } : null;
}

/**
 * Switch the theme. Given `from` (the button, or the click), the new theme grows out of that spot as a circle over the whole page;
 * without it the page crossfades. Browsers without view transitions, and people who asked for less motion, get an instant change.
 */
export function setTheme(value, from = null) {
  try { localStorage.setItem(KEY, value); } catch { /* the choice lasts for this visit only */ }
  const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  if (!document.startViewTransition || still || value === document.documentElement.dataset.theme) {
    applyTheme(value);
    return value;
  }
  const root = document.documentElement;
  const point = pointOf(from);
  if (point) root.dataset.themeReveal = "";
  try {
    const transition = document.startViewTransition(() => applyTheme(value));
    transition.ready
      ?.then(() => {
        if (!point) return;
        const radius = Math.hypot(Math.max(point.x, window.innerWidth - point.x), Math.max(point.y, window.innerHeight - point.y));
        root.animate(
          { clipPath: [`circle(0px at ${point.x}px ${point.y}px)`, `circle(${radius}px at ${point.x}px ${point.y}px)`] },
          { duration: 560, easing: "cubic-bezier(0.65, 0, 0.35, 1)", pseudoElement: "::view-transition-new(root)" },
        );
      })
      .catch(() => {});
    transition.finished?.catch(() => {}).finally(() => { delete root.dataset.themeReveal; });
    transition.updateCallbackDone?.catch(() => {});
  } catch {
    delete root.dataset.themeReveal;
    applyTheme(value);
  }
  return value;
}
