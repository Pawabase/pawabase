import { useEffect, useState } from "react";
import { Icon } from "@/shared/components/icons";
import { Button } from "@/shared/components/ui";
import { Pane, Stack } from "@/features/analytics/Pane";
import { blank, PaneEditor, PaneView } from "@/features/analytics/Panes";

/** The dashboards saved for this project, kept in this browser. */
export function useReports(env) {
  const key = `pawabase.observability.reports.${env?.slug || env?.id || env || "env"}`;
  const [reports, set] = useState(() => { try { return JSON.parse(localStorage.getItem(key)) || []; } catch { return []; } });
  useEffect(() => { try { localStorage.setItem(key, JSON.stringify(reports)); } catch { /* optional */ } }, [key, reports]);
  const add = (name, panels) => { const id = Math.random().toString(36).slice(2, 8); set((now) => [...now, { id, name: name || `Dashboard ${now.length + 1}`, panels: panels || [] }]); return id; };
  return { reports, add, update: (id, patch) => set((now) => now.map((r) => (r.id === id ? { ...r, ...patch } : r))), remove: (id) => set((now) => now.filter((r) => r.id !== id)) };
}

/** A dashboard of your own: add panes, say what each shows, and arrange them. */
export default function Boards({ env, minutes, report, update, remove }) {
  const [arranging, setArranging] = useState(false);
  const [editor, setEditor] = useState(null);  // null, "new", or the pane being edited
  const panes = (report.panels || []).filter((p) => p.type);  // dashboards saved before panes had kinds are skipped
  const save = (next) => update(report.id, { panels: next });
  const move = (i, by) => { const next = [...panes]; [next[i], next[i + by]] = [next[i + by], next[i]]; save(next); };
  return (
    <>
      <div className="flex items-center justify-between gap-3 pt-5">
        {arranging
          ? <input aria-label="Dashboard name" value={report.name} onChange={(e) => update(report.id, { name: e.target.value })} className="h-control w-[260px] rounded-control border border-field-line bg-field px-3 text-ui" />
          : <span className="text-ui text-muted">{panes.length} {panes.length === 1 ? "pane" : "panes"}</span>}
        <div className="flex items-center gap-2">
          {arranging && <Button onClick={() => { if (window.confirm(`Delete “${report.name}”?`)) remove(report.id); }}>Delete dashboard</Button>}
          <Button onClick={() => setArranging(!arranging)}>{arranging ? "Done" : "Arrange"}</Button>
          <Button variant="primary" onClick={() => setEditor("new")}><Icon name="plus" />Add pane</Button>
        </div>
      </div>
      <Stack className="pt-4">
        {panes.map((pane, i) => (
          <PaneView key={pane.id} env={env} minutes={minutes} pane={pane} arranging={arranging} first={i === 0} last={i === panes.length - 1}
            onMove={(by) => move(i, by)} onEdit={() => setEditor(pane)} onRemove={() => save(panes.filter((p) => p.id !== pane.id))} />
        ))}
        {panes.length === 0 && (
          <Pane className="md:col-span-6" bodyClass="py-14 text-center">
            <p className="m-0 text-ui text-muted">This dashboard is empty.</p>
            <div className="mt-4"><Button variant="primary" onClick={() => setEditor("new")}><Icon name="plus" />Add a pane</Button></div>
          </Pane>
        )}
      </Stack>
      {editor && (
        <PaneEditor initial={editor === "new" ? null : editor} onClose={() => setEditor(null)}
          onSave={(pane) => { save(editor === "new" ? [...panes, pane] : panes.map((p) => (p.id === pane.id ? pane : p))); setEditor(null); }} />
      )}
    </>
  );
}
