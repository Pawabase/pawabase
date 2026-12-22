import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, usePage } from "@/app/core/nav";
import { Icon } from "@/shared/components/icons";
import { envHref } from "@/app/shell/Layout";
import { Badge, Button, buttonClass, Card, cn, copyToClipboard, highlightJs, Json, MenuEntry, MenuList, Popover, Select, Sheet } from "@/shared/components/ui";
import { envPath, post, useApi } from "@/app/core/api";
import { LOGOS } from "@/features/connect/logos";
import { CLIENTS, PLACEHOLDER, snippet as mcpSnippet, WHERE } from "@/features/connect/mcp";
import { apiUrl } from "@/app/cloud/pawabase";
import { fullUrl, LANGUAGES, OPERATIONS, QUERY_PARAMETERS, requestFor, restCode } from "@/features/connect/rest";
import { FRAMEWORKS, frameworkById, frameworksOf, guide, MANAGERS, PLATFORMS, PROMPT_JOBS, promptFor, TASKS } from "@/features/connect/sdk";

/*
 * Connect: everything an app, a server or an AI assistant needs to reach this environment, in one panel opened from the top bar.
 * Four tabs. Your app: choose where it runs, the framework and the package manager from three dropdowns, and get the install command,
 * the settings, the client and working code for what you will do first. REST API: any operation in ten languages. MCP: connect an
 * assistant. AI prompt: one prompt with this environment's details in it. Examples use this environment's own address, project,
 * tables and buckets. Calm on purpose: dropdowns, then the steps, and nothing else.
 */

const TABS = [
  { value: "app", label: "Your app" },
  { value: "rest", label: "REST API" },
  { value: "mcp", label: "MCP" },
  { value: "prompt", label: "AI prompt" },
];
const METHOD_TONE = { GET: "ok", POST: "info", PUT: "info", PATCH: "warn", DELETE: "danger" };
const METHOD_TEXT = { ok: "text-ok", info: "text-info", warn: "text-warn", danger: "text-danger" };
const MEMORY = "pawabase.connect.v2";

function remembered() {
  try {
    return JSON.parse(localStorage.getItem(MEMORY) || "{}") || {};
  } catch {
    return {};
  }
}
function remember(values) {
  try {
    localStorage.setItem(MEMORY, JSON.stringify({ ...remembered(), ...values }));
  } catch {
    /* storage off: the choices just don't stick */
  }
}

/** A tick for a moment after something was copied. */
function useCopied(text) {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return undefined;
    const timer = setTimeout(() => setCopied(false), 1500);
    return () => clearTimeout(timer);
  }, [copied]);
  return [copied, async () => { if (text && await copyToClipboard(text)) setCopied(true); }];
}

// ── small pieces ─────────────────────────────────────────────────────────────────────────────────────────────────────

/** A product's mark in the current text colour; two letters when it has none. */
function Glyph({ logo, mark, icon, size = 17, className }) {
  const art = logo && LOGOS[logo];
  if (!art && !icon && !mark) return null;
  return (
    <span className={cn("grid size-5 shrink-0 place-items-center text-muted", className)} aria-hidden="true">
      {art ? <svg viewBox="0 0 24 24" width={size} height={size} fill="currentColor"><path d={art.d} /></svg>
        : icon ? <Icon name={icon} size={size} />
        : <span className="font-mono text-3xs font-semibold tracking-tight">{mark}</span>}
    </span>
  );
}

/** One choice from a list, with its mark: a button that opens a menu. */
function Dropdown({ label, value, options, onChange, disabled = false, className }) {
  const current = options.find((o) => o.id === value) || options[0];
  return (
    <div className={cn("min-w-0", className)}>
      {label && <span className="mb-1.5 block text-xs font-medium text-muted">{label}</span>}
      <Popover label={label || "Choose"} width={300} maxHeight={380} className="w-full"
        trigger={(props) => (
          <button type="button" disabled={disabled} {...props} className={cn(buttonClass("secondary", "md"), "w-full justify-between gap-2.5 font-medium-plus")}>
            <span className="flex min-w-0 items-center gap-2.5"><Glyph {...current} className="text-fg" /><span className="truncate">{current.label}</span></span>
            {!disabled && <Icon name="chevronDown" size={14} className="shrink-0 text-faint" />}
          </button>
        )}>
        {({ close }) => (
          <MenuList className="py-1.5">
            {options.map((o) => (
              <MenuEntry key={o.id} icon={<Glyph {...o} />} title={o.label} sub={o.sub} current={o.id === value}
                trailing={o.id === value ? <Icon name="check" size={14} className="text-brand-fg" /> : o.badge}
                onClick={() => { close(false); onChange(o.id); }} />
            ))}
          </MenuList>
        )}
      </Popover>
    </div>
  );
}

/** A value you copy: a quiet label over the value in a well, with its button. */
function Value({ label, value }) {
  const [copied, copy] = useCopied(value);
  return (
    <div className="min-w-0">
      <span className="text-xs font-medium text-muted">{label}</span>
      <div className="mt-1 flex items-center gap-1.5 rounded-control bg-sunken py-1 pr-1 pl-3">
        <code className="min-w-0 flex-1 truncate font-mono text-ui-sm text-fg" title={value}>{value || "—"}</code>
        <button type="button" onClick={copy} aria-label={`Copy ${label}`} className={cn("grid size-7 shrink-0 place-items-center rounded-control border-0 bg-transparent transition-colors hover:bg-hover", copied ? "text-ok" : "text-muted hover:text-fg")}>
          <Icon name={copied ? "check" : "copy"} size={14} />
        </button>
      </div>
    </div>
  );
}

/** A file, as it would sit in an editor: its name on a bar with the copy button, then the code. */
function CodePane({ file, code, note, plain = false }) {
  const [copied, copy] = useCopied(code);
  return (
    <figure className="m-0 min-w-0 animate-fade overflow-hidden rounded-card border border-line bg-sunken">
      <figcaption className="flex items-center justify-between gap-3 border-b border-line bg-surface py-1.5 pr-1.5 pl-3">
        <span className="truncate font-mono text-xs text-muted">{file}</span>
        <button type="button" onClick={copy} className={cn("inline-flex h-7 shrink-0 items-center gap-1.5 rounded-control border-0 bg-transparent px-2 text-xs font-medium transition-colors hover:bg-hover", copied ? "text-ok" : "text-muted hover:text-fg")}>
          <Icon name={copied ? "check" : "copy"} size={13} />{copied ? "Copied" : "Copy"}
        </button>
      </figcaption>
      <pre className="m-0 max-h-[440px] overflow-auto px-3.5 py-3 font-mono text-ui-sm leading-[1.65] whitespace-pre text-fg"><code>{plain ? code : highlightJs(code)}</code></pre>
      {note && <p className="m-0 border-t border-line px-3.5 py-2 text-ui-sm text-muted">{note}</p>}
    </figure>
  );
}

/** A numbered step with a line down to the next. */
function Step({ n, title, hint, last, children }) {
  return (
    <li className="grid grid-cols-[28px_minmax(0,1fr)] gap-x-4">
      <div className="flex flex-col items-center">
        <span className="grid size-7 shrink-0 place-items-center rounded-full border border-line-strong bg-sunken text-ui-sm font-semibold text-muted">{n}</span>
        {!last && <span aria-hidden="true" className="mt-1.5 w-px flex-1 bg-line" />}
      </div>
      <div className={cn("flex min-w-0 flex-col gap-3", last ? "pb-1" : "pb-7")}>
        <div className="pt-[3px]">
          <h3 className="m-0 text-base leading-snug font-semibold tracking-[-0.01em]">{title}</h3>
          {hint && <p className="m-0 mt-0.5 text-ui-sm text-muted">{hint}</p>}
        </div>
        {children}
      </div>
    </li>
  );
}

const Steps = ({ children }) => <ol className="m-0 flex list-none flex-col p-0">{children}</ol>;
const Row = ({ columns = 3, children }) => <div className={cn("grid gap-3", columns === 3 ? "grid-cols-3" : "grid-cols-2", "max-tablet:grid-cols-1")}>{children}</div>;
const keysLink = "inline-flex h-8 items-center gap-1.5 rounded-control border border-line-strong bg-control px-3 text-ui-sm font-medium transition-colors hover:bg-control-hover";

// ── a real request ────────────────────────────────────────────────────────────────────────────────────────────────────

/**
 * Run a list request for real, through Studio, and show what came back. It runs as a visitor with no signed-in person, which is
 * exactly what a publishable key gets, so an access rule that asks for sign-in shows up honestly as a refusal.
 */
function LiveRun({ env, table, tables, onTable, auto = false }) {
  const [run, setRun] = useState({ phase: "idle" });
  const ready = Boolean(table) && tables.length > 0;
  const go = useCallback(async () => {
    if (!ready) return;
    setRun({ phase: "running" });
    try {
      const result = await post("/request", { env, version: "v1", method: "GET", endpoint: `/rest/v1/${encodeURIComponent(table)}`, query: { per_page: 3 } }, { service: "explorer" });
      setRun({ phase: "done", ...result });
    } catch (error) {
      setRun({ phase: "failed", message: error.message || "Studio couldn't send the request." });
    }
  }, [env, table, ready]);
  useEffect(() => { if (auto) go(); }, [auto, go]);

  const refused = run.status === 401 || run.status === 403;
  return (
    <section className="animate-fade overflow-hidden rounded-card border border-line bg-surface">
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-line py-2 pr-2 pl-3.5">
        <span className="flex min-w-0 items-center gap-2 text-ui font-semibold">
          In action
          {run.phase === "done" && <Badge tone={run.status >= 500 ? "danger" : run.status >= 400 ? "warn" : "ok"}>{run.status}</Badge>}
          {run.phase === "done" && <span className="text-ui-sm font-normal text-muted">{Math.round(run.duration_ms)} ms</span>}
        </span>
        <span className="flex items-center gap-2">
          {tables.length > 1 && (
            <Select value={table} onChange={(e) => onTable(e.target.value)} aria-label="Table" className="min-w-[150px]">
              {tables.map((t) => <option key={t.name} value={t.name}>{t.name}</option>)}
            </Select>
          )}
          <Button size="sm" variant={run.phase === "idle" ? "primary" : "secondary"} disabled={!ready || run.phase === "running"} onClick={go}>
            <Icon name="refresh" size={13} />{run.phase === "idle" ? "Run it" : run.phase === "running" ? "Running…" : "Run again"}
          </Button>
        </span>
      </header>
      <div className="px-3.5 py-3">
        {!ready && <p className="m-0 text-ui text-muted">Make a table to try this against your own data.</p>}
        {ready && run.phase === "idle" && <p className="m-0 text-ui text-muted">Sends <code>GET /rest/v1/{table}</code> to your project now and shows the real answer.</p>}
        {run.phase === "running" && <p className="m-0 text-ui text-muted">Asking {table}…</p>}
        {run.phase === "failed" && <p className="m-0 text-ui text-danger">{run.message}</p>}
        {run.phase === "done" && (
          <>
            {refused && <p className="m-0 mb-2.5 text-ui text-muted">Refused: this request has no signed-in person, and your access rule for <b className="text-fg">{table}</b> asks for one. That is the rule doing its job. In your app, sign in first.</p>}
            {run.status === 404 && <p className="m-0 mb-2.5 text-ui text-muted">Nothing is served for <b className="text-fg">{table}</b>: its table may not be created yet, or listing is switched off in its access settings.</p>}
            {run.status === 200 && Array.isArray(run.body?.data) && <p className="m-0 mb-2.5 text-ui text-muted">{run.body.data.length === 0 ? "Connected. The table has no rows yet." : `Your data, live: ${run.body.data.length} of ${run.body.total ?? run.body.data.length} rows.`}</p>}
            <Json value={run.body} className="max-h-64" />
          </>
        )}
      </div>
    </section>
  );
}

// ── the tabs ──────────────────────────────────────────────────────────────────────────────────────────────────────────

function AppTab({ env, ctx, state, set, tables }) {
  const { platform, frameworkId, manager, task } = state;
  const g = useMemo(() => guide(frameworkId, manager, ctx), [frameworkId, manager, ctx]);
  const fw = g.framework;
  const [credentials, ...clientFiles] = g.files;
  const taskCode = g.tasks[task];
  const serverSide = fw.platform === "server";

  const pickPlatform = (id) => {
    const keep = frameworksOf(id).find((f) => f.id === frameworkId) || frameworksOf(id)[0];
    set({ platform: id, frameworkId: keep.id, manager: keep.managers.includes(manager) ? manager : keep.managers[0] });
  };
  const pickFramework = (id) => {
    const f = frameworkById(id);
    set({ frameworkId: id, manager: f.managers.includes(manager) ? manager : f.managers[0] });
  };

  const steps = [
    {
      title: "Install",
      hint: fw.sdk === "js" ? "The JavaScript and TypeScript client, with no dependencies." : fw.sdk === "python" ? "The Python client, blocking and asyncio." : "There is no SDK for this yet: you call the REST API.",
      body: g.install ? <CodePane file="Terminal" code={g.install} plain /> : <p className="m-0 text-ui text-muted">Nothing to install: {fw.id === "ios" ? "URLSession is part of iOS." : "you only need an HTTP client."}</p>,
    },
    {
      title: "Add your settings",
      hint: serverSide ? "A secret key acts as the whole project, so keep it on the server." : "A publishable key is safe to ship: your access rules decide what it can do.",
      body: (
        <>
          <CodePane file={credentials.file} code={credentials.code} note={credentials.note} plain />
          <div><Link className={keysLink} href={envHref(env, "keys")}><Icon name="keys" size={14} />{serverSide ? "Make a secret key" : "Make a publishable key"}</Link></div>
        </>
      ),
    },
    ...(clientFiles.length ? [{
      title: "Create the client",
      hint: "One client for the whole app.",
      body: clientFiles.map((f) => <CodePane key={f.file} file={f.file} code={f.code} note={f.note} />),
    }] : []),
    {
      title: "Use it",
      hint: g.note || "Pick what you want to do first.",
      body: (
        <>
          <div role="tablist" aria-label="What to do" className="flex flex-wrap gap-1.5">
            {TASKS.map((t) => (
              <button key={t.id} type="button" role="tab" aria-selected={task === t.id} onClick={() => set({ task: t.id })}
                className={cn("inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-ui-sm font-medium transition-colors", task === t.id ? "border-brand bg-brand-soft text-brand-fg" : "border-line bg-surface text-muted hover:bg-hover hover:text-fg")}>
                <Icon name={t.icon} size={13} />{t.label}
              </button>
            ))}
          </div>
          <CodePane key={`${frameworkId}-${task}`} file={taskCode.file} code={taskCode.code} note={taskCode.note} />
          {task === "read" && <LiveRun env={env} table={ctx.table} tables={tables} onTable={(table) => set({ table })} auto />}
        </>
      ),
    },
    ...(g.types ? [{
      title: "Know your columns",
      hint: `Optional. Types for your tables, so from("${ctx.table}") knows what each row holds.`,
      body: <CodePane file="Terminal" code={g.types} plain />,
    }] : []),
  ];

  return (
    <div className="flex flex-col gap-7">
      <Row>
        <Dropdown label="Where does it run?" value={platform} onChange={pickPlatform} options={PLATFORMS.map((p) => ({ id: p.id, label: p.label, sub: p.sub, icon: p.icon }))} />
        <Dropdown label="Framework" value={frameworkId} onChange={pickFramework} options={frameworksOf(platform).map((f) => ({ id: f.id, label: f.label, logo: f.logo, mark: f.mark, badge: f.sdk === "rest" ? <Badge tone="outline">REST</Badge> : undefined }))} />
        <Dropdown label="Package manager" value={manager} onChange={(m) => set({ manager: m })} disabled={fw.managers.length < 2} options={fw.managers.map((m) => ({ id: m, label: MANAGERS[m].label, logo: MANAGERS[m].logo, icon: MANAGERS[m].logo ? undefined : "code" }))} />
      </Row>
      <Steps>{steps.map((s, i) => <Step key={`${frameworkId}-${s.title}`} n={i + 1} last={i === steps.length - 1} title={s.title} hint={s.hint}>{s.body}</Step>)}</Steps>
    </div>
  );
}

function RestTab({ env, ctx, state, set, tables }) {
  const { op, lang } = state;
  const [options, setOptions] = useState(false);
  const request = useMemo(() => requestFor(op, ctx), [op, ctx]);
  const code = useMemo(() => restCode(op, lang, ctx), [op, lang, ctx]);
  const language = LANGUAGES.find((l) => l.id === lang);
  const note = { get: "Replace ROW_ID with the row's id.", update: "Replace ROW_ID with the row's id.", delete: "Replace ROW_ID with the row's id.", signin: "Keep the access_token it returns, and send it as Authorization: Bearer on later calls.", signup: "Keep the access_token it returns, and send it as Authorization: Bearer on later calls.", upload: "The bucket's access rule decides who may upload." }[op];

  return (
    <div className="flex flex-col gap-6">
      <Row columns={2}>
        <Dropdown label="What do you want to do?" value={op} onChange={(id) => set({ op: id })}
          options={OPERATIONS.map((o) => { const m = requestFor(o.id, ctx).method; return { id: o.id, icon: o.icon, label: o.label, sub: o.hint, badge: <span className={cn("font-mono text-2xs font-semibold", METHOD_TEXT[METHOD_TONE[m]])}>{m}</span> }; })} />
        <Dropdown label="Language" value={lang} onChange={(id) => set({ lang: id })} options={LANGUAGES.map((l) => ({ id: l.id, label: l.label, logo: l.logo, mark: l.mark }))} />
      </Row>
      <div className="flex min-w-0 items-center gap-2.5 rounded-card border border-line bg-surface px-3.5 py-2.5">
        <Badge tone={METHOD_TONE[request.method]}>{request.method}</Badge>
        <code className="min-w-0 flex-1 truncate font-mono text-ui-sm" title={fullUrl(request)}>{fullUrl(request)}</code>
      </div>
      <CodePane key={`${op}-${lang}`} file={language.label} code={code} plain={lang === "curl"} note={note} />
      {op === "list" && (
        <>
          <LiveRun env={env} table={ctx.table} tables={tables} onTable={(table) => set({ table })} />
          <div>
            <button type="button" onClick={() => setOptions((v) => !v)} className="inline-flex items-center gap-1.5 border-0 bg-transparent p-0 text-ui-sm font-medium text-muted transition-colors hover:text-fg">
              <Icon name={options ? "chevronUp" : "chevronDown"} size={13} />Filter, sort and page
            </button>
            {options && (
              <dl className="m-0 mt-3 grid grid-cols-[auto_auto_minmax(0,1fr)] items-baseline gap-x-4 gap-y-1.5 text-ui-sm max-tablet:grid-cols-1">
                {QUERY_PARAMETERS.map(([name, example, what]) => (
                  <div key={name} className="contents">
                    <dt className="font-mono text-fg">{name}</dt>
                    <dd className="m-0 font-mono text-muted">{example}</dd>
                    <dd className="m-0 text-muted max-tablet:mb-1.5">{what}</dd>
                  </div>
                ))}
              </dl>
            )}
          </div>
        </>
      )}
    </div>
  );
}

const CLIENT_GLYPH = { claude: { logo: "claude" }, cursor: { logo: "cursor" }, codex: { logo: "openai" }, vscode: { icon: "code" }, other: { icon: "mcp" } };
const AGENTS = [
  ["claude-code", "Claude Code", "Open your project, start Claude Code, and paste.", { logo: "claude" }],
  ["cursor", "Cursor", "Open the project in Cursor, open the agent chat, and paste.", { logo: "cursor" }],
  ["copilot", "Copilot", "Open Copilot Chat in agent mode in your editor, and paste.", { logo: "copilot" }],
  ["codex", "Codex", "Start Codex in your project, and paste.", { logo: "openai" }],
  ["gemini", "Gemini", "Start Gemini CLI in your project, and paste.", { logo: "gemini" }],
  ["windsurf", "Windsurf", "Open the project in Windsurf, open Cascade, and paste.", { logo: "windsurf" }],
  ["other", "Another assistant", "Paste it into any coding assistant that can read a web page and edit your files.", { icon: "sparkle" }],
];

function McpTab({ env, url, state, set }) {
  const client = state.mcpClient;
  const { studioProject } = usePage().props;
  const mcpUrl = apiUrl(`/mcp/v1/${studioProject || ""}`);
  const ideas = ["Design the tables for a booking app and set the access rules", "Find out why my last flow run failed", "Show me everything that changed this week, then ship staging to production"];
  return (
    <div className="flex flex-col gap-6">
      <Row columns={2}>
        <Dropdown label="Your assistant" value={client} onChange={(id) => set({ mcpClient: id })} options={CLIENTS.map(([id, label]) => ({ id, label, ...CLIENT_GLYPH[id] }))} />
      </Row>
      <Steps>
        <Step n={1} title="Make a token for your assistant" hint="Each assistant gets its own token, so you can see what it did and cut it off alone. Anything permanent, like deleting a table or sending email, stops and asks first.">
          <div><Link className={keysLink} href={envHref(env, "mcp")}><Icon name="keys" size={14} />Make a token on the MCP page</Link></div>
        </Step>
        <Step n={2} title="Add the server to your assistant" hint={WHERE[client]}>
          <CodePane key={client} file={CLIENTS.find(([id]) => id === client)[1]} code={mcpSnippet(client, mcpUrl, PLACEHOLDER)} plain note="Replace pbp_your_token with the token from step 1." />
        </Step>
        <Step n={3} last title="Ask it for something" hint="It can build your data, read your logs and run your flows, and every call is on the record.">
          <div className="flex flex-col gap-1.5">{ideas.map((idea) => <Idea key={idea} text={idea} />)}</div>
        </Step>
      </Steps>
    </div>
  );
}

/** A thing to say to the assistant: click it to copy it. */
function Idea({ text }) {
  const [copied, copy] = useCopied(text);
  return (
    <button type="button" onClick={copy} className="flex items-center justify-between gap-3 rounded-control border border-line bg-surface px-3 py-2 text-left text-ui transition-colors hover:border-line-hover hover:bg-hover">
      <span className="min-w-0">{text}</span>
      <span className={cn("shrink-0 text-xs font-medium", copied ? "text-ok" : "text-faint")}>{copied ? "Copied" : "Copy"}</span>
    </button>
  );
}

/** The assistants this prompt is written for, as small round marks side by side (not a choice: the dropdown above chooses). */
function Assistants() {
  return (
    <span className="flex items-center gap-1" aria-label="Works with these assistants" role="group">
      {AGENTS.filter(([id]) => id !== "other").map(([id, label, , glyph]) => (
        <span key={id} title={label} className="grid size-6 place-items-center rounded-full border border-line-strong bg-sunken text-muted">
          <Glyph {...glyph} size={13} className="size-[13px]" />
        </span>
      ))}
    </span>
  );
}

/** One thing the prompt can set up: a switch row, so what is chosen is plain to see. */
function Job({ label, on, onToggle }) {
  return (
    <button type="button" role="switch" aria-checked={on} onClick={onToggle}
      className={cn("flex h-control items-center gap-2.5 rounded-control border px-3 text-left text-ui transition-colors duration-150", on ? "border-line-strong bg-press text-fg" : "border-line bg-canvas text-muted hover:bg-hover hover:text-fg")}>
      <span className={cn("grid size-4 shrink-0 place-items-center rounded-chip border", on ? "border-brand bg-brand text-on-brand" : "border-line-hover")}>{on && <Icon name="check" size={11} />}</span>
      <span className="min-w-0 truncate">{label}</span>
    </button>
  );
}

function PromptTab({ ctx, state, set }) {
  const { frameworkId, wants, agent } = state;
  const [showing, setShowing] = useState(false);
  const framework = frameworkById(frameworkId);
  const prompt = useMemo(() => promptFor({ framework, ctx, wants }), [framework, ctx, wants]);
  const [copied, copy] = useCopied(prompt);
  const how = AGENTS.find(([id]) => id === agent) || AGENTS[0];
  const toggle = (id) => set({ wants: wants.includes(id) ? wants.filter((w) => w !== id) : [...wants, id] });
  return (
    <div className="flex flex-col gap-6">
      <Row columns={2}>
        <Dropdown label="Your assistant" value={agent} onChange={(id) => set({ agent: id })} options={AGENTS.map(([id, label, , glyph]) => ({ id, label, ...glyph }))} />
        <Dropdown label="Your app is built with" value={frameworkId} onChange={(id) => set({ frameworkId: id, platform: frameworkById(id).platform, manager: frameworkById(id).managers[0] })}
          options={FRAMEWORKS.map((f) => ({ id: f.id, label: f.label, sub: PLATFORMS.find((p) => p.id === f.platform).label, logo: f.logo, mark: f.mark }))} />
      </Row>
      <section className="flex flex-col gap-2">
        <span className="text-xs font-medium text-muted">What it should set up</span>
        <div className="grid grid-cols-2 gap-2 max-mobile:grid-cols-1" role="group" aria-label="What it should set up">
          {PROMPT_JOBS.map(([id, label]) => <Job key={id} label={label} on={wants.includes(id)} onToggle={() => toggle(id)} />)}
        </div>
      </section>
      <Card title="Your prompt" icon="sparkle" description={`${how[1]} learns how Pawabase works, then builds what you chose into your ${framework.label} app, with this environment's details already in. It never sees your key.`}
        actions={<><Assistants /><Button size="sm" variant="primary" onClick={copy}><Icon name={copied ? "check" : "copy"} size={14} />{copied ? "Copied" : "Copy the prompt"}</Button></>}>
        <p className="m-0 text-ui text-muted"><b className="font-medium-plus text-fg">Then:</b> {how[2]}</p>
        <button type="button" onClick={() => setShowing((v) => !v)} className="inline-flex items-center gap-1.5 self-start border-0 bg-transparent p-0 text-ui-sm font-medium text-muted transition-colors hover:text-fg">
          <Icon name={showing ? "chevronUp" : "chevronDown"} size={13} />{showing ? "Hide the prompt" : "See what it says"}
        </button>
        {showing && <CodePane file="Prompt" code={prompt} plain />}
      </Card>
    </div>
  );
}

// ── the panel ─────────────────────────────────────────────────────────────────────────────────────────────────────────

export default function Connect({ env, envs, onClose }) {
  const props = usePage()?.props || {};
  const here = (envs || []).find((e) => e.name === env);
  const url = String(props.gateway_url || "").replace(/\/$/, "");
  const project = here?.project_id || "";
  const short = here?.slug || env;

  const resources = useApi(envPath(env, "/resources"));
  const buckets = useApi(envPath(env, "/buckets"));
  // Tables whose list route is on come first: those are the ones an example can read (a table with listing off answers 404).
  const tables = useMemo(() => {
    const all = resources.data?.data || [];
    const readable = all.filter((t) => t.operations?.list?.enabled);
    return readable.length ? readable : all;
  }, [resources.data]);

  const saved = useMemo(remembered, []);
  const startFramework = FRAMEWORKS.some((f) => f.id === saved.frameworkId) ? saved.frameworkId : "react";
  const [tab, setTab] = useState(TABS.some((t) => t.value === saved.tab) ? saved.tab : "app");
  const [state, setState] = useState({
    platform: frameworkById(startFramework).platform,
    frameworkId: startFramework,
    manager: frameworkById(startFramework).managers.includes(saved.manager) ? saved.manager : frameworkById(startFramework).managers[0],
    task: "read",
    op: "list",
    lang: LANGUAGES.some((l) => l.id === saved.lang) ? saved.lang : "curl",
    table: "",
    wants: ["client", "tables", "auth"],
    agent: AGENTS.some(([id]) => id === saved.agent) ? saved.agent : "claude-code",
    mcpClient: CLIENTS.some(([id]) => id === saved.mcpClient) ? saved.mcpClient : "claude",
  });
  const set = (change) => setState((s) => ({ ...s, ...change }));
  useEffect(() => {
    remember({ tab, frameworkId: state.frameworkId, manager: state.manager, lang: state.lang, agent: state.agent, mcpClient: state.mcpClient });
  }, [tab, state.frameworkId, state.manager, state.lang, state.agent, state.mcpClient]);

  const picked = tables.find((t) => t.name === state.table) || tables[0];
  const ctx = useMemo(() => ({
    url, project, env: short, fullEnv: env,
    table: picked?.name || "posts", fields: picked?.fields || [],
    bucket: buckets.data?.data?.[0]?.name || "avatars",
  }), [url, project, short, env, picked, buckets.data]);

  return (
    <Sheet wide icon="link" title="Connect" subtitle="Connect an app, a server or an AI assistant" tabs={TABS} tab={tab} onTab={setTab} onClose={onClose}>
      <div className="mx-auto flex w-full max-w-[940px] flex-col gap-7">
        <Value label="Project URL" value={url} />
        {tab === "app" && <AppTab env={env} ctx={ctx} state={state} set={set} tables={tables} />}
        {tab === "rest" && <RestTab env={env} ctx={ctx} state={state} set={set} tables={tables} />}
        {tab === "mcp" && <McpTab env={env} url={url} state={state} set={set} />}
        {tab === "prompt" && <PromptTab ctx={ctx} state={state} set={set} />}
      </div>
    </Sheet>
  );
}
