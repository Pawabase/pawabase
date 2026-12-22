// The template library: every template with a live thumbnail, how often it is
// sent and by which flows; search, filters, folders and favourites; and a
// gallery of prebuilt templates to start from.

import { useEffect, useMemo, useState } from "react";
import { Icon } from "@/shared/components/icons";
import { Alert, Badge, Button, Card, Field, Modal, Popover, Segmented, Select, Table, useAction, when } from "@/shared/components/ui";
import { del, envPath, post, put, useApi } from "@/app/core/api";
import { Thumbnail } from "@/features/mail/common";
import { DEFAULT_THEME, renderEmail, sampleData } from "@/features/mail/editor/render";
import { BLANK, STARTERS } from "@/features/mail/editor/starters";
import { TEMPLATE_NAME } from "@/features/mail/TemplateWorkspace";

const STATUS_FILTERS = [["all", "All"], ["published", "Published"], ["draft", "Drafts"], ["archived", "Archived"]];

/** Sample values written into a rendered email, for thumbnails. Logic tags are dropped; the real preview renders on the server. */
function fillSample(html, variables) {
  const lookup = (data, path) => path.split(".").reduce((o, k) => (o && typeof o === "object" ? o[k] : undefined), data);
  const fill = (part, data) => part
    // Loops repeat once per sample item, with the item in scope.
    .replace(/\{%\s*for\s+(\w+)\s+in\s+([\w.]+)\s*%\}([\s\S]*?)\{%\s*endfor\s*%\}/g, (_, item, list, body) => {
      const items = lookup(data, list);
      return Array.isArray(items) ? items.map((value) => fill(body, { ...data, [item]: value })).join("") : "";
    })
    .replace(/\{\{\s*([A-Za-z_][\w.]*)\s*(?:\|\s*default\(("(?:[^"\\]|\\.)*")(?:\s*,\s*true)?\))?\s*\}\}/g, (_, path, fallback) => {
      const value = lookup(data, path);
      if (value !== undefined && value !== "" && typeof value !== "object") return String(value);
      return fallback ? JSON.parse(fallback) : "";
    });
  const visible = html
    .replace(/\{#[\s\S]*?#\}/g, "") // comments
    .replace(/\{%-?\s*macro\b[\s\S]*?\{%-?\s*endmacro\s*-?%\}/g, "") // macro definitions draw nothing by themselves
    .replace(/\{%\s*raw\s*%\}([\s\S]*?)\{%\s*endraw\s*%\}/g, "$1");
  return fill(visible, sampleData(variables)).replace(/\{%[^%]*%\}/g, "");
}

/** What a template looks like now: its draft when it has one. */
const currentHtml = (t) => (t.draft?.html || t.html || "");

/** ``createSignal`` is a number the page raises each time its "New template" button is pressed. */
export function Library({ env, kit, onOpen, createSignal = 0 }) {
  const base = envPath(env);
  const templates = useApi(`${base}/mail-templates`);
  const usage = useApi(`${base}/mail/templates/usage`);
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("all");
  const [folder, setFolder] = useState("");
  const [creating, setCreating] = useState(createSignal > 0);
  useEffect(() => { if (createSignal > 0) setCreating(true); }, [createSignal]);
  const [modal, setModal] = useState(null);
  const [run] = useAction();

  const rows = templates.data?.data || [];
  const folders = [...new Set([...(kit?.folders || []), ...rows.map((t) => t.folder)].filter(Boolean))].sort();
  const stateOf = (t) => (t.status === "archived" ? "archived" : t.status === "draft" && !t.html ? "draft" : "published");
  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = rows.filter((t) => {
      if (status === "all" ? stateOf(t) === "archived" : stateOf(t) !== status) return false;
      if (folder && t.folder !== folder) return false;
      if (q && ![t.name, t.subject, t.description, t.draft?.subject, ...(t.tags || [])].some((s) => String(s || "").toLowerCase().includes(q))) return false;
      return true;
    });
    return list.sort((a, b) => String(b.updated_at).localeCompare(String(a.updated_at)));
  }, [rows, query, status, folder]);

  const save = (t, patch, message) => run(() => put(`${base}/mail-templates/${encodeURIComponent(t.name)}`, { ...t, ...patch }), message).then((ok) => ok && templates.reload());
  const remove = async (t) => {
    const use = usage.data?.data?.[t.name];
    const warning = use?.flows?.length ? `\n\nThese flows send it and will fail: ${use.flows.join(", ")}.` : "";
    if (!confirm(`Delete ${t.name}? Its version history goes too.${warning}`)) return;
    if (await run(() => del(`${base}/mail-templates/${encodeURIComponent(t.name)}`), "Template deleted")) templates.reload();
  };

  const sent = (t) => usage.data?.data?.[t.name]?.last_30_days;
  const flowsOf = (t) => usage.data?.data?.[t.name]?.flows || [];
  const label = (t) => {
    const state = stateOf(t);
    if (state === "published") return t.draft ? ["Unpublished changes", "yellow"] : ["Published", "green"];
    return state === "draft" ? ["Draft", "yellow"] : ["Archived", ""];
  };

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-2 [&>[data-popover]]:w-auto [&>[data-popover]]:min-w-[150px]">
        <div className="relative flex max-w-80 flex-[1_1_220px] items-center [&>svg]:pointer-events-none [&>svg]:absolute [&>svg]:left-2.5 [&>svg]:text-faint [&_input]:pl-8"><Icon name="search" size={14} /><input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search names, subjects and tags" aria-label="Search templates" /></div>
        <Segmented value={status} onChange={setStatus} options={STATUS_FILTERS} />
        {folders.length > 0 && <Select value={folder} onChange={(e) => setFolder(e.target.value)} aria-label="Folder"><option value="">Every folder</option>{folders.map((f) => <option key={f} value={f}>{f}</option>)}</Select>}
      </div>

      <Card flush title="Templates">
        {templates.loading && !templates.data ? <p className="m-0 px-4 py-6 text-ui text-muted">Loading templates…</p> : rows.length === 0 ? (
          <p className="m-0 px-4 py-6 text-ui text-muted">No templates yet. Press <b className="text-fg">New template</b> to start from a welcome, receipt or password reset email.</p>
        ) : shown.length === 0 ? (
          <p className="m-0 px-4 py-6 text-ui text-muted">No template matches{query ? ` “${query}”` : ""}.</p>
        ) : (
          <Table
            rows={shown}
            onRowClick={(t) => onOpen(t.name)}
            columns={[
              { label: "Name", render: (t) => <b className="font-mono">{t.name}{t.favorite && <span className="ml-1.5 text-brand" title="Favourite">★</span>}</b> },
              { label: "Subject", render: (t) => <span className="inline-block max-w-[360px] truncate align-bottom">{t.draft?.subject || t.subject || <span className="text-faint">—</span>}</span> },
              { label: "Sent, 30 days", render: (t) => <span className="tabular-nums">{usage.loading && !usage.data ? "…" : sent(t) ?? 0}</span> },
              { label: "Used by", render: (t) => (flowsOf(t).length ? <span title={flowsOf(t).join(", ")}>{flowsOf(t).length} flow{flowsOf(t).length === 1 ? "" : "s"}</span> : <span className="text-faint">—</span>) },
              { label: "State", render: (t) => { const [text, tone] = label(t); return <Badge tone={tone}>{text}</Badge>; } },
              { label: "Edited", render: (t) => <span className="text-muted">{when(t.updated_at)}</span> },
              { label: "", render: (t) => (
                <span onClick={(e) => e.stopPropagation()} className="flex justify-end">
                  <Popover align="end" width={200} label="Template actions" trigger={(props) => <button type="button" className="inline-grid size-7 place-items-center rounded-control border border-transparent bg-transparent text-heading leading-none text-muted transition-colors hover:border-line-strong hover:text-fg" {...props}>⋯</button>}>
                    {({ close }) => (<div className="flex flex-col p-1 [&_button]:w-full [&_button]:rounded-chip [&_button]:px-2.5 [&_button]:py-2 [&_button]:text-left [&_button]:text-ui [&_button]:text-fg [&_button:hover]:bg-hover [&_button.danger]:text-danger" onClick={(e) => e.target.closest("button") && close(false)}>
                      <button type="button" onClick={() => setModal({ kind: "duplicate", t })}>Duplicate</button>
                      <button type="button" onClick={() => setModal({ kind: "rename", t })}>Rename</button>
                      <button type="button" onClick={() => setModal({ kind: "folder", t })}>Move to folder</button>
                      <button type="button" onClick={() => save(t, { favorite: !t.favorite })}>{t.favorite ? "Remove favourite" : "Favourite"}</button>
                      {stateOf(t) === "archived"
                        ? <button type="button" onClick={() => save(t, { status: t.html ? "published" : "draft" }, "Restored from the archive")}>Unarchive</button>
                        : <button type="button" onClick={() => save(t, { status: "archived" }, "Archived")}>Archive</button>}
                      <button type="button" className="danger" onClick={() => remove(t)}>Delete</button>
                    </div>)}
                  </Popover>
                </span>
              ) },
            ]}
          />
        )}
      </Card>

      {creating && <NewTemplate env={env} kit={kit} existing={rows.map((t) => t.name)} onClose={() => setCreating(false)} onCreated={(name) => { setCreating(false); templates.reload(); onOpen(name); }} />}
      {modal?.kind === "rename" && <RenameModal base={base} t={modal.t} usage={usage.data?.data?.[modal.t.name]} onClose={() => setModal(null)} onDone={() => { setModal(null); templates.reload(); usage.reload(); }} />}
      {modal?.kind === "duplicate" && <CopyModal base={base} t={modal.t} existing={rows.map((t) => t.name)} onClose={() => setModal(null)} onDone={(name) => { setModal(null); templates.reload(); onOpen(name); }} />}
      {modal?.kind === "folder" && <FolderModal t={modal.t} folders={folders} onClose={() => setModal(null)} onSave={(value) => { save(modal.t, { folder: value }, value ? `Moved to ${value}` : "Removed from its folder"); setModal(null); }} />}
    </div>
  );
}

// ── creating ──────────────────────────────────────────────────────────

function uniqueName(base, existing) {
  let name = base.replace(/[^a-z0-9_-]+/g, "_").replace(/^[^a-z]+/, "") || "template";
  if (!existing.includes(name)) return name;
  let i = 2;
  while (existing.includes(`${name}_${i}`)) i += 1;
  return `${name}_${i}`;
}

function NewTemplate({ env, kit, existing, onClose, onCreated }) {
  const [picked, setPicked] = useState(null);
  const [name, setName] = useState("");
  const [run, busy] = useAction();
  const theme = { ...DEFAULT_THEME, ...(kit?.brand || {}) };
  const options = [BLANK, ...STARTERS];
  const previews = useMemo(() => Object.fromEntries(options.map((s) => [s.key, fillSample(renderEmail({ doc: s.doc, theme, subject: s.subject, preheader: s.preheader }).html, s.variables)])), [kit]); // eslint-disable-line react-hooks/exhaustive-deps
  const choose = (s) => { setPicked(s); setName(uniqueName(s.key === "blank" ? "untitled" : s.key, existing)); };
  const create = async () => {
    const out = renderEmail({ doc: picked.doc, theme, subject: picked.subject, preheader: picked.preheader });
    const created = await run(() => post(envPath(env, "/mail-templates"), {
      name, description: picked.description, status: "draft", subject: "", preheader: "", html: "", text: "", category: picked.category,
      variables: picked.variables,
      draft: { subject: picked.subject, preheader: picked.preheader, html: out.html, text: out.text, design: { doc: picked.doc, theme }, saved_at: new Date().toISOString() },
    }), "Template created");
    if (created) onCreated(created.name);
  };
  return (
    <Modal title={picked ? `New template from “${picked.name}”` : "New template"} onClose={onClose} footer={picked ? <><Button onClick={() => setPicked(null)}>Back</Button><Button variant="primary" disabled={busy || !TEMPLATE_NAME.test(name) || existing.includes(name)} onClick={create}>Create and edit</Button></> : <Button onClick={onClose}>Cancel</Button>}>
      {picked ? (
        <div className="grid grid-cols-[220px_minmax(0,1fr)] items-start gap-4 max-phone:grid-cols-1 [&>:first-child]:rounded-control [&>:first-child]:border [&>:first-child]:border-line-strong">
          <Thumbnail html={previews[picked.key]} height={300} />
          <div className="flex flex-col gap-3">
            <Field label="Name" hint={existing.includes(name) ? "A template with this name already exists." : "Your code and flows send it by this name."}>
              <input className="font-mono" autoFocus value={name} onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === "Enter" && create()} />
            </Field>
            <p className="text-ui-sm leading-normal text-muted">{picked.description} It starts as a draft: publish it when it's ready to send.</p>
          </div>
        </div>
      ) : (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(190px,1fr))] gap-3">
          {options.map((s) => (
            <button key={s.key} type="button" className="flex flex-col gap-[3px] overflow-hidden rounded-control border border-line-strong bg-surface pb-2.5 text-left text-fg transition-colors hover:border-line-hover [&>:first-child]:mb-[7px] [&>:first-child]:border-b [&>:first-child]:border-line [&_b]:px-2.5 [&_b]:text-ui [&_small]:px-2.5 [&_small]:text-caption [&_small]:leading-[1.4] [&_small]:text-muted" onClick={() => choose(s)}>
              <Thumbnail html={previews[s.key]} height={170} />
              <b>{s.name}</b>
              <small>{s.description}</small>
            </button>
          ))}
        </div>
      )}
    </Modal>
  );
}

function RenameModal({ base, t, usage, onClose, onDone }) {
  const [name, setName] = useState(t.name);
  const [run, busy] = useAction();
  const [flows, setFlows] = useState(null);
  const go = async () => {
    const out = await run(() => post(`${base}/mail-templates/${encodeURIComponent(t.name)}/rename`, { to: name }), "Renamed");
    if (!out) return;
    if (out.flows_to_update?.length) setFlows(out.flows_to_update);
    else onDone();
  };
  if (flows) {
    return (
      <Modal title="Renamed" onClose={onDone} footer={<Button variant="primary" onClick={onDone}>Done</Button>}>
        <p>These flows still send <code>{t.name}</code>. Open each and pick <code>{name}</code> in its Send email step: {flows.join(", ")}.</p>
      </Modal>
    );
  }
  return (
    <Modal title={`Rename ${t.name}`} onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={busy || !TEMPLATE_NAME.test(name) || name === t.name} onClick={go}>Rename</Button></>}>
      <div className="flex flex-col gap-3">
        <Field label="New name"><input className="font-mono" autoFocus value={name} onChange={(e) => setName(e.target.value)} /></Field>
        {usage?.flows?.length > 0 && <Alert tone="warn">Sent by {usage.flows.join(", ")}. Update those flows after renaming.</Alert>}
        <p className="text-ui-sm leading-normal text-muted">Code that sends this template by name must use the new name too.</p>
      </div>
    </Modal>
  );
}

function CopyModal({ base, t, existing, onClose, onDone }) {
  const [name, setName] = useState(uniqueName(`${t.name}_copy`, existing));
  const [run, busy] = useAction();
  const go = async () => {
    const draft = t.draft || { subject: t.subject, preheader: t.preheader, html: t.html, text: t.text, design: t.design, saved_at: new Date().toISOString() };
    const created = await run(() => post(`${base}/mail-templates`, { ...t, name, status: "draft", favorite: false, subject: "", preheader: "", html: "", text: "", design: null, draft }), "Duplicated");
    if (created) onDone(created.name);
  };
  return (
    <Modal title={`Duplicate ${t.name}`} onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={busy || !TEMPLATE_NAME.test(name) || existing.includes(name)} onClick={go}>Duplicate</Button></>}>
      <Field label="Name of the copy" hint="The copy starts as a draft."><input className="font-mono" autoFocus value={name} onChange={(e) => setName(e.target.value)} /></Field>
    </Modal>
  );
}

function FolderModal({ t, folders, onClose, onSave }) {
  const [value, setValue] = useState(t.folder || "");
  return (
    <Modal title={`Move ${t.name}`} onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" onClick={() => onSave(value.trim())}>Move</Button></>}>
      <div className="flex flex-col gap-3">
        <Field label="Folder" hint="Pick one, type a new name, or leave empty for no folder.">
          <input list="mail-folder-list" autoFocus value={value} onChange={(e) => setValue(e.target.value)} placeholder="No folder" />
          <datalist id="mail-folder-list">{folders.map((f) => <option key={f} value={f} />)}</datalist>
        </Field>
      </div>
    </Modal>
  );
}
