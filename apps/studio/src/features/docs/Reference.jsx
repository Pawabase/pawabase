// A project's published API reference: /docs/<org>/<project>/<environment>. Public (no sign-in), in the dashboard's design, built from
// what the project's own server publishes (published.py): its tables, routes and flow endpoints, and the whole of the platform's own
// APIs its users call (sign-in, storage, realtime, AI).
//
// Every endpoint is a page of its own and is listed in the sidebar, so nothing hides: groups fold open and shut, and the one you're
// in opens by itself. A group's first page lists everything in it with a line each. Code sits beside the words, with "Try it" under it.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Badge, Button, cn, copyToClipboard, PasswordField, Select, Switch } from "@/shared/ui";
import { highlight } from "@/shared/ui/code";
import { Icon } from "@/shared/components/icons";
import { LogoMark } from "@/shared/dashboard/Logo";
import { ThemeToggle } from "@/shared/dashboard/ThemeToggle";
import { QUERY_PARAMETERS } from "@/features/connect/rest";
import { FRAMEWORKS, frameworkById, guide } from "@/features/connect/sdk";
import { errorsOf, inlineMarks, pagesOf, parametersOf, parseHash, successOf } from "@/features/docs/model";
import { LANGUAGES, codeFor, hasSdkMethod, languageById, sampleFor } from "@/features/docs/snippets";
import TryIt from "@/features/docs/TryIt";
import Assistant from "@/features/docs/Assistant";

const METHOD_TEXT = { GET: "text-ok", POST: "text-info", PUT: "text-warn", PATCH: "text-warn", DELETE: "text-danger" };
const MEMORY = "pawabase.docs.v3";
const SDK_FRAMEWORKS = ["node", "react", "next", "vue", "python", "fastapi", "flutter"];
const POLICY_WORDS = { public: "Anyone with a key", authenticated: "Signed-in people", owner: "The row's owner", service: "Servers with a secret key", custom: "Set by the owner's rule" };

function remembered() {
  try { return JSON.parse(localStorage.getItem(MEMORY) || "{}") || {}; } catch { return {}; }
}
function remember(values) {
  try { localStorage.setItem(MEMORY, JSON.stringify({ ...remembered(), ...values })); } catch { /* choices just don't stick */ }
}

// ── small pieces ─────────────────────────────────────────────────────────────────────────────────────────────────────

function Method({ method, className }) {
  return <span className={cn("font-mono text-xs font-semibold tracking-wide", METHOD_TEXT[method] || "text-muted", className)}>{method}</span>;
}

function CopyButton({ text, label }) {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return undefined;
    const timer = setTimeout(() => setCopied(false), 1500);
    return () => clearTimeout(timer);
  }, [copied]);
  return (
    <button type="button" onClick={async () => { if (text && await copyToClipboard(text)) setCopied(true); }} aria-label={`Copy ${label}`} title={copied ? "Copied" : "Copy"}
      className={cn("grid size-7 shrink-0 place-items-center rounded-control border-0 bg-transparent transition-colors hover:bg-hover", copied ? "text-ok" : "text-muted hover:text-fg")}>
      <Icon name={copied ? "check" : "copy"} size={14} />
    </button>
  );
}

function Marked({ text }) {
  return inlineMarks(text).map(([kind, part], i) => (
    kind === "code" ? <code key={i} className="rounded-chip bg-sunken px-1 py-px font-mono text-[0.92em] text-fg">{part}</code>
      : kind === "bold" ? <strong key={i} className="font-semibold text-fg">{part}</strong> : part
  ));
}

function Prose({ text, className }) {
  const paragraphs = String(text || "").split(/\n\s*\n/).map((p) => p.trim()).filter(Boolean);
  return paragraphs.map((p, i) => <p key={i} className={cn("m-0 max-w-[720px] text-body leading-[1.7] whitespace-pre-line text-muted", className)}><Marked text={p} /></p>);
}

function Value({ label, value }) {
  return (
    <div className="min-w-0">
      <span className="text-xs font-medium text-muted">{label}</span>
      <div className="mt-1 flex items-center gap-1.5 rounded-control bg-sunken py-1 pr-1 pl-3">
        <code className="min-w-0 flex-1 truncate font-mono text-ui-sm text-fg" title={value}>{value || "—"}</code>
        <CopyButton text={value} label={label} />
      </div>
    </div>
  );
}

function Rows({ rows }) {
  if (!rows.length) return null;
  return (
    <div className="divide-y divide-line overflow-hidden rounded-card border border-line">
      {rows.map((row) => (
        <div key={row.key || row.name} className="flex flex-col gap-1 px-3.5 py-2.5">
          <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
            <code className="font-mono text-ui-sm font-medium text-fg">{row.name}</code>
            <span className="font-mono text-xs text-faint">{row.type}</span>
            {row.where && <span className="text-xs text-faint">{row.where}</span>}
            {row.required && <span className="text-xs font-medium text-warn">required</span>}
          </div>
          {row.description && <p className="m-0 text-ui-sm leading-normal text-muted"><Marked text={row.description} /></p>}
        </div>
      ))}
    </div>
  );
}

function Block({ title, children }) {
  return (
    <section className="flex flex-col gap-2.5">
      <h2 className="m-0 text-heading font-semibold text-fg">{title}</h2>
      {children}
    </section>
  );
}

function Card({ title, code, language }) {
  return (
    <figure className="m-0 flex min-w-0 flex-col overflow-hidden rounded-card border border-line bg-sunken">
      <figcaption className="flex items-center justify-between gap-3 border-b border-line bg-surface py-1 pr-1 pl-3">
        <span className="truncate font-mono text-xs text-muted">{title}</span>
        <CopyButton text={code} label={title} />
      </figcaption>
      <pre className="m-0 max-h-[420px] overflow-auto px-3.5 py-3 font-mono text-ui-sm leading-[1.65] whitespace-pre text-fg"><code>{highlight(language, code)}</code></pre>
    </figure>
  );
}

function Head({ crumbs = [], title, method, path, children }) {
  return (
    <header className="flex flex-col gap-3 pb-8">
      {crumbs.length > 0 && (
        <nav className="flex flex-wrap items-center gap-1 text-xs text-faint" aria-label="Where you are">
          {crumbs.map(([label, go], i) => (
            <span key={i} className="flex items-center gap-1">
              {i > 0 && <Icon name="chevronRight" size={11} />}
              {go ? <button type="button" onClick={go} className="border-0 bg-transparent p-0 text-xs text-faint hover:text-fg">{label}</button> : <span>{label}</span>}
            </span>
          ))}
        </nav>
      )}
      <h1 className="m-0 text-display leading-tight font-semibold tracking-[-0.02em] text-fg">{title}</h1>
      {path && (
        <div className="flex w-fit max-w-full min-w-0 items-center gap-2 rounded-control bg-sunken py-1 pr-1 pl-3">
          <Method method={method} />
          <code className="min-w-0 truncate font-mono text-ui-sm text-fg" title={path}>{path}</code>
          <CopyButton text={path} label="path" />
        </div>
      )}
      {children}
    </header>
  );
}

/** A list of endpoints that each open their page: a group's or a table's contents. */
function Directory({ pages, go }) {
  return (
    <div className="divide-y divide-line overflow-hidden rounded-card border border-line">
      {pages.map((p) => (
        <button key={p.id} type="button" onClick={() => go(p.id)} className="flex w-full min-w-0 items-center gap-3 border-0 bg-transparent px-3.5 py-2.5 text-left transition-colors hover:bg-hover">
          <Method method={p.method} className="w-14 shrink-0" />
          <span className="min-w-0 flex-1">
            <span className="block truncate text-ui font-medium text-fg">{p.label}</span>
            <code className="block truncate font-mono text-xs text-faint">{p.data?.path}</code>
          </span>
          <Icon name="chevronRight" size={14} className="shrink-0 text-faint" />
        </button>
      ))}
    </div>
  );
}

// ── one endpoint ─────────────────────────────────────────────────────────────────────────────────────────────────────

function CodePanel({ entry, ctx, lang, setLang, tryIt, TryPanel = TryIt, tryOpen = false }) {
  const [trying, setTrying] = useState(tryOpen);
  const language = languageById(lang);
  const code = useMemo(() => codeFor({ ...entry, body: sampleFor(entry) }, lang, ctx), [entry, lang, ctx]);
  const generic = language.sdk && !hasSdkMethod(entry);
  return (
    <div className="flex min-w-0 flex-col gap-3">
      <div className="flex min-w-0 flex-col overflow-hidden rounded-card border border-line bg-surface">
        <div className="flex shrink-0 items-center gap-2 border-b border-line py-1.5 pr-1.5 pl-3">
          <span className="text-ui-sm font-medium text-muted">Example</span>
          <div className="ml-auto flex items-center gap-1">
            <div className="w-[160px]">
              <Select value={lang} onChange={(e) => setLang(e.target.value)} aria-label="Language" menuWidth={220}>
                <optgroup label="SDKs">{LANGUAGES.filter((l) => l.sdk).map((l) => <option key={l.id} value={l.id}>{l.label}</option>)}</optgroup>
                <optgroup label="HTTP">{LANGUAGES.filter((l) => !l.sdk).map((l) => <option key={l.id} value={l.id}>{l.label}</option>)}</optgroup>
              </Select>
            </div>
            <CopyButton text={code} label="code" />
          </div>
        </div>
        <pre key={lang} className="m-0 max-h-[460px] min-h-[180px] animate-fade overflow-auto bg-sunken px-4 py-3.5 font-mono text-ui-sm leading-[1.7] whitespace-pre text-fg"><code>{highlight(language.code, code)}</code></pre>
        {generic && <p className="m-0 border-t border-line px-3.5 py-2 text-xs text-faint">The SDK has no method of its own for this one: its <code className="font-mono">request</code> call sends it with your key and session.</p>}
      </div>
      {tryIt && (
        <div className="overflow-hidden rounded-card border border-line bg-surface">
          <button type="button" onClick={() => setTrying(!trying)} className="flex w-full items-center gap-2 border-0 bg-transparent px-3.5 py-2.5 text-left text-ui-sm font-medium text-fg hover:bg-hover">
            <Icon name="play" size={13} className="text-brand-fg" />Try this request
            <Icon name={trying ? "chevronDown" : "chevronRight"} size={13} className="ml-auto text-faint" />
          </button>
          {trying && <div className="border-t border-line"><TryPanel key={entry.path + entry.method} entry={{ ...entry, body: sampleFor(entry) }} ctx={ctx} /></div>}
        </div>
      )}
    </div>
  );
}

function Endpoint({ page, document, ctx, lang, setLang, tryIt, crumbs, TryPanel, tryOpen, tools, sticky = "xl:top-[76px]" }) {
  const entry = page.data;
  const operation = entry.operation;
  const params = operation ? parametersOf(document, operation).filter((p) => !["project", "environment"].includes(p.name)) : [];
  const success = operation ? successOf(operation) : null;
  const example = success?.media && (Object.values(success.media.examples || {})[0]?.value ?? success.media.example);
  const errors = operation ? errorsOf(operation) : [];
  const fields = entry.kind === "create" ? entry.fields.map((f) => ({ ...f, type: f.type === "choice" ? `one of ${(f.choices || []).join(", ")}` : f.type }))
    : entry.kind === "flow" ? (entry.input || []).map((name) => ({ name, type: "any", description: "Read by the flow" }))
    : entry.kind === "route" ? (entry.reads || []).map((name) => ({ name, type: "any", description: "Read by the route's flow" }))
    : [];
  const body = entry.body && typeof entry.body === "object" && Object.keys(entry.body).length && !fields.length ? entry.body : null;
  return (
    <>
      <Head crumbs={crumbs} title={page.label} method={entry.method} path={entry.path}>
        {entry.description && entry.kind === "flow" && <Prose text={entry.description} />}
        {entry.note && <Prose text={entry.note} />}
        {tools}
      </Head>
      <div className="grid gap-x-10 gap-y-8 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.05fr)]">
        <div className="flex min-w-0 flex-col gap-8">
          {operation?.description && <Prose text={operation.description} />}
          {entry.kind === "flow" && (
            <Block title="Who can run it"><p className="m-0 text-ui-sm text-muted">{POLICY_WORDS[entry.policy] || <>The <code className="font-mono">{entry.policy}</code> rule</>}. It answers with whatever the flow returns.</p></Block>
          )}
          {params.length > 0 && <Block title="Parameters"><Rows rows={params.map((p) => ({ ...p, key: `${p.in}:${p.name}`, where: p.in === "path" ? "in the path" : "in the query" }))} /></Block>}
          {fields.length > 0 && <Block title="Body"><Rows rows={fields} /></Block>}
          {body && <Block title="Body"><pre className="m-0 max-h-[320px] overflow-auto rounded-card border border-line bg-sunken px-3.5 py-3 font-mono text-ui-sm leading-[1.6] text-fg">{highlight("json", JSON.stringify(body, null, 2))}</pre></Block>}
          {example !== undefined && (
            <Block title={`Response ${success.status}`}>
              {success.description && <p className="m-0 text-ui-sm text-muted"><Marked text={success.description} /></p>}
              <pre className="m-0 max-h-[360px] overflow-auto rounded-card border border-line bg-sunken px-3.5 py-3 font-mono text-ui-sm leading-[1.6] text-fg">{highlight("json", JSON.stringify(example, null, 2))}</pre>
            </Block>
          )}
          {errors.length > 0 && (
            <Block title="Errors">
              <div className="divide-y divide-line overflow-hidden rounded-card border border-line">
                {errors.map((e) => (
                  <div key={e.status} className="flex items-baseline gap-3 px-3.5 py-2">
                    <code className={cn("w-10 shrink-0 font-mono text-ui-sm", Number(e.status) >= 500 ? "text-danger" : "text-warn")}>{e.status}</code>
                    <span className="text-ui-sm text-muted"><Marked text={e.description || ""} /></span>
                  </div>
                ))}
              </div>
            </Block>
          )}
        </div>
        <div className={cn("min-w-0 xl:sticky xl:self-start", sticky)}>
          <CodePanel entry={entry} ctx={ctx} lang={lang} setLang={setLang} tryIt={tryIt && entry.kind !== "upload"} TryPanel={TryPanel} tryOpen={tryOpen} />
        </div>
      </div>
    </>
  );
}

// ── guide pages ──────────────────────────────────────────────────────────────────────────────────────────────────────

function Overview({ reference, nav, go, pages }) {
  const counts = nav.filter((g) => g.title !== "Getting started").map((g) => [g.title, pages.filter((p) => p.kind === "endpoint" && (g.items.some((i) => i.id === p.id || i.children?.some((c) => c.id === p.id)))).length, g.items[0]?.id]);
  return (
    <>
      <Head title={reference.title}>
        {reference.intro ? <Prose text={reference.intro} /> : (
          <Prose text="Everything an app can call on this API: your own tables, routes and flows, and the platform's sign-in, file storage and live updates. Every endpoint has a page with its parameters, an example answer and code in the official SDKs or plain HTTP." />
        )}
      </Head>
      <div className="flex flex-col gap-10">
        <div className="grid gap-3 sm:grid-cols-3">
          <Value label="Base URL" value={reference.api_url} />
          <Value label="Project ID" value={reference.project} />
          <Value label="Environment" value={reference.environment} />
        </div>
        <Block title="What's in it">
          <div className="grid gap-3 sm:grid-cols-2">
            {counts.map(([title, n, first]) => (
              <button key={title} type="button" onClick={() => go(first)} className="flex items-center justify-between gap-3 rounded-card border border-line bg-surface px-4 py-3.5 text-left transition-colors hover:bg-hover">
                <span className="text-ui font-semibold text-fg">{title}</span>
                <span className="text-ui-sm text-faint">{n} endpoint{n === 1 ? "" : "s"}</span>
              </button>
            ))}
          </div>
        </Block>
        <Block title="Start here">
          <ol className="m-0 flex list-decimal flex-col gap-2 pl-5 text-body marker:text-faint leading-[1.7] text-muted">
            <li>Get a publishable key (<code className="font-mono">pb_pk_…</code>) from the owner of this API.</li>
            <li>Install the SDK and set it up with the values above: <button type="button" onClick={() => go("quickstart")} className="border-0 bg-transparent p-0 text-brand-fg hover:underline">SDK quickstart</button>.</li>
            <li>Read how calls work, errors and lists: <button type="button" onClick={() => go("requests")} className="border-0 bg-transparent p-0 text-brand-fg hover:underline">Making requests</button>.</li>
            <li>Pick an endpoint on the left. Each has code you can copy, and most you can try right on the page.</li>
          </ol>
        </Block>
        {reference.support && <p className="m-0 text-ui-sm text-muted">Questions about this API: <Marked text={reference.support} /></p>}
      </div>
    </>
  );
}

function Requests({ reference }) {
  return (
    <>
      <Head crumbs={[["Getting started"]]} title="Making requests">
        <Prose text="The SDKs do all of this for you. Read it when you call the API over plain HTTP, or want to know what happens underneath." />
      </Head>
      <div className="flex max-w-[860px] flex-col gap-10">
        <Block title="Address and headers">
          <Prose text={`Every call goes to \`${reference.api_url}\` and carries these headers.`} />
          <Rows rows={[
            { name: "apikey", type: "header", required: true, description: "A publishable key (pb_pk_…), safe in browsers and apps. A secret key (pb_sk_…) acts as the whole project and stays on servers." },
            { name: "x-project-id", type: "header", required: true, description: `The project: \`${reference.project}\`.` },
            { name: "authorization", type: "header", description: "`Bearer <access token>` to act as a signed-in person. Sign in (Authentication) to get one." },
            { name: "content-type", type: "header", description: "`application/json` when you send a body." },
          ]} />
        </Block>
        <Block title="Signed-in calls">
          <Prose text={"Sign up or sign in and you get an `access_token` (short-lived) and a `refresh_token`. Send the access token as `Authorization: Bearer …`; when it expires, trade the refresh token for a new one. Each table's rules then decide what that person may read and change. The SDKs store the session, refresh it and send it for you."} />
        </Block>
        <Block title="Lists: filters, sorting and pages">
          <Prose text="Every table's list takes these query parameters." />
          <Rows rows={QUERY_PARAMETERS.map(([name, example, description]) => ({ name, type: `e.g. ${example}`, description }))} />
          <Prose text={"The answer is `{ data: [rows], total, page, per_page }`. `total` is `null` until the last page; add `count=true` to get it on every page."} />
        </Block>
        <Block title="Errors">
          <Prose text={'A failed call answers with a status code and a JSON body naming the error and saying what to do, for example `{"error": "missing_api_key", "message": "Send a valid API key in the apikey header."}`. Each endpoint\'s page lists the errors it can give. The SDKs raise them as errors you can catch.'} />
          <Rows rows={[
            { name: "400 / 422", type: "your request", description: "Something in it is missing or not valid; the message says what." },
            { name: "401", type: "who you are", description: "No key, a wrong key, or an expired access token." },
            { name: "403", type: "what you may do", description: "The key or the signed-in person isn't allowed to do this." },
            { name: "404", type: "not there", description: "No such row, route or file (or you may not see it)." },
            { name: "429", type: "slow down", description: "Too many calls: wait the seconds in `retry-after`." },
            { name: "5xx", type: "the server", description: "Something went wrong on the server; trying again later is safe for reads." },
          ]} />
        </Block>
      </div>
    </>
  );
}

function Quickstart({ ctx, firstTable, lang }) {
  const saved = useMemo(remembered, []);
  const [frameworkId, setFrameworkId] = useState(SDK_FRAMEWORKS.includes(saved.framework) ? saved.framework : lang === "python-sdk" ? "python" : "node");
  useEffect(() => remember({ framework: frameworkId }), [frameworkId]);
  const sdk = useMemo(() => {
    const framework = frameworkById(frameworkId);
    return guide(frameworkId, framework.managers[0], { ...ctx, table: firstTable?.name || "posts", fields: firstTable?.fields || [] });
  }, [frameworkId, ctx, firstTable]);
  const kind = (file) => (/\.(ts|js|tsx|jsx|vue)$/.test(file) ? "ts" : /^\.env/.test(file) ? "bash" : "js");
  return (
    <>
      <Head crumbs={[["Getting started"]]} title="SDK quickstart">
        <Prose text="Install the client for your stack, set it up once, and read your first rows. The code uses this API's own address, project and tables." />
      </Head>
      <div className="flex flex-col gap-5">
        <div className="w-full max-w-[280px]">
          <Select value={frameworkId} onChange={(e) => setFrameworkId(e.target.value)} aria-label="Your stack">
            {FRAMEWORKS.filter((f) => SDK_FRAMEWORKS.includes(f.id)).map((f) => <option key={f.id} value={f.id}>{f.label}</option>)}
          </Select>
        </div>
        <div key={frameworkId} className="flex animate-fade flex-col gap-5">
          {sdk.install && <Block title="1. Install"><Card title="Terminal" code={sdk.install} language="bash" /></Block>}
          <Block title="2. Set it up">{sdk.files.map((f) => <Card key={f.file} title={f.file} code={f.code} language={kind(f.file)} />)}</Block>
          {sdk.tasks?.read && <Block title={`3. Read ${firstTable?.name || "rows"}`}><Card title={sdk.tasks.read.file} code={sdk.tasks.read.code} language={sdk.framework.sdk === "js" ? "ts" : "js"} /></Block>}
          {sdk.note && <p className="m-0 text-ui-sm text-faint">{sdk.note}</p>}
        </div>
      </div>
    </>
  );
}

function Socket({ reference, ctx, lang }) {
  const framework = lang === "python-sdk" ? "python" : "node";
  const task = guide(framework, frameworkById(framework).managers[0], { ...ctx, table: "posts", fields: [] }).tasks?.realtime;
  return (
    <>
      <Head crumbs={[["Realtime"]]} title="Live updates (WebSocket)">
        <Prose text="Subscribe to a channel and every message published on it arrives at once. The SDK opens the socket, reconnects and resubscribes for you." />
      </Head>
      <div className="flex max-w-[860px] flex-col gap-8">
        <Value label="WebSocket address" value={`${String(reference.api_url).replace(/^http/, "ws")}/realtime/v1/socket?apikey=pb_pk_your_key&project=${reference.project}&environment=${reference.environment}`} />
        {task && <Block title={`With the ${framework === "python" ? "Python" : "JavaScript"} SDK`}><Card title={task.file} code={task.code} language={framework === "python" ? "js" : "ts"} />{task.note && <p className="m-0 text-ui-sm text-faint">{task.note}</p>}</Block>}
      </div>
    </>
  );
}

// ── the sidebar ──────────────────────────────────────────────────────────────────────────────────────────────────────

function NavEntry({ item, current, go, open, toggle, isPage, depth = 0 }) {
  const isOpen = open.has(item.id);
  const here = item.id === current;
  const row = cn("flex w-full min-w-0 items-center gap-2 rounded-control border-0 py-1.5 pr-2 text-left text-ui no-underline transition-colors",
    here ? "bg-press text-fg" : "bg-transparent text-muted hover:bg-hover hover:text-fg");
  const pad = { paddingLeft: 8 + depth * 14 };
  const lead = item.method ? <Method method={item.method} className="w-11 shrink-0 text-3xs" /> : item.icon ? <Icon name={item.icon} size={15} className="shrink-0 text-faint" /> : null;
  if (!item.children) {
    return <a href={`#${item.id}`} onClick={(e) => { e.preventDefault(); go(item.id); }} aria-current={here ? "page" : undefined} className={row} style={pad}>{lead}<span className="truncate">{item.label}</span></a>;
  }
  // A group: its own page when it has one (a table), and its endpoints folding out under it.
  const ownPage = isPage(item.id);
  return (
    <div className="flex flex-col gap-0.5">
      <div className="flex items-center">
        <button type="button" onClick={() => { if (ownPage) go(item.id); toggle(item.id, ownPage ? true : !isOpen); }} className={cn(row, "flex-1")} style={pad} aria-expanded={isOpen}>
          {lead}<span className="truncate">{item.label}</span>
          <span className="ml-auto text-2xs text-faint">{item.children.length}</span>
        </button>
        <button type="button" onClick={() => toggle(item.id, !isOpen)} aria-label={isOpen ? `Fold ${item.label}` : `Open ${item.label}`} className="grid size-7 shrink-0 place-items-center rounded-control border-0 bg-transparent text-faint hover:bg-hover hover:text-fg">
          <Icon name="chevronRight" size={13} className={cn("transition-transform duration-150", isOpen && "rotate-90")} />
        </button>
      </div>
      {isOpen && (
        <div className="flex flex-col gap-0.5">
          {item.children.map((child) => <NavEntry key={child.id} item={child} current={current} go={go} open={open} toggle={toggle} isPage={isPage} depth={depth + 1} />)}
        </div>
      )}
    </div>
  );
}

/** Every item whose subtree holds *id*: the groups to open so the current page shows. */
function ancestors(items, id, trail = []) {
  for (const item of items) {
    if (item.id === id) return trail;
    if (item.children) {
      const found = ancestors(item.children, id, [...trail, item.id]);
      if (found) return found;
    }
  }
  return null;
}

function filterNav(nav, words) {
  if (!words) return nav;
  const match = (item) => item.label.toLowerCase().includes(words) || (item.method || "").toLowerCase() === words;
  const keep = (items) => items.flatMap((item) => {
    if (item.children) {
      const children = keep(item.children);
      return match(item) ? [item] : children.length ? [{ ...item, children }] : [];
    }
    return match(item) ? [item] : [];
  });
  return nav.map((g) => ({ ...g, items: keep(g.items) })).filter((g) => g.items.length);
}

// ── the page ─────────────────────────────────────────────────────────────────────────────────────────────────────────

/**
 * The reference. On its own page (docs.html) it is the whole screen; *embedded* in Studio it fills the work area, scrolls in its own
 * box and gives up its brand header for *toolbar* (Studio's version, view and Publish controls). *TryPanel* replaces "Try it" (Studio
 * sends through its own proxy, without a key), *tryOpen* opens it on every endpoint, and *toolsFor(page)* adds a page's owner
 * controls under its title (shown to readers or not, its note).
 */
export default function Reference({ reference, ask, start = "", embedded = false, toolbar = null, actions = null, signedInLabel = "Signed in", TryPanel = TryIt, tryOpen = false, toolsFor = null }) {
  const saved = useMemo(remembered, []);
  const [lang, setLangState] = useState(LANGUAGES.some((l) => l.id === saved.lang) ? saved.lang : (reference.default_language || "js-sdk"));
  const setLang = useCallback((value) => { if (LANGUAGES.some((l) => l.id === value)) { setLangState(value); remember({ lang: value }); } }, []);
  const [asUser, setAsUser] = useState(false);
  const [menu, setMenu] = useState(false);
  const [asking, setAsking] = useState(false);
  const [query, setQuery] = useState("");
  const [where, setWhere] = useState(() => parseHash(typeof window === "undefined" ? start : window.location.hash || start));
  const scroller = useRef(null);

  const document = reference.document;
  const { pages, nav } = useMemo(() => pagesOf(reference), [reference]);
  const page = pages.find((p) => p.id === where.id) || pages[0];
  const index = pages.indexOf(page);
  const ctx = useMemo(() => ({ url: reference.api_url, project: reference.project, env: reference.environment, fullEnv: reference.full_environment, asUser }), [reference, asUser]);
  const firstTable = pages.find((p) => p.kind === "table")?.data;
  const pageIds = useMemo(() => new Set(pages.map((p) => p.id)), [pages]);
  const isPage = useCallback((id) => pageIds.has(id), [pageIds]);

  const allItems = useMemo(() => nav.flatMap((g) => g.items), [nav]);
  const [open, setOpen] = useState(() => new Set(ancestors(allItems, page.id) || []));
  const toggle = useCallback((id, value) => setOpen((now) => { const next = new Set(now); if (value) next.add(id); else next.delete(id); return next; }), []);
  useEffect(() => { setOpen((now) => new Set([...now, ...(ancestors(allItems, page.id) || [])])); }, [page.id, allItems]);

  useEffect(() => {
    const follow = () => setWhere(parseHash(window.location.hash));
    window.addEventListener("hashchange", follow);
    return () => window.removeEventListener("hashchange", follow);
  }, []);

  const go = useCallback((id) => {
    setMenu(false);
    if (window.location.hash !== `#${id}`) window.history.pushState(window.history.state, "", `#${id}`);
    setWhere({ id, op: "" });
    (embedded ? scroller.current : window)?.scrollTo?.({ top: 0 });
  }, [embedded]);

  const words = query.trim().toLowerCase();
  const shownNav = useMemo(() => filterNav(nav, words), [nav, words]);
  const searchOpen = useMemo(() => (words ? new Set(shownNav.flatMap((g) => g.items.filter((i) => i.children).map((i) => i.id))) : null), [shownNav, words]);

  const crumbsFor = (p) => {
    const trail = ancestors(allItems, p.id) || [];
    const group = nav.find((g) => g.items.some((i) => i.id === p.id || trail.includes(i.id)))?.title;
    return [[group], ...trail.map((id) => {
      const target = pages.find((x) => x.id === id);
      const label = target?.label || allItems.flatMap((i) => [i, ...(i.children || [])]).find((i) => i.id === id)?.label || id;
      return [label, target ? () => go(id) : null];
    })].filter(([label]) => label);
  };

  const tools = toolsFor ? toolsFor(page) : null;
  const endpointProps = { document, ctx, lang, setLang, tryIt: embedded || reference.try_it !== false, TryPanel, tryOpen, tools, sticky: embedded ? "xl:top-6" : "xl:top-[76px]" };
  let body;
  if (page.kind === "overview") body = <Overview reference={reference} nav={nav} go={go} pages={pages} />;
  else if (page.kind === "quickstart") body = <Quickstart ctx={ctx} firstTable={firstTable} lang={lang} />;
  else if (page.kind === "requests") body = <Requests reference={reference} />;
  else if (page.kind === "socket") body = <Socket reference={reference} ctx={ctx} lang={lang} />;
  else if (page.kind === "data") {
    body = (
      <>
        <Head crumbs={[["Data API"]]} title="Data API">
          <Prose text={"Every table is a REST resource at `/rest/v1/<table>`: list rows (with filters, sorting and pages), get one by its id, create, update and delete. Each table's rules decide who may do which; a signed-in person's token makes them apply to that person.\n\nWith the SDK it's `pawabase.from(\"<table>\")` in JavaScript and `pb.from_(\"<table>\")` in Python."} />
        </Head>
        <Block title={`Tables (${page.data.tables.length})`}>
          <div className="divide-y divide-line overflow-hidden rounded-card border border-line">
            {page.data.tables.map((t) => (
              <button key={t.id} type="button" onClick={() => go(t.id)} className="flex w-full min-w-0 items-center gap-3 border-0 bg-transparent px-3.5 py-2.5 text-left transition-colors hover:bg-hover">
                <Icon name="table" size={15} className="shrink-0 text-faint" />
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-mono text-ui font-medium text-fg">{t.label}</span>
                  <span className="block truncate text-xs text-faint">{t.data.pages.length} endpoint{t.data.pages.length === 1 ? "" : "s"} · {t.data.fields.length} column{t.data.fields.length === 1 ? "" : "s"}{t.data.note ? ` · ${t.data.note}` : ""}</span>
                </span>
                <Icon name="chevronRight" size={14} className="shrink-0 text-faint" />
              </button>
            ))}
          </div>
        </Block>
      </>
    );
  }
  else if (page.kind === "section") {
    body = (
      <>
        <Head crumbs={[[page.data.title]]} title={page.data.title}><Prose text={page.data.intro} /></Head>
        <div className="flex flex-col gap-10">
          {page.data.groups.map((g) => (
            <Block key={g.title} title={page.data.groups.length > 1 ? g.title : `Every ${page.data.title.toLowerCase()} endpoint`}>
              {g.about && <p className="m-0 text-ui-sm text-muted">{g.about}</p>}
              <Directory pages={g.pages} go={go} />
            </Block>
          ))}
        </div>
      </>
    );
  } else if (page.kind === "table") {
    const t = page.data;
    body = (
      <>
        <Head crumbs={[["Data API", () => go("data-api")]]} title={t.name}>
          {t.note && <Prose text={t.note} />}
          <Prose text={`Rows live at \`/rest/v1/${t.name}\`. Every row also has \`id\`, \`created_at\` and \`updated_at\`.`} />
          {tools}
        </Head>
        <div className="flex flex-col gap-10">
          <Block title="Endpoints"><Directory pages={t.pages} go={go} /></Block>
          {t.fields.length > 0 && (
            <Block title={`Columns (${t.fields.length})`}>
              <Rows rows={t.fields.map((f) => ({ ...f, type: `${f.type === "choice" ? `one of ${(f.choices || []).join(", ")}` : f.type}${f.nullable ? " · optional" : ""}` }))} />
            </Block>
          )}
        </div>
      </>
    );
  } else {
    body = <Endpoint page={page} {...endpointProps} crumbs={crumbsFor(page)} />;
  }

  const previous = pages[index - 1];
  const next = pages[index + 1];

  const signedIn = (
    <div className="max-md:hidden [&_span]:text-ui-sm [&_span]:font-medium" title="Write the examples as a signed-in person">
      <Switch size="sm" checked={asUser} onChange={setAsUser} label={signedInLabel} />
    </div>
  );
  const menuButton = (
    <button type="button" className="grid size-8 place-items-center rounded-control border-0 bg-transparent text-muted hover:bg-hover lg:hidden" aria-label="Contents" onClick={() => setMenu(!menu)}>
      <Icon name={menu ? "x" : "menu"} size={18} />
    </button>
  );
  const sidebar = (
    <div className="flex flex-col gap-5 p-4">
      <div className="flex items-center gap-2 rounded-control bg-sunken px-2.5">
        <Icon name="search" size={14} className="text-faint" />
        <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search endpoints" aria-label="Search the reference" className="h-control w-full border-0 bg-transparent p-0 text-ui shadow-none outline-none focus:shadow-none" />
      </div>
      {shownNav.map((group) => (
        <nav key={group.title} className="flex flex-col gap-0.5" aria-label={group.title}>
          <span className="px-2 pb-1 text-xs font-medium text-faint">{group.title}</span>
          {group.items.map((item) => <NavEntry key={item.id} item={item} current={page.id} go={go} open={searchOpen || open} toggle={toggle} isPage={isPage} />)}
        </nav>
      ))}
      {shownNav.length === 0 && <p className="m-0 px-2 text-ui-sm text-faint">Nothing matches “{query}”.</p>}
    </div>
  );
  const pager = (
    <nav className="mx-auto mt-16 flex max-w-[1180px] gap-3 border-t border-line pt-6" aria-label="Previous and next">
      {previous && (
        <button type="button" onClick={() => go(previous.id)} className="flex min-w-0 flex-1 flex-col items-start gap-0.5 rounded-card border border-line bg-transparent px-4 py-3 text-left transition-colors hover:bg-hover">
          <span className="text-xs text-faint">Previous</span><span className="max-w-full truncate text-ui font-medium text-fg">{previous.label}</span>
        </button>
      )}
      {next && (
        <button type="button" onClick={() => go(next.id)} className="ml-auto flex min-w-0 flex-1 flex-col items-end gap-0.5 rounded-card border border-line bg-transparent px-4 py-3 text-right transition-colors hover:bg-hover">
          <span className="text-xs text-faint">Next</span><span className="max-w-full truncate text-ui font-medium text-fg">{next.label}</span>
        </button>
      )}
    </nav>
  );

  if (embedded) {
    return (
      <div className="flex h-full min-h-0 flex-col bg-canvas text-fg">
        <header className="flex min-h-[56px] shrink-0 flex-wrap items-center gap-3 border-b border-line px-4 py-2">
          {menuButton}
          {toolbar}
          <div className="ml-auto flex items-center gap-3">{signedIn}{actions}</div>
        </header>
        <div className="relative flex min-h-0 flex-1">
          <aside className={cn("w-[272px] shrink-0 overflow-y-auto border-r border-line bg-canvas", menu ? "absolute inset-0 z-20 block w-full" : "max-lg:hidden")}>{sidebar}</aside>
          <main ref={scroller} className="min-w-0 flex-1 overflow-y-auto px-gutter pt-8 pb-16">
            <div key={page.id} className="mx-auto min-h-[60vh] max-w-[1180px] animate-fade">{body}</div>
            {pager}
          </main>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-full bg-canvas text-fg">
      <header className="sticky top-0 z-30 flex h-bar items-center gap-3 border-b border-line bg-chrome/95 px-4 backdrop-blur">
        {menuButton}
        <button type="button" onClick={() => go("overview")} className="flex min-w-0 items-center gap-2.5 border-0 bg-transparent p-0 text-fg">
          <LogoMark size={22} />
          <span className="truncate text-ui font-semibold">{reference.title}</span>
        </button>
        <Badge tone="outline" className="max-phone:hidden">{reference.environment}</Badge>
        <div className="ml-auto flex items-center gap-2">
          {signedIn}
          {reference.assistant && ask && (
            <Button size="sm" variant={asking ? "secondary" : "primary"} onClick={() => setAsking(!asking)}><Icon name="sparkle" size={14} />Ask AI</Button>
          )}
          <ThemeToggle />
        </div>
      </header>

      <div className="mx-auto flex w-full max-w-[1520px]">
        <aside className={cn(
          "w-[288px] shrink-0 border-r border-line bg-canvas",
          "lg:sticky lg:top-[52px] lg:block lg:h-[calc(100vh-52px)] lg:overflow-y-auto",
          menu ? "fixed inset-x-0 top-[52px] bottom-0 z-20 block w-full overflow-y-auto" : "hidden",
        )}>
          {sidebar}
        </aside>

        <main className={cn("min-w-0 flex-1 px-gutter pt-10 pb-16 transition-[padding] duration-200", asking && "xl:pr-[436px]")}>
          <div key={page.id} className="mx-auto min-h-[60vh] max-w-[1180px] animate-fade">{body}</div>
          {pager}
          <footer className="mx-auto mt-8 flex max-w-[1180px] items-center gap-2 text-ui-sm text-faint">
            <LogoMark size={16} /><span>Built with <a href="https://pawabase.com" className="text-muted no-underline hover:text-fg">Pawabase</a></span>
          </footer>
        </main>
      </div>

      {asking && ask && <Assistant title={reference.title} api={ask} onClose={() => setAsking(false)} />}
    </div>
  );
}

// ── locked, missing ──────────────────────────────────────────────────────────────────────────────────────────────────

function Frame({ children }) {
  return (
    <div className="grid min-h-full place-items-center bg-canvas p-6 text-fg">
      <div className="flex w-full max-w-[380px] animate-enter flex-col items-center gap-5 text-center">
        <LogoMark size={36} />
        {children}
      </div>
    </div>
  );
}

export function Locked({ message, busy, onOpen }) {
  const [password, setPassword] = useState("");
  return (
    <Frame>
      <div className="flex flex-col gap-1.5">
        <h1 className="m-0 text-title font-semibold">This API reference is private</h1>
        <p className="m-0 text-ui-sm text-muted">Enter the password its owner gave you.</p>
      </div>
      <form className="flex w-full flex-col gap-3 text-left" onSubmit={(e) => { e.preventDefault(); if (password) onOpen(password); }}>
        <PasswordField autoFocus value={password} onChange={(e) => setPassword(e.target.value)} placeholder="Password" aria-label="Password" autoComplete="current-password" />
        {message && <p className="m-0 text-ui-sm text-danger">{message}</p>}
        <Button type="submit" variant="primary" busy={busy} disabled={!password}>Open</Button>
      </form>
    </Frame>
  );
}

export function Missing({ text }) {
  return (
    <Frame>
      <div className="flex flex-col gap-1.5">
        <h1 className="m-0 text-title font-semibold">Nothing to see here</h1>
        <p className="m-0 text-ui-sm text-muted">{text || "This API reference isn't published. If you were sent this link, ask its owner to publish it."}</p>
      </div>
    </Frame>
  );
}
