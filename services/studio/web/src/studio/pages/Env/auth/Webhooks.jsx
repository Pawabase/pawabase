import { useState } from "react";
import { Link } from "../../../lib/nav";
import { envHref } from "../../../components/Layout";
import { Icon } from "../../../components/icons";
import { Alert, Badge, Button, Card, CopyText, EmptyState, Field, Loading, Modal, Section, Segmented, Select, Sheet, Switch, Table, useAction } from "../../../components/ui";
import { useRefs } from "../../../components/definitions/refs";
import { editable } from "../../../lib/kinds";
import { del, envPath, post, put, useApi } from "../../../lib/api";
import { SettingsColumn } from "./shared";

const AUTH_PREFIXES = ["user.", "session.", "identity.", "organization.", "invitation."];
const AUTH_WILDCARDS = AUTH_PREFIXES.map((prefix) => `${prefix}*`);

const AUTH_EVENTS = [
  ["user.created", "Someone registers, accepts an invitation or is created by an operator."],
  ["user.signed_in", "Every successful sign-in, including refresh-token reuse warnings."],
  ["user.verified", "An email address is confirmed."],
  ["user.updated", "A profile or metadata changes."],
  ["user.disabled", "An operator blocks a person."],
  ["user.enabled", "An operator unblocks a person."],
  ["user.deleted", "An account is removed."],
  ["user.password_changed", "A person chooses a new password while signed in."],
  ["user.password_reset", "A recovery link is used."],
  ["user.email_changed", "A new email address is confirmed."],
  ["user.mfa_enabled", "A second factor is added."],
  ["user.mfa_disabled", "A second factor is removed."],
  ["user.mfa_reset", "An operator clears someone's factors."],
  ["user.passkey_added", "A passkey is registered."],
  ["user.api_key_created", "A personal API key is issued."],
  ["user.api_key_revoked", "A personal API key is revoked."],
  ["user.upgraded", "A guest account gains an email address."],
  ["session.revoked", "A session ends: signed out, expired or revoked."],
  ["session.reuse_detected", "A stolen refresh token was replayed; the family is revoked."],
  ["identity.linked", "A social or company identity is attached."],
  ["identity.unlinked", "A social or company identity is detached."],
  ["organization.created", "An organization is created."],
  ["organization.deleted", "An organization is removed."],
  ["invitation.accepted", "An invited person joins."],
];

const isAuthPattern = (pattern) => pattern === "*" || AUTH_PREFIXES.some((prefix) => pattern.startsWith(prefix));
const isAuthEndpoint = (row) => (row.events || []).some(isAuthPattern);
const isAuthSubscription = (row) => row.target_type === "flow" && isAuthPattern(row.event || "");

const blankUrl = () => ({ name: "", description: "", url: "", events: ["user.*"], headers: {}, enabled: true, max_attempts: 5 });
const blankFlow = () => ({ name: "", description: "", event: "user.created", target_type: "flow", target: "", condition: null, enabled: true });

/** Send auth events — sign-ups, sign-ins, MFA changes — to your own URLs, or run a flow when they happen. */
export default function AuthWebhooks({ env }) {
  const webhooksBase = envPath(env, "/webhooks");
  const subscriptionsBase = envPath(env, "/subscriptions");
  const webhooks = useApi(webhooksBase);
  const subscriptions = useApi(subscriptionsBase);
  const refs = useRefs(env);
  const [run, busy] = useAction();
  const [editing, setEditing] = useState(null);
  const [reveal, setReveal] = useState(null);

  const state = {
    data: webhooks.data && subscriptions.data ? true : null,
    error: webhooks.error || subscriptions.error,
    loading: webhooks.loading || subscriptions.loading,
  };
  const rows = [
    ...(webhooks.data?.data || []).filter(isAuthEndpoint).map((row) => ({ kind: "url", ...row })),
    ...(subscriptions.data?.data || []).filter(isAuthSubscription).map((row) => ({ kind: "flow", ...row })),
  ];

  const save = () => run(async () => {
    if (editing.kind === "url") {
      const result = editing.isNew ? await post(webhooksBase, editing.body) : await put(`${webhooksBase}/${editing.body.name}`, editing.body);
      if (result && (result.secret || result.key)) setReveal(result);
    } else if (editing.isNew) {
      await post(subscriptionsBase, editing.body);
    } else {
      await put(`${subscriptionsBase}/${editing.body.name}`, editing.body);
    }
    setEditing(null);
    webhooks.reload();
    subscriptions.reload();
  }, editing.isNew ? "Created" : "Saved");

  const remove = () => run(async () => {
    await del(`${editing.kind === "url" ? webhooksBase : subscriptionsBase}/${editing.body.name}`);
    setEditing(null);
    webhooks.reload();
    subscriptions.reload();
  }, "Deleted");

  const patch = (values) => setEditing((current) => ({ ...current, body: { ...current.body, ...values } }));
  const toggleEvent = (event) => {
    const events = editing.body.events.includes(event) ? editing.body.events.filter((e) => e !== event) : [...editing.body.events, event];
    patch({ events });
  };
  const setKind = (kind) => setEditing((current) => ({ ...current, kind, body: { ...(kind === "url" ? blankUrl() : blankFlow()), name: current.body.name, description: current.body.description, enabled: current.body.enabled } }));

  const create = () => setEditing({ isNew: true, kind: "url", body: blankUrl() });
  const valid = editing && editing.body.name.trim() && (editing.kind === "url" ? editing.body.url.trim() && editing.body.events.length : editing.body.event && editing.body.target);

  return (
    <SettingsColumn>
      <Card flush bleed title="Webhooks">
        <Loading state={state}>
          {() => rows.length === 0 ? (
            <EmptyState
              art="webhooks"
              guide
              title="Send auth events to your app"
              action={<Button variant="primary" onClick={create}><Icon name="plus" />Create the first one</Button>}
            >
              Send sign-ups, sign-ins, password changes and MFA events to your own URLs — signed and retried — or run a flow the moment they happen.
            </EmptyState>
          ) : (
            <Table
              rows={rows}
              onRowClick={({ kind, ...row }) => setEditing(kind === "url"
                ? { isNew: false, kind, body: { headers: {}, ...editable(row) } }
                : { isNew: false, kind, body: { condition: null, ...editable(row) } })}
              columns={[
                { label: "name", key: "name", render: (r) => <b>{r.name}</b> },
                { label: "target", key: "target", render: (r) => r.kind === "url" ? r.url : <span className="min-w-0 flex items-center gap-2"><Badge tone="blue">flow</Badge><b className="font-mono text-ui-sm">{r.target}</b></span> },
                { label: "auth events", key: "events", render: (r) => <div className="min-w-0 flex-wrap flex items-center gap-2" style={{ gap: 4 }}>{(r.kind === "url" ? r.events : [r.event]).filter(isAuthPattern).map((e) => <Badge key={e} tone="brand">{e}</Badge>)}{r.kind === "url" && (r.events || []).includes("*") && <Badge tone="yellow">* includes auth</Badge>}</div> },
                { label: "enabled", key: "enabled", render: (r) => <Badge tone={r.enabled ? "green" : ""}>{r.enabled ? "On" : "Off"}</Badge> },
              ]}
            />
          )}
        </Loading>
      </Card>
      {rows.length > 0 && (
        <div className="min-w-0 flex items-center gap-2" style={{ marginTop: 12 }}>
          <Button variant="primary" onClick={create}><Icon name="plus" />New auth webhook</Button>
          <Link href={envHref(env, "webhook-deliveries")}>Delivery history</Link>
        </div>
      )}
      {editing && (
        <Sheet
          icon="webhooks"
          title={editing.isNew ? "New auth webhook" : editing.body.name}
          subtitle={editing.kind === "url" ? "Signed, retried delivery of auth events." : "Run a flow when an auth event happens."}
          onClose={() => setEditing(null)}
          footer={<>
            {!editing.isNew && <Button disabled={busy} onClick={remove}>Delete</Button>}
            {!editing.isNew && editing.kind === "url" && <Button disabled={busy} onClick={() => run(() => post(`${webhooksBase}/${editing.body.name}/test`), "Test delivery queued")}><Icon name="play" />Send test</Button>}
          </>}
          changes={1} saveMessage={editing.isNew ? "New auth webhook" : `Editing ${editing.body.name}`} saveLabel={editing.isNew ? "Create" : "Save"} busy={busy} canSave={valid} onSave={save} onDiscard={() => setEditing(null)}
        >
          <Section title="Target">
            {editing.isNew && (
              <Field label="When an event happens">
                <Segmented options={[["url", "Call a URL"], ["flow", "Run a flow"]]} value={editing.kind} onChange={setKind} />
              </Field>
            )}
            <Field label="Name" hint="Lowercase letters, numbers, dashes and underscores.">
              <input value={editing.body.name} disabled={!editing.isNew} onChange={(e) => patch({ name: e.target.value.trim().toLowerCase() })} placeholder="auth_to_crm" />
            </Field>
            {editing.kind === "url" ? (
              <Field label="URL" hint="Must answer within a few seconds. Deliveries carry a signature header your server should verify.">
                <input value={editing.body.url} onChange={(e) => patch({ url: e.target.value })} spellCheck={false} placeholder="https://example.com/hooks/pawabase" />
              </Field>
            ) : (
              <Field label="Flow" hint="The event's payload is the flow's input.">
                <Select value={editing.body.target} onChange={(e) => patch({ target: e.target.value })}>
                  <option value="">Choose a flow…</option>
                  {(refs.flows || []).map((name) => <option key={name} value={name}>{name}</option>)}
                </Select>
              </Field>
            )}
            <Field label="Description" optional>
              <input value={editing.body.description || ""} onChange={(e) => patch({ description: e.target.value })} placeholder="Keeps the CRM in step with accounts" />
            </Field>
            {editing.kind === "url" && (
              <Field label="Attempts" hint="Retries after the first failure.">
                <input type="number" min={1} max={10} value={editing.body.max_attempts ?? 5} onChange={(e) => patch({ max_attempts: Math.max(1, Number(e.target.value) || 5) })} />
              </Field>
            )}
            <Switch checked={editing.body.enabled} onChange={(enabled) => patch({ enabled })} label="Enabled" hint={editing.kind === "url" ? "Off pauses deliveries without losing the subscription." : "Off stops the flow from running without losing the wiring."} />
          </Section>
          {editing.kind === "url" ? (
            <Section title="Auth events" description="Wildcards cover a whole family: user.* is every user event.">
              <div className="flex flex-wrap items-center gap-1.5">
                {AUTH_WILDCARDS.map((wildcard) => (
                  <button key={wildcard} type="button" onClick={() => toggleEvent(wildcard)}
                    className={`cursor-pointer rounded-sm p-[5px_10px] text-ui-sm border border-line ${editing.body.events.includes(wildcard) ? "bg-sunken text-fg" : "text-muted hover:bg-hover"}`}>
                    {wildcard}
                  </button>
                ))}
              </div>
              <div className="flex flex-col gap-1.5">
                {AUTH_EVENTS.map(([event, about]) => (
                  <label key={event} className="flex items-start gap-2.5 rounded-sm p-[8px_10px] cursor-pointer border border-line hover:bg-hover">
                    <input type="checkbox" checked={editing.body.events.includes(event)} onChange={() => toggleEvent(event)} />
                    <span className="min-w-0">
                      <b className="font-mono text-ui-sm">{event}</b>
                      <span className="block text-ui-sm text-muted">{about}</span>
                    </span>
                  </label>
                ))}
              </div>
            </Section>
          ) : (
            <Section title="Auth event" description="One event per flow wiring. A wildcard covers a whole family: user.* is every user event.">
              <Field label="Event">
                <Select value={editing.body.event} onChange={(e) => patch({ event: e.target.value })}>
                  <optgroup label="Families">
                    {AUTH_WILDCARDS.map((wildcard) => <option key={wildcard} value={wildcard}>{wildcard}</option>)}
                  </optgroup>
                  <optgroup label="Events">
                    {AUTH_EVENTS.map(([event]) => <option key={event} value={event}>{event}</option>)}
                  </optgroup>
                </Select>
              </Field>
            </Section>
          )}
        </Sheet>
      )}
      {reveal && (
        <Modal title="Signing secret" onClose={() => setReveal(null)} footer={<Button variant="primary" onClick={() => setReveal(null)}>I have stored it</Button>}>
          <Alert tone="warn">Shown once. Store it where the other side can verify signatures.</Alert>
          <CopyText text={reveal.secret || reveal.key} />
        </Modal>
      )}
    </SettingsColumn>
  );
}
