import clsx from "clsx";
import type { LucideIcon } from "lucide-react";
import { useId, useLayoutEffect, useRef, useState, type ComponentProps, type ReactNode } from "react";

/** A panel by its button, in the browser's top layer: over dialogs too, closed by Escape or a click elsewhere. */
export function Popover({ trigger, children, align = "start", width, label }: {
  trigger: (props: Pick<ComponentProps<"button">, "popoverTarget" | "aria-expanded" | "ref">) => ReactNode;
  children: (close: () => void) => ReactNode; align?: "start" | "end"; width?: number | "trigger"; label: string;
}) {
  const id = useId();
  const button = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const close = () => panel.current?.hidePopover();
  useLayoutEffect(() => {
    const [b, p] = [button.current, panel.current];
    if (!open || !b || !p) return;
    const place = () => {
      const at = b.getBoundingClientRect();
      if (width === "trigger") p.style.minWidth = `${at.width}px`;
      const below = innerHeight - at.bottom - 12;
      const above = at.top - 12;
      p.style.maxHeight = "";
      const up = p.scrollHeight > below && above > below;
      p.style.maxHeight = `${Math.min(up ? above : below, 420)}px`;
      const size = p.getBoundingClientRect();
      p.style.top = `${up ? at.top - size.height - 4 : at.bottom + 4}px`;
      p.style.left = `${Math.max(8, Math.min(align === "end" ? at.right - size.width : at.left, innerWidth - size.width - 8))}px`;
      p.style.visibility = "visible";
    };
    place();
    const watch = new ResizeObserver(place);
    watch.observe(p);
    addEventListener("scroll", place, true);
    addEventListener("resize", place);
    return () => { watch.disconnect(); removeEventListener("scroll", place, true); removeEventListener("resize", place); };
  }, [open, align, width]);
  return (
    <>
      {trigger({ popoverTarget: id, "aria-expanded": open, ref: button })}
      <div
        id={id} ref={panel} popover="auto" role="dialog" aria-label={label} style={{ width: typeof width === "number" ? width : undefined, visibility: "hidden" }}
        onBeforeToggle={(event) => { if (event.target === panel.current) setOpen(event.newState === "open"); }}
        className="floating fixed max-w-[calc(100vw-16px)] overflow-auto text-ui"
      >
        {open && children(close)}
      </div>
    </>
  );
}
export function Menu({ trigger, items, label, align = "end" }: { trigger: Parameters<typeof Popover>[0]["trigger"]; label: string; align?: "start" | "end"; items: ({ label: string; icon?: LucideIcon; danger?: boolean; disabled?: boolean; onSelect: () => void } | null | false)[] }) {
  return (
    <Popover trigger={trigger} label={label} align={align} width={200}>
      {(close) => (
        <div role="menu" className="flex flex-col p-1">
          {items.map((item) => item && <MenuItem key={item.label} icon={item.icon} danger={item.danger} disabled={item.disabled} onClick={() => { close(); item.onSelect(); }}>{item.label}</MenuItem>)}
        </div>
      )}
    </Popover>
  );
}
export function MenuItem({ icon: Icon, danger, className, children, ...props }: ComponentProps<"button"> & { icon?: LucideIcon; danger?: boolean }) {
  return (
    <button type="button" role="menuitem" {...props} className={clsx("flex min-h-8 w-full items-center gap-2 rounded-chip px-2 py-1 text-left text-ui hover:bg-hover focus-visible:bg-hover focus-visible:outline-none disabled:opacity-45", danger && "text-danger", className)}>
      {Icon && <Icon size={15} className={danger ? "" : "text-faint"} />}{children}
    </button>
  );
}
