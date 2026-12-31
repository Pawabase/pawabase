import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Button, cn } from "@/shared/ui";
import { Icon } from "@/shared/components/icons";
import { router } from "@/app/core/nav";
import { envHref } from "@/app/shell/Layout";
import Conversation from "@/features/pawa/components/Conversation";
import { closePawa, fitting, setWidth, usePawa } from "@/features/pawa/lib/state";

/** Under this much page left beside it, a drawer keeps its place and Pawa lies over it. */
const ROOM = 560;

/**
 * Pawa's own panel: over the page from the right, under the top bar, never squeezing what is beside it. It stays there from page to
 * page and keeps its conversation when it is closed. Its left edge drags to make it wider.
 */
export default function Panel({ env, title }) {
  const { open, width } = usePawa();
  const [dragged, setDragged] = useState(null);
  const panel = useRef(null);
  const wide = dragged ?? width;

  // Studio's own drawers come from the right too: they stand beside it instead of under it.
  useEffect(() => {
    const root = document.documentElement;
    const fit = () => root.style.setProperty("--pawa-room", open && window.innerWidth - wide >= ROOM ? `${wide}px` : "0px");
    fit();
    window.addEventListener("resize", fit);
    return () => { window.removeEventListener("resize", fit); root.style.removeProperty("--pawa-room"); };
  }, [open, wide]);

  const drag = {
    onPointerDown: (e) => { e.preventDefault(); e.currentTarget.setPointerCapture(e.pointerId); setDragged(wide); },
    onPointerMove: (e) => { if (dragged !== null) setDragged(fitting(window.innerWidth - e.clientX)); },
    onPointerUp: () => { if (dragged !== null) setWidth(dragged); setDragged(null); },
    onPointerCancel: () => setDragged(null),
    onKeyDown: (e) => { const step = { ArrowLeft: 24, ArrowRight: -24 }[e.key]; if (step) { e.preventDefault(); setWidth(width + step); } },
  };

  return createPortal(
    <aside
      ref={panel}
      aria-label="Pawa"
      inert={!open}
      style={{ width: wide }}
      // Escape closes Pawa alone, not the drawer beside it
      onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); closePawa(); document.querySelector("[data-tour=ask-pawa]")?.focus(); } }}
      className={cn(
        "fixed top-14 right-0 bottom-0 z-58 max-w-full border-l border-line bg-chrome shadow-float transition-[translate,visibility] duration-200 ease-smooth motion-reduce:transition-none max-phone:!w-full",
        open ? "visible translate-x-0" : "invisible translate-x-full shadow-none",
      )}
    >
      <div {...drag} role="separator" aria-orientation="vertical" aria-label="Width of Pawa" tabIndex={0} className={cn("absolute inset-y-0 -left-1 z-1 w-2 cursor-col-resize touch-none outline-none after:absolute after:inset-y-0 after:left-1 after:w-px hover:after:bg-line-hover focus-visible:after:bg-fg max-phone:hidden", dragged !== null && "after:bg-line-hover")} />
      <Conversation
        env={env}
        title={title}
        actions={<>
          <Button size="icon-sm" variant="ghost" className="max-phone:hidden" onClick={() => { closePawa(); router.visit(envHref(env, "pawa")); }} title="Open as a page" aria-label="Open as a page"><Icon name="maximize" size={14} /></Button>
          <Button size="icon-sm" variant="ghost" onClick={closePawa} title="Close (⌘I)" aria-label="Close"><Icon name="x" size={15} /></Button>
        </>}
      />
    </aside>,
    document.body,
  );
}
