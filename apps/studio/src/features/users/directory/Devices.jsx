import { useState } from "react";
import { Badge, Button, Card, Field, Loading, Modal, Switch, Table, useAction, when, Section } from "@/shared/components/ui";
import { Icon } from "@/shared/components/icons";
import { device as deviceName } from "@/features/users/auth/shared";
import { del, useApi } from "@/app/core/api";
import { AUTH, useAuthConfig, useSection } from "@/features/users/auth/shared";

/** Which devices people sign in from, and whether a known device may skip the second factor. */
export default function Devices({ env, base }) {
  const [configuring, setConfiguring] = useState(false);
  const devices = useApi(`${base}/devices`, { ...AUTH, interval: 30000 });
  const [run, busy] = useAction();
  const forget = async (row) => { if (await run(() => del(`${base}/users/${row.user_id}/devices/${row.id}`, AUTH), "Device forgotten")) devices.reload(); };
  const [search, setSearch] = useState("");
  const all = devices.data?.data || [];
  const rows = all.filter((d) => !search.trim() || `${d.user_email} ${d.label || ""} ${d.last_ip || ""}`.toLowerCase().includes(search.trim().toLowerCase()));
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-2">
        <label className="flex h-control w-[min(340px,100%)] items-center gap-2 rounded-control border border-field-line bg-field px-2.5 text-faint focus-within:border-brand focus-within:ring-3 focus-within:ring-brand/15 [&_input]:h-full [&_input]:min-h-0 [&_input]:min-w-0 [&_input]:flex-1 [&_input]:border-0 [&_input]:bg-transparent [&_input]:p-0 [&_input]:text-ui [&_input]:shadow-none [&_input:focus]:ring-0 [&_input:focus]:shadow-none"><Icon name="search" size={14} /><input placeholder="Search by person, device or address" value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Search devices" /></label>
        <span className="flex-1 min-w-0" />
        <span className="mr-1 text-ui-sm text-muted tabular-nums">{devices.data ? `${all.length.toLocaleString()} ${all.length === 1 ? "device" : "devices"}` : ""}</span>
        <Button onClick={() => setConfiguring(true)}><Icon name="settings" size={14} />Device settings</Button>
      </div>
      <Card bleed flush title="Devices">
        <Loading state={devices} empty="No devices yet. A device is recorded the first time someone signs in from it.">
          {() => (
            <Table
              rows={rows}
              empty={search ? "No device matches." : "No devices yet."}
              columns={[
                { label: "Person", key: "user_email", sort: (d) => d.user_email, render: (d) => <b>{d.user_email}</b> },
                { label: "Device", sort: (d) => d.label, render: (d) => <span className="flex min-w-0 flex-col gap-px [&_small]:text-caption [&_small]:text-faint"><span>{d.label || deviceName(d.user_agent)}</span>{d.user_agent && d.label && <small>{deviceName(d.user_agent)}</small>}</span> },
                { label: "Last address", render: (d) => <code>{d.last_ip || "—"}</code> },
                { label: "Sign-ins", sort: (d) => d.sign_ins, render: (d) => <span className="tabular-nums">{(d.sign_ins ?? 0).toLocaleString()}</span> },
                { label: "Trusted", render: (d) => (d.trusted ? <Badge tone="green">until {when(d.trusted_until)}</Badge> : <span className="text-faint">No</span>) },
                { label: "Last seen", sort: (d) => d.last_seen_at, render: (d) => when(d.last_seen_at) },
                { label: "", render: (d) => <span className="flex justify-end gap-1"><Button size="sm" variant="ghost" disabled={busy} onClick={() => forget(d)}>Forget</Button></span> },
              ]}
            />
          )}
        </Loading>
      </Card>
      {configuring && <DeviceConfiguration env={env} onClose={() => setConfiguring(false)} />}
    </div>
  );
}

function DeviceConfiguration({ env, onClose }) {
  const config = useAuthConfig(env);
  const [policy, setPolicy] = useSection(config, "devices");
  return (
    <Modal size="large" title="Device configuration" onClose={config.busy ? () => {} : onClose} changes={config.count} busy={config.busy} onSave={config.save} onDiscard={config.discard}>
      <Loading state={config.state}>
        {() => (
          <Section icon="users" title="Devices" description="Manage how browsers and apps are remembered when people sign in.">
            <Switch checked={policy.track} onChange={(v) => setPolicy({ track: v })} label="Track devices" hint="Recorded at sign-in, by the id the app or hosted page keeps." />
            <Switch checked={policy.notify_new} onChange={(v) => setPolicy({ notify_new: v })} label="Email when a new device signs in" hint="Not sent for a person's first ever sign-in." />
            <div className="grid grid gap-3.5 grid-cols-[repeat(auto-fill,_minmax(220px,_1fr))] [&.wide]:grid-cols-[repeat(auto-fill,_minmax(320px,_1fr))] [&.two]:grid-cols-2 max-navigation:[&.two]:grid-cols-1 grid-cols-2 gap-4 max-tablet:grid-cols-1">
              <Field label="Remember a device after two-step verification" hint="Days a device may skip the second factor. 0 always asks. Only a device with its own id can be remembered.">
                <div className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5"><input type="number" min={0} max={365} value={policy.remember_days} onChange={(e) => setPolicy({ remember_days: Math.min(365, Math.max(0, Number(e.target.value) || 0)) })} style={{ maxWidth: 120 }} /><span className="text-muted">days</span></div>
              </Field>
              <Field label="Devices per person" hint="0 is unlimited. Over the limit, the least recently used is forgotten.">
                <input type="number" min={0} max={100} value={policy.max_per_user} onChange={(e) => setPolicy({ max_per_user: Math.min(100, Math.max(0, Number(e.target.value) || 0)) })} style={{ maxWidth: 120 }} />
              </Field>
            </div>
          </Section>
        )}
      </Loading>
    </Modal>
  );
}
