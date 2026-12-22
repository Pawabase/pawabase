import { cn } from "../../../components/ui";

/** The one frame everything on an Analytics page sits in: a bordered card with a header rule, so each part has a clear edge. */
export function Pane({ title, description, actions, flush, children, className, bodyClass }) {
  return (
    <section className={cn("flex min-w-0 flex-col overflow-hidden rounded-card border border-line bg-surface", flush && "[&_tbody_tr:last-child>td]:border-b-0", className)}>
      {(title || actions) && (
        <header className={cn("flex min-h-[44px] justify-between gap-3 px-5", flush ? "items-center border-b border-line py-3" : "items-start pt-4 pb-0")}>
          <div className="min-w-0">
            {title && <h3 className="m-0 truncate text-base font-semibold tracking-[-0.01em]">{title}</h3>}
            {description && <p className="m-0 mt-0.5 text-ui-sm text-muted">{description}</p>}
          </div>
          {actions && <div className="flex shrink-0 items-center gap-1.5">{actions}</div>}
        </header>
      )}
      <div className={cn("min-w-0 flex-1", !flush && "px-5 pt-3 pb-4", title || actions ? "pt-3" : "", bodyClass)}>{children}</div>
    </section>
  );
}

/** A page's panes, laid out on a six-column grid with an even gap. */
export function Stack({ children, className }) {
  return <div className={cn("grid grid-cols-1 gap-4 pt-5 pb-10 md:grid-cols-6", className)}>{children}</div>;
}

export const SPAN = { third: "md:col-span-2", half: "md:col-span-3", wide: "md:col-span-4", full: "md:col-span-6" };
