import { useEffect, useMemo, useState } from "react";
import { Badge, Button, Card, CopyText, Field, Loading, Modal, SaveBar, Select, Switch, TagInput, useAction } from "@/shared/components/ui";
import { fn, orgs } from "@/app/cloud/pawabase";
import { SetupCells } from "@/shared/ui/loader";

// The project itself, from inside Studio, in the same cards as the other Settings pages: its details, what it is, what it may use,
// who can reach it, and what only its owners do (protect, pause, move, delete).

const STATE_TONES = { running: "green", paused: "", creating: "", failed: "red" };
const ROLE_ORDER = { owner: 0, admin: 1, member: 2, viewer: 3 };

const dated = (iso) => (iso ? new Date(iso).toLocaleDateString(undefined, { year: "numeric", month: "long", day: "numeric" }) : "—");

function Confirm({ title, word, action, tone = "danger", busy, body, onClose, onConfirm }) {
  const [value, setValue] = useState("");
  return (
    <Modal title={title} onClose={onClose} footer={<><Button onClick={onClose} disabled={busy}>Cancel</Button><Button variant={tone} disabled={busy || value !== word} onClick={onConfirm}>{action}</Button></>}>
      <p className="text-muted" style={{ margin: 0 }}>{body}</p>
      <Field label={`Type ${word} to confirm`}><input autoFocus value={value} onChange={(e) => setValue(e.target.value)} autoComplete="off" /></Field>
    </Modal>
  );
}

/** A read-only fact inside a card: its name beside its value. */
function Fact({ label, children }) {
  return <div className="flex min-h-11 items-center justify-between gap-6 py-1.5 text-body [&+&]:border-t [&+&]:border-line [&>span]:flex-none [&>span]:text-muted [&>div]:flex [&>div]:min-w-0 [&>div]:items-center [&>div]:justify-end [&>div]:gap-2.5 [&>div]:text-right [&_code]:text-ui-sm"><span>{label}</span><div>{children}</div></div>;
}

const percent = (value) => (value == null ? "—" : `${value}%`);
const bytes = (value) => {
  if (value == null) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let n = value, i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i += 1; }
  return `${n.toFixed(n >= 10 || i === 0 ? 0 : 1)} ${units[i]}`;
};

/** A dedicated project's own server: where it runs, its size, how setup is going, and the health its monitoring agent last reported. */
function ServerCard({ server }) {
  const h = server.health || {};
  const seen = server.last_seen_at ? new Date(server.last_seen_at).toLocaleString() : "Not reported yet";
  return (
    <Card icon="database" title="Dedicated database" description="This project's database runs on a server of its own; its files are in its bucket, like every project's. Health is read every minute.">
      <div className="flex flex-col">
        <Fact label="Region">{server.region?.name || "—"}</Fact>
        <Fact label="Spec">{server.size?.name}{server.size?.vcpus ? ` · ${server.size.vcpus} vCPU · ${server.size.memory_gb} GB` : ""}</Fact>
        <Fact label="Disk">{server.disk_gb ? `${server.disk_gb} GB` : "—"}</Fact>
        {server.status !== "ready" && <Fact label="Setup"><span>{server.stage}</span>{server.status === "failed" ? <Badge tone="red">Failed</Badge> : <SetupCells columns={16} progress={(server.progress?.step || 0) / (server.progress?.steps || 1)} label={`Setting up: ${server.stage}`} />}</Fact>}
        <Fact label="CPU">{percent(h.cpu_percent)}</Fact>
        <Fact label="Memory">{percent(h.memory_percent)}</Fact>
        <Fact label="Disk used">{percent(h.data_disk_percent)}</Fact>
        <Fact label="Database connections">{h.database_connections ?? "—"}</Fact>
        <Fact label="Database size">{bytes(h.database_bytes)}</Fact>
        <Fact label="Last report">{seen}</Fact>
      </div>
    </Card>
  );
}

export default function ProjectSettings({ slug, env }) {
  const [project, setProject] = useState(null);
  const [error, setError] = useState(null);
  const [draft, setDraft] = useState(null);
  const [targets, setTargets] = useState([]);
  const [to, setTo] = useState("");
  const [dialog, setDialog] = useState(null);
  const [run, busy] = useAction();

  const original = (p) => ({ name: p.name, description: p.description || "", labels: p.settings?.labels || [] });
  const load = async () => {
    try {
      const detail = await fn("projects.get", { project: slug });
      setProject(detail);
      setDraft(original(detail));
    } catch (e) { setError(e); }
  };
  useEffect(() => { load(); }, [slug]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!project) return;
    orgs.mine().then((all) => setTargets(all.filter((o) => o.slug !== project.organization && ["owner", "admin"].includes(o.role)))).catch(() => setTargets([]));
  }, [project?.organization]); // eslint-disable-line react-hooks/exhaustive-deps

  const people = useMemo(() => [...(project?.members || [])].sort((a, b) => (ROLE_ORDER[a.role] ?? 9) - (ROLE_ORDER[b.role] ?? 9)), [project]);
  const toDashboard = () => window.location.assign(`/${project.organization}/projects`);
  const changed = project && draft ? ["name", "description", "labels"].filter((k) => JSON.stringify(draft[k]) !== JSON.stringify(original(project)[k])).length : 0;
  const save = async () => {
    const ok = await run(async () => {
      if (draft.name !== project.name || draft.description !== (project.description || "")) await fn("projects.update", { project: slug, name: draft.name.trim(), description: draft.description.trim() });
      if (JSON.stringify(draft.labels) !== JSON.stringify(project.settings?.labels || [])) await fn("projects.configure", { project: slug, labels: draft.labels });
    }, "Saved");
    if (ok) load();
  };

  return <>
    <Loading state={{ error, data: project, loading: !project && !error }}>
      {() => !project || !draft ? null : (
        <div className="flex flex-col gap-4 mx-auto w-full max-w-[760px] flex flex-col gap-5">
          <SaveBar count={changed} busy={busy} canSave={!!draft.name.trim()} onSave={save} onDiscard={() => setDraft(original(project))} saveLabel="Save changes" />

          <Card icon="projects" title="Details" description="Shown wherever this project is listed.">
            <div className="flex flex-col gap-3">
              <Field label="Name"><input maxLength={80} value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} /></Field>
              <Field label="Description" optional hint="A line about what this project is for."><input maxLength={300} value={draft.description} onChange={(e) => setDraft({ ...draft, description: e.target.value })} /></Field>
              <Field label="Labels" optional hint="Short tags to tell projects apart, like prod or internal."><TagInput value={draft.labels} onChange={(labels) => setDraft({ ...draft, labels: labels.slice(0, 8) })} /></Field>
            </div>
          </Card>

          <Card icon="org" title="About this project" description="Use the project ID when you contact support or call the platform API.">
            <div className="flex flex-col">
              <Fact label="Project ID"><CopyText text={project.id} label="project ID" /></Fact>
              <Fact label="URL name"><CopyText text={project.slug} label="URL name" /></Fact>
              {project.endpoints?.api && <Fact label="API address"><CopyText text={project.endpoints.api} label="API address" /></Fact>}
              <Fact label="Status"><Badge tone={STATE_TONES[project.state]}>{project.state}</Badge></Fact>
              <Fact label="Plan"><span>{project.plan?.name || "Free"}</span><a className="border-0 bg-transparent p-0 text-ui-sm whitespace-nowrap text-brand-fg hover:underline" href={`/${project.organization}/billing/plans`}>Change plan</a></Fact>
              <Fact label="Region">{project.region || "—"}</Fact>
              <Fact label="Organization">{project.organization}</Fact>
              <Fact label="Created">{dated(project.created_at)}{project.created_by_email ? ` by ${project.created_by_email}` : ""}</Fact>
            </div>
          </Card>

          {project.server && <ServerCard server={project.server} />}

          <Card icon="team" title="People with access" description={`Everyone in ${project.organization} can reach this project, with the role they hold there.`}
            actions={<Button size="sm" onClick={() => window.location.assign(`/${project.organization}/settings/team`)}>Manage team</Button>}>
            <div className="flex flex-col [&>div]:flex [&>div]:min-h-13 [&>div]:items-center [&>div]:gap-3 [&>div+div]:border-t [&>div+div]:border-line">
              {people.map((m) => (
                <div key={m.user_id}>
                  <span className="grid size-[30px] flex-none place-items-center rounded-full border border-line-strong text-xs leading-none font-semibold text-muted">{(m.name || m.email).slice(0, 1).toUpperCase()}</span>
                  <span className="flex min-w-0 flex-1 flex-col text-body [&_span]:text-ui-sm [&_span]:text-muted"><b>{m.name || m.email}</b>{m.name && <span>{m.email}</span>}</span>
                  <Badge tone={m.role === "owner" ? "green" : ""}>{m.role}</Badge>
                </div>
              ))}
            </div>
          </Card>

          <Card icon="policies" title="Deletion protection" description="Guard against deleting or moving this project by mistake.">
            <Switch checked={project.settings.protected} onChange={(on) => run(() => fn("projects.configure", { project: slug, protected: on }), on ? "Protection on" : "Protection off").then((ok) => ok && load())}
              label="Protect this project" hint="While on, the project can't be deleted or transferred. Turn it off first to do either." />
          </Card>

          <Card icon="clock" title={project.state === "paused" ? "Restart project" : "Pause project"} description="Pausing closes Studio and the project's API address. Its data, environments and settings are kept.">
            <div className="flex items-center gap-2 min-w-0"><Button disabled={busy || !["running", "paused"].includes(project.state)} onClick={() => setDialog("pause")}>{project.state === "paused" ? "Restart project" : "Pause project"}</Button></div>
          </Card>

          <Card icon="send" title="Transfer project" description="Move this project, with its data and keys, to another organization you administer. Its limits follow that organization's plan.">
            {targets.length === 0 ? <p className="text-ui-sm leading-normal text-muted">You don't administer another organization.</p> : (
              <div className="flex flex-col gap-3">
                <Field label="Organization"><Select value={to} onChange={(e) => setTo(e.target.value)}><option value="">Choose an organization</option>{targets.map((o) => <option key={o.slug} value={o.slug}>{o.name}</option>)}</Select></Field>
                <div className="flex items-center gap-2 min-w-0"><Button disabled={!to || busy || project.settings.protected} onClick={() => setDialog("transfer")}>Transfer project</Button></div>
              </div>
            )}
          </Card>

          <Card icon="trash" title="Delete project" description="Removes every table, file and user in this project for good.">
            <div className="flex items-center gap-2 min-w-0"><Button variant="danger" disabled={busy || project.settings.protected} onClick={() => setDialog("delete")}>Delete project</Button>{project.settings.protected && <span className="text-muted">Turn off deletion protection first.</span>}</div>
          </Card>

          {dialog === "pause" && (project.state === "paused" ? (
            <Modal title="Restart this project?" onClose={() => setDialog(null)} footer={<><Button onClick={() => setDialog(null)}>Cancel</Button><Button variant="primary" disabled={busy} onClick={async () => { if (await run(() => fn("projects.set_state", { project: slug, running: true }), "Project restarting: about a minute")) { setDialog(null); load(); } }}>Restart</Button></>}>
              <p className="text-muted" style={{ margin: 0 }}>The project's address and Studio open again.</p>
            </Modal>
          ) : (
            <Confirm title="Pause this project?" word={project.slug} action="Pause project" tone="primary" busy={busy} body="Studio and the project's address close until you restore it from the dashboard. Nothing is deleted." onClose={() => setDialog(null)}
              onConfirm={async () => { if (await run(() => fn("projects.set_state", { project: slug, running: false }), "Project paused")) toDashboard(); }} />
          ))}
          {dialog === "transfer" && (
            <Confirm title={`Move to ${to}?`} word={project.slug} action="Transfer project" tone="primary" busy={busy}
              body={`${project.name} leaves ${project.organization} and joins ${to}. People in ${project.organization} lose access to it; people in ${to} gain it.`} onClose={() => setDialog(null)}
              onConfirm={async () => { if (await run(() => fn("projects.transfer", { project: slug, to }), `Moved to ${to}`)) window.location.assign(`/${to}/projects`); }} />
          )}
          {dialog === "delete" && (
            <Confirm title="Delete this project?" word={project.slug} action="Delete project" busy={busy} body="Every table, file and user in it is removed for good. This cannot be undone." onClose={() => setDialog(null)}
              onConfirm={async () => { if (await run(() => fn("projects.delete", { project: slug }), "Deletion started")) toDashboard(); }} />
          )}
        </div>
      )}
    </Loading>
  </>;
}
