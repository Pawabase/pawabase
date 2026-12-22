import { usePage } from "../../lib/nav";
import { useEffect, useState } from "react";
import Layout from "../../components/Layout";
import { Select, Badge, Button, CopyText, Field, Loading, PageHead, SaveBar, Section, Switch, Table, useAction } from "../../components/ui";
import { envPath, put, useApi } from "../../lib/api";

const SOURCES = {
  data: "Data API",
  auth: "Sign-in",
  storage: "Storage",
  realtime: "Realtime",
  flows: "Flows",
  workers: "Jobs and schedules",
};
const TONES = { operational: "green", degraded: "yellow", outage: "red" };

/** The status page's own address: ``status.<project host>``, or ``<api address>/status`` when the host is an IP address (no subdomain possible). */
function statusAddress(apiUrl) {
  try {
    const url = new URL(apiUrl);
    if (/^[\d.]+$/.test(url.hostname) || url.hostname.includes(":")) return `${url.origin}/status`;
    url.hostname = `status.${url.hostname}`;
    return url.origin;
  } catch {
    return `${String(apiUrl || "").replace(/\/$/, "")}/status`;
  }
}

export default function Status({ env }) {
  const { gateway_url: gatewayUrl } = usePage().props;
  const base = envPath(env);
  const page = useApi(`${base}/status-page`);
  const [draft, setDraft] = useState(null);
  const [run, busy] = useAction();

  useEffect(() => {
    if (page.data && !draft) setDraft(page.data.settings);
  }, [page.data]);

  const set = (patch) => setDraft({ ...draft, ...patch });
  const setComponent = (i, patch) => set({ components: draft.components.map((c, n) => (n === i ? { ...c, ...patch } : c)) });
  const publicUrl = statusAddress(gatewayUrl);

  const save = async () => {
    if (await run(() => put(`${base}/status-page`, draft), "Status page saved")) page.reload();
  };

  return (
    <Layout title="Status page">
      <PageHead
        title="Status page"
        description="A public page for this project's own services: how each is doing now, with 90 days of history. Anyone can open it, no key needed. Nothing private is on it."
      />
      <SaveBar count={draft && page.data && JSON.stringify(draft) !== JSON.stringify(page.data.settings) ? 1 : 0} busy={busy} saveLabel="Save" message="Unsaved changes to the status page" onSave={save} onDiscard={() => setDraft(page.data.settings)} />
      <Loading state={page}>
        {(data) => draft && (
          <div className="flex flex-col gap-3 [&.sm]:gap-1.5 [&.lg]:gap-5 max-w-[920px] mx-auto">
            <Section icon="terminal" title="Page" description="On from the start. Each service is checked every minute and judged on its real traffic; turn it off to hide the page.">
              <div className="flex flex-col gap-4">
                <Switch checked={draft.enabled} onChange={(enabled) => set({ enabled })} label="Publish the status page" hint={draft.enabled ? <>Live at <CopyText text={publicUrl} label={publicUrl} /> · <a className="text-brand-fg hover:underline" href={publicUrl} target="_blank" rel="noreferrer">Open</a> · <a className="text-brand-fg hover:underline" href={publicUrl.endsWith("/status") ? `${publicUrl}.json` : `${publicUrl}/status.json`} target="_blank" rel="noreferrer">JSON</a></> : "Hidden: the address returns 404."} />
                <div className="grid grid-cols-2 gap-4 max-tablet:grid-cols-1 grid grid-cols-2 gap-[14px_16px] max-tablet:grid-cols-1">
                  <Field label="Title"><input value={draft.title} onChange={(e) => set({ title: e.target.value })} /></Field>
                  <Field label="Support link" optional><input value={draft.contact_url} onChange={(e) => set({ contact_url: e.target.value })} placeholder="https://example.com/support" /></Field>
                </div>
                <Field label="Description" optional><input value={draft.description} onChange={(e) => set({ description: e.target.value })} placeholder="How Acme is doing right now" /></Field>
              </div>
            </Section>
            <Section icon="layers" title="Components" description="What visitors see. Each is checked every minute, and a busy service that starts failing or slowing down shows as degraded on its own.">
              <Table
                rows={draft.components.map((c, i) => ({ ...c, i }))}
                empty="No components."
                columns={[
                  { label: "Name", render: (c) => <input value={c.name} onChange={(e) => setComponent(c.i, { name: e.target.value })} /> },
                  { label: "Watches", render: (c) => (
                    <Select value={c.source} onChange={(e) => setComponent(c.i, { source: e.target.value })}>
                      {data.sources.map((s) => <option key={s} value={s}>{SOURCES[s]}</option>)}
                    </Select>
                  ) },
                  { label: "Now", render: (c) => {
                    const live = data.preview?.components.find((x) => x.name === c.name);
                    return live ? <Badge tone={TONES[live.status]}>{live.status}{live.uptime != null ? ` · ${live.uptime}%` : ""}</Badge> : <span className="text-faint">—</span>;
                  } },
                  { label: "", render: (c) => <Button size="sm" variant="danger" onClick={() => set({ components: draft.components.filter((_, n) => n !== c.i) })}>Remove</Button> },
                ]}
              />
              <div className="self-start">
                <Button disabled={draft.components.length >= data.sources.length} onClick={() => { const source = data.sources.find((x) => !draft.components.some((c) => c.source === x)); set({ components: [...draft.components, { name: SOURCES[source], source, description: "" }] }); }}>Add component</Button>
              </div>
            </Section>
          </div>
        )}
      </Loading>
    </Layout>
  );
}
