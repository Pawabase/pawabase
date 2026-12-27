/** One block of a Traffic page: a rule above it, a title row, then its content. Flush content (tables) runs to the edges. */
export function Block({ title, description, actions, flush, framed, children }) {
  return (
    <section className="flex min-w-0 flex-col border-t border-line first:border-t-0">
      {(title || actions) && (
        <div className="flex min-h-12 items-end justify-between gap-3 pt-6 pb-3">
          <div className="min-w-0">
            {title && <h3 className="m-0 text-heading font-semibold tracking-[-0.01em]">{title}</h3>}
            {description && <p className="mt-0.5 text-ui-sm text-muted">{description}</p>}
          </div>
          {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
        </div>
      )}
      <div className={framed ? "rounded-card border border-line bg-surface px-5 pt-5 pb-3" : flush ? "overflow-hidden rounded-card border border-line" : "pb-6"}>{children}</div>
    </section>
  );
}
