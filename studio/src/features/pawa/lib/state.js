// What the whole of Studio shares with Pawa: whether its panel is open, what waits to be asked, and what the open page says about
// itself. A page tells Pawa what it shows with `usePawaPage`; Pawa reads it at the moment a message is sent.
import { useEffect, useRef, useSyncExternalStore } from "react";

const WIDTH = "pawabase.pawa.width";
export const NARROWEST = 380;
export const WIDEST = 820;
export const fitting = (width) => Math.round(Math.min(WIDEST, Math.max(NARROWEST, width)));

function kept() {
  try { return fitting(Number(localStorage.getItem(WIDTH)) || 460); } catch { return 460; }
}

let state = { open: false, used: false, width: kept(), ask: null, mood: "idle", pages: 0 };
const listeners = new Set();
function set(next) {
  state = { ...state, ...next };
  listeners.forEach((listener) => listener());
}
const listen = (listener) => { listeners.add(listener); return () => listeners.delete(listener); };

export const usePawa = () => useSyncExternalStore(listen, () => state, () => state);

/** Open the panel. `message` goes in its box, or is sent straight away with `send`. */
export function openPawa({ message, send = false } = {}) {
  set({ open: true, used: true, ask: message ? { message, send, id: Date.now() } : state.ask });
}
export const closePawa = () => set({ open: false });
export const togglePawa = () => (state.open ? closePawa() : openPawa());
export const taken = () => set({ ask: null });
export const setMood = (mood) => { if (mood !== state.mood) set({ mood }); };
export function setWidth(width) {
  set({ width: fitting(width) });
  try { localStorage.setItem(WIDTH, String(state.width)); } catch { /* lasts for this tab */ }
}

/* ── the open page ── */

const pages = []; // the ones on screen, the innermost last
let draft = null; // written for a function that is not open yet

/**
 * What this part of the page tells Pawa. `label` names it above the message box; `asks` are questions worth asking here;
 * `read()` gives the details when a message is sent; `takes(draft)` says whether a draft is for it, and `use(draft)` puts it in place.
 * Null while there is nothing to tell.
 */
export function usePawaPage(page) {
  const entry = useRef({}).current;
  entry.page = page;
  const there = Boolean(page);
  const seen = page ? JSON.stringify([page.label, page.asks]) : "";
  useEffect(() => {
    if (!there) return undefined;
    pages.push(entry);
    return () => {
      pages.splice(pages.indexOf(entry), 1);
      set({ pages: state.pages + 1 });
    };
  }, [there, entry]);
  useEffect(() => {
    if (!there) return;
    set({ pages: state.pages + 1 });
    if (draft && entry.page.takes?.(draft)) {
      const made = draft;
      draft = null;
      entry.page.use(made);
    }
  }, [there, seen, entry]);
}

const now = () => pages.map((entry) => entry.page).filter(Boolean);
/** The innermost part's name and questions. */
export const pageHere = () => now().at(-1) ?? null;
/** Everything the parts on screen say, in one object. */
export const readPages = () => Object.assign({}, ...now().map((page) => page.read?.() ?? {}));

/** Put a draft where it belongs. False when that is not open. */
export function placeDraft(made) {
  const page = now().reverse().find((p) => p.takes?.(made));
  page?.use(made);
  return Boolean(page);
}
/** Keep it for the page about to open. */
export const holdDraft = (made) => { draft = made; };
