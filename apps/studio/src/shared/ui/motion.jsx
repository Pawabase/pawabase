/*
 * Motion the design system shares.
 *
 *   useInk(value)  a sliding indicator (tab underline, segmented thumb, side-menu highlight). Put the ref on the container, give it
 *                  `group/ink`, and render <Ink className=…/> last inside it. The hook measures the active child (.active,
 *                  aria-selected, aria-checked, aria-current) into --ink-x/-y/-w/-h and sets data-ink="on"; data-ready is added a frame
 *                  later, so the indicator slides between choices but never on first paint.
 *   <Ticker>       a figure that rolls in when its value changes.
 */
import { useLayoutEffect, useRef } from "react";
import { cn } from "@/shared/ui/cn";

const ACTIVE = ".active, [aria-selected='true'], [aria-checked='true'], [aria-current='page']";

export function useInk(value) {
  const ref = useRef(null);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return undefined;
    const place = () => {
      const active = [...el.children].find((child) => child.matches?.(ACTIVE));
      if (!active) {
        delete el.dataset.ink;
        return;
      }
      el.style.setProperty("--ink-x", `${active.offsetLeft}px`);
      el.style.setProperty("--ink-y", `${active.offsetTop}px`);
      el.style.setProperty("--ink-w", `${active.offsetWidth}px`);
      el.style.setProperty("--ink-h", `${active.offsetHeight}px`);
      el.dataset.ink = "on";
    };
    place();
    const frame = requestAnimationFrame(() => { el.dataset.ready = ""; });
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(place);
    observer?.observe(el);
    [...el.children].forEach((child) => observer?.observe(child));
    return () => {
      cancelAnimationFrame(frame);
      observer?.disconnect();
    };
  }, [value]);
  return ref;
}

/** The indicator. Horizontal by default (left/width follow the active item); `vertical` follows top/height instead. */
export function Ink({ vertical = false, className }) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        "pointer-events-none absolute hidden group-data-[ink=on]/ink:block",
        vertical
          ? "inset-x-0 top-0 h-(--ink-h) translate-y-(--ink-y) group-data-ready/ink:transition-[translate,height]"
          : "left-0 w-(--ink-w) translate-x-(--ink-x) group-data-ready/ink:transition-[translate,width]",
        "duration-[440ms] ease-smooth",
        className,
      )}
    />
  );
}

export function Ticker({ value, children }) {
  const shown = children ?? value;
  return <span key={String(value ?? shown)} className="inline-block animate-roll">{shown}</span>;
}
