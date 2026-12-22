import { useEffect } from "react";

// While a sheet, modal or palette is open, the page behind it must not scroll. Studio scrolls inside its own containers (not the
// document), so overflow:hidden on the body would not help. Instead the wheel and touch gestures are watched: one may scroll only
// something inside the open layer (marked `data-scroll-layer`), and only while that thing can still move in that direction, so a
// gesture that reaches the end of the sheet does not carry on into the page.

const LAYER = "[data-scroll-layer]";
let locks = 0;

function scrollsVertically(el) {
  const { overflowY } = getComputedStyle(el);
  return (overflowY === "auto" || overflowY === "scroll") && el.scrollHeight > el.clientHeight;
}

/** Whether a gesture of `deltaY` starting on `target` may go ahead: it must be inside a layer, on something that can still scroll that way. */
export function gestureAllowed(target, deltaY) {
  if (!(target instanceof Element)) return false;
  const layer = target.closest(LAYER);
  if (!layer) return false;
  for (let el = target; el && layer.contains(el); el = el.parentElement) {
    if (!scrollsVertically(el)) continue;
    const atTop = el.scrollTop <= 0, atBottom = el.scrollTop + el.clientHeight >= el.scrollHeight - 1;
    if ((deltaY < 0 && !atTop) || (deltaY > 0 && !atBottom)) return true;
  }
  return false;
}

let lastY = 0;
const onWheel = (e) => { if (!gestureAllowed(e.target, e.deltaY)) e.preventDefault(); };
const onTouchStart = (e) => { lastY = e.touches[0]?.clientY ?? 0; };
const onTouchMove = (e) => {
  const y = e.touches[0]?.clientY ?? lastY;
  const deltaY = lastY - y; // fingers up scroll down
  lastY = y;
  if (!gestureAllowed(e.target, deltaY)) e.preventDefault();
};

/** Hold the page still while this component is mounted (and `active`). Several layers stack: the page is released when the last closes. */
export function useScrollLock(active = true) {
  useEffect(() => {
    if (!active) return undefined;
    if (locks === 0) {
      document.addEventListener("wheel", onWheel, { passive: false });
      document.addEventListener("touchstart", onTouchStart, { passive: true });
      document.addEventListener("touchmove", onTouchMove, { passive: false });
    }
    locks += 1;
    return () => {
      locks -= 1;
      if (locks === 0) {
        document.removeEventListener("wheel", onWheel);
        document.removeEventListener("touchstart", onTouchStart);
        document.removeEventListener("touchmove", onTouchMove);
      }
    };
  }, [active]);
}
