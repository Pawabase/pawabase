// What Studio has read lately, shared by every component. Two that want the same thing are one request, a page opened again within a few
// seconds uses what is held, and what refreshes itself stops while nobody is looking: not at all in a hidden tab, and four times slower
// once the keyboard and pointer have been still for five minutes.
import { useCallback, useEffect, useRef, useState } from "react";

const KEEP_MS = 10_000;
const TOGETHER_MS = 50; // two asks this close are the same ask
const STILL_AFTER_MS = 5 * 60_000;
const STILL_SLOWER = 4;
const BEAT_MS = 10_000;
const HELD = 200;

const entries = new Map(); // key → { data, error, at, change, run, started, inflight, readers }
let change = 0; // goes up with every write: whatever was read before one may be out of date
let lastTouch = Date.now();

const hidden = () => typeof document !== "undefined" && document.hidden;
const slower = () => (Date.now() - lastTouch > STILL_AFTER_MS ? STILL_SLOWER : 1);

function entryOf(key) {
  let entry = entries.get(key);
  if (!entry) {
    if (entries.size >= HELD) for (const [k, e] of entries) if (!e.readers.size && !e.inflight) entries.delete(k);
    entry = { data: null, error: null, at: 0, change: -1, run: 0, started: 0, inflight: null, readers: new Set() };
    entries.set(key, entry);
  }
  return entry;
}

const isFresh = (entry, keep) => Boolean(entry && entry.at && !entry.error && entry.change === change && Date.now() - entry.at < keep);
const tell = (entry) => entry.readers.forEach((reader) => reader.say(entry));

/** Something was written: what is held is only shown again after it has been read again. */
export const changed = () => { change += 1; };

/** Something changed the project from outside this page (Pawa): what is on screen is read again now, the rest when it is next shown. */
export function readAgain() {
  changed();
  for (const entry of entries.values()) {
    entry.at = 0;
    const [reader] = entry.readers;
    if (reader) load(entry, reader.fetch, { joins: false });
  }
}

/** Forget everything (another project was opened). */
export function forgetReads() {
  for (const [key, entry] of entries) { entry.at = 0; if (!entry.readers.size) entries.delete(key); }
  changed();
}

function load(entry, fetcher, { joins = true } = {}) {
  if (entry.inflight && entry.startedAt === change && (joins || Date.now() - entry.started < TOGETHER_MS)) return entry.inflight;
  const run = ++entry.run;
  const at = change;
  entry.started = Date.now();
  entry.startedAt = at;
  const inflight = Promise.resolve().then(fetcher).then(
    (data) => { if (run === entry.run) Object.assign(entry, { data, error: null, at: Date.now(), change: at }); },
    (error) => { if (run === entry.run) Object.assign(entry, { error, at: Date.now(), change: at }); },
  ).then(() => {
    if (run !== entry.run) return entry.inflight; // a newer read is on its way: wait for that one
    entry.inflight = null;
    tell(entry);
    plan(entry);
    return undefined;
  });
  entry.inflight = inflight;
  return inflight;
}

/** Read *key* once: what is held when it is fresh, else the answer. Fails when the read does. */
export async function readOnce(key, fetcher, { keep = KEEP_MS } = {}) {
  const entry = entryOf(key);
  if (!isFresh(entry, keep)) await load(entry, fetcher);
  if (entry.error) throw entry.error;
  return entry.data;
}

/** Put an answer that came another way where everyone reads it. */
export function hold(key, data) {
  const entry = entryOf(key);
  entry.run += 1;
  Object.assign(entry, { data, error: null, at: Date.now(), change, inflight: null });
  tell(entry);
}

/** How long until *ms* after *at*. Slow refreshes fall on the same ten-second beat, so the ones on a page leave as one request. */
function wait(at, ms) {
  const due = Math.max(at + ms * slower(), Date.now());
  return (ms < BEAT_MS ? due : Math.ceil(due / BEAT_MS) * BEAT_MS) - Date.now();
}

function plan(entry) {
  clearTimeout(entry.timer);
  const every = Math.min(...[...entry.readers].map((r) => r.interval || Infinity));
  if (every === Infinity || hidden()) return;
  entry.timer = setTimeout(() => {
    const reader = [...entry.readers].find((r) => r.interval);
    if (reader && !hidden()) load(entry, reader.fetch);
  }, wait(entry.at, every));
}

const loops = new Set(); // every()'s: { run, ms, last }

/** Someone is back: whatever is due is read now. */
function wake() {
  if (hidden()) return;
  entries.forEach((entry) => { if (entry.readers.size && !entry.inflight) plan(entry); });
  loops.forEach((loop) => loop.plan());
}

if (typeof window !== "undefined") {
  document.addEventListener("visibilitychange", () => { lastTouch = Date.now(); wake(); });
  const touched = () => {
    const wasStill = slower() > 1;
    lastTouch = Date.now();
    if (wasStill) wake();
  };
  for (const kind of ["pointermove", "pointerdown", "keydown", "wheel"]) window.addEventListener(kind, touched, { passive: true, capture: true });
}

/** Run *work* every *ms* under the same rules (for the few that keep their own state). The next wait starts when it is done. Returns how to stop it. */
export function every(ms, work) {
  let timer = null;
  let last = Date.now();
  let stopped = false;
  const loop = {
    plan() {
      clearTimeout(timer);
      if (stopped || hidden()) return;
      timer = setTimeout(async () => {
        last = Infinity; // running: wake() leaves it alone
        try { await work(); } catch { /* the work shows its own errors */ }
        last = Date.now();
        loop.plan();
      }, last === Infinity ? 2 ** 31 - 1 : wait(last, ms));
    },
  };
  loops.add(loop);
  loop.plan();
  return () => { stopped = true; clearTimeout(timer); loops.delete(loop); };
}

/** Follow *key* in a component: ``{ data, error, loading, reload }``. No key asks for nothing. */
export function useRead(key, fetcher, { interval = 0, keep = KEEP_MS } = {}) {
  const fetchNow = useRef(fetcher);
  fetchNow.current = fetcher;
  const [state, setState] = useState(() => {
    const entry = key ? entries.get(key) : null;
    return isFresh(entry, keep) ? { data: entry.data, error: null, loading: false } : { data: null, error: null, loading: true };
  });
  useEffect(() => {
    if (!key) { setState((s) => ({ ...s, loading: true })); return undefined; }
    const entry = entryOf(key);
    const reader = {
      interval,
      fetch: () => fetchNow.current(),
      say: (e) => setState((s) => ({ data: e.error ? s.data : e.data, error: e.error, loading: false })),
    };
    entry.readers.add(reader);
    if (isFresh(entry, keep)) {
      reader.say(entry);
      plan(entry);
    } else {
      setState((s) => ({ ...s, loading: true }));
      load(entry, reader.fetch);
    }
    return () => { entry.readers.delete(reader); plan(entry); };
  }, [key, interval, keep]);
  const reload = useCallback(() => (key ? load(entryOf(key), () => fetchNow.current(), { joins: false }) : Promise.resolve()), [key]);
  return { ...state, reload };
}
