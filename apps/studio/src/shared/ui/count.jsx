import { useEffect, useRef, useState } from "react";

const still = () => typeof window === "undefined" || window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/** A number that counts from where it was to where it is, easing out, shown through `format`. Holds still for reduced motion. */
export function CountUp({ value, format = (v) => String(Math.round(v)), duration = 1100 }) {
  const [shown, setShown] = useState(still() ? Number(value) || 0 : 0);
  const from = useRef(0);
  useEffect(() => {
    const target = Number(value);
    if (value == null || Number.isNaN(target)) return undefined;
    if (still()) { setShown(target); from.current = target; return undefined; }
    const start = performance.now();
    const a = from.current;
    let frame;
    const step = (now) => {
      const k = Math.min(1, (now - start) / duration);
      setShown(a + (target - a) * (1 - (1 - k) ** 3));
      if (k < 1) frame = requestAnimationFrame(step);
      else from.current = target;
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [value, duration]);
  if (value == null || Number.isNaN(Number(value))) return "—";
  return format(shown);
}
