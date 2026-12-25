// How Studio's pages move between each other: Link, router, usePage and Head. The pages were written against these four, and they are
// now thin layers over TanStack Router: `router.visit` pushes onto its history, `usePage` reads what the studio layout route provides.

import { createContext, useContext, useEffect, useState } from "react";
import { useRouterState } from "@tanstack/react-router";
import { onCloud } from "@/app/core/host";
import { projectAddress } from "@/app/core/address";
import { changed } from "@/app/core/reads";

/** The page now shown, as Studio's pages read it: ``{ props, url, key }`` where ``url`` is the address and ``props`` is the project's session plus the page's own data. */
const PageContext = createContext({ props: {}, url: "/", key: "/" });
export const PageProvider = PageContext.Provider;
export const usePage = () => useContext(PageContext);

let routerRef = null;

/** Called once by `src/router.tsx`, so code outside React (a toast's action, a keyboard shortcut) can navigate too. */
export function connectRouter(router) {
  routerRef = router;
}

/** Where Studio's addresses start in the browser: nothing on an instance's own host, ``/<org>/<project>`` on Cloud. */
export const basePath = () => {
  if (!onCloud || typeof window === "undefined") return "";
  const found = projectAddress(window.location.pathname);
  return found ? `/${found.org}/${found.slug}` : "";
};

/** Studio's address → the browser's. Whole URLs and addresses already under the base are left alone. */
export const href = (to) => {
  const target = String(to || "/");
  const base = basePath();
  if (!base || /^[a-z]+:/i.test(target) || target === base || target.startsWith(`${base}/`) || target.startsWith(`${base}?`)) return target;
  return target === "/" ? base : `${base}${target}`;
};

/** The organization the project belongs to: in the address on Cloud, none on an instance's own Studio. */
export const orgSlug = () => (onCloud && typeof window !== "undefined" ? projectAddress(window.location.pathname)?.org ?? null : null);

export const router = {
  /** Go to *to*; ``{ replace: true }`` swaps the current history entry. Options that belonged to the old router are ignored. */
  visit(to, { replace = false } = {}) {
    const target = href(to);
    if (/^[a-z]+:/i.test(target)) window.location.assign(target);
    else routerRef?.history[replace ? "replace" : "push"](target);
  },
  /** Load the current page's data again. */
  reload() {
    changed();
    routerRef?.invalidate();
  },
};

/** How long a move runs before the progress strip shows: a page that arrives at once never flashes it. */
const MOVING_DELAY_MS = 180;

/** Whether Studio has been on its way to another page for a moment, for the dotted progress strip. */
export function useMoving() {
  const loading = useRouterState({ select: (state) => state.isLoading });
  const [value, setValue] = useState(false);
  useEffect(() => {
    if (!loading) {
      setValue(false);
      return undefined;
    }
    const timer = setTimeout(() => setValue(true), MOVING_DELAY_MS);
    return () => clearTimeout(timer);
  }, [loading]);
  return value;
}

/** A link to another Studio page: an ordinary anchor (so it opens in a new tab), followed in place on a plain click. */
export function Link({ href: to, onClick, preserveScroll, preserveState, replace, only, method, as, data, headers, ...rest }) {
  const target = href(to);
  const follow = (event) => {
    onClick?.(event);
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    if (rest.target && rest.target !== "_self") return;
    if (/^[a-z]+:/i.test(target)) return;
    event.preventDefault();
    router.visit(target, { replace: Boolean(replace) });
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
