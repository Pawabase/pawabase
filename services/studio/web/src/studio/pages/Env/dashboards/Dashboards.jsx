import { useEffect, useState } from "react";
import { Icon } from "../../../components/icons";
import { Select, Badge, Button, Card, CopyText, EmptyState, Field, Loading, PageHead, Section, Sheet, Switch, Table, useAction } from "../../../components/ui";
import { del, envPath, patch, post, put, useApi } from "../../../lib/api";

const WIDGET_TYPES = [
  ["metric", "Metric", "A single number — count, sum, average, minimum or maximum."],
  ["table", "Table", "Rows from a resource, with optional columns, filters and sorting."],
  ["chart", "Chart", "A bar or line chart: one value per group."],
  ["kanban", "Kanban board", "Cards grouped by a field; dragging a card changes it."],
  ["form", "Form", "Create or update one record."],
];
const AGGREGATES = [["count", "Count"], ["sum", "Sum"], ["avg", "Average"], ["min", "Minimum"], ["max", "Maximum"]];
const FILTER_OPS = [["eq", "is"], ["neq", "is not"], ["gt", "is greater than"], ["gte", "is at least"], ["lt", "is less than"], ["lte", "is at most"], ["like", "matches"], ["ilike", "matches (any case)"]];
const WIDTHS = [["full", "Full width"], ["half", "Half width"], ["third", "A third"]];

const uid = (prefix) => `${prefix}-${Math.random().toString(36).slice(2, 9)}`;
const blankPage = (n) => ({ id: uid("page"), name: `Page ${n}`, path: n === 1 ? "/" : `/page-${n}`, widgets: [] });
const blankWidget = () => ({ id: uid("widget"), type: "metric", title: "", width: "full", binding: { source: "resource", resource: "", aggregate: "count", filters: [] } });

export function Dashboards({ env }) {
  const list = useApi(envPath(env, "/dashboards"));
  const [editing, setEditing] = useState(null);
  const [creating, setCreating] = useState(false);
  const [run, busy] = useAction();
  const reload = () => list.reload();
  return (
    <>
      <PageHead title="Dashboards" description="Pages of metrics, tables, kanban boards and forms, published as their own web page. Every read and write goes through the normal REST API, so each resource's own policies decide what a viewer can do." actions={<Button variant="primary" onClick={() => setCreating(true)}><Icon name="plus" />New dashboard</Button>} />
      <Card flush title="All dashboards">
        <Loading state={list} empty={
          <EmptyState art="dashboards" guide title="Build your first dashboard" action={<Button variant="primary" onClick={() => setCreating(true)}><Icon name="plus" />New dashboard</Button>}>
            Build one from your resources — a metric strip, a table, a kanban board, or a form — and publish it as its own page.
          </EmptyState>
        }>
          {(data) => (
            <Table
              rows={data.data}
              onRowClick={(row) => setEditing(row)}
              columns={[
                { label: "Dashboard", render: (d) => <div><b>{d.title || d.name}</b><div className="text-xs font-book text-muted leading-[1.45] font-mono text-ui-sm">{d.name}</div></div> },
                { label: "Pages", render: (d) => (d.definition?.pages || []).length },
                { label: "Status", render: (d) => d.published ? <Badge tone={d.public ? "green" : undefined}>{d.public ? "published" : "unpublished"}</Badge> : <Badge>draft</Badge> },
                { label: "Enabled", render: (d) => (d.enabled ? "Yes" : "No") },
                { label: "", render: (d) => <div className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" onClick={(e) => e.stopPropagation()}><Button size="sm" variant="danger" disabled={busy} onClick={async () => { if (confirm(`Delete "${d.title || d.name}"?`) && await run(() => del(envPath(env, `/dashboards/${d.id}`)), "Deleted")) reload(); }}>Delete</Button></div> },
              ]}
            />
          )}
        </Loading>
      </Card>
      {creating && (
        <NewDashboardSheet
          env={env}
          onClose={() => setCreating(false)}
          onCreated={(row) => { setCreating(false); reload(); setEditing(row); }}
        />
      )}
      {editing && (
        <DashboardEditor
          env={env}
          dashboard={editing}
          onClose={() => setEditing(null)}
          onSaved={(row) => { setEditing(row); reload(); }}
        />
      )}
    </>
  );
}

function NewDashboardSheet({ env, onClose, onCreated }) {
  const [name, setName] = useState("");
  const [title, setTitle] = useState("");
  const [run, busy] = useAction();
  const slug = name.trim().toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/(^-|-$)/g, "");
  const create = async () => {
    const body = { name: slug, title: title.trim() || slug, definition: { pages: [blankPage(1)] } };
    const row = await run(() => post(envPath(env, "/dashboards"), body), "Dashboard created");
    if (row) onCreated(row);
  };
  return (
    <Sheet size="small" title="New dashboard" subtitle="Starts with one empty page — add widgets next." icon="layers" tone="lavender" onClose={onClose}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={busy || !slug} onClick={create}>Create</Button></>}>
      <Field label="Title"><input autoFocus value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Sales overview" /></Field>
      <Field label="URL slug" hint={slug ? `Published at /dashboards/v1/${env}/${slug}` : "a-z, 0-9 and hyphens"}><input className="font-mono text-ui-sm" value={name} onChange={(e) => setName(e.target.value)} placeholder="sales-overview" /></Field>
    </Sheet>
  );
}

function DashboardEditor({ env, dashboard, onClose, onSaved }) {
  const [tab, setTab] = useState("pages");
  const [draft, setDraft] = useState(dashboard);
  const [pageId, setPageId] = useState(draft.definition.pages[0]?.id);
  const [editingWidget, setEditingWidget] = useState(null);
  const [run, busy] = useAction();
  const resources = useApi(envPath(env, "/resources"));
  const base = envPath(env, `/dashboards/${dashboard.id}`);

  useEffect(() => { setDraft(dashboard); setPageId(dashboard.definition.pages[0]?.id); }, [dashboard.id]);

  const page = draft.definition.pages.find((p) => p.id === pageId) || draft.definition.pages[0];
  const setPages = (pages) => setDraft({ ...draft, definition: { ...draft.definition, pages } });
  const setPage = (next) => setPages(draft.definition.pages.map((p) => (p.id === next.id ? next : p)));

  const save = async (patchBody = { definition: draft.definition, title: draft.title }) => {
    const row = await run(() => patch(base, patchBody), "Saved");
    if (row) onSaved(row);
  };

  const addPage = () => { const next = blankPage(draft.definition.pages.length + 1); setPages([...draft.definition.pages, next]); setPageId(next.id); };
  const removePage = (id) => { if (draft.definition.pages.length <= 1) return; const pages = draft.definition.pages.filter((p) => p.id !== id); setPages(pages); if (pageId === id) setPageId(pages[0].id); };

  const saveWidget = (widget) => {
    const widgets = page.widgets.some((w) => w.id === widget.id) ? page.widgets.map((w) => (w.id === widget.id ? widget : w)) : [...page.widgets, widget];
    setPage({ ...page, widgets });
    setEditingWidget(null);
  };
  const removeWidget = (id) => setPage({ ...page, widgets: page.widgets.filter((w) => w.id !== id) });

  return (
    <Sheet
      title={draft.title || draft.name}
      subtitle={<code className="text-faint">{draft.name}</code>}
      icon="layers"
      tone="lavender"
      tabs={[["pages", "Pages"], ["widgets", "Widgets"], ["publish", "Publish"]]}
      tab={tab}
      onTab={setTab}
      onClose={onClose}
      footer={tab === "publish" ? <Button onClick={onClose}>Done</Button> : undefined}
      changes={tab === "publish" ? 0 : 1} saveMessage="Editing this dashboard" busy={busy} onSave={() => save()} onDiscard={onClose}
    >
      {tab === "pages" && (
        <>
          <Section icon="layers" title="Dashboard" description="The name people see at the top of the published page.">
            <Field label="Dashboard title"><input value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} /></Field>
          </Section>
          <Section icon="document" title="Pages" description="Shown as tabs on the published page when there's more than one." actions={<Button size="sm" onClick={addPage}><Icon name="plus" size={13} />Add page</Button>} flush>
            {draft.definition.pages.map((p) => (
              <div key={p.id} className="flex items-center gap-2.5 border-b border-line px-4 py-2.5 last:border-b-0">
                <Icon name={p.id === pageId ? "check" : "document"} size={14} className={p.id === pageId ? "text-fg" : "text-faint"} />
                <input aria-label="Page name" className="min-w-0 flex-1" value={p.name} onChange={(e) => setPage({ ...p, name: e.target.value })} />
                <input aria-label="Page path" className="w-[140px] font-mono text-ui-sm" value={p.path} onChange={(e) => setPage({ ...p, path: e.target.value })} />
                <Button size="sm" onClick={() => { setPageId(p.id); setTab("widgets"); }}>Widgets ({p.widgets.length})</Button>
                {draft.definition.pages.length > 1 && <Button size="icon-sm" variant="danger" aria-label="Remove page" onClick={() => removePage(p.id)}><Icon name="trash" size={13} /></Button>}
              </div>
            ))}
          </Section>
        </>
      )}

      {tab === "widgets" && (
        <Section icon="layers" title="Widgets" description="What this page shows, top to bottom."
          actions={<><Select className="w-[180px]" aria-label="Page" value={pageId} onChange={(e) => setPageId(e.target.value)}>{draft.definition.pages.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</Select><Button size="sm" variant="primary" onClick={() => setEditingWidget(blankWidget())}><Icon name="plus" size={13} />Add widget</Button></>} flush>
          {page.widgets.length === 0 && <p className="m-0 px-4 py-5 text-ui text-muted">No widgets on this page yet.</p>}
          {page.widgets.map((w) => (
            <div key={w.id} className="flex items-center gap-2.5 border-b border-line px-4 py-2.5 last:border-b-0">
              <Icon name={{ metric: "usage", table: "resources", chart: "observability", kanban: "layers", form: "edit" }[w.type] || "layers"} size={15} className="text-faint" />
              <div className="min-w-0 flex-1"><b className="font-medium">{w.title || WIDGET_TYPES.find(([t]) => t === w.type)?.[1]}</b><div className="font-mono text-xs text-muted">{w.type} · {w.binding.resource || "no resource"}</div></div>
              <Button size="sm" onClick={() => setEditingWidget(w)}>Edit</Button>
              <Button size="icon-sm" variant="danger" aria-label="Remove widget" onClick={() => removeWidget(w.id)}><Icon name="trash" size={13} /></Button>
            </div>
          ))}
        </Section>
      )}

      {tab === "publish" && <PublishPanel env={env} dashboard={draft} base={base} onChanged={(row) => { setDraft(row); onSaved(row); }} />}

      {editingWidget && (
        <WidgetSheet
          env={env}
          widget={editingWidget}
          resources={resources.data?.data || []}
          onClose={() => setEditingWidget(null)}
          onSave={saveWidget}
        />
      )}
    </Sheet>
  );
}

function PublishPanel({ env, dashboard, base, onChanged }) {
  const [key, setKey] = useState("");
  const [run, busy] = useAction();
  const publicUrl = `${window.location.protocol}//${window.location.host.replace(/^studio\./, "")}/dashboards/v1/${env}/${dashboard.name}`;
  const toggle = async (value) => {
    const body = { public: value };
    if (value && key.trim()) body.publishable_key = key.trim();
    const row = await run(() => put(`${base}/publish`, body), value ? "Published" : "Unpublished");
    if (row) { onChanged(row); setKey(""); }
  };
  return (
    <Section icon="globe" title="Publish" description="Anyone with the link can load the page. Each widget still only shows what its resource's own policy allows.">
      <Switch checked={dashboard.public} disabled={busy} onChange={toggle} label="Public" hint="Serve this dashboard as its own web page." />
      {!dashboard.published && (
        <Field label="Publishable key" hint="Paste in this environment's publishable key from API keys — sealed and stored, never shown again. Needed once, the first time you publish.">
          <input className="font-mono text-ui-sm" value={key} onChange={(e) => setKey(e.target.value)} placeholder="pk_…" />
        </Field>
      )}
      {dashboard.published && dashboard.public && <Field label="Published at"><CopyText text={publicUrl} label="dashboard URL" /></Field>}
      {dashboard.published && !dashboard.public && <p className="m-0 text-ui-sm text-muted">A publishable key is already sealed — turning this on republishes without asking for it again.</p>}
    </Section>
  );
}

function WidgetSheet({ env, widget, resources, onClose, onSave }) {
  const [draft, setDraft] = useState(widget);
  const b = draft.binding;
  const setB = (patch) => setDraft({ ...draft, binding: { ...b, ...patch } });
  const columns = useApi(b.resource ? envPath(env, `/database/tables/${b.resource}`) : null);
  const fields = columns.data?.columns || [];
  const needsField = b.aggregate && b.aggregate !== "count";
  return (
    <Sheet title={WIDGET_TYPES.find(([t]) => t === draft.type)?.[1] || "Widget"} subtitle={WIDGET_TYPES.find(([t]) => t === draft.type)?.[2]} icon="layers" tone="mint" onClose={onClose}
      changes={1} saveMessage="Editing this widget" saveLabel="Save widget" canSave={Boolean(b.resource)} onSave={() => onSave(draft)} onDiscard={onClose}>
      <Section icon="layers" title="Widget" description="What kind of widget, and how wide it sits.">
      <div className="grid grid-cols-2 gap-x-4 gap-y-3.5 max-navigation:grid-cols-1">
        <Field label="Type"><Select value={draft.type} onChange={(e) => setDraft({ ...draft, type: e.target.value })}>{WIDGET_TYPES.map(([t, label]) => <option key={t} value={t}>{label}</option>)}</Select></Field>
        <Field label="Width"><Select value={draft.width} onChange={(e) => setDraft({ ...draft, width: e.target.value })}>{WIDTHS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</Select></Field>
      </div>
      <Field label="Title" optional><input value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} placeholder="Shown above the widget" /></Field>
      </Section>
      <Section icon="resources" title="Data" description="Which resource it reads, and how.">
      <Field label="Resource"><Select value={b.resource} onChange={(e) => setB({ resource: e.target.value })}><option value="">Choose a resource…</option>{resources.map((r) => <option key={r.name} value={r.name}>{r.name}</option>)}</Select></Field>

      {(draft.type === "metric" || draft.type === "chart") && (
        <div className="grid grid-cols-2 gap-x-4 gap-y-3.5 max-navigation:grid-cols-1">
          <Field label="Aggregate"><Select value={b.aggregate || "count"} onChange={(e) => setB({ aggregate: e.target.value })}>{AGGREGATES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</Select></Field>
          {needsField && <Field label="Field"><Select value={b.field || ""} onChange={(e) => setB({ field: e.target.value })}><option value="">Choose a field…</option>{fields.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}</Select></Field>}
        </div>
      )}
      {draft.type === "chart" && (
        <div className="grid grid-cols-2 gap-x-4 gap-y-3.5 max-navigation:grid-cols-1">
          <Field label="Group by"><Select value={b.group_by || ""} onChange={(e) => setB({ group_by: e.target.value })}><option value="">Choose a field…</option>{fields.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}</Select></Field>
          <Field label="Chart type"><Select value={b.chart_type || "bar"} onChange={(e) => setB({ chart_type: e.target.value })}><option value="bar">Bar</option><option value="line">Line</option></Select></Field>
        </div>
      )}
      {draft.type === "table" && (
        <>
          <Field label="Columns" hint="None selected shows every column."><div className="flex flex-wrap items-center gap-1.5">{fields.map((c) => { const on = (b.fields || []).includes(c.name); return <Button key={c.name} size="sm" variant={on ? "primary" : ""} onClick={() => setB({ fields: on ? (b.fields || []).filter((n) => n !== c.name) : [...(b.fields || []), c.name] })}>{c.name}</Button>; })}</div></Field>
          <div className="grid grid-cols-2 gap-x-4 gap-y-3.5 max-navigation:grid-cols-1"><Field label="Sort by" optional><Select value={b.sort || ""} onChange={(e) => setB({ sort: e.target.value })}><option value="">Default order</option>{fields.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}</Select></Field><Field label="Row limit"><input type="number" min={1} max={500} value={b.limit || 50} onChange={(e) => setB({ limit: Number(e.target.value) || 50 })} /></Field></div>
        </>
      )}
      {draft.type === "kanban" && (
        <>
          <div className="grid grid-cols-2 gap-x-4 gap-y-3.5 max-navigation:grid-cols-1">
            <Field label="Group by (columns)"><Select value={b.group_field || ""} onChange={(e) => setB({ group_field: e.target.value })}><option value="">Choose a field…</option>{fields.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}</Select></Field>
            <Field label="Card title field"><Select value={b.card_title_field || ""} onChange={(e) => setB({ card_title_field: e.target.value })}><option value="">Choose a field…</option>{fields.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}</Select></Field>
          </div>
          <Field label="Id field" hint="Usually id."><input className="font-mono text-ui-sm" value={b.id_field || "id"} onChange={(e) => setB({ id_field: e.target.value })} /></Field>
        </>
      )}
      {draft.type === "form" && <FormFieldsEditor binding={b} setB={setB} fields={fields} />}

      </Section>
      {(draft.type === "metric" || draft.type === "table" || draft.type === "chart" || draft.type === "kanban") && (
        <Section icon="search" title="Filters" description="Only rows that match are counted or shown.">
          <FiltersEditor columns={fields} filters={b.filters || []} onChange={(filters) => setB({ filters })} />
        </Section>
      )}
    </Sheet>
  );
}

function FiltersEditor({ columns, filters, onChange }) {
  const add = () => onChange([...filters, { field: columns[0]?.name || "", op: "eq", value: "" }]);
  return (
    <div className="flex flex-col gap-2.5">
      <div className="flex flex-col gap-1.5">
        {filters.map((f, i) => (
          <div key={i} className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ gap: 6 }}>
            <Select value={f.field} onChange={(e) => onChange(filters.map((x, j) => (j === i ? { ...x, field: e.target.value } : x)))}>{columns.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}</Select>
            <Select value={f.op} onChange={(e) => onChange(filters.map((x, j) => (j === i ? { ...x, op: e.target.value } : x)))}>{FILTER_OPS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</Select>
            <input className="flex-1 min-w-0" value={f.value} onChange={(e) => onChange(filters.map((x, j) => (j === i ? { ...x, value: e.target.value } : x)))} />
            <button type="button" className="grid size-control place-items-center rounded-control border-0 bg-transparent text-muted transition-colors hover:bg-hover hover:text-fg w-control h-control rounded-[calc(var(--radius-control)_-_1px)] grid place-items-center border-0 bg-transparent text-fg cursor-pointer [&:hover]:bg-brand-soft [&:hover]:text-brand-fg" aria-label="Remove filter" onClick={() => onChange(filters.filter((_, j) => j !== i))}><Icon name="x" size={14} /></button>
          </div>
        ))}
      </div>
      <Button className="self-start" size="sm" disabled={!columns.length} onClick={add}><Icon name="plus" size={13} />Add a filter</Button>
    </div>
  );
}

function FormFieldsEditor({ binding, setB, fields }) {
  const list = binding.fields || [];
  const add = () => setB({ fields: [...list, { name: fields[0]?.name || "", label: "", type: "text" }] });
  return (
    <>
      <div className="grid grid-cols-2 gap-x-4 gap-y-3.5 max-navigation:grid-cols-1">
        <Field label="Mode"><Select value={binding.mode || "create"} onChange={(e) => setB({ mode: e.target.value })}><option value="create">Create a record</option><option value="update">Update a record</option></Select></Field>
        {binding.mode === "update" && <Field label="Record id from URL param" hint="e.g. ?id=…"><input className="font-mono text-ui-sm" value={binding.id_param || "id"} onChange={(e) => setB({ id_param: e.target.value })} /></Field>}
      </div>
      <div className="flex min-h-[46px] items-center justify-between gap-3 border-b border-line bg-raised px-inset py-2 [&_h3]:text-body [&_h3]:font-semibold flex items-start justify-between gap-3 [&_h3]:text-base [&_p]:m-[3px_0_0] [&_p]:text-ui-sm [&_p]:text-muted [&_.row]:shrink-0 [&_>_button]:shrink-0 [&_h3]:font-semibold"><div><h3>Fields</h3></div><Button size="sm" onClick={add}><Icon name="plus" size={13} />Add field</Button></div>
      <div className="flex flex-col gap-3 [&.sm]:gap-1.5 [&.lg]:gap-5" style={{ gap: 6 }}>
        {list.map((f, i) => (
          <div key={i} className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ gap: 6 }}>
            <Select value={f.name} onChange={(e) => setB({ fields: list.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)) })}>{fields.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}</Select>
            <input className="flex-1 min-w-0" placeholder="Label" value={f.label} onChange={(e) => setB({ fields: list.map((x, j) => (j === i ? { ...x, label: e.target.value } : x)) })} />
            <Select value={f.type || "text"} onChange={(e) => setB({ fields: list.map((x, j) => (j === i ? { ...x, type: e.target.value } : x)) })}><option value="text">Text</option><option value="number">Number</option></Select>
            <button type="button" className="grid size-control place-items-center rounded-control border-0 bg-transparent text-muted transition-colors hover:bg-hover hover:text-fg w-control h-control rounded-[calc(var(--radius-control)_-_1px)] grid place-items-center border-0 bg-transparent text-fg cursor-pointer [&:hover]:bg-brand-soft [&:hover]:text-brand-fg" aria-label="Remove field" onClick={() => setB({ fields: list.filter((_, j) => j !== i) })}><Icon name="x" size={14} /></button>
          </div>
        ))}
      </div>
    </>
  );
}
