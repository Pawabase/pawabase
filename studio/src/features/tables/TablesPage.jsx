import { useEffect, useMemo, useState } from "react";
import Layout from "@/app/shell/Layout";
import { SchemaPicker, chooseSchema, schemaParams, useDataSubnav } from "@/app/shell/DataNav";
import { Icon } from "@/shared/components/icons";
import { Alert, Badge, Button, Card, copyToClipboard, EmptyState, ExportMenu, Field, HeaderActions, PageTabs, Popover, SaveBar, Modal, Select, Sheet, Skeleton, Spinner, Switch, Table, useAction, useToast } from "@/shared/components/ui";
import RowForm, { kindOf, parsed } from "@/features/tables/components/RowForm";
import ImportWizard from "@/features/tables/components/ImportWizard";
import TableAccess from "@/features/tables/components/TableAccess";
import { HistoryPanel, IndexesPanel, SchemaPanel } from "@/features/tables/components/SchemaPanels";
import { ResourceForm, problem } from "@/features/definitions/forms";
import { DefinitionSheet } from "@/features/definitions/DefinitionSheet";
import { useRefs } from "@/features/definitions/refs";
import { editable, KINDS } from "@/app/core/kinds";
import { ApiError, del, envPath, get, patch, post, put, saveDefinition, useApi } from "@/app/core/api";
import { download, toCsv } from "@/features/tables/lib/tabular";
import { toggleTableList, useTableListHidden } from "@/app/core/secondaryNav";

/**
 * The table editor: browse the environment's database like a spreadsheet. Tables open as tabs (kept per
 * environment in this browser), each with its own filter, sort and page; a row opens in a side sheet.
 */

const PAGE_SIZES = [50, 100, 250, 500];

function storageKey(env) {
  return `pawabase.tables.${env}`;
}

function readTabs(env) {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey(env)) || "{}");
    return { open: Array.isArray(saved.open) ? saved.open : [], active: saved.active || null };
  } catch {
    return { open: [], active: null };
  }
}

function writeTabs(env, open, active) {
  try { localStorage.setItem(storageKey(env), JSON.stringify({ open, active })); } catch { /* tabs last for this page only */ }
}

/** A table is a Resource definition plus its safe initial schema migration. */
async function createTable(env, body) {
  const name = body.name;
  let resource;
  try {
    resource = await post(envPath(env, "/resources"), { ...body, provision_table: true });
  } catch (error) {
    // A previous version may have saved the Resource but stopped before its
    // CREATE TABLE migration. Finish that table instead of reporting a vague
    // duplicate-name error to the user.
    if (!(error instanceof ApiError) || !/already exists|exists/i.test(error.message)) throw error;
    resource = await get(envPath(env, `/resources/${encodeURIComponent(name)}`));
    const path = envPath(env, `/resources/${encodeURIComponent(name)}/schema`);
    const plan = await get(path);
    const changes = (plan.changes || []).filter((change) => change.safe).map((change) => change.id);
    if (changes.length) await post(`${path}/apply`, { changes });
  }
  return resource;
}

export default function Tables({ env }) {
  const base = envPath(env, "/database");
  const [creatingTable, setCreatingTable] = useState(false);
  const [tabs, setTabs] = useState(() => {
    const saved = readTabs(env);
    const wanted = new URLSearchParams(window.location.search).get("table");
    if (wanted && !saved.open.includes(wanted)) saved.open = [...saved.open, wanted];
    return { open: saved.open, active: wanted || null };
  });
  const [deepLink] = useState(() => {
    const params = new URLSearchParams(window.location.search);
    return { table: params.get("table"), tab: normaliseView(params.get("tab") || "data") };
  });
  const openCreateTable = () => setCreatingTable(true);
  const tableListHidden = useTableListHidden();
  const { subnav, tables, schemas, schema, own, locked, loading, reload } = useDataSubnav(env, "tables");
  const [expanded, setExpanded] = useState(false);
  const open = (name) => setTabs((current) => ({ open: current.open.includes(name) ? current.open : [...current.open, name], active: name }));
  const close = (name) => setTabs((current) => {
    const at = current.open.indexOf(name);
    const rest = current.open.filter((n) => n !== name);
    const active = current.active === name ? rest[Math.min(at, rest.length - 1)] || null : current.active;
    return { open: rest, active };
  });
  // A table clicked in the sidebar changes the address (?table=) without loading the page again, so follow it: open that table and make it the active tab.
  useEffect(() => {
    const follow = () => {
      const wanted = new URLSearchParams(window.location.search).get("table");
      if (!wanted) return;
      setTabs((current) => (current.active === wanted ? current : { open: current.open.includes(wanted) ? current.open : [...current.open, wanted], active: wanted }));
    };
    window.addEventListener("locationchange", follow);
    window.addEventListener("popstate", follow);
    return () => {
      window.removeEventListener("locationchange", follow);
      window.removeEventListener("popstate", follow);
    };
  }, []);
  // Forget tabs whose table is not in the schema now open.
  const tableNames = tables.map((t) => t.name).join("\0");
  useEffect(() => {
    if (loading) return;
    const names = new Set(tableNames ? tableNames.split("\0") : []);
    setTabs((current) => {
      const open = current.open.filter((name) => names.has(name));
      const active = names.has(current.active) ? current.active : null;
      return open.length === current.open.length && active === current.active ? current : { open, active };
    });
  }, [loading, tableNames]);

  useEffect(() => {
    writeTabs(env, tabs.open, tabs.active);
    const url = new URL(window.location.href);
    if (tabs.active) url.searchParams.set("table", tabs.active);
    else url.searchParams.delete("table");
    window.history.replaceState({}, "", `${url.pathname}${url.search}`);
  }, [env, tabs]);

  // Both the global New menu and direct links use ?new. Keep creation here,
  // where a table means a Resource definition—not a reusable Schema.
  useEffect(() => {
    const url = new URL(window.location.href);
    if (!url.searchParams.has("new") || locked) return;
    setCreatingTable(true);
    url.searchParams.delete("new");
    window.history.replaceState({}, "", `${url.pathname}${url.search}`);
  }, [env, locked]);

  useEffect(() => {
    if (!expanded) return undefined;
    // Escape leaves full screen, unless a row sheet or menu is open: then Escape is theirs.
    const key = (event) => { if (event.key === "Escape" && !document.querySelector(".sheet, .popover")) setExpanded(false); };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [expanded]);

  return (
    <Layout title={tabs.active || "Tables"} subnav={subnav} full>
      <div className={`tbl-editor flex flex-col h-full min-h-0 bg-canvas [&.expanded]:fixed [&.expanded]:inset-0 [&.expanded]:z-[45] ${expanded ? "expanded" : ""}`}>
        <div className="tbl-tabs flex items-stretch h-10 shrink-0 border-b border-b-line bg-raised overflow-x-auto scrollbar-none [&_.grow]:flex-1" role="tablist" aria-label="Open tables">
          <button type="button" className="tbl-icon grid shrink-0 place-items-center w-[32px] h-[32px] m-[auto_4px] border-0 rounded-sm bg-none text-muted cursor-pointer [&:hover]:bg-hover [&:hover]:text-fg" onClick={toggleTableList} aria-label={tableListHidden ? "Show table list" : "Hide table list"} title={tableListHidden ? "Show table list" : "Hide table list"}><Icon name="panelLeft" size={16} /></button>
          {tabs.open.map((name) => (
            <div key={name} role="tab" aria-selected={tabs.active === name} className={`text-ui-sm font-medium-plus text-muted [&.active]:bg-canvas! [&.active]:text-fg! [&.active]:shadow-[inset_0_-2px_var(--color-brand)] flex items-center max-w-[220px] shrink-0 text-muted relative [&.active]:bg-canvas [&.active]:text-fg [&:hover_.tbl-tab-close]:opacity-100 [&.active_.tbl-tab-close]:opacity-100 ${tabs.active === name ? "active" : ""}`}>
              <button type="button" className="tbl-tab-name flex items-center gap-[7px] min-w-0 h-full p-[0_4px_0_12px] border-0 bg-none text-inherit font-medium text-ui-sm font-mono cursor-pointer [&_span]:overflow-hidden [&_span]:text-ellipsis [&_span]:whitespace-nowrap" onClick={() => open(name)} title={name}><Icon name={locked ? "lock" : "resources"} size={13} /><span>{name}</span></button>
              <button type="button" className="tbl-tab-close grid place-items-center w-[22px] h-[22px] mr-1.5 border-0 rounded-xs bg-none text-faint cursor-pointer opacity-0 [&:hover]:bg-hover [&:hover]:text-fg" onClick={() => close(name)} aria-label={`Close ${name}`}><Icon name="x" size={12} /></button>
            </div>
          ))}
          <TablePicker tables={tables} onPick={open} />
          <span className="flex-1 min-w-0" />
          <button type="button" className="tbl-icon grid place-items-center w-[30px] h-[30px] m-[auto_4px] border-0 rounded-sm bg-none text-muted cursor-pointer [&:hover]:bg-hover [&:hover]:text-fg" onClick={() => setExpanded(!expanded)} title={expanded ? "Exit full screen (Esc)" : "View full screen"} aria-label={expanded ? "Exit full screen" : "View full screen"}>
            <Icon name={expanded ? "minimize" : "maximize"} size={15} />
          </button>
        </div>
        {tabs.active ? (
          <TableTab key={`${schema}.${tabs.active}`} env={env} base={base} table={tabs.active} schema={schema} own={own} locked={locked} resource={locked ? null : tables.find((t) => t.name === tabs.active)?.resource} about={tables.find((t) => t.name === tabs.active)} initialView={tabs.active === deepLink.table ? deepLink.tab : "data"} onTablesChanged={reload} onClose={() => { reload(); close(tabs.active); }} />
        ) : (
          <Welcome env={env} tables={tables} loading={loading} onPick={open} onCreate={openCreateTable} onChanged={reload} schemas={schemas} schema={schema} own={own} locked={locked} />
        )}
      </div>
      {creatingTable && <DefinitionSheet
        kind="resources"
        env={env}
        editing={{ isNew: true, body: structuredClone(KINDS.resources.blank) }}
        onSave={(body) => createTable(env, body)}
        onClose={(result) => {
          setCreatingTable(false);
          if (result !== undefined) reload();
        }}
      />}
    </Layout>
  );
}

function TablePicker({ tables, onPick }) {
  const [query, setQuery] = useState("");
  const shown = tables.filter((t) => t.name.toLowerCase().includes(query.toLowerCase().trim()));
  return (
    <Popover
      label="Open a table"
      width={300}
      trigger={(props) => <button type="button" className="tbl-icon grid place-items-center w-[30px] h-[30px] m-[auto_4px] border-0 rounded-sm bg-none text-muted cursor-pointer [&:hover]:bg-hover [&:hover]:text-fg" title="Open a table in a new tab" aria-label="Open a table in a new tab" {...props}><Icon name="plus" size={15} /></button>}
    >
      {({ close }) => (
        <>
          <div className="rounded-control border border-field-line bg-field focus-within:border-brand [&_input]:h-full [&_input]:min-h-0 [&_input]:border-0 [&_input]:bg-transparent [&_input]:p-0 [&_input]:shadow-none [&_input:focus]:ring-0 flex items-center gap-2 m-[2px_8px_6px] p-[0_10px] h-control border border-line-strong rounded-sm text-faint [&:focus-within]:border-brand [&_input]:flex-1 [&_input]:min-w-0 [&_input]:h-full [&_input]:p-0 [&_input]:border-0 [&_input]:bg-transparent [&_input]:shadow-none! [&_input]:text-ui"><Icon name="search" size={14} /><input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Find a table…" aria-label="Find a table" /></div>
          <div className=" flex flex-col gap-px p-[2px_6px_6px] overflow-y-auto min-h-0" style={{ maxHeight: 360 }}>
            {shown.map((t) => (
              <button key={t.name} type="button" role="option" className="pop-item flex items-center gap-2.5 w-full min-h-10 p-[6px_8px] border-0 rounded-xs bg-none text-fg font-inherit text-ui text-left cursor-pointer [&:hover]:bg-hover [&:hover]:outline-none [&:focus-visible]:bg-hover [&:focus-visible]:outline-none [&.current]:bg-press [&:disabled]:opacity-50 [&:disabled]:cursor-default [&_b]:block [&_b]:font-medium-plus [&_b]:text-ui [&_b]:overflow-hidden [&_b]:text-ellipsis [&_b]:whitespace-nowrap [&_b]:normal-case [&.finding_b]:normal-case [&_small]:block [&_small]:text-muted [&_small]:text-xs [&_small]:overflow-hidden [&_small]:text-ellipsis [&_small]:whitespace-nowrap [&.finding_small]:whitespace-normal [&_.grow]:min-w-0 [&.finding_small]:normal-case" onClick={() => { close(false); onPick(t.name); }}>
                <Icon name="resources" size={14} className="text-faint" />
                <span className="flex-1 min-w-0"><b className="font-mono text-ui-sm">{t.name}</b>{t.resource && <small>resource {t.resource}</small>}</span>
              </button>
            ))}
            {shown.length === 0 && <p className="pop-empty m-0 p-[14px_12px] text-muted text-ui-sm">No table matches.</p>}
          </div>
        </>
      )}
    </Popover>
  );
}

/** The list of tables, in the design system's own parts: a head, then the standard table under its filters. */
export function Welcome({ env, tables, loading, onPick, onCreate, onChanged, schemas = [], schema, own, locked = false }) {
  return <section className="flex min-h-0 flex-1 flex-col gap-4 overflow-auto px-gutter pb-12">
    <header className="-mx-gutter flex min-h-19 flex-wrap items-center justify-between gap-x-6 gap-y-3 border-b border-line px-gutter py-[18px]">
      <div><h1 className="text-display-sm">Tables</h1><p className="mt-1.5 text-ui text-muted">Browse your database. Select a table to view its rows, columns, and settings.</p></div>
      <HeaderActions>{locked
        ? <span className="inline-flex items-center gap-1.5 text-ui-sm text-muted" title="Only public can be changed"><Icon name="lock" size={14} />Read only</span>
        : <Button variant="primary" onClick={onCreate}><Icon name="plus" size={15} />Create table</Button>}
      </HeaderActions>
    </header>
    <Table
      framed
      state={{ loading, data: loading ? null : tables }}
      rows={tables.map((table) => ({ ...table, id: table.name }))}
      search="tables"
      text={(table) => `${table.name} ${table.resource || ""}`}
      filters={[{ any: "All tables", of: (table) => (table.resource ? "api" : "none"), options: [["api", "Has an API"], ["none", "No API"]] }]}
      tools={schemas.length > 1 && <div className="w-[160px]"><SchemaPicker schemas={schemas} value={schema} own={own} onChange={chooseSchema} /></div>}
      empty={locked
        ? <EmptyState title="No tables in this schema">It is read-only: only public can be changed.</EmptyState>
        : <EmptyState title="No tables yet" action={<Button onClick={onCreate}><Icon name="plus" size={14} />Create table</Button>}>Every table gets an API, live updates and access rules.</EmptyState>}
      onRowClick={(table) => onPick(table.name)}
      pageSize={50}
      columns={[
        { label: "Table", key: "name", sortable: true, render: (table) => <button type="button" aria-label={`Open table ${table.name}`} onClick={(event) => { event.stopPropagation(); onPick(table.name); }} className="flex min-w-0 items-center gap-2.5 border-0 bg-transparent p-0 text-left text-fg"><Icon name="resources" size={15} className="shrink-0 text-faint" /><span className="truncate font-medium">{table.name}</span></button> },
        { label: "API", key: "resource", sortable: true, render: (table) => <span className="text-muted">{table.resource ? `/rest/v1/${table.resource}` : "—"}</span> },
        { label: "", align: "right", render: () => <Icon name="chevronRight" size={14} className="ml-auto text-faint" /> },
      ]}
    />
    {env && <DeletedTables env={env} onChanged={onChanged} waiting={loading} />}
  </section>;
}

/** JSON stored as text (Postgres jsonb arrives this way), parsed so it can be shown as structure. */
function asJson(value) {
  if (typeof value !== "string" || !/^\s*[[{]/.test(value)) return undefined;
  try { return JSON.parse(value); } catch { return undefined; }
}

function display(value) {
  if (value === null || value === undefined) return { text: "NULL", kind: "null" };
  if (asJson(value) !== undefined) return { text: value, kind: "json" };
  if (typeof value === "boolean") return { text: value ? "true" : "false", kind: "bool" };
  if (typeof value === "number") return { text: String(value), kind: "num" };
  if (typeof value === "object") return { text: JSON.stringify(value), kind: "json" };
  return { text: String(value), kind: "text" };
}

/** Schema became Definition, then folded into Columns: old deep links land on the tab that holds a table's columns. */
function normaliseView(view) {
  return view === "schema" || view === "definition" ? "columns" : view;
}

const VIEWS = [
  ["data", "Data", "database"],
  ["columns", "Columns", "columns"],
  ["access", "Access", "secrets"],
  ["indexes", "Indexes", "keys"],
  ["history", "History", "clock"],
  ["settings", "Settings", "settings"],
];

function TableTab({ env, base, table, resource, about, schema, own, locked = false, initialView = "data", onTablesChanged, onClose }) {
  const [view, setView] = useState(normaliseView(initialView));
  const info = useApi(`${base}/tables/${table}`, { params: schemaParams(schema, own) });
  const columns = info.data?.columns || [];
  return (
    <div className="tbl-body flex flex-col flex-1 min-h-0 overflow-auto">
      <div className="h-11! flex items-center gap-2 min-w-0 h-10 shrink-0 p-[0_16px]">
        <b className="font-mono text-ui-sm tbl-title text-body inline-flex items-center gap-1.5">{locked && <Icon name="lock" size={13} className="text-faint" title="Read only" />}{table}</b>
        <span className="text-faint small text-ui-sm">{info.data ? `${(info.data.rows ?? 0).toLocaleString()} rows · ${columns.length} columns` : "…"}</span>
        {resource && <Badge tone="brand">resource <b>{resource}</b></Badge>}
      </div>
      <PageTabs
        tabs={VIEWS.map(([value, label, icon]) => ({ value, label: <><Icon name={icon} size={14} />{label}</> }))}
        value={view}
        onChange={setView}
      />
      {resource && view !== "access" && (about?.broken || about?.unanswered) && (
        <div className="flex min-h-10 shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-b border-line bg-sunken px-4 py-2 text-ui-sm" role="status">
          <span className={about.broken ? "text-danger" : "text-muted"}>{about.broken
            ? "A rule of this table needs a column that is gone, so it lets nobody in."
            : "Only your secret keys can use this table. Who else should?"}</span>
          <Button size="sm" onClick={() => setView("access")}>{about.broken ? "Fix the rule" : "Choose who can use it"}</Button>
        </div>
      )}
      {view === "data" && <DataView env={env} base={base} table={table} columns={columns} info={info} resource={resource} schema={schema} own={own} locked={locked} />}
      {locked && view !== "data" && <ReadOnlySchema name={schema} />}
      {!locked && view === "columns" && (
        resource
          ? <ResourceColumns env={env} resource={resource} onRowsChanged={info.reload} onTablesChanged={onTablesChanged} />
          : <UnclaimedSchema env={env} table={table} columns={columns} onClaimed={() => onTablesChanged?.()} />
      )}
      {!locked && view === "access" && <TableAccess env={env} table={table} resource={resource} onDefine={() => setView("columns")} onChanged={onTablesChanged} />}
      {!locked && view === "indexes" && (resource
        ? <div className="resource-columns p-[0_var(--spacing-gutter)_48px] pt-5 [&_.stack.lg]:gap-3 [&_.schema-change]:border-line-strong [&_.schema-change]:rounded-none [&_.schema-change]:bg-transparent [&_.schema-change_+_.schema-change]:border-t-0 [&_.schema-entry]:rounded-none max-mobile:p-[0_16px_32px]"><div className="resource-columns-inner w-[min(100%,_720px)] m-[0_auto]"><IndexesPanel env={env} name={resource} onChanged={info.reload} /></div></div>
        : <div className="tbl-state flex items-center justify-center gap-2 p-[48px_16px] text-muted text-ui">Put this table in the API from the Columns tab to manage its indexes.</div>
      )}
      {!locked && view === "history" && (resource
        ? <div style={{ padding: 16 }}><HistoryPanel env={env} name={resource} onChanged={info.reload} /></div>
        : <div className="tbl-state flex items-center justify-center gap-2 p-[48px_16px] text-muted text-ui">Put this table in the API from the Columns tab to keep a history of it.</div>
      )}
      {!locked && view === "settings" && (resource
        ? <ResourceSettings env={env} table={table} resource={resource} onRowsChanged={info.reload} onTablesChanged={onTablesChanged} onDeleted={onClose} />
        : <TableSettings env={env} table={table} resource={resource} onDeleted={onClose} onDisabled={onTablesChanged} />
      )}
    </div>
  );
}

function ReadOnlySchema({ name }) {
  return (
    <div className="flex items-center gap-2 p-4 text-ui text-muted">
      <Icon name="lock" size={15} className="text-faint" />
      <span><span className="font-mono">{name}</span> is read-only. Only the public schema can be changed.</span>
    </div>
  );
}

function DataView({ env, base, table, columns, info, resource, schema, own, locked = false }) {
  const [page, setPage] = useState({ offset: 0, size: 100 });
  const [sort, setSort] = useState(null); // [column, "asc" | "desc"]
  const [filter, setFilter] = useState(null); // { column, op, value }
  const [searchText, setSearchText] = useState("");
  const [searchQuery, setSearchQuery] = useState(""); // debounced searchText, actually queried
  const [row, setRow] = useState(null);
  const [creating, setCreating] = useState(false);
  const [newValues, setNewValues] = useState({});
  const [createError, setCreateError] = useState(null);
  const [createBusy, setCreateBusy] = useState(false);
  const [importing, setImporting] = useState(false);
  const toast = useToast();
  const [runExport, exportBusy] = useAction();
  useEffect(() => {
    const timer = setTimeout(() => {
      setSearchQuery(searchText.trim());
      setPage((p) => ({ ...p, offset: 0 }));
    }, 300);
    return () => clearTimeout(timer);
  }, [searchText]);
  const params = {
    limit: page.size,
    offset: page.offset,
    ...(sort ? { sort: sort[0], order: sort[1] } : {}),
    ...(filter ? { filter_column: filter.column, filter_op: filter.op, filter_value: filter.value } : {}),
    ...(searchQuery ? { q: searchQuery } : {}),
  };
  const rows = useApi(`${base}/tables/${table}/rows`, { params: { ...params, ...schemaParams(schema, own) } });
  const data = rows.data?.data || [];
  const total = filter || searchQuery ? rows.data?.total : info.data?.rows;
  const names = columns.length ? columns.map((c) => c.name) : Object.keys(data[0] || {});
  const types = useMemo(() => Object.fromEntries(columns.map((c) => [c.name, c])), [columns]);
  const toggleSort = (name) => {
    setSort((current) => (!current || current[0] !== name ? [name, "asc"] : current[1] === "asc" ? [name, "desc"] : null));
    setPage((p) => ({ ...p, offset: 0 }));
  };
  const last = page.offset + data.length;
  const pkCol = columns.find((c) => c.primary_key)?.name;
  const definition = useApi(resource ? envPath(env, `/resources/${resource}`) : null);
  const fields = useMemo(() => Object.fromEntries((definition.data?.fields || []).map((f) => [f.name, f])), [definition.data]);
  const searchFields = definition.data?.operations?.list?.search?.fields || [];
  const exportRows = (format) => runExport(async () => {
    const exported = await get(envPath(env, `/resources/${resource}/export`));
    const exportColumns = exported.columns?.length ? exported.columns : names;
    const count = exported.data.length;
    if (format === "csv") download(`${table}.csv`, toCsv(exportColumns, exported.data), "text/csv;charset=utf-8");
    else download(`${table}.json`, JSON.stringify(exported.data, null, 2), "application/json");
    toast(
      exported.truncated
        ? `Exported ${count.toLocaleString()} of ${exported.total.toLocaleString()} rows; the export limit was reached.`
        : `Exported ${count.toLocaleString()} rows as ${format.toUpperCase()}`,
      exported.truncated ? "warn" : "ok",
    );
  });
  // Columns the database or the platform fills in: not asked for when adding a row.
  const automatic = new Set([pkCol, "created_at", "updated_at"].filter(Boolean));
  const createRow = async () => {
    setCreateError(null);
    setCreateBusy(true);
    try {
      const body = {};
      for (const name of names) {
        const v = newValues[name];
        if (v === "" || v === null || v === undefined || automatic.has(name)) continue;
        body[name] = v;
      }
      await post(envPath(env, `/resources/${resource}/records`), body);
      setCreating(false);
      setNewValues({});
      rows.reload();
      info.reload();
    } catch (err) {
      setCreateError(err.message);
    } finally {
      setCreateBusy(false);
    }
  };
  return (
    <>
      <div className="tbl-toolbar flex items-center justify-between gap-3 h-12 shrink-0 p-[0_16px] border-b border-b-line">
        <span className="flex-1 min-w-0" />
        <div className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ gap: 6 }}>
          {resource && !locked && (
            <>
              <Button size="sm" variant="primary" onClick={() => { setNewValues({}); setCreateError(null); setCreating(true); }}><Icon name="plus" size={13} /> Add row</Button>
              <Button size="sm" disabled={!definition.data} onClick={() => setImporting(true)}><Icon name="upload" size={13} /> Import</Button>
              <ExportMenu size="sm" busy={exportBusy} onExport={exportRows} />
            </>
          )}
          {searchFields.length > 0 && (
            <div className="rounded-control! border! border-field-line! bg-field! focus-within:border-brand! focus-within:ring-3 focus-within:ring-brand/15 [&_input]:h-full [&_input]:min-h-0 [&_input]:border-0 [&_input]:bg-transparent [&_input]:p-0 [&_input]:shadow-none [&_input:focus]:ring-0 flex items-center gap-1.5 h-[28px] p-[0_8px] border border-line-strong rounded-sm text-faint [&:focus-within]:border-brand [&_input]:w-[180px] [&_input]:min-w-0 [&_input]:border-0 [&_input]:bg-transparent [&_input]:outline-none [&_input]:text-ui-sm [&_input]:text-fg [&_input]:shadow-none!" title={`Full-text search over: ${searchFields.join(", ")}`}>
              <Icon name="search" size={13} />
              <input value={searchText} onChange={(e) => setSearchText(e.target.value)} placeholder={`Search ${searchFields.join(", ")}…`} aria-label="Search rows" />
            </div>
          )}
          <FilterButton columns={names} filter={filter} onApply={(next) => { setFilter(next); setPage((p) => ({ ...p, offset: 0 })); }} />
          <SortButton columns={names} sort={sort} onApply={(next) => { setSort(next); setPage((p) => ({ ...p, offset: 0 })); }} />
          <Button size="sm" onClick={() => { info.reload(); rows.reload(); }} title="Reload rows"><Icon name="refresh" size={14} /></Button>
        </div>
      </div>

      <div className="tbl-grid-wrap relative flex-1 min-h-0 overflow-auto">
        {rows.error ? <Alert tone="error" style={{ margin: 16 }}>{rows.error.message}</Alert> : (
          <table className="tbl-grid w-[max-content] min-w-[100%] border-separate border-spacing-0 text-ui-sm [&_th]:h-[34px] [&_th]:p-[0_12px] [&_th]:border-b [&_th]:border-b-line [&_th]:border-r [&_th]:border-r-line [&_th]:whitespace-nowrap [&_th]:text-left [&_td]:h-[34px] [&_td]:p-[0_12px] [&_td]:border-b [&_td]:border-b-line [&_td]:border-r [&_td]:border-r-line [&_td]:whitespace-nowrap [&_td]:text-left [&_th]:sticky [&_th]:top-0 [&_th]:z-[2] [&_th]:bg-raised [&_th]:text-fg [&_th]:text-xs [&_th]:font-medium-plus [&_th]:normal-case [&_th]:cursor-pointer [&_th]:select-none [&_th]:shadow-none [&_th::first-letter]:normal-case [&_th:hover]:bg-hover [&_th.sorted]:text-brand-fg [&_.tbl-num]:sticky [&_.tbl-num]:left-0 [&_.tbl-num]:z-[1] [&_.tbl-num]:w-12 [&_.tbl-num]:min-w-12 [&_.tbl-num]:p-[0_10px] [&_.tbl-num]:bg-canvas [&_.tbl-num]:text-faint [&_.tbl-num]:text-2xs [&_.tbl-num]:font-mono [&_.tbl-num]:text-right [&_th.tbl-num]:z-[3] [&_th.tbl-num]:bg-raised [&_th.tbl-num]:cursor-default [&_tbody_tr]:cursor-pointer [&_tbody_tr:hover_td]:bg-hover [&_tbody_tr:hover_td.tbl-num]:bg-[color-mix(in_srgb,_var(--color-canvas)_92%,_var(--color-fg))]">
            <thead>
              <tr>
                <th className="tbl-num">#</th>
                {names.map((name) => {
                  const c = types[name];
                  const sorted = sort && sort[0] === name ? sort[1] : null;
                  return (
                    <th key={name} onClick={() => toggleSort(name)} className={sorted ? "sorted" : ""} title={`Sort by ${name}`}>
                      <span className="tbl-th inline-flex items-center gap-1.5">
                        {c?.primary_key && <Icon name="keys" size={11} className="tbl-pk text-warn" />}
                        <span className="tbl-th-name font-mono">{name}</span>
                        {c?.type && <span className="tbl-th-type font-medium text-2xs font-mono text-faint">{String(c.type).toLowerCase()}</span>}
                        {sorted && <Icon name="chevronDown" size={12} style={{ transform: sorted === "asc" ? "rotate(180deg)" : "none" }} />}
                      </span>
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {data.map((r, i) => (
                <tr key={r.id ?? `${page.offset}-${i}`} onClick={() => setRow(r)}>
                  <td className="tbl-num">{page.offset + i + 1}</td>
                  {names.map((name) => {
                    const { text, kind } = display(r[name]);
                    return <td key={name} className={`tbl-cell max-w-[320px] overflow-hidden text-ellipsis font-mono text-xs [&.null]:text-faint [&.null]:italic [&.null]:text-2xs [&.num]:text-right [&.num]:text-info [&.bool]:text-warn [&.json]:text-muted ${kind}`} title={text.length > 40 ? text : undefined}>{text}</td>;
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {rows.loading && !rows.data && <Skeleton rows={5} />}
        {rows.data && data.length === 0 && <div className="tbl-state flex items-center justify-center gap-2 p-[48px_16px] text-muted text-ui">{searchQuery ? "No rows match this search." : filter ? "No rows match this filter." : "This table is empty."}</div>}
      </div>

      <div className="tbl-footer flex items-center justify-between gap-3 h-[44px] shrink-0 p-[0_16px] border-t border-t-line text-muted text-ui-sm">
        <span>{data.length ? `Rows ${(page.offset + 1).toLocaleString()}–${last.toLocaleString()}${total != null ? ` of ${total.toLocaleString()}` : ""}` : "No rows"}{filter && <> · filtered</>}{searchQuery && <> · searched</>}{rows.loading && rows.data && <> · <Spinner /></>}</span>
        <div className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ gap: 8 }}>
          <label className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5 small text-ui-sm text-muted" style={{ gap: 6 }}>Rows per page
            <Select value={page.size} onChange={(e) => setPage({ offset: 0, size: Number(e.target.value) })} style={{ width: 80, height: 28 }}>
              {PAGE_SIZES.map((n) => <option key={n} value={n}>{n}</option>)}
            </Select>
          </label>
          <div className="tbl-pager inline-flex items-center border border-line-strong rounded-sm overflow-hidden h-[28px] [&_button]:grid [&_button]:grid-flow-col [&_button]:place-items-center [&_button]:h-full [&_button]:p-[0_8px] [&_button]:border-0 [&_button]:border-l [&_button]:border-l-line-strong [&_button]:bg-none [&_button]:text-fg [&_button]:cursor-pointer [&_button:first-child]:border-l-0 [&_button:disabled]:text-faint [&_button:disabled]:cursor-default [&_button:not(:disabled):hover]:bg-hover [&_.tbl-page_+_button]:border-l [&_.tbl-page_+_button]:border-l-line-strong">
            <button type="button" disabled={page.offset === 0} onClick={() => setPage((p) => ({ ...p, offset: 0 }))} aria-label="First page"><Icon name="chevronRight" size={13} className="rotate-180 transform-[rotate(180deg)]" /><Icon name="chevronRight" size={13} className="rotate-180 transform-[rotate(180deg)]" style={{ marginLeft: -8 }} /></button>
            <button type="button" disabled={page.offset === 0} onClick={() => setPage((p) => ({ ...p, offset: Math.max(0, p.offset - p.size) }))} aria-label="Previous page"><Icon name="chevronRight" size={13} className="rotate-180 transform-[rotate(180deg)]" /></button>
            <span className="tbl-page p-[0_10px] border-l border-l-line-strong h-full grid place-items-center text-xs text-muted whitespace-nowrap">Page {Math.floor(page.offset / page.size) + 1}{total != null ? ` of ${Math.max(1, Math.ceil(total / page.size))}` : ""}</span>
            <button type="button" disabled={data.length < page.size || (total != null && last >= total)} onClick={() => setPage((p) => ({ ...p, offset: p.offset + p.size }))} aria-label="Next page"><Icon name="chevronRight" size={13} /></button>
          </div>
        </div>
      </div>

      {creating && (
        <Sheet title={`Add row to ${table}`} onClose={() => { setCreating(false); setCreateError(null); setNewValues({}); }} footer={
          <>
            <Button onClick={() => { setCreating(false); setCreateError(null); setNewValues({}); }}>Cancel</Button>
            <Button variant="primary" disabled={createBusy} onClick={createRow}>{createBusy ? "Creating…" : "Create row"}</Button>
          </>
        }>
          {createError && <Alert tone="error">{createError}</Alert>}
          <RowForm
            columns={columns.filter((c) => !automatic.has(c.name))}
            fields={fields}
            values={newValues}
            onChange={(name, value) => setNewValues((current) => ({ ...current, [name]: value }))}
          />
      </Sheet>
      )}

      {importing && definition.data && (
        <ImportWizard
          env={env}
          resource={definition.data}
          onClose={() => setImporting(false)}
          onDone={() => { rows.reload(); info.reload(); }}
        />
      )}

      {row && <RowSheet table={table} row={row} columns={columns} fields={fields} env={env} resource={locked || definition.data?.keyless ? null : resource} keyless={definition.data?.keyless} locked={locked} schema={schema} onClose={() => setRow(null)} onUpdated={() => { rows.reload(); info.reload(); setRow(null); }} />}
    </>
  );
}

/** A resource-backed table's Columns tab: the table's headings — their names, types, constraints and relations — plus
 *  the schema changes they imply and their index panel, reusing the editors built for the Resources page. */
function ResourceColumns({ env, resource, onRowsChanged, onTablesChanged }) {
  const path = envPath(env, `/resources/${resource}`);
  const item = useApi(path);
  const refs = useRefs(env);
  const [draft, setDraft] = useState(null);
  const [baseline, setBaseline] = useState(null);
  const [run, busy] = useAction();
  useEffect(() => { if (item.data) { const next = editable(item.data); setDraft(next); setBaseline(next); } }, [item.data]);
  if (!item.data || !draft) return <Skeleton rows={5} />;
  const issue = problem("resources", draft);
  const dirty = !!baseline && JSON.stringify(draft) !== JSON.stringify(baseline);
  const save = async () => {
    const result = await run(() => saveDefinition(path, draft), "Columns saved");
    if (result) { item.reload(); onRowsChanged?.(); }
  };
  return (
    <div className="resource-columns p-[0_var(--spacing-gutter)_48px] pt-5 [&_.stack.lg]:gap-3 [&_.schema-change]:border-line-strong [&_.schema-change]:rounded-none [&_.schema-change]:bg-transparent [&_.schema-change_+_.schema-change]:border-t-0 [&_.schema-entry]:rounded-none max-mobile:p-[0_16px_32px]">
      <div className="resource-columns-inner w-[min(100%,_720px)] m-[0_auto]">
        <div className="resource-columns-head flex items-center justify-between gap-4 min-h-[68px] border-t border-t-line [&_>_div:first-child]:flex [&_>_div:first-child]:flex-col [&_>_div:first-child]:gap-0.5 [&_>_div:first-child_>_b]:text-base [&_>_div:first-child_>_b]:font-semibold max-mobile:items-start max-mobile:flex-col max-mobile:justify-center max-mobile:p-[14px_0]">
          <div><b>Columns</b><span className="text-muted">The columns and relations behind <b className="font-mono text-ui-sm">{resource}</b>.</span></div>
          <div className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5">
            <span className="text-xs font-book text-muted leading-[1.45]">{issue}</span>
            <SaveBar count={dirty ? 1 : 0} busy={busy} canSave={!issue} saveLabel="Save columns" message="Unsaved changes to the columns" onSave={save} onDiscard={() => setDraft(baseline)} />
          </div>
        </div>
        <div className="resource-columns-form [&_.field-card]:bg-canvas">
          <ResourceForm body={draft} patch={(changes) => setDraft((current) => ({ ...current, ...changes }))} refs={refs} isNew={false} mode="columns" />
        </div>
        <div className="mt-5"><SchemaPanel env={env} name={resource} onChanged={() => { item.reload(); onRowsChanged?.(); }} onAdopted={() => item.reload()} /></div>
      </div>
    </div>
  );
}

function ResourceSettings({ env, table, resource, onRowsChanged, onTablesChanged, onDeleted }) {
  const path = envPath(env, `/resources/${resource}`);
  const item = useApi(path);
  const refs = useRefs(env);
  const [draft, setDraft] = useState(null);
  const [run, busy] = useAction();
  useEffect(() => { if (item.data) setDraft(editable(item.data)); }, [item.data]);
  if (!item.data || !draft) return <Skeleton rows={5} />;
  const issue = problem("resources", draft);
  const save = async () => {
    const result = await run(() => saveDefinition(path, draft), "Settings saved");
    if (result) { item.reload(); onRowsChanged?.(); onTablesChanged?.(); }
  };
  return (
    <div className="resource-settings w-full flex-none px-gutter pb-12 pt-6 max-mobile:px-4">
      <div className="mx-auto flex w-[min(100%,720px)] flex-col gap-5">
        <header className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
          <div>
            <h2 className="text-title font-semibold">Settings</h2>
            <p className="mt-1 text-ui-sm text-muted">Details, API and danger zone for <span className="font-mono">{table}</span>.</p>
          </div>
          <div className="flex items-center gap-3">
            {issue && <span className="text-ui-sm text-danger">{issue}</span>}
            <Button size="sm" variant="primary" disabled={busy || !!issue} onClick={save}>Save settings</Button>
          </div>
        </header>
        <ResourceForm body={draft} patch={(changes) => setDraft((current) => current ? { ...current, ...changes } : current)} refs={refs} isNew={false} mode="settings" />
        <TableSettings env={env} table={table} resource={resource} onDeleted={onDeleted} onDisabled={onTablesChanged} embedded />
      </div>
    </div>
  );
}

/** A plain SQL table with no resource yet: its raw columns, and a way to define one from them. */
function UnclaimedSchema({ env, table, columns, onClaimed }) {
  const suggestion = useApi(envPath(env, "/schema/tables"));
  const [run, busy] = useAction();
  const [name, setName] = useState(table);
  const found = (suggestion.data?.data || []).find((t) => t.table === table);
  const claim = async () => {
    const definition = found.definition;
    const result = await run(async () => {
      await post(envPath(env, "/resources"), {
        name,
        table,
        primary_key: definition.primary_key,
        id_type: definition.id_type,
        timestamps: definition.timestamps,
        fields: definition.fields_,
        operations: {},
      });
      return post(envPath(env, `/resources/${name}/schema/acknowledge`), { note: `Imported from the existing table ${table}` });
    }, `${name} is in the API now`);
    if (result) onClaimed(name);
  };
  return (
    <div className="flex flex-col gap-3 [&.sm]:gap-1.5 [&.lg]:gap-5" style={{ padding: 16 }}>
      <p className="text-muted">This table is not in the API, so there are no rules for it and no history, only its columns.</p>
      <div className="min-w-0 flex-wrap flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ gap: 6 }}>
        {columns.map((c) => <Badge key={c.name}>{c.name} · {String(c.type).toLowerCase()}</Badge>)}
      </div>
      {suggestion.loading ? <Spinner /> : found ? (
        <div className="flex flex-col gap-3 [&.sm]:gap-1.5 [&.lg]:gap-5">
          <label className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5 small text-ui-sm text-muted" style={{ gap: 6 }}>Resource name
            <input className="font-mono text-ui-sm" value={name} onChange={(e) => setName(e.target.value)} style={{ width: 200 }} />
          </label>
          {found.problem && <Alert tone="warn">{found.problem}</Alert>}
          {found.skipped.length > 0 && <span className="text-xs font-book text-muted leading-[1.45]">Left out (not usable as field names): {found.skipped.join(", ")}</span>}
          <div className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5"><Button variant="primary" disabled={busy || !name.trim()} onClick={claim}><Icon name="database" size={14} />Put it in the API</Button></div>
        </div>
      ) : <span className="text-xs font-book text-muted leading-[1.45]">Reload the Columns tab once the table has finished loading to define a resource from it.</span>}
    </div>
  );
}

/** One line of a settings card: what it does on the left, its control on the right. */
function SettingRow({ title, action, children }) {
  return (
    <div className="flex items-center justify-between gap-6 px-4 py-3.5 [&+&]:border-t [&+&]:border-line">
      <div className="min-w-0">
        <div className="text-ui font-medium">{title}</div>
        <p className="mt-0.5 text-ui-sm leading-snug text-muted">{children}</p>
      </div>
      <div className="shrink-0">{action}</div>
    </div>
  );
}

/** Settings beyond the definition: pause the API, broadcast changes, and delete the table (which can be undone from Tables). */
export function TableSettings({ env, table, resource, onDeleted, onDisabled, embedded = false }) {
  const [run, busy] = useAction();
  const [confirming, setConfirming] = useState(false);
  const [typed, setTyped] = useState("");
  const [realtime, setRealtime] = useState(null);
  const disable = async () => {
    const path = envPath(env, `/resources/${resource}`);
    const result = await run(async () => {
      const current = await get(path);
      const operations = Object.fromEntries(Object.entries(current.operations || {}).map(([op, setting]) => [op, { ...setting, enabled: false }]));
      return put(path, { ...editable(current), operations });
    }, "The API is now off. Columns, rows and history are untouched.");
    if (result) onDisabled?.();
  };
  const toggleRealtime = async (value) => {
    const path = envPath(env, `/resources/${resource}`);
    const result = await run(async () => {
      const current = await get(path);
      return put(path, { ...editable(current), realtime: value });
    }, value ? "Broadcasting row changes to realtime subscribers." : "Stopped broadcasting row changes.");
    if (result) setRealtime(value);
  };
  const deleteTable = async () => {
    const result = await run(async () => {
      if (resource) return post(envPath(env, `/resources/${resource}/delete`), { confirm: table });
      return del(envPath(env, `/database/tables/${table}`));
    }, resource ? `${table} was deleted. Restore it from Recently deleted on the Tables page.` : `${table} is gone`);
    if (result) { setConfirming(false); setTyped(""); onDisabled?.(); onDeleted?.(); }
  };
  useEffect(() => {
    if (!resource) return;
    let cancelled = false;
    get(envPath(env, `/resources/${resource}`)).then((current) => { if (!cancelled) setRealtime(Boolean(current.realtime)); });
    return () => { cancelled = true; };
  }, [env, resource]);
  return (
    <div className={embedded ? "flex flex-col gap-5" : "flex max-w-[720px] flex-col gap-5 p-4"}>
      {resource && (
        <Card icon="bolt" title="API" description="Control how this table is reached." flush>
          <SettingRow title="Turn the API off" action={<Button size="sm" disabled={busy} onClick={disable}>Turn off</Button>}>
            Stops every operation (list, get, create, update, delete) on <span className="font-mono">{resource}</span>. Rows and columns are not touched, and you can turn operations back on in Access.
          </SettingRow>
          {!embedded && (
            <SettingRow title="Broadcast changes" action={<Switch size="sm" checked={realtime ?? false} onChange={toggleRealtime} disabled={busy} />}>
              Push row changes to subscribers of <span className="font-mono">resource:{resource}</span> and keep live queries on this table current.
            </SettingRow>
          )}
        </Card>
      )}
      <Card icon="trash" title="Danger zone" flush>
        <SettingRow title="Delete this table" action={<Button size="sm" variant="danger" disabled={busy} onClick={() => setConfirming(true)}><Icon name="trash" size={14} />Delete table</Button>}>
          {resource
            ? <>Removes <span className="font-mono">{table}</span> and its definition (columns, API and access rules). The rows are kept aside, so you can restore everything from Recently deleted.</>
            : <>Drops <span className="font-mono">{table}</span> and all of its rows. This cannot be undone.</>}
        </SettingRow>
      </Card>
      {confirming && (
        <Modal
          title={`Delete ${table}?`}
          onClose={() => { setConfirming(false); setTyped(""); }}
          footer={<><Button onClick={() => { setConfirming(false); setTyped(""); }}>Cancel</Button><Button variant="danger" disabled={busy || typed !== table} onClick={deleteTable}>Delete table</Button></>}
        >
          <div className="flex flex-col gap-4">
            <p className="m-0 text-ui text-muted">
              {resource
                ? <>The table and its definition are removed, and its API stops. Nothing is lost yet: the rows stay on one side and <b className="font-semibold text-fg">Restore</b> brings the table back exactly as it was. Delete it for good from Recently deleted.</>
                : <>This drops the table and all of its rows. It has no definition to restore from, so <b className="font-semibold text-fg">this cannot be undone</b>.</>}
            </p>
            <Field label={<>Type <span className="font-mono">{table}</span> to confirm</>}>
              <input className="font-mono text-ui-sm" autoFocus value={typed} onChange={(event) => setTyped(event.target.value)} placeholder={table} />
            </Field>
          </div>
        </Modal>
      )}
    </div>
  );
}

/** Deleted tables that can still come back: restore one with its rows and definition, or delete it for good. */
function DeletedTables({ env, onChanged, waiting }) {
  const list = useApi(envPath(env, "/schema/deleted"));
  const [run, busy] = useAction();
  const [forgetting, setForgetting] = useState(null);
  const rows = list.data?.data || [];
  if (waiting || list.loading || rows.length === 0) return null;
  const restore = async (row) => {
    const result = await run(() => post(envPath(env, `/schema/deleted/${row.id}/restore`), {}), `${row.name} is back`);
    if (result) { list.reload(); onChanged?.(); }
  };
  const forget = async () => {
    const row = forgetting;
    const result = await run(() => del(envPath(env, `/schema/deleted/${row.id}`)), `${row.table}'s rows were deleted for good`);
    if (result) { setForgetting(null); list.reload(); }
  };
  const when = (iso) => (iso ? new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "");
  return (
    <>
      <Card icon="undo" title="Recently deleted" description="Restoring brings back the table, its definition, its rows and its indexes." flush>
        {rows.map((row) => (
          <div key={row.id} className="flex items-center justify-between gap-4 px-4 py-3 [&+&]:border-t [&+&]:border-line">
            <div className="min-w-0">
              <div className="truncate font-mono text-ui-sm font-medium">{row.name}</div>
              <div className="mt-0.5 text-ui-sm text-muted">
                {row.columns} {row.columns === 1 ? "column" : "columns"}{row.rows != null && <> · {row.rows.toLocaleString()} {row.rows === 1 ? "row" : "rows"}</>} · deleted {when(row.deleted_at)}
              </div>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <Button size="sm" disabled={busy} onClick={() => setForgetting(row)}>Delete for good</Button>
              <Button size="sm" variant="primary" disabled={busy} onClick={() => restore(row)}>Restore</Button>
            </div>
          </div>
        ))}
      </Card>
      {forgetting && (
        <Modal
          title={`Delete ${forgetting.table} for good?`}
          onClose={() => setForgetting(null)}
          footer={<><Button onClick={() => setForgetting(null)}>Cancel</Button><Button variant="danger" disabled={busy} onClick={forget}>Delete for good</Button></>}
        >
          <p className="m-0 text-ui text-muted">
            The {forgetting.rows != null ? `${forgetting.rows.toLocaleString()} rows` : "rows"} kept aside are removed, and the table can no longer be restored. <b className="font-semibold text-fg">This cannot be undone.</b>
          </p>
        </Modal>
      )}
    </>
  );
}

function FilterButton({ columns, filter, onApply }) {
  const [draft, setDraft] = useState(filter || { column: columns[0] || "", op: "contains", value: "" });
  useEffect(() => { if (!draft.column && columns[0]) setDraft((d) => ({ ...d, column: columns[0] })); }, [columns]); // eslint-disable-line react-hooks/exhaustive-deps
  const needsValue = draft.op === "eq" || draft.op === "contains";
  return (
    <Popover
      label="Filter rows"
      width={320}
      align="end"
      trigger={(props) => <Button size="sm" className={filter ? "on" : ""} {...props}><Icon name="search" size={13} />{filter ? `${filter.column} ${filter.op === "contains" ? "∋" : filter.op === "eq" ? "=" : filter.op === "null" ? "is null" : "is not null"} ${filter.value || ""}`.trim() : "Filter"}</Button>}
    >
      {({ close }) => (
        <form className="tbl-pop" onSubmit={(e) => { e.preventDefault(); onApply(needsValue && !draft.value ? null : { ...draft }); close(); }}>
          <div className="pop-head flex items-center justify-between gap-2 p-[10px_12px_6px] [&_.eyebrow]:text-2xs [&_.eyebrow]:tracking-[0.06em]"><span className="eyebrow text-2xs font-bold uppercase tracking-[0.09em] text-faint">Filter rows</span></div>
          <div className="tbl-pop-body flex flex-col gap-2 p-[4px_12px_12px]">
            <Select value={draft.column} onChange={(e) => setDraft({ ...draft, column: e.target.value })} aria-label="Column">{columns.map((c) => <option key={c}>{c}</option>)}</Select>
            <Select value={draft.op} onChange={(e) => setDraft({ ...draft, op: e.target.value })} aria-label="Condition">
              <option value="contains">contains</option>
              <option value="eq">equals</option>
              <option value="null">is null</option>
              <option value="not_null">is not null</option>
            </Select>
            {needsValue && <input value={draft.value} onChange={(e) => setDraft({ ...draft, value: e.target.value })} placeholder="Value" aria-label="Value" />}
          </div>
          <div className="pop-foot flex flex-col gap-px p-1.5 border-t border-t-line tbl-pop-actions flex-row justify-end gap-1.5">
            {filter && <Button size="sm" onClick={() => { onApply(null); close(); }}>Clear</Button>}
            <Button size="sm" variant="primary" type="submit">Apply</Button>
          </div>
        </form>
      )}
    </Popover>
  );
}

function SortButton({ columns, sort, onApply }) {
  return (
    <Popover
      label="Sort rows"
      width={260}
      align="end"
      trigger={(props) => <Button size="sm" className={sort ? "on" : ""} {...props}><Icon name="chevronsUpDown" size={13} />{sort ? `${sort[0]} ${sort[1]}` : "Sort"}</Button>}
    >
      {({ close }) => (
        <>
          <div className="pop-head flex items-center justify-between gap-2 p-[10px_12px_6px] [&_.eyebrow]:text-2xs [&_.eyebrow]:tracking-[0.06em]"><span className="eyebrow text-2xs font-bold uppercase tracking-[0.09em] text-faint">Sort by</span>{sort && <button type="button" className="link-more inline-flex items-center gap-0.5 text-ui-sm font-semibold text-muted [&:hover]:text-fg" onClick={() => { onApply(null); close(); }}>Clear</button>}</div>
          <div className=" flex flex-col gap-px p-[2px_6px_6px] overflow-y-auto min-h-0" style={{ maxHeight: 320 }}>
            {columns.map((c) => (
              <div key={c} className="tbl-sort-row flex items-center gap-1 p-[4px_6px] rounded-xs text-ui-sm [&:hover]:bg-hover [&_button]:h-6 [&_button]:p-[0_8px] [&_button]:border [&_button]:border-line-strong [&_button]:rounded-xs [&_button]:bg-none [&_button]:text-muted [&_button]:text-caption [&_button]:cursor-pointer [&_button:hover]:text-fg [&_button:hover]:border-brand [&_button.on]:text-fg [&_button.on]:border-brand">
                <span className="font-mono text-ui-sm flex-1 min-w-0">{c}</span>
                <button type="button" role="menuitem" className={sort?.[0] === c && sort[1] === "asc" ? "on" : ""} onClick={() => { onApply([c, "asc"]); close(); }}>Asc</button>
                <button type="button" role="menuitem" className={sort?.[0] === c && sort[1] === "desc" ? "on" : ""} onClick={() => { onApply([c, "desc"]); close(); }}>Desc</button>
              </div>
            ))}
          </div>
        </>
      )}
    </Popover>
  );
}

/** A row opens ready to edit: typed inputs, only what changed is sent, Cmd/Ctrl+S saves. A table that is not yet a resource is shown read-only. */
function RowSheet({ table, row, columns, fields, env, resource, keyless, locked = false, schema, onClose, onUpdated }) {
  const toast = useToast();
  const pk = columns.find((c) => c.primary_key)?.name;
  const original = useMemo(
    () => Object.fromEntries(columns.map((c) => [c.name, kindOf(c, fields[c.name]) === "json" ? parsed(row[c.name]) : row[c.name]])),
    [columns, fields, row],
  );
  const [values, setValues] = useState(original);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const automatic = [pk, "created_at", "updated_at"].filter(Boolean);
  const editable = columns.filter((c) => !automatic.includes(c.name));
  const same = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
  const changed = editable.filter((c) => !same(values[c.name], original[c.name])).map((c) => c.name);
  const json = JSON.stringify(row, null, 2);
  const id = pk ? row[pk] : row.id;
  const save = async () => {
    if (!changed.length || busy || !resource) return;
    setError(null);
    setBusy(true);
    try {
      const body = Object.fromEntries(changed.map((name) => [name, values[name] ?? null]));
      await patch(envPath(env, `/resources/${resource}/records/${id}`), body);
      onUpdated?.();
      toast("Row saved", "ok");
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  const meta = columns.filter((c) => automatic.includes(c.name));
  return (
    <Sheet wide
      title={id != null ? `${table} · ${id}` : table}
      icon="resources"
      onClose={onClose}
      footer={
        <>
          <Button size="sm" className="mr-auto" onClick={async () => toast((await copyToClipboard(json)) ? "Row copied as JSON" : "Could not copy", "ok")}><Icon name="copy" size={14} /> Copy as JSON</Button>
        </>
      }
      changes={resource ? changed.length : 0} busy={busy} saveLabel="Save changes" onSave={resource ? save : undefined} onDiscard={() => setValues(original)}
    >
      {!resource && (
        <p className="m-0 rounded-sm bg-sunken p-[10px_14px] text-ui text-muted">{locked
          ? <><span className="font-mono">{schema}</span> is read-only. Only the public schema can be changed.</>
          : keyless
            ? "This table has no primary key of one column, so a single row cannot be changed here. Use the SQL editor."
            : "This table is not in the API, so its rows are read-only here. Put it in from the Columns tab to edit rows."}</p>
      )}
      {error && <div className="rounded-sm p-[11px_14px] text-ui text-danger bg-danger-soft border border-current/22" role="alert">{error}</div>}
      {meta.length > 0 && (
        <dl className="m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1.5 rounded-sm bg-sunken p-[12px_14px] text-ui-sm">
          {meta.map((c) => (
            <div key={c.name} className="contents">
              <dt className="font-mono text-muted">{c.name}</dt>
              <dd className="m-0 truncate font-mono">{row[c.name] == null ? "—" : String(row[c.name])}</dd>
            </div>
          ))}
        </dl>
      )}
      <RowForm
        columns={editable}
        fields={fields}
        values={values}
        readOnly={resource ? [] : editable.map((c) => c.name)}
        onChange={(name, value) => setValues((current) => ({ ...current, [name]: value }))}
      />
    </Sheet>
  );
}
