import { useState } from "react";
import { Icon } from "../../../components/icons";
import { PolicyPicker } from "../../../components/definitions/PolicyPicker";
import { AddRow, Badge, Button, Card, Choices, Empty, Field, Figure, Figures, Json, JsonInput, Loading, PageHead, SearchInput, Section, Select, Sheet, Switch, Table, useAction, when } from "../../../components/ui";
import { del, envPath, patch, post, useApi } from "../../../lib/api";

/*
 * Realtime channels in Studio. A channel exists as soon as someone subscribes or publishes; a rule (a pattern such as chat:* or
 * user:{{ auth.user_id }}) decides who may use the channels it covers and how their messages behave.
 *
 * The page is the channels in use. Rules live one click away in their own panel (a list with Add rule under it, then the editor),
 * and opening a channel shows who is on it, what was said, who is present and which rule governs it. Studio uses the same publish
 * route and socket messages any client does: nothing here is a new protocol.
 */

export const RT = { service: "realtime" };

const KINDS = [["public", "Public"], ["private", "Private"], ["presence", "Presence"], ["protected", "Protected"], ["ephemeral", "Ephemeral"], ["durable", "Durable"]];
const POLICY_NAMES = { public: "Anyone", authenticated: "Signed-in users", service: "Your servers & Studio", deny: "Nobody", mfa: "Signed in with 2FA", owner: "Record owner" };
const ago = (seconds) => (seconds ? when(new Date(seconds * 1000).toISOString()) : "—");
const count = (n) => (n == null ? "—" : Number(n).toLocaleString());
const channelPath = (env, channel, rest = "") => `/channels/${encodeURIComponent(channel)}${rest}`;

/** A policy as people read it: "Signed-in users", "Role admin", or the name of one of yours. */
export function policyLabel(policy) {
  if (policy == null || policy === "") return "Default rule";
  if (typeof policy !== "string") return "Custom";
  if (POLICY_NAMES[policy]) return POLICY_NAMES[policy];
  const [kind, ...rest] = policy.split(":");
  if (rest.length) return `${kind[0].toUpperCase()}${kind.slice(1)} ${rest.join(":")}`;
  return policy;
}

export const blankRule = (pattern = "") => ({ pattern, kind: "public", subscribe: "authenticated", publish: "authenticated", presence: true, history: 50, message_size_limit: 0, publish_rate_limit: 0, subscription_limit: 0, retention_seconds: 0, description: "" });

/** Ready-made starting points for a new channel: each fills the rule's settings, and every setting stays editable. */
const PRESETS = [
  ["chat", "Chat room", "Signed-in people talk; recent messages replay on join.", { kind: "presence", subscribe: "authenticated", publish: "authenticated", presence: true, history: 50 }],
  ["notify", "Personal notifications", "One private channel per person, sent from your servers.", { kind: "private", subscribe: "authenticated", publish: "service", presence: false, history: 20, suffix: "{{ auth.user_id }}" }],
  ["broadcast", "Broadcast", "Anyone listens; only your servers and Studio send.", { kind: "protected", subscribe: "public", publish: "service", presence: false, history: 10 }],
  ["lobby", "Who's online", "Presence only: see who is here, keep no messages.", { kind: "presence", subscribe: "authenticated", publish: "deny", presence: true, history: 0 }],
  ["log", "Durable log", "Every message is stored and survives restarts.", { kind: "durable", subscribe: "authenticated", publish: "authenticated", presence: false, history: 200, retention_seconds: 604800 }],
  ["custom", "Custom", "Start from the defaults and set everything yourself.", {}],
];

// ── the page ─────────────────────────────────────────────────────────────────────────────────────────────────────────

export function Channels({ env, onWatch }) {
  const rulesPath = envPath(env, "/realtime-channels");
  const rules = useApi(rulesPath);
  const live = useApi(`/channels`, { ...RT, interval: 4000 });
  const policies = useApi(envPath(env, "/policies"));
  const names = (policies.data?.data || []).map((p) => p.name);
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(null);
  const [rulesOpen, setRulesOpen] = useState(null); // null, or { edit?: pattern }
  const [creating, setCreating] = useState(false);

  const all = live.data?.data || [];
  const shown = all.filter((c) => c.channel.toLowerCase().includes(query.trim().toLowerCase()));
  const ruleCount = rules.data?.data?.length ?? 0;
  const totals = all.reduce((t, c) => ({ subscribers: t.subscribers + (c.subscribers || 0), published: t.published + (c.published || 0), active: t.active + (c.subscribers ? 1 : 0) }), { subscribers: 0, published: 0, active: 0 });

  return (
    <>
      <PageHead
        title="Channels"
        description="Channels in use and who is on them. Open one to see its subscribers, messages and rule."
        actions={<>
          <Button onClick={() => setRulesOpen({})}><Icon name="policies" size={15} />Rules{ruleCount ? <Badge className="ml-0.5">{ruleCount}</Badge> : null}</Button>
          <Button variant="primary" onClick={() => setCreating(true)}><Icon name="plus" />New channel</Button>
        </>}
      />

      <div className="mb-5 overflow-hidden rounded-card border border-line bg-surface">
        <Figures>
          <Figure label="Channels with subscribers" value={count(totals.active)} />
          <Figure label="Subscribers" value={count(totals.subscribers)} />
          <Figure label="Messages since start" value={count(totals.published)} />
        </Figures>
      </div>

      <Card bleed flush icon="pulse" title="In use" actions={all.length ? <SearchInput value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Find a channel" /> : null}>
        <Loading state={live}>
          {() => all.length === 0 ? (
            <Empty art="realtime" className="py-10">
              <b className="block text-fg">No channel in use yet</b>
              A channel shows up here when a client subscribes to it or something is published to it.
              <span className="mt-4 flex justify-center gap-2">
                <Button size="sm" onClick={() => onWatch("")}><Icon name="eye" size={14} />Open the workbench</Button>
                <Button size="sm" variant="primary" onClick={() => setCreating(true)}><Icon name="plus" size={14} />New channel</Button>
              </span>
            </Empty>
          ) : (
            <Table
              bleed
              rows={shown.map((c) => ({ ...c, id: c.channel }))}
              onRowClick={(c) => setOpen(c.channel)}
              empty="No channel matches."
              columns={[
                { label: "Channel", render: (c) => <code className="font-mono text-ui-sm">{c.channel}</code> },
                { label: "Subscribers", render: (c) => <span className="inline-flex items-center gap-2">{count(c.subscribers)}</span> },
                { label: "Present", render: (c) => count(c.presence) },
                { label: "Messages", render: (c) => count(c.published) },
                { label: "Last activity", render: (c) => <span className="text-muted">{ago(c.last_at)}</span> },
                { label: "", render: (c) => <span className="flex justify-end" onClick={(e) => e.stopPropagation()}><Button size="sm" variant="ghost" onClick={() => onWatch(c.channel)}><Icon name="eye" size={13} />Watch</Button></span> },
              ]}
            />
          )}
        </Loading>
      </Card>

      {open && <ChannelSheet env={env} channel={open} onClose={() => setOpen(null)} onWatch={(c) => { setOpen(null); onWatch(c); }} onEditRule={(pattern) => { setOpen(null); setRulesOpen({ edit: pattern }); }} />}
      {creating && <NewChannel base={rulesPath} onClose={() => setCreating(false)} onCreated={() => { setCreating(false); rules.reload(); }} />}
      {rulesOpen && <RulesSheet env={env} base={rulesPath} rules={rules} names={names} start={rulesOpen.edit} onClose={() => { setRulesOpen(null); rules.reload(); }} />}
    </>
  );
}

// ── one channel ──────────────────────────────────────────────────────────────────────────────────────────────────────

const CHANNEL_TABS = [{ value: "subscribers", label: "Subscribers" }, { value: "messages", label: "Messages" }, { value: "presence", label: "Presence" }, { value: "rule", label: "Rule" }];

function ChannelSheet({ env, channel, onClose, onWatch, onEditRule }) {
  const detail = useApi(channelPath(env, channel, "?limit=100"), { ...RT, interval: 3000 });
  const [tab, setTab] = useState("subscribers");
  const d = detail.data;
  const tabs = CHANNEL_TABS.map((t) => ({ ...t, count: t.value === "subscribers" ? d?.subscribers?.length : t.value === "presence" ? d?.presence?.length : t.value === "messages" ? d?.history?.length : undefined }));
  return (
    <Sheet wide icon="realtime" title={<code>{channel}</code>} subtitle={d ? `${count(d.subscribers?.length)} subscribed · ${count(d.stats?.published)} messages · last activity ${ago(d.stats?.last_at)}` : "Loading…"}
      tabs={tabs} tab={tab} onTab={setTab} onClose={onClose}
      footer={<Button onClick={() => onWatch(channel)}><Icon name="eye" size={14} />Watch in the workbench</Button>}>
      <Loading state={detail}>
        {(data) => (
          <>
            {tab === "subscribers" && <Subscribers env={env} channel={channel} data={data} reload={detail.reload} />}
            {tab === "messages" && <Messages env={env} channel={channel} data={data} reload={detail.reload} />}
            {tab === "presence" && <Presence data={data} />}
            {tab === "rule" && <RuleView data={data} onEditRule={onEditRule} channel={channel} />}
          </>
        )}
      </Loading>
    </Sheet>
  );
}

function Subscribers({ env, channel, data, reload }) {
  const [run, busy] = useAction();
  const remove = async (id) => { if (await run(() => del(channelPath(env, channel, `/subscribers/${id}`), RT), "Removed from the channel")) reload(); };
  const clear = async () => {
    if (!confirm(`Take everyone off ${channel}? They stay connected and may subscribe again if their rule allows it.`)) return;
    if (await run(() => del(channelPath(env, channel, "/subscribers"), RT), "Channel cleared")) reload();
  };
  const rows = data.subscribers || [];
  return (
    <Card bleed flush title="Subscribed now" icon="users" actions={rows.length ? <Button size="sm" variant="danger" disabled={busy} onClick={clear}>Remove everyone</Button> : null}>
      <Table
        bleed
        rows={rows}
        empty="Nobody is subscribed right now."
        columns={[
          { label: "Who", render: (s) => (s.user_id ? <code className="text-ui-sm">{s.user_id}</code> : <span className="text-muted">Anonymous</span>) },
          { label: "Role", render: (s) => <span className="text-muted">{s.role}</span> },
          { label: "Connected", render: (s) => when(s.connected_at) },
          { label: "Sent", render: (s) => count(s.received) },
          { label: "Waiting", render: (s) => (s.pending ? <Badge tone="yellow">{s.pending}</Badge> : "0") },
          { label: "From", render: (s) => <span className="text-muted">{s.ip || "—"}</span> },
          { label: "", render: (s) => <span className="flex justify-end"><Button size="sm" disabled={busy} onClick={() => remove(s.id)}>Remove</Button></span> },
        ]}
      />
    </Card>
  );
}

function Messages({ env, channel, data, reload }) {
  const [run, busy] = useAction();
  const [event, setEvent] = useState("message");
  // JsonInput parses as you type and only hands over valid JSON, so this always holds what would be sent.
  const [payload, setPayload] = useState({ text: "Hello from Studio" });
  const send = async () => { if (await run(() => post(`/publish`, { channel, event: event || "message", payload }, RT), "Sent")) reload(); };
  const history = [...(data.history || [])].reverse();
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_340px] items-start gap-5 max-search:grid-cols-1">
      <Card bleed flush title="Recent messages" icon="clock">
        <Table
          bleed
          rows={history.map((m, i) => ({ ...m, id: m.id || i }))}
          empty={data.rule?.history === 0 ? "This channel keeps no history." : "No messages kept yet."}
          columns={[
            { label: "Event", render: (m) => <code className="text-ui-sm">{m.event}</code> },
            { label: "From", render: (m) => (m.from ? <code className="text-ui-sm">{m.from}</code> : <span className="text-muted">Server</span>) },
            { label: "Sent", render: (m) => <span className="whitespace-nowrap text-muted">{m.sent_at ? when(m.sent_at) : "—"}</span> },
            { label: "Payload", render: (m) => <Json value={m.payload} className="max-h-32 max-w-[440px] overflow-auto" /> },
          ]}
        />
      </Card>
      <Card title="Send a message" icon="send" description="To everyone subscribed, as your servers would.">
        <Field label="Event"><input className="font-mono text-ui-sm" value={event} onChange={(e) => setEvent(e.target.value)} placeholder="message" /></Field>
        <Field label="Payload"><JsonInput value={payload} onChange={setPayload} rows={6} /></Field>
        <Button variant="primary" disabled={busy} onClick={send}><Icon name="send" size={14} />Send</Button>
      </Card>
    </div>
  );
}

function Presence({ data }) {
  const members = data.presence || [];
  if (data.rule && !data.rule.presence) return <Empty art="realtime"><b className="block text-fg">Presence is off for this channel</b>Turn it on in the channel's rule to see who is here.</Empty>;
  return (
    <Card bleed flush title="Here now" icon="users">
      <Table
        bleed
        rows={members.map((m, i) => ({ ...m, id: m.presence_ref || i }))}
        empty="Nobody has announced themselves on this channel."
        columns={[
          { label: "Who", render: (m) => (m.user_id ? <code className="text-ui-sm">{m.user_id}</code> : <span className="text-muted">Anonymous</span>) },
          { label: "Since", render: (m) => <span className="text-muted">{m.online_at ? when(m.online_at) : "—"}</span> },
          { label: "Details", render: (m) => (m.meta && Object.keys(m.meta).length ? <Json value={m.meta} className="max-h-32 overflow-auto" /> : <span className="text-muted">—</span>) },
        ]}
      />
    </Card>
  );
}

function Facts({ items }) {
  return (
    <dl className="m-0 grid grid-cols-2 gap-x-6 gap-y-3.5 max-navigation:grid-cols-1">
      {items.map(([k, v]) => (
        <div key={k} className="flex min-w-0 flex-col gap-0.5"><dt className="text-ui-sm text-muted">{k}</dt><dd className="m-0 text-ui text-fg">{v}</dd></div>
      ))}
    </dl>
  );
}

function ruleFacts(rule) {
  return [
    ["Who can listen", policyLabel(rule.subscribe)],
    ["Who can publish", policyLabel(rule.publish)],
    ["Show who is here", rule.presence ? "Yes" : "No"],
    ["Messages kept for latecomers", rule.history ? rule.history : "None"],
    ["Most subscribers", rule.subscription_limit || "No limit"],
    ["Publishes a second, per sender", rule.publish_rate_limit || "No limit"],
    ["Largest message", rule.message_size_limit ? `${rule.message_size_limit.toLocaleString()} bytes` : "Installation default"],
    ["Kind", KINDS.find(([v]) => v === rule.kind)?.[1] || rule.kind],
  ];
}

function RuleView({ data, channel, onEditRule }) {
  const rule = data.rule || {};
  const fromTable = String(rule.pattern).startsWith("resource:");
  return (
    <Card icon="policies"
      title={rule.configured ? <span className="inline-flex items-center gap-2">Rule <code className="text-ui-sm">{rule.pattern}</code></span> : "Default rule"}
      description={rule.configured ? rule.description || "The first rule whose pattern matches this channel." : "No rule matches this channel, so the environment's default decides who may use it."}
      actions={fromTable ? null : rule.configured ? <Button size="sm" onClick={() => onEditRule(rule.pattern)}>Edit rule</Button> : <Button size="sm" variant="primary" onClick={() => onEditRule(channel)}><Icon name="plus" size={13} />Add a rule for it</Button>}>
      <Facts items={ruleFacts(rule)} />
      {fromTable && <p className="m-0 text-ui-sm text-muted">This channel carries a table's changes. Its rule comes from the table's Broadcast changes setting.</p>}
    </Card>
  );
}

// ── rules: one panel, the list first, the editor in place ───────────────────────────────────────────────────────────

function RulesSheet({ env, base, rules, names, start, onClose }) {
  const settings = useApi(envPath(env, "/settings"));
  const list = rules.data?.data || [];
  const [editing, setEditing] = useState(() => (start === undefined ? null : list.find((r) => r.pattern === start) || blankRule(start)));
  const [run, busy] = useAction();
  const realtime = settings.data?.settings?.realtime || {};
  const fromSettings = realtime.channels || [];

  if (editing) {
    const isNew = !editing.id;
    const save = async () => {
      const { id, environment_id, created_at, updated_at, ...body } = editing; // eslint-disable-line no-unused-vars
      const done = isNew ? await run(() => post(base, body), "Rule added") : await run(() => patch(`${base}/${id}`, body), "Rule saved");
      if (done) { rules.reload(); setEditing(null); }
    };
    const remove = async () => {
      if (!confirm(`Delete the rule for "${editing.pattern}"? Its channels fall back to the default rule.`)) return;
      if (await run(() => del(`${base}/${editing.id}`), "Rule deleted")) { rules.reload(); setEditing(null); }
    };
    return (
      <Sheet icon="policies" title={isNew ? "New rule" : <code>{editing.pattern}</code>} subtitle="Who may use the channels it covers, and how their messages behave." onClose={onClose}
        footer={<>
          <Button onClick={() => setEditing(null)}><Icon name="chevronLeft" size={14} />All rules</Button>
          <span className="flex-1" />
          {!isNew && <Button variant="danger" disabled={busy} onClick={remove}>Delete rule</Button>}
        </>}
        changes={1} saveMessage={isNew ? "New rule" : `Editing ${editing.pattern}`} saveLabel={isNew ? "Add rule" : "Save"} busy={busy} canSave={Boolean(editing.pattern.trim())} onSave={save} onDiscard={() => setEditing(null)}>
        <RuleForm rule={editing} isNew={isNew} names={names} onChange={(change) => setEditing((r) => ({ ...r, ...change }))} />
      </Sheet>
    );
  }

  return (
    <Sheet wide icon="policies" title="Channel rules" subtitle="Who may listen and publish on which channels. The first rule that matches a channel applies." onClose={onClose}>
      <Card bleed flush title="Rules" icon="policies">
        {list.length === 0 ? <p className="m-0 px-5 py-8 text-center text-ui text-muted">No rules yet. Every channel uses the default rule below.</p> : <Table
          bleed
          rows={list}
          onRowClick={(r) => setEditing(r)}
          columns={[
            { label: "Channels", render: (r) => <span className="flex min-w-0 flex-col"><code className="font-mono text-ui-sm">{r.pattern}</code>{r.description && <span className="truncate text-ui-sm text-muted">{r.description}</span>}</span> },
            { label: "Who can listen", render: (r) => policyLabel(r.subscribe) },
            { label: "Who can publish", render: (r) => policyLabel(r.publish) },
            { label: "Presence", render: (r) => (r.presence ? "Yes" : "No") },
            { label: "Kept", render: (r) => (r.history ? `${r.history} messages` : "None") },
            { label: "Limits", render: (r) => <Limits rule={r} /> },
          ]}
        />}
      </Card>
      <AddRow onClick={() => setEditing(blankRule())}>Add rule</AddRow>

      {fromSettings.length > 0 && (
        <Card bleed flush title="From Settings" icon="settings" description="Simple rules kept in this environment's settings. They're checked before the rules above. Change them under Settings.">
          <Table
            bleed
            rows={fromSettings.map((r, i) => ({ ...r, id: `${r.pattern}-${i}` }))}
            columns={[
              { label: "Channels", render: (r) => <code className="font-mono text-ui-sm">{r.pattern}</code> },
              { label: "Who can listen", render: (r) => policyLabel(r.subscribe) },
              { label: "Who can publish", render: (r) => policyLabel(r.publish) },
              { label: "Presence", render: (r) => (r.presence === false ? "No" : "Yes") },
              { label: "Kept", render: (r) => (r.history === 0 ? "None" : `${r.history ?? 50} messages`) },
            ]}
          />
        </Card>
      )}

      <Card title="Every other channel" icon="realtime" description="Channels no rule matches use the default rule, set under Settings.">
        <Facts items={[
          ["Who can listen and publish", realtime.default_policy ? policyLabel(realtime.default_policy) : "Signed-in users"],
          ["Apps may publish", realtime.allow_client_publish === false ? "No, only your servers and flows" : "Yes"],
        ]} />
      </Card>
    </Sheet>
  );
}

function Limits({ rule }) {
  const parts = [
    rule.subscription_limit ? `${rule.subscription_limit} people` : null,
    rule.publish_rate_limit ? `${rule.publish_rate_limit}/s` : null,
    rule.message_size_limit ? `${Math.max(1, Math.round(rule.message_size_limit / 1024))} KB` : null,
  ].filter(Boolean);
  return parts.length ? <span className="text-ui-sm">{parts.join(" · ")}</span> : <span className="text-muted">None</span>;
}

const KIND_HINT = {
  public: "Anyone the listen rule allows can join.",
  private: "One person's channel: use a pattern like user:{{ auth.user_id }}.",
  presence: "Shows who is here. Keep Show who is here on.",
  protected: "Broadcast: set Who can publish to Your servers & Studio.",
  ephemeral: "Keeps nothing. Set Messages kept to 0.",
  durable: "Every message is stored in the database and kept for the time below.",
};

function RuleForm({ rule, isNew, names, onChange }) {
  const number = (key) => ({ type: "number", min: 0, value: rule[key], onChange: (e) => onChange({ [key]: Number(e.target.value) || 0 }) });
  return (
    <>
      <Section icon="realtime" title="Channels it covers">
        <Field label="Pattern" hint={isNew ? "A name, * as a wildcard (chat:*), or {{ auth.user_id }} for the caller's own channel." : "A rule's pattern can't change; delete it and add another."}>
          <input autoFocus={isNew} disabled={!isNew} className="font-mono text-ui-sm" value={rule.pattern} onChange={(e) => onChange({ pattern: e.target.value })} placeholder="chat:*" />
        </Field>
        <Field label="Description" optional><input value={rule.description} onChange={(e) => onChange({ description: e.target.value })} placeholder="What these channels are for" /></Field>
      </Section>
      <Section icon="policies" title="Who may use them">
        <div className="grid grid-cols-2 gap-x-4 gap-y-3.5 max-navigation:grid-cols-1">
          <Field label="Who can listen"><PolicyPicker value={rule.subscribe} onChange={(v) => onChange({ subscribe: v })} policies={names} allowNull={false} allowCustom={false} allowList={false} /></Field>
          <Field label="Who can publish"><PolicyPicker value={rule.publish} onChange={(v) => onChange({ publish: v })} policies={names} allowNull={false} allowCustom={false} allowList={false} /></Field>
        </div>
        <Switch checked={rule.presence} onChange={(v) => onChange({ presence: v })} label="Show who is here" hint="Subscribers can announce themselves and see who else is on the channel." />
      </Section>
      <Section icon="usage" title="Messages and limits" description="0 means no limit of the rule's own.">
        <div className="grid grid-cols-2 gap-x-4 gap-y-3.5 max-navigation:grid-cols-1">
          <Field label="Messages kept for latecomers"><input {...number("history")} max={1000} /></Field>
          <Field label="Most subscribers at once"><input {...number("subscription_limit")} /></Field>
          <Field label="Publishes a second, per sender"><input {...number("publish_rate_limit")} /></Field>
          <Field label="Largest message (bytes)"><input {...number("message_size_limit")} /></Field>
        </div>
      </Section>
      <Section icon="layers" title="Kind" description={KIND_HINT[rule.kind]}>
        <div className="grid grid-cols-2 gap-x-4 gap-y-3.5 max-navigation:grid-cols-1">
          <Field label="Kind"><Select value={rule.kind} onChange={(e) => onChange({ kind: e.target.value })}>{KINDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</Select></Field>
          {rule.kind === "durable" && <Field label="Keep messages for (seconds)" hint="0 uses the installation default."><input {...number("retention_seconds")} /></Field>}
        </div>
      </Section>
    </>
  );
}

// ── making a channel ─────────────────────────────────────────────────────────────────────────────────────────────────

function NewChannel({ base, onClose, onCreated }) {
  const [preset, setPreset] = useState("chat");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [run, busy] = useAction();
  const chosen = PRESETS.find(([key]) => key === preset)[3];
  const stem = name.trim().replace(/:+$/, "");
  const pattern = chosen.suffix ? (stem ? `${stem}:${chosen.suffix}` : "") : stem;
  const valid = /^[A-Za-z0-9][A-Za-z0-9:_.@=+\-*{} ]{0,199}$/.test(pattern);
  const create = async () => {
    const { suffix, ...settings } = chosen; // eslint-disable-line no-unused-vars
    if (await run(() => post(base, { ...blankRule(pattern), ...settings, description }), `Channel ${pattern} ready`)) onCreated();
  };
  const preview = { ...blankRule(), ...chosen };
  return (
    <Sheet icon="realtime" title="New channel" subtitle="Pick what it's for, then name it. You can change every setting later." onClose={onClose}
      changes={1} saveMessage={pattern ? <>Creates the rule <code>{pattern}</code></> : "Name the channel"} saveLabel="Create channel" busy={busy} canSave={valid} onSave={create} onDiscard={onClose}>
      <Section icon="layers" title="What is it for?">
        <Choices value={preset} onChange={setPreset} options={PRESETS.map(([key, label, hint]) => [key, label, hint])} />
      </Section>
      <Section icon="realtime" title="Name" description={chosen.suffix ? "Each person gets their own channel under this name." : "A name, or a pattern with * for a family of channels: chat:* covers chat:general and chat:sales."}>
        <Field label={chosen.suffix ? "Name" : "Channel or pattern"} hint={pattern ? <>Clients subscribe to <code>{chosen.suffix ? `${stem}:<their user id>` : pattern}</code></> : undefined}>
          <input autoFocus className="font-mono text-ui-sm" value={name} onChange={(e) => setName(e.target.value)} placeholder={chosen.suffix ? "notifications" : "chat:*"} />
        </Field>
        <Field label="Description" optional><input value={description} onChange={(e) => setDescription(e.target.value)} placeholder="What this channel is for" /></Field>
      </Section>
      {preset !== "custom" && (
        <Section icon="policies" title="What you get" description="Change any of it later under Rules.">
          <Facts items={ruleFacts(preview).slice(0, 4)} />
        </Section>
      )}
    </Sheet>
  );
}

