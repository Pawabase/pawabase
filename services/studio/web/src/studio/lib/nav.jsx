// How Studio's pages move between each other inside the dashboard: Link, router, usePage and Head, with the meaning Studio's pages
// already give them. Studio's own addresses (/envs/main/tables) live under the project's Studio address
// (/<org>/projects/<slug>/studio/envs/main/tables); the page that hosts Studio (pages/studio.jsx) loads each page's data and calls
// show().

import { useEffect, useState } from "react";
import { toBrowser } from "../../../studio-address.js";

let state = { base: "", page: { component: null, props: {}, url: "/", key: 0 } };
const listeners = new Set();
let navigate = () => {};
let reload = () => {};

/** Called by the hosting page: where Studio lives, how to change the address, and how to load the current page again. */
export function host({ base, go, again }) {
  state = { ...state, base };
  navigate = go;
  reload = again;
}

let moving = false;
const movingListeners = new Set();

/** Called by the hosting page while the next page loads (true) and once it is shown or fails (false). */
export function setMoving(value) {
  if (moving === value) return;
  moving = value;
  movingListeners.forEach((listener) => listener(value));
}

/** How long a move runs before the progress strip shows: a page that arrives at once never flashes it. */
const MOVING_DELAY_MS = 180;

/** Whether Studio has been on its way to another page for a moment, for the dotted progress strip. */
export function useMoving() {
  const [value, setValue] = useState(false);
  useEffect(() => {
    let timer;
    const listener = (now) => {
      clearTimeout(timer);
      if (now) timer = setTimeout(() => setValue(true), MOVING_DELAY_MS);
      else setValue(false);
    };
    movingListeners.add(listener);
    listener(moving);
    return () => { clearTimeout(timer); movingListeners.delete(listener); };
  }, []);
  return value;
}

/** The page now shown, as Studio's pages read it: ``{ props, url }`` where ``url`` is Studio's own address. */
export function show(page) {
  state = { ...state, page };
  listeners.forEach((listener) => listener(page));
}

export function usePage() {
  const [page, setPage] = useState(state.page);
  useEffect(() => {
    listeners.add(setPage);
    setPage(state.page);
    return () => listeners.delete(setPage);
  }, []);
  return page;
}

/** Studio's address → the browser's. One that is already the browser's (built from window.location) is left as it is. */
/** The Cloud organization this Studio is opened under (the first segment of its base address), or null outside Cloud. */
export function orgSlug() {
  return state.base ? state.base.split("/").filter(Boolean)[0] || null : null;
}

export function href(to) {
  const target = String(to || "/");
  if (/^[a-z]+:/i.test(target) || target.startsWith("#")) return target;
  if (state.base && (target === state.base || target.startsWith(`${state.base}/`) || target.startsWith(`${state.base}?`))) return target;
  return toBrowser(state.base, target);
}

export const router = {
  visit(to) {
    navigate(href(to));
  },
  reload() {
    reload();
  },
};

/** A link to another Studio page: an ordinary anchor (so it opens in a new tab), followed in place on a plain click. */
export function Link({ href: to, onClick, preserveScroll, preserveState, replace, only, method, as, data, headers, ...rest }) {
  const target = href(to);
  const follow = (event) => {
    onClick?.(event);
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    if (rest.target && rest.target !== "_self") return;
    event.preventDefault();
    navigate(target);
  };
  return <a {...rest} href={target} onClick={follow} />;
}

/** The browser tab's title. */
export function Head({ title }) {
  useEffect(() => {
    document.title = title ? `${title} · Pawabase Studio` : "Pawabase Studio";
  }, [title]);
  return null;
}
