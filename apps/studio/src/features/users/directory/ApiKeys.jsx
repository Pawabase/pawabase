import { Icon } from "@/shared/components/icons";
import { useState } from "react";
import { Badge, Button, Field, Loading, Modal, Switch, Table, useAction, when, Section } from "@/shared/components/ui";
import { del, useApi } from "@/app/core/api";
import { AUTH, useAuthConfig, useSection } from "@/features/users/auth/shared";

/** Keys people create for themselves to call the API as themselves. */
export default function ApiKeys({ env, base }) {
  const [configuring, setConfiguring] = useState(false);
  const keys = useApi(`${base}/api-keys`, { ...AUTH, interval: 30000 });
  const [run, busy] = useAction();
  const revoke = async (row) => { if (await run(() => del(`${base}/api-keys/${row.id}`, AUTH), "Key revoked")) keys.reload(); };
  return (
    <div className="flex flex-col gap-3 [&.sm]:gap-1.5 [&.lg]:gap-5">
            <Table
              framed
              state={keys}
              search="keys"
              filters={[{ any: "Any status", of: (k) => k.status }]}
              actions={<Button onClick={() => setConfiguring(true)}><Icon name="settings" size={14} />Key settings</Button>}
              rows={keys.data?.data || []}
              empty="Nobody has created a key."
              columns={[
                { label: "Name", render: (k) => <b>{k.name}</b> },
                { label: "Owner", render: (k) => k.user_email },
                { label: "Key", render: (k) => <code>{k.prefix}…</code> },
                { label: "Scopes", render: (k) => (k.scopes.length ? k.scopes.join(", ") : <span className="text-faint">all of the owner's</span>) },
                { label: "Status", render: (k) => <Badge tone={k.status === "active" ? "green" : "yellow"}>{k.status}</Badge> },
                { label: "Last used", render: (k) => (k.last_used_at ? when(k.last_used_at) : <span className="text-faint">never</span>) },
                { label: "Expires", render: (k) => (k.expires_at ? when(k.expires_at) : <span className="text-faint">never</span>) },
                { label: "", render: (k) => (k.status === "active" ? <Button size="sm" disabled={busy} onClick={() => revoke(k)}>Revoke</Button> : null) },
              ]}
            />
      {configuring && <ApiKeyConfiguration env={env} onClose={() => setConfiguring(false)} />}
    </div>
  );
}

function ApiKeyConfiguration({ env, onClose }) {
  const config = useAuthConfig(env);
  const [policy, setPolicy] = useSection(config, "api_keys");
  return (
    <Modal size="large" title="User API key configuration" onClose={config.busy ? () => {} : onClose} changes={config.count} busy={config.busy} onSave={config.save} onDiscard={config.discard}>
      <Loading state={config.state}>
        {() => (
          <Section icon="keys" title="API keys for people" description="People use these keys to call the API with their own roles and permissions. Keys stop working when their owner is disabled.">
            <Switch checked={policy.enabled} onChange={(v) => setPolicy({ enabled: v })} label="Let people create API keys" hint="Off, existing keys stop working too." />
            <div className="grid grid gap-3.5 grid-cols-[repeat(auto-fill,_minmax(220px,_1fr))] [&.wide]:grid-cols-[repeat(auto-fill,_minmax(320px,_1fr))] [&.two]:grid-cols-2 max-navigation:[&.two]:grid-cols-1 grid-cols-2 gap-4 max-tablet:grid-cols-1">
              <Field label="Keys per person"><input type="number" min={1} max={100} value={policy.max_per_user} onChange={(e) => setPolicy({ max_per_user: Math.min(100, Math.max(1, Number(e.target.value) || 10)) })} style={{ maxWidth: 140 }} /></Field>
              <Field label="Longest a key may live" hint="Days. 0 lets a key never expire."><div className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5"><input type="number" min={0} max={3650} value={policy.max_days} onChange={(e) => setPolicy({ max_days: Math.min(3650, Math.max(0, Number(e.target.value) || 0)) })} style={{ maxWidth: 140 }} /><span className="text-muted">days</span></div></Field>
            </div>
            <Switch checked={policy.scoped} onChange={(v) => setPolicy({ scoped: v })} label="Allow scoped keys" hint="A key may be limited to some of its owner's permissions." />
          </Section>
        )}
      </Loading>
    </Modal>
  );
}
