import { useState } from "react";
import { Badge, Button, Card, Field, Loading, Sheet, Table, useAction, when, Section } from "@/shared/components/ui";
import { del, useApi } from "@/app/core/api";
import { AUTH, Avatar, device, duration, useAuthConfig } from "@/features/users/auth/shared";
import { Icon } from "@/shared/components/icons";

/** Every active session in the environment, who holds it, and how long sessions last. */
export default function Sessions({ env, base }) {
  const sessions = useApi(`${base}/sessions`, { ...AUTH, interval: 20000 });
  const config = useAuthConfig(env);
  const [run, busy] = useAction();
  const [settingsOpen, setSettingsOpen] = useState(false);
  const rows = sessions.data?.data || [];
  const end = async (row) => { if (await run(() => del(`${base}/sessions/${row.id}`, AUTH), "Session ended")) sessions.reload(); };
  const [search, setSearch] = useState("");
  const shown = rows.filter((r) => !search.trim() || `${r.email} ${r.ip || ""} ${r.org || ""}`.toLowerCase().includes(search.trim().toLowerCase()));
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-2">
        <label className="flex h-control w-[min(340px,100%)] items-center gap-2 rounded-control border border-field-line bg-field px-2.5 text-faint focus-within:border-brand focus-within:ring-3 focus-within:ring-brand/15 [&_input]:h-full [&_input]:min-h-0 [&_input]:min-w-0 [&_input]:flex-1 [&_input]:border-0 [&_input]:bg-transparent [&_input]:p-0 [&_input]:text-ui [&_input]:shadow-none [&_input:focus]:ring-0 [&_input:focus]:shadow-none"><Icon name="search" size={14} /><input placeholder="Search by person, address or organization" value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Search sessions" /></label>
        <span className="flex-1 min-w-0" />
        <span className="mr-1 text-ui-sm text-muted tabular-nums">{sessions.data ? `${rows.length.toLocaleString()} signed in` : ""}</span>
        <Button onClick={() => setSettingsOpen(true)}><Icon name="settings" size={14} />Session settings</Button>
      </div>
      <Card bleed flush title="Signed in now">
        <Loading state={sessions} empty="Nobody is signed in right now.">
          {() => (
            <Table
              rows={shown}
              empty={search ? "No session matches." : "Nobody is signed in right now."}
              columns={[
                { label: "User", sort: (s) => s.email, render: (s) => <span className="inline-flex min-w-0 items-center gap-2.5"><Avatar text={s.email} size={26} /><b>{s.email}</b></span> },
                { label: "Device", render: (s) => device(s.user_agent) },
                { label: "Address", render: (s) => <code>{s.ip || "—"}</code> },
                { label: "Method", render: (s) => <span className="inline-flex flex-wrap items-center gap-1.5"><Badge>{s.method}</Badge>{s.aal === "aal2" && <Badge tone="blue">MFA</Badge>}</span> },
                { label: "Organization", render: (s) => s.org || <span className="text-faint">—</span> },
                { label: "Started", sort: (s) => s.created_at, render: (s) => when(s.created_at) },
                { label: "Last active", sort: (s) => s.last_refreshed_at || s.created_at, render: (s) => when(s.last_refreshed_at || s.created_at) },
                { label: "", render: (s) => <span className="flex justify-end gap-1"><Button size="sm" variant="ghost" disabled={busy} onClick={() => end(s)}>End session</Button></span> },
              ]}
            />
          )}
        </Loading>
      </Card>
      {settingsOpen && (
        <Sheet
          icon="clock"
          title="Session settings"
          subtitle="Access tokens are short and refresh quietly. A refresh token that is used twice ends the whole session, on the assumption it was stolen."
          onClose={() => setSettingsOpen(false)}
          changes={config.count} busy={config.busy} onSave={config.save} onDiscard={config.discard}
        >
          <Loading state={config.state}>
            {() => (
              <Section icon="clock" title="Sessions" description="How long people stay signed in. Changes reach sign-ins within about 10 seconds, and apply to sessions that start after that.">
            <div className="grid grid gap-3.5 grid-cols-[repeat(auto-fill,_minmax(220px,_1fr))] [&.wide]:grid-cols-[repeat(auto-fill,_minmax(320px,_1fr))] [&.two]:grid-cols-2 max-navigation:[&.two]:grid-cols-1 grid-cols-2 gap-4 max-tablet:grid-cols-1">
                  <Field label="Access token lifetime" hint={`Seconds. Now ${duration(config.value.access_ttl)}.`}><input type="number" min={60} value={config.value.access_ttl} onChange={(e) => config.set({ access_ttl: Number(e.target.value) || 900 })} /></Field>
                  <Field label="Refresh token lifetime" hint={`Seconds. Now ${duration(config.value.refresh_ttl)}. This is how long someone stays signed in without activity.`}><input type="number" min={3600} value={config.value.refresh_ttl} onChange={(e) => config.set({ refresh_ttl: Number(e.target.value) || 2592000 })} /></Field>
                </div>
                <Field label="Sessions per user" hint="0 is unlimited. Over the limit, the oldest session ends when a new one starts.">
                  <input type="number" min={0} max={100} value={config.value.max_sessions || 0} onChange={(e) => config.set({ max_sessions: Math.max(0, Number(e.target.value) || 0) })} style={{ maxWidth: 160 }} />
                </Field>
              </Section>
            )}
          </Loading>
        </Sheet>
      )}
    </div>
  );
}
