import { Empty, FlatSections, cn } from "@/shared/components/ui";
import { Icon } from "@/shared/components/icons";

/** A flat table: columns resizable from their right edge, the whole table scrolls sideways, rules between rows and columns. */
export function DataTable({ rows, columns, widths, onWidth, selectedId, onRowClick, empty = "Nothing matches these filters." }) {
  const widthOf = (c) => widths[c.key] || c.width;
  const total = columns.reduce((sum, c) => sum + widthOf(c), 0);
  const drag = (event, column) => {
    event.preventDefault();
    event.stopPropagation();
    const startX = event.clientX;
    const startWidth = widthOf(column);
    const move = (e) => onWidth(column.key, Math.max(80, Math.round(startWidth + e.clientX - startX)));
    const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };
  if (!rows.length) return <Empty>{empty}</Empty>;
  return (
    <div className="min-h-0 flex-1 overflow-auto border-b border-line">
      <table className="border-separate border-spacing-0 text-ui [&_tbody_tr:last-child_td]:border-b [&_tbody_tr:last-child_td]:border-line" style={{ minWidth: total, width: "100%", tableLayout: "fixed" }}>
        <colgroup>{columns.map((c) => <col key={c.key} style={{ width: widthOf(c) }} />)}</colgroup>
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c.key} className="sticky top-0 z-1 relative h-9 border-r border-b border-line bg-canvas px-3 text-left align-middle text-ui-sm font-medium whitespace-nowrap text-muted">
                <span className="block truncate">{c.label}</span>
                <span role="separator" aria-label={`Resize ${c.label}`} onPointerDown={(e) => drag(e, c)} className="absolute top-0 right-0 z-2 h-full w-2 cursor-col-resize hover:bg-line-hover" />
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.id} onClick={() => onRowClick(row)} aria-selected={selectedId === row.id}
              className={cn("cursor-pointer hover:bg-hover aria-selected:bg-hover", "[&>td]:border-b [&>td]:border-line")}>
              {columns.map((c) => (
                <td key={c.key} className="h-10 max-w-0 overflow-hidden border-r border-line px-3 align-middle">{c.render(row)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** A person's panel docked beside the table (Supabase's way): a header, tabs on an underline, and a scrolling body. */
export function DockedPanel({ title, subtitle, tabs, tab, onTab, onClose, footer, children }) {
  return (
    <aside className="flex h-full w-full min-w-0 flex-col border-t border-l border-line bg-canvas" aria-label={title}>
      <div className="flex h-12 shrink-0 items-center gap-3 border-b border-line px-5">
        <div className="min-w-0 flex-1">
          <h2 className="m-0 truncate text-heading font-semibold tracking-[-0.01em]">{title}</h2>
          {subtitle && <div className="truncate text-ui-sm text-muted">{subtitle}</div>}
        </div>
        <button type="button" onClick={onClose} aria-label="Close panel" className="grid size-7 shrink-0 place-items-center rounded-control border-0 bg-transparent text-faint hover:bg-hover hover:text-fg"><Icon name="x" size={15} /></button>
      </div>
      {tabs && (
        <div role="tablist" className="flex shrink-0 gap-4 overflow-x-auto border-b border-line px-5">
          {tabs.map((t) => (
            <button key={t.value} type="button" role="tab" aria-selected={tab === t.value} onClick={() => onTab(t.value)}
              className="-mb-px shrink-0 border-0 border-b-2 border-transparent bg-transparent px-0.5 pt-1 pb-2.5 text-ui-sm font-medium text-muted hover:text-fg aria-selected:border-fg aria-selected:text-fg">{t.label}</button>
          ))}
        </div>
      )}
      <FlatSections.Provider value={true}><div className="min-h-0 flex-1 overflow-y-auto">{children}</div></FlatSections.Provider>
      {footer && <div className="flex shrink-0 justify-end gap-2 border-t border-line px-5 py-3">{footer}</div>}
    </aside>
  );
}

