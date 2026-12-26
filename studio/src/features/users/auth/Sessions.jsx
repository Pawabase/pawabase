import { useState } from "react";
import { Badge, Button, Field, Loading, Sheet, Table, useAction, when, Section } from "@/shared/components/ui";
import { del, useApi } from "@/app/core/api";
import { AUTH, Avatar, device, duration, useAuthConfig } from "@/features/users/auth/shared";
import { Icon } from "@/shared/components/icons";

/** Every active session in the environment, who holds it, and how long sessions last. */
export default function Sessions({ env, base }) {
  const sessions = useApi(`${base}/sessions`, { ...AUTH, interval: 60000 });
  const config = useAuthConfig(env);
  const [run, busy] = useAction();
  const [settingsOpen, setSettingsOpen] = useState(false);
  const end = async (row) => { if (await run(() => del(`${base}/sessions/${row.id}`, AUTH), "Session ended")) sessions.reload(); };
  return (
    <div className="flex flex-col gap-4">
            <Table
              framed
              state={sessions}
              rows={sessions.data?.data}
              search="sessions"
              filters={[{ any: "Any method", of: (s) => s.method }, { any: "Any organization", of: (s) => s.org }]}
              actions={<Button onClick={() => setSettingsOpen(true)}><Icon name="settings" size={14} />Session settings</Button>}
              empty="Nobody is signed in right now."
              columns={[
                { label: "User", sort: (s) => s.email, render: (s) => <span className="inline-flex min-w-0 items-center gap-2.5"><Avatar text={s.email} size={26} /><b>{s.email}</b></span> },
                { label: "Device", render: (s) => device(s.user_agent) },
                { label: "Address", render: (s) => <code>{s.ip || "—"}</code> },
                { label: "Method", render: (s) => <span className="inline-flex flex-wrap items-center gap-1.5"><Badge>{s.method}</Badge>{s.aal === "aal2" && <Badge tone="blue">MFA</Badge>}</span> },
                ...(sessions.data?.data.some((s) => s.org) ? [{ label: "Organization", render: (s) => s.org || <span className="text-faint">—</span> }] : []),
                { label: "Started", sort: (s) => s.created_at, render: (s) => when(s.created_at) },
                { label: "Last active", sort: (s) => s.last_refreshed_at || s.created_at, render: (s) => when(s.last_refreshed_at || s.created_at) },
                { label: "", render: (s) => <span className="flex justify-end gap-1"><Button size="sm" variant="ghost" disabled={busy} onClick={() => end(s)}>End session</Button></span> },
              ]}
            />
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
