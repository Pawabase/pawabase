import { useEffect, useRef, useState } from "react";
import { Icon } from "@/shared/components/icons";
import { Alert, Badge, Button, Card, CopyText, Empty, Field, Figure, Figures, JsonInput, Loading, Modal, PageHead, Select, Switch, Table, useAction, when } from "@/shared/components/ui";
import { editable } from "@/app/core/kinds";
import { del, envPath, get, post, put, useApi } from "@/app/core/api";
import { useRealtimeSocket } from "@/features/realtime/lib/realtime";
import { Ticker } from "@/shared/lib/motion";

export const RT = { service: "realtime" };
const STATUS_LABEL = { open: "Live", connecting: "Connecting…", closed: "Reconnecting…" };
export function ConnectionBadge({ status }) {
  return <span className={`conn-badge inline-flex items-center gap-[7px] p-[6px_12px] rounded-sm bg-sunken text-ui-sm font-semibold text-muted [&_.dot]:w-2 [&_.dot]:h-2 [&_.dot]:rounded-full [&_.dot]:bg-[var(--color-faint)] [&.open]:text-ok [&.open]:bg-ok-soft [&.open_.dot]:hidden [&.connecting_.dot]:bg-warn [&.connecting_.dot]:animate-[blink_1s_ease-in-out_infinite] [&.closed_.dot]:bg-warn [&.closed_.dot]:animate-[blink_1s_ease-in-out_infinite] [&.connecting]:text-warn [&.connecting]:bg-warn-soft [&.closed]:text-warn [&.closed]:bg-warn-soft ${status}`}><span className="mr-[5px] inline-block size-1.5 rounded-full bg-current align-[1px] w-[7px] h-[7px] rounded-full bg-[var(--color-faint)] flex-none inline-block [&.ok]:hidden [&.warn]:bg-warn [&.bad]:bg-danger [&.info]:bg-info" />{STATUS_LABEL[status] || status}</span>;
}

// ── overview ────────────────────────────────────────────────────────────

const count = (value) => <Ticker value={value}>{Number(value ?? 0).toLocaleString()}</Ticker>;

export function Overview({ env }) {
  const base = ``;
  const summary = useApi(`${base}/summary`, { ...RT, interval: 10000 });
  return (
    <div className="flex flex-col gap-6">
      <Loading state={summary}>
        {(s) => (
          <div className="overflow-hidden rounded-card border border-line bg-surface">
            <Figures>
              <Figure label="Connections" value={count(s.connections)} />
              <Figure label="Active channels" value={count(s.channels)} />
              <Figure label="Live queries" value={count(s.live_queries)} />
            </Figures>
            <Figures className="border-t border-line">
              <Figure label="Published" value={count(s.counters?.published)} />
              <Figure label="Delivered" value={count(s.counters?.delivered)} />
              <Figure label="Live updates sent" value={count(s.counters?.live_query_updates)} />
              <Figure label="Dropped" tone={s.counters?.dropped ? "warn" : undefined} value={count(s.counters?.dropped)} />
            </Figures>
          </div>
        )}
      </Loading>
    </div>
  );
}

// ── connections ───────────────────────────────────────────────────────────

export function Connections({ env }) {
  const base = ``;
  const connections = useApi(`${base}/connections`, { ...RT, interval: 10000 });
  const [run, busy] = useAction();
  return (
    <>
      <PageHead title="Connections" description="Every socket and SSE stream open to this environment right now." />
            <Table
              framed
              state={connections}
              rows={connections.data?.data}
              search="connections"
              filters={[{ any: "Any person", of: (c) => (c.user_id ? "user" : "anon"), options: [["user", "Signed in"], ["anon", "Anonymous"]] }]}
              empty="Nobody is connected."
              columns={[
                { label: "Connection", render: (c) => <code>{String(c.id).slice(0, 10)}</code> },
                { label: "User", render: (c) => c.user_id || <Badge>anon</Badge> },
                { label: "Channels", render: (c) => (c.channels || []).length },
                { label: "Since", render: (c) => when(c.connected_at) },
                { label: "", render: (c) => (
                  <Button size="sm" variant="danger" disabled={busy} onClick={async () => { if (await run(() => del(`${base}/connections/${c.id}`, RT), "Disconnected")) connections.reload(); }}>Disconnect</Button>
                ) },
              ]}
            />
    </>
  );
}

// ── protocols ───────────────────────────────────────────────────────────

const LIVE_PROTOCOLS = [
  {
    key: "websocket", label: "WebSocket", icon: "bolt", tone: "lavender",
    about: "Full duplex: subscribe, publish, presence and history all go over one socket.",
    snippet: (host) => `wss://${host}/realtime/v1/socket?token=…`,
    traits: ["Duplex", "Presence", "History replay"],
  },
  {
    key: "live", label: "Live queries", icon: "database", tone: "sky",
    about: "Over the WebSocket: subscribe to a query instead of a channel. The client gets the result of GET /rest/v1/<table>, then again whenever it changes, with the same filters and list policy. The table needs Broadcast changes on.",
    snippet: () => `pawabase.realtime.live("tasks", { filter: { done: "eq.false" } }).onChange(({ data }) => render(data))`,
    traits: ["Whole result", "Same policies as REST", "Reopens after reconnect"],
  },
  {
    key: "sse", label: "Server-Sent Events", icon: "send", tone: "mint",
    about: "One-way: subscribe to one or more channels and receive messages and presence diffs as events on the stream. Publishing still goes through POST /realtime/v1/publish.",
    snippet: (host) => `${host}/realtime/v1/sse?channels=public:lobby&token=…`,
    traits: ["One-way", "Presence", "Plain HTTP"],
  },
];

const UNAVAILABLE = [
  { key: "mqtt", label: "MQTT", icon: "terminal", tone: "sky", about: "A pub/sub broker protocol used by IoT and embedded clients." },
  { key: "mqtt-ws", label: "MQTT over WebSocket", icon: "link", tone: "butter", about: "MQTT framed over a WebSocket, for browser MQTT clients." },
  { key: "http-streaming", label: "HTTP streaming", icon: "layers", tone: "peach", about: "Chunked-transfer streaming without SSE's event framing." },
  { key: "long-polling", label: "Long polling", icon: "clock", tone: "rose", about: "A fallback transport for clients that cannot hold a streaming connection open." },
];

function ProtocolIcon({ icon, tone }) {
  return <span className={`tile-icon pastel-contrast [&.lavender]:text-muted [&.peach]:text-muted [&.mint]:text-muted [&.butter]:text-muted [&.sky]:text-muted [&.rose]:text-muted ${tone || ""}`}><Icon name={icon} size={24} /></span>;
}

export function Protocols({ env }) {
  const host = typeof window !== "undefined" ? window.location.host : "";
  return (
    <>
      <PageHead title="Protocols" description="How a client can connect to realtime today." />
      <div className="grid grid gap-3.5 grid-cols-[repeat(auto-fill,_minmax(220px,_1fr))] [&.wide]:grid-cols-[repeat(auto-fill,_minmax(320px,_1fr))] [&.two]:grid-cols-2 max-navigation:[&.two]:grid-cols-1 wide">
        {LIVE_PROTOCOLS.map((p) => (
          <Card
            key={p.key}
            title={<span className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ gap: 10 }}><ProtocolIcon icon={p.icon} tone={p.tone} />{p.label}</span>}
            actions={<Badge tone="green">live</Badge>}
          >
            <p className="text-muted" style={{ marginTop: 0 }}>{p.about}</p>
            <div className="min-w-0 flex-wrap flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ gap: 6, margin: "0 0 12px" }}>
              {p.traits.map((t) => <Badge key={t}>{t}</Badge>)}
            </div>
            <CopyText text={p.snippet(host)} label={`${p.label} endpoint`} />
          </Card>
        ))}
      </div>
      <Card className="mt-4" icon="clock" title="Not available yet" description="Clients that need one of these can use the WebSocket or Server-Sent Events above for now.">
        <ul className="m-0 grid list-none grid-cols-2 gap-x-6 gap-y-3 p-0 max-navigation:grid-cols-1">
          {UNAVAILABLE.map((p) => (
            <li key={p.key} className="flex min-w-0 items-start gap-3">
              <Icon name={p.icon} size={16} className="mt-0.5 shrink-0 text-faint" />
              <span className="min-w-0"><b className="block text-ui font-medium text-fg">{p.label}</b><span className="text-ui-sm text-muted">{p.about}</span></span>
            </li>
          ))}
        </ul>
      </Card>
    </>
  );
}

// ── subscriptions: database changes + webhook fan-out ────────────────────

export function Subscriptions({ env, onWatch }) {
  const resources = useApi(envPath(env, "/resources"));
  const webhooks = useApi(envPath(env, "/webhooks"));
  const [run, busy] = useAction();
  const [newHook, setNewHook] = useState(null);
  const toggleRealtime = async (name, value) => {
    const path = envPath(env, `/resources/${name}`);
    const done = await run(async () => {
      const current = await get(path);
      return put(path, { ...editable(current), realtime: value });
    }, value ? `Broadcasting changes on resource:${name}` : "Stopped broadcasting changes");
    if (done) resources.reload();
  };
  const realtimeHooks = (webhooks.data?.data || []).filter((w) => (w.events || []).some((e) => e === "realtime.message" || e === "realtime.*" || e === "*"));
  return (
    <>
      <PageHead title="Subscriptions" description="Two ways something outside a channel finds out about an event: database-change broadcasting (which also keeps live queries on a table up to date), and webhooks that fire on every publish." />
      <div className="flex flex-col gap-6">
      <Card icon="database" flush title="Database changes">
            <Table
              state={resources}
              rows={resources.data?.data}
              search="tables"
              text={(r) => r.name}
              filters={[{ any: "Any state", of: (r) => (r.realtime ? "on" : "off"), options: [["on", "On"], ["off", "Off"]] }]}
              empty="No tables with an API yet."
              columns={[
                { label: "Resource", render: (r) => <code>{r.name}</code> },
                { label: "Channel", render: (r) => <code className="text-faint">resource:{r.name}</code> },
                { label: "Broadcasting", render: (r) => <span onClick={(e) => e.stopPropagation()}><Switch size="sm" checked={!!r.realtime} disabled={busy} onChange={(v) => toggleRealtime(r.name, v)} /></span> },
                { label: "", render: (r) => (r.realtime ? <Button size="sm" onClick={() => onWatch(`resource:${r.name}`)}><Icon name="eye" size={13} />Watch</Button> : null) },
              ]}
            />
      </Card>
      <Card icon="webhooks" flush title="Webhook subscriptions" actions={<Button variant="primary" size="sm" onClick={() => setNewHook({ name: "", url: "" })}><Icon name="plus" />New webhook</Button>}>
              <Table
                state={webhooks}
                rows={realtimeHooks}
                search="webhooks"
                filters={[{ any: "Any state", of: (r) => (r.enabled ? "on" : "off"), options: [["on", "On"], ["off", "Off"]] }]}
                empty="No webhooks yet. One pointed at realtime.message gets every publish."
                columns={[
                  { label: "Name", key: "name" },
                  { label: "URL", render: (w) => <code className="small text-ui-sm">{w.url}</code> },
                  { label: "Events", render: (w) => (w.events || []).map((e) => <Badge key={e}>{e}</Badge>) },
                  { label: "Enabled", render: (w) => (w.enabled ? <Badge tone="green">on</Badge> : <Badge>off</Badge>) },
                ]}
              />
      </Card>
      </div>
      {newHook && (
        <Modal title="New webhook subscription" onClose={() => setNewHook(null)} footer={<><Button onClick={() => setNewHook(null)}>Cancel</Button><Button variant="primary" disabled={busy || !newHook.name || !newHook.url} onClick={async () => { if (await run(() => post(envPath(env, "/webhooks"), { name: newHook.name, url: newHook.url, events: ["realtime.message"] }), "Webhook created")) { setNewHook(null); webhooks.reload(); } }}>Create</Button></>}>
          <Field label="Name"><input autoFocus value={newHook.name} onChange={(e) => setNewHook({ ...newHook, name: e.target.value })} placeholder="realtime-to-logs" /></Field>
          <Field label="URL"><input value={newHook.url} onChange={(e) => setNewHook({ ...newHook, url: e.target.value })} placeholder="https://example.com/hooks/realtime" /></Field>
          <p className="text-xs font-book text-muted leading-[1.45]">Subscribed to <code>realtime.message</code> — fired on every publish, on every channel.</p>
        </Modal>
      )}
    </>
  );
}

// ── playground ────────────────────────────────────────────────────────────

/** Watched channels live in the page, not in a modal: a small sidebar on the left picks which one
 *  the main panel shows. ``initialChannel`` arrives from a "Watch" button elsewhere in the workspace. */
const sideHead = "px-2.5 pt-1 pb-1.5 text-2xs font-medium tracking-[0.04em] text-faint uppercase";
const sideItem = "group/item flex w-full items-center gap-2 rounded-control border-0 bg-transparent px-2.5 py-[7px] text-left text-ui-sm text-muted transition-colors hover:bg-hover hover:text-fg";

export function Playground({ env, socket, initialChannel, onConsumedInitial }) {
  const [channels, setChannels] = useState([]);
  const [active, setActive] = useState(null);
  const [target, setTarget] = useState("");

  useEffect(() => {
    if (!initialChannel) return;
    setChannels((cs) => (cs.includes(initialChannel) ? cs : [...cs, initialChannel]));
    setActive(initialChannel);
    onConsumedInitial?.();
    // onConsumedInitial is a setter from the parent; only initialChannel should retrigger this
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialChannel]);

  const watch = (name) => {
    const clean = name.trim();
    if (!clean) return;
    setChannels((cs) => (cs.includes(clean) ? cs : [...cs, clean]));
    setActive(clean);
    setTarget("");
  };
  const stopWatching = (name) => {
    setChannels((cs) => cs.filter((c) => c !== name));
    setActive((current) => (current === name ? null : current));
  };
  // Channels others are on right now, one click from being watched (Studio's own watch counts as a subscriber, so skip those).
  const inUse = useApi(`/channels`, { ...RT, interval: 10000 });
  const suggestions = (inUse.data?.data || []).filter((c) => c.subscribers && !channels.includes(c.channel)).slice(0, 12);

  return (
    <div className=" h-full flex flex-col min-h-0">
      <div className="in-[.realtime-workspace]:px-5 in-[.realtime-workspace]:py-3 max-phone:justify-between max-phone:[&>.flex-1]:hidden in-[.realtime-workspace]:[&>.flex-1]:text-2xs flex items-center gap-3 p-[14px_20px] border-b border-b-line shrink-0 [&_b]:text-base">
        <b>Live workbench</b>
        <span className="text-faint small text-ui-sm flex-1 min-w-0">Watch channels, inspect incoming events, and send a message.</span>
        <ConnectionBadge status={socket.status} />
      </div>
      <div className="in-[.realtime-workspace]:bg-canvas max-phone:flex-col max-phone:overflow-auto flex flex-1 min-h-0 bg-surface">
        <aside className="in-[.realtime-workspace]:w-60 in-[.realtime-workspace]:bg-canvas max-search:w-[200px] max-phone:max-h-[260px] max-phone:w-full! max-phone:shrink-0 max-phone:border-r-0 max-phone:border-b max-phone:border-line w-[216px] shrink-0 flex flex-col border-r border-r-line bg-sunken">
          <form className="mb-2.5 flex flex-col gap-2 border-b border-line px-3 py-4 [&_label]:text-2xs [&_label]:text-muted [&_input]:w-full [&_input]:text-xs" onSubmit={(event) => { event.preventDefault(); watch(target); }}>
            <label htmlFor="realtime-channel-name">Watch a channel</label>
            <input id="realtime-channel-name" value={target} onChange={(event) => setTarget(event.target.value)} placeholder="orders:created" autoComplete="off" />
            <Button variant="primary" size="sm" type="submit" disabled={!target.trim()}><Icon name="plus" size={14} />Watch channel</Button>
          </form>
          <div className="flex flex-1 flex-col gap-4 overflow-y-auto px-1.5 pb-3">
            {channels.length > 0 && (
              <div className="flex flex-col gap-0.5">
                <span className={sideHead}>Watching</span>
                {channels.map((c) => (
                  <button key={c} type="button" className={`${sideItem} ${c === active ? "bg-press text-fg" : ""}`} onClick={() => setActive(c)}>
                    
                    <code className="min-w-0 flex-1 truncate">{c}</code>
                    <span className="grid size-5 place-items-center rounded-chip text-faint opacity-0 transition-opacity group-hover/item:opacity-100 hover:bg-hover hover:text-fg" role="button" aria-label={`Stop watching ${c}`} onClick={(e) => { e.stopPropagation(); stopWatching(c); }}><Icon name="x" size={12} /></span>
                  </button>
                ))}
              </div>
            )}
            {suggestions.length > 0 && (
              <div className="flex flex-col gap-0.5">
                <span className={sideHead}>In use now</span>
                {suggestions.map((c) => (
                  <button key={c.channel} type="button" className={sideItem} onClick={() => watch(c.channel)}>
                    <Icon name="plus" size={12} className="shrink-0 text-faint" />
                    <code className="min-w-0 flex-1 truncate">{c.channel}</code>
                    <span className="text-2xs text-faint tabular-nums">{c.subscribers}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
        </aside>
        <div className="max-phone:min-h-[360px] max-phone:shrink-0 flex min-h-0 min-w-0 flex-1">
          {active ? <ChannelFeed key={active} channel={active} socket={socket} /> : (
            <div className="flex flex-1 items-center justify-center overflow-auto p-6">
              <Empty art="realtime" className="max-w-[460px]">
                <b className="block text-title text-fg">Nothing watched yet</b>
                Type a channel name on the left, or pick one that's in use, to see its messages and who is here as they happen.
              </Empty>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

/** One channel's live console: a real subscription over the shared socket (messages arrive as they're
 *  published, presence updates live). Each message is formatted by default; its own toggle reveals the raw wire message. */
function ChannelFeed({ channel, socket }) {
  const [feed, setFeed] = useState([]);
  const [snapshot, setSnapshot] = useState(null);
  const [search, setSearch] = useState("");
  const [members, setMembers] = useState(null);
  const [joined, setJoined] = useState(false);
  const [error, setError] = useState(null);
  const bottomRef = useRef(null);
  const seen = useRef(new Set());

  useEffect(() => {
    let cancelled = false;
    setFeed([]);
    setMembers(null);
    setJoined(false);
    setError(null);
    seen.current = new Set();

    const off = socket.on((msg) => {
      if (msg.channel !== channel && msg.type !== "ack") return;
      if (msg.type === "message") {
        const key = msg.id || `${msg.sent_at}:${msg.event}`;
        if (seen.current.has(key)) return;
        seen.current.add(key);
        setFeed((f) => [...f.slice(-199), msg]);
      } else if (msg.type === "presence_state") {
        setMembers(msg.members || []);
      } else if (msg.type === "presence_diff") {
        setMembers((m) => {
          const base = m || [];
          const left = new Set((msg.leaves || []).map((x) => x.connection_id || x.id));
          const kept = base.filter((x) => !left.has(x.connection_id || x.id));
          return [...kept, ...(msg.joins || [])];
        });
      }
    });

    socket.subscribe(channel, { presence: true, since: 0 })
      .then((ack) => { if (!cancelled) { if (ack.ok === false) setError(ack.reason || ack.error); else setJoined(true); } })
      .catch((err) => !cancelled && setError(err.message));

    return () => {
      cancelled = true;
      off();
      socket.unsubscribe(channel).catch(() => {});
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [channel, socket.subscribe, socket.unsubscribe, socket.on]);

  useEffect(() => { bottomRef.current?.scrollIntoView({ block: "nearest" }); }, [feed.length]);

  const visibleFeed = (snapshot || feed).filter((message) => JSON.stringify(message).toLowerCase().includes(search.trim().toLowerCase()));

  return (
    <div className="max-search:flex-col max-search:overflow-auto flex min-h-0 min-w-0 flex-1">
      <div className="max-phone:min-h-[420px] max-search:flex-none max-search:border-r-0 flex min-h-0 min-w-0 flex-1 flex-col border-r border-line">
        <div className="flex h-[52px] shrink-0 items-center gap-2.5 border-b border-line px-5 max-phone:h-auto max-phone:flex-wrap max-phone:py-3 [&_input]:h-8 [&_input]:w-52 [&_input]:min-w-24 [&_input]:shrink [&_input]:text-xs max-phone:[&_input]:flex-1 [&>span]:text-2xs [&>span]:whitespace-nowrap [&>span]:text-faint">
          <code className="rtp-channel-name max-w-[45%] shrink-0 truncate text-base text-fg" title={channel}>{channel}</code>
          <Badge tone={joined ? "green" : error ? "red" : undefined}>{joined ? "subscribed" : error ? "refused" : "subscribing…"}</Badge>
          <i className="flex-1" />
          <input aria-label="Filter channel events" placeholder="Filter…" value={search} onChange={(event) => setSearch(event.target.value)} /><span>{visibleFeed.length} {visibleFeed.length === 1 ? "event" : "events"}</span><Button size="sm" onClick={() => setSnapshot((current) => current ? null : [...feed])}>{snapshot ? "Resume" : "Pause"}</Button><Button size="sm" onClick={() => { setFeed([]); if (snapshot) setSnapshot([]); }}>Clear</Button>
        </div>
        {error && <div className="shrink-0 px-5 pt-4"><Alert tone="error">{error}</Alert></div>}
        <div className="max-phone:max-h-[420px] flex min-h-[160px] flex-1 flex-col gap-2 overflow-y-auto p-5">
          {visibleFeed.length === 0 && <p className="m-auto text-center text-xs text-faint">{search.trim() ? "No events match your filter." : joined ? "No messages yet. Publish one to see it arrive here." : "Waiting to subscribe…"}</p>}
          {visibleFeed.map((m, i) => <MessageCard key={m.id || i} message={m} />)}
          <div ref={bottomRef} />
        </div>
        <div className="rtp-presence flex min-h-[46px] shrink-0 flex-wrap items-center gap-2.5 border-t border-line px-5 py-2.5">
            <b className="small text-ui-sm">Presence {members != null && <span className="text-faint">({members.length})</span>}</b>
            {members == null ? (
              <span className="text-faint small text-ui-sm">off, or not loaded yet</span>
            ) : members.length === 0 ? (
              <span className="text-faint small text-ui-sm">nobody present</span>
            ) : (
              <div className="min-w-0 flex-wrap flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ gap: 6 }}>
                {members.map((m) => <Badge key={m.connection_id || m.id || m.user_id}>{m.user_id || m.connection_id || "anon"}</Badge>)}
              </div>
            )}
        </div>
      </div>
      <PublishBox channel={channel} socket={socket} />
    </div>
  );
}

const TRUNCATE_AT = 90;

/** One key/value line, truncated past a length with its own "show more" — long values (a big JSON blob, a
 *  long string field) stay out of the way of the rest of the message until asked for. */
function KVRow({ k, v }) {
  const [expanded, setExpanded] = useState(false);
  const text = v !== null && typeof v === "object" ? JSON.stringify(v) : String(v);
  const long = text.length > TRUNCATE_AT;
  return (
    <div className="rtp-kv-row contents">
      <span className="rtp-kv-key text-muted font-mono whitespace-nowrap overflow-hidden text-ellipsis pt-px" title={k}>{k}</span>
      <span className="rtp-kv-val font-mono min-w-0 wrap-break-word leading-[1.5]">
        {expanded || !long ? text : `${text.slice(0, TRUNCATE_AT)}…`}
        {long && <button type="button" className="rtp-more ml-1.5 border-0 bg-none p-0 text-2xs font-semibold text-brand cursor-pointer [&:hover]:underline" onClick={() => setExpanded((v) => !v)}>{expanded ? "less" : "more"}</button>}
      </span>
    </div>
  );
}

/** Pretty JSON that collapses past a few lines, with a "show more" to see the rest. */
function JsonBlock({ value }) {
  const [expanded, setExpanded] = useState(false);
  const text = JSON.stringify(value, null, 2);
  const long = text.split("\n").length > 7 || text.length > 400;
  return (
    <div>
      <pre className={`rtp-json text-caption m-0 whitespace-pre-wrap wrap-break-word text-muted max-w-[100%] [&.clamped]:max-h-[110px] [&.clamped]:overflow-hidden ${!expanded && long ? "clamped" : ""}`}>{text}</pre>
      {long && <button type="button" className="rtp-more ml-1.5 border-0 bg-none p-0 text-2xs font-semibold text-brand cursor-pointer [&:hover]:underline" onClick={() => setExpanded((v) => !v)}>{expanded ? "Show less" : "Show more"}</button>}
    </div>
  );
}

/** A plain object's keys and values, read-only, one per line — the "fancy" default view. Anything
 *  that isn't a simple object (array, scalar) falls back to pretty JSON. */
function PrettyPayload({ payload }) {
  if (payload === null || payload === undefined) return <span className="text-faint small text-ui-sm">—</span>;
  if (typeof payload !== "object") return <code className="rtp-scalar text-ui-sm">{JSON.stringify(payload)}</code>;
  if (Array.isArray(payload) || Object.keys(payload).length === 0) {
    return <JsonBlock value={payload} />;
  }
  return (
    <div className="rtp-kv grid grid-cols-[minmax(60px,_140px)_minmax(0,_1fr)] gap-[7px_14px] text-ui-sm max-w-[100%]">
      {Object.entries(payload).map(([k, v]) => <KVRow key={k} k={k} v={v} />)}
    </div>
  );
}

const EVENT_ICONS = { message: "send", created: "plus", updated: "refresh", deleted: "trash", notification: "bell" };
const eventIcon = (event) => EVENT_ICONS[event] || "layers";

/** A small pill that flips one message between its formatted view and the raw wire message. */
function RawToggle({ raw, onChange }) {
  return (
    <div className="rtp-rawtoggle flex items-center gap-px p-0.5 rounded-full bg-sunken border border-line-strong shrink-0 [&_button]:flex [&_button]:items-center [&_button]:justify-center [&_button]:w-5 [&_button]:h-[18px] [&_button]:border-0 [&_button]:rounded-full [&_button]:bg-none [&_button]:text-faint [&_button]:cursor-pointer [&_button]:transition-[background_0.12s_ease,_color_0.12s_ease] [&_button:hover]:text-fg [&_button.on]:bg-surface [&_button.on]:text-fg [&_button.on]:shadow-xs" role="group" aria-label="Payload view">
      <button type="button" className={!raw ? "on" : ""} aria-pressed={!raw} title="Formatted" onClick={() => onChange(false)}><Icon name="sparkle" size={12} /></button>
      <button type="button" className={raw ? "on" : ""} aria-pressed={raw} title="Raw" onClick={() => onChange(true)}><Icon name="code" size={12} /></button>
    </div>
  );
}

function MessageCard({ message }) {
  const [raw, setRaw] = useState(false);
  return (
    <div className="rtp-msg bg-sunken border border-line rounded-sm p-[10px_12px] min-w-0 max-w-[100%]">
      <div className="rtp-msg-head flex items-center gap-2 mb-2">
        <span className="rtp-msg-icon inline-flex items-center justify-center text-brand shrink-0"><Icon name={eventIcon(message.event)} size={16} /></span>
        <Badge tone="lavender">{message.event || "message"}</Badge>
        <span className="rtp-msg-meta text-caption text-muted text-right flex-1 min-w-0">{message.from ? `from ${message.from}` : "server"} · {when(message.sent_at)}</span>
        <RawToggle raw={raw} onChange={setRaw} />
      </div>
      {raw ? <JsonBlock value={message} /> : <PrettyPayload payload={message.payload} />}
    </div>
  );
}

const EVENT_PRESETS = ["message", "created", "updated", "deleted", "notification"];

function PublishBox({ channel, socket }) {
  const [event, setEvent] = useState("message");
  const [customEvent, setCustomEvent] = useState("");
  const [payload, setPayload] = useState({ text: "hello from Studio" });
  const [run, busy] = useAction();
  const [last, setLast] = useState(null);
  const effectiveEvent = event === "__custom" ? customEvent : event;
  return (
    <div className="max-search:w-auto max-search:border-t max-search:border-line flex w-[300px] shrink-0 flex-col">
      <div className="flex h-[52px] shrink-0 items-center gap-2.5 border-b border-line px-5"><b className="text-ui-sm">Publish</b></div>
      <div className="flex flex-col overflow-y-auto p-5">
      <p className="mb-4 text-xs font-book leading-[1.45] text-muted">Sent through the same authorization and delivery path a real client uses.</p>
      <Field label="Event">
        <Select value={event} onChange={(e) => setEvent(e.target.value)}>
          {EVENT_PRESETS.map((v) => <option key={v} value={v}>{v}</option>)}
          <option value="__custom">Custom…</option>
        </Select>
      </Field>
      {event === "__custom" && <input className="font-mono text-ui-sm" style={{ marginTop: 8 }} value={customEvent} onChange={(e) => setCustomEvent(e.target.value)} placeholder="event name" autoFocus />}
      <div style={{ marginTop: 10 }}><Field label="Payload"><JsonInput value={payload} onChange={setPayload} rows={5} /></Field></div>
      <div className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ justifyContent: "flex-end", marginTop: 10 }}>
        <Button variant="primary" disabled={busy || !effectiveEvent} onClick={() => run(async () => { const ack = await socket.publish(channel, effectiveEvent, payload); setLast(ack); }, "Published")}><Icon name="send" size={13} />Send</Button>
      </div>
      {last?.ok === false && <Alert tone="error" style={{ marginTop: 10 }}>{last.reason || last.error}</Alert>}
      </div>
    </div>
  );
}
