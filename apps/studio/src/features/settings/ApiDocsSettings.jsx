// The published API reference's settings, one tab each (Develop → API docs): General (publishing, link, wording, default language),
// Content (which parts show, what to hide, a note per table, route or flow), Access (password, "Try it"), AI assistant (the
// environment's own model answers readers' questions) and Preview. Saved with the environment's settings (public_docs, api_docs,
// api_docs_password); the project's server hashes the password and checks it.

import { useState } from "react";
import { Alert, Button, Card, Field, PasswordField, Select, Switch, Textarea, buttonClass, cn, copyToClipboard } from "@/shared/components/ui";
import { Icon } from "@/shared/components/icons";
import { Link, usePage } from "@/app/core/nav";
import { envPath, useApi } from "@/app/core/api";
import { envHref } from "@/app/shell/Layout";
import { projectAddress } from "@/app/core/address.js";
import { LANGUAGES } from "@/features/docs/snippets";

export const SECTIONS = [
  ["tables", "Tables", "Each table's REST endpoints: list, get, create, update, delete."],
  ["routes", "Routes", "Your own endpoints and the flows behind them."],
  ["flows", "Flow endpoints", "Flows with an HTTP trigger and no path, run at /flows/v1/<name>."],
  ["auth", "Authentication", "Everything about your users: sign-up and sign-in, their account, second factors, passkeys, organizations."],
  ["storage", "Storage", "Files in buckets: upload, download, list, delete, signed links."],
  ["realtime", "Realtime", "Live updates over a WebSocket."],
];
const ALL = SECTIONS.map(([id]) => id);
const DEFAULTS = { title: "", intro: "", sections: ALL, hidden: [], notes: {}, default_language: "js-sdk", try_it: true, support: "" };

/** The public page's address: /docs/<org>/<project>/<environment>, on this dashboard. */
export function docsLink(pathname, envSlug, origin = typeof window === "undefined" ? "" : window.location.origin) {
  const at = projectAddress(pathname);
  return at ? `${origin}/docs/${at.org}/${at.slug}/${envSlug}` : "";
}

/** The editor's options with every default filled in, and a setter that writes the whole object back. */
export function useDocsOptions(editor) {
  const options = { ...DEFAULTS, ...(editor.draft.api_docs || {}) };
  const setOptions = (values) => editor.set({ api_docs: { ...options, ...values } });
  return [options, setOptions];
}

function LinkValue({ url }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="flex items-center gap-1.5 rounded-control bg-sunken py-1 pr-1 pl-3">
      <code className="min-w-0 flex-1 truncate font-mono text-ui-sm text-fg" title={url}>{url}</code>
      <button type="button" aria-label="Copy the link" onClick={async () => { if (await copyToClipboard(url)) { setCopied(true); setTimeout(() => setCopied(false), 1500); } }}
        className={cn("grid size-7 shrink-0 place-items-center rounded-control border-0 bg-transparent hover:bg-hover", copied ? "text-ok" : "text-muted hover:text-fg")}>
        <Icon name={copied ? "check" : "copy"} size={14} />
      </button>
      <a href={url} target="_blank" rel="noreferrer" className={cn(buttonClass("secondary", "sm"), "no-underline")}>Open<Icon name="external" size={13} /></a>
    </div>
  );
}

function useLink(env) {
  const { envs } = usePage().props;
  const here = (envs || []).find((e) => e.name === env);
  const slug = here?.slug || env;
  return [typeof window === "undefined" ? "" : docsLink(window.location.pathname, slug), slug];
}

// ── General ──────────────────────────────────────────────────────────────────────────────────────────────────────────

export function GeneralTab({ env, editor }) {
  const { draft, set, original } = editor;
  const [options, setOptions] = useDocsOptions(editor);
  const [link, slug] = useLink(env);
  return (
    <div className="flex flex-col gap-5">
      <Card icon="globe" title="Sharing" description="A public page documenting this environment's API, with SDK and HTTP examples, for the people building on it.">
        <div className="flex flex-col gap-4">
          <Switch checked={!!draft.public_docs} onChange={(v) => set({ public_docs: v })} label="Share as a public page"
            hint="Anyone with the link can read it: your tables, routes, flow endpoints, sign-in, storage and realtime. Never your keys, settings or the management API." />
          {draft.public_docs && link && <Field label="Link" hint={original.public_docs ? "Share it with your team or your API's users." : "Works once you save."}><LinkValue url={link} /></Field>}
        </div>
      </Card>
      <Card icon="settings" title="Wording" description="What readers see first.">
        <div className="flex flex-col gap-4">
          <Field label="Title" optional hint="Shown at the top. Left empty: your project's name and “API”.">
            <input maxLength={80} value={options.title} onChange={(e) => setOptions({ title: e.target.value })} placeholder={`${slug} API`} />
          </Field>
          <Field label="Introduction" optional hint="What the API is for and how to get a key. Plain text; `code` and **bold** work; a blank line starts a paragraph.">
            <Textarea rows={5} maxLength={4000} value={options.intro} onChange={(e) => setOptions({ intro: e.target.value })} placeholder="This is the API behind our app. Ask us for a publishable key at dev@example.com." />
          </Field>
          <Field label="Contact" optional hint="Where readers ask questions: an email or a link.">
            <input maxLength={300} value={options.support} onChange={(e) => setOptions({ support: e.target.value })} placeholder="dev@example.com" />
          </Field>
          <Field label="Examples start in" hint="Readers can switch; their choice is remembered on their device.">
            <Select value={options.default_language} onChange={(e) => setOptions({ default_language: e.target.value })}>
              <optgroup label="SDKs">{LANGUAGES.filter((l) => l.sdk).map((l) => <option key={l.id} value={l.id}>{l.label}</option>)}</optgroup>
              <optgroup label="HTTP">{LANGUAGES.filter((l) => !l.sdk).map((l) => <option key={l.id} value={l.id}>{l.label}</option>)}</optgroup>
            </Select>
          </Field>
        </div>
      </Card>
    </div>
  );
}

// ── Content ──────────────────────────────────────────────────────────────────────────────────────────────────────────

/** One table, route or flow: shown or not, and the note readers see on its page. */
function ItemRow({ label, shown, note, onShown, onNote }) {
  const [open, setOpen] = useState(Boolean(note));
  return (
    <div className="flex flex-col gap-2 px-3.5 py-2.5">
      <div className="flex items-center gap-3">
        <Switch size="sm" checked={shown} onChange={onShown} label={<code className="font-mono text-ui-sm font-medium">{label}</code>} />
        <button type="button" onClick={() => setOpen(!open)} className="ml-auto flex shrink-0 items-center gap-1 border-0 bg-transparent p-0 text-xs text-muted hover:text-fg">
          <Icon name={open ? "chevronDown" : "chevronRight"} size={12} />{note ? "Note" : "Add a note"}
        </button>
      </div>
      {open && <Textarea rows={2} maxLength={4000} value={note} onChange={(e) => onNote(e.target.value)} placeholder="Shown on its page: what it's for, limits, anything a reader should know." />}
    </div>
  );
}

export function ContentTab({ env, editor }) {
  const [options, setOptions] = useDocsOptions(editor);
  const info = useApi(envPath(env, "/api-docs"));
  const outline = info.data?.outline || { tables: [], routes: [], flows: [] };
  const hidden = new Set(options.hidden);
  const toggleSection = (id, on) => setOptions({ sections: ALL.filter((s) => (s === id ? on : options.sections.includes(s))) });
  const show = (key, shown) => setOptions({ hidden: shown ? options.hidden.filter((h) => h !== key) : [...options.hidden, key] });
  const note = (key, text) => setOptions({ notes: { ...options.notes, [key]: text } });
  const lists = [
    ["tables", "Tables", "table", outline.tables.map((n) => [n, n])],
    ["routes", "Routes", "routes", outline.routes.map((r) => [r, r])],
    ["flows", "Flow endpoints", "flows", (outline.flows || []).map((f) => [`flow:${f}`, f])],
  ];
  return (
    <div className="flex flex-col gap-5">
      <Card icon="layers" title="Parts" description="What the reference has a page for.">
        <div className="flex flex-col gap-3">
          {SECTIONS.map(([id, label, hint]) => <Switch key={id} size="sm" checked={options.sections.includes(id)} onChange={(v) => toggleSection(id, v)} label={label} hint={hint} />)}
        </div>
      </Card>
      {lists.map(([section, title, icon, items]) => options.sections.includes(section) && (
        <Card key={section} icon={icon} title={title}
          description={items.length ? `Turn one off to leave it out. ${items.filter(([k]) => !hidden.has(k)).length} of ${items.length} shown.` : "None in this environment yet."}>
          {items.length > 0 && (
            <div className="-mx-3.5 divide-y divide-line">
              {items.map(([key, label]) => (
                <ItemRow key={key} label={label} shown={!hidden.has(key)} note={options.notes[key] || ""} onShown={(v) => show(key, v)} onNote={(text) => note(key, text)} />
              ))}
            </div>
          )}
        </Card>
      ))}
    </div>
  );
}

// ── Access ───────────────────────────────────────────────────────────────────────────────────────────────────────────

export function AccessTab({ env, editor }) {
  const { draft, set, original } = editor;
  const [options, setOptions] = useDocsOptions(editor);
  const [changing, setChanging] = useState(false);
  const saved = Boolean(original.api_docs_password);
  const unchanged = saved && draft.api_docs_password === original.api_docs_password;
  const removed = saved && draft.api_docs_password === undefined;
  const typed = !unchanged && typeof draft.api_docs_password === "string" ? draft.api_docs_password : "";
  const tooShort = typed && typed.length < 6;
  // An empty box keeps the password there is (removing it is its own button).
  const type = (value) => set({ api_docs_password: value || (saved && !removed ? original.api_docs_password : undefined) });
  return (
    <div className="flex flex-col gap-5">
      <Card icon="keys" title="Password" description="Only people with the password can open the reference or ask its assistant. Leave it off for anyone with the link.">
        <div className="flex flex-col gap-2">
          {unchanged && !changing ? (
            <div className="flex items-center gap-2 rounded-control bg-sunken py-1 pr-1 pl-3">
              <Icon name="keys" size={14} className="text-muted" />
              <span className="flex-1 text-ui-sm text-fg">Protected with a password</span>
              <Button size="sm" onClick={() => setChanging(true)}>Change</Button>
              <Button size="sm" variant="ghost" onClick={() => set({ api_docs_password: undefined })}>Remove</Button>
            </div>
          ) : (
            <div className="flex items-center gap-2">
              <div className="min-w-0 flex-1"><PasswordField value={typed} onChange={(e) => type(e.target.value)} placeholder={saved && !removed ? "A new password" : "No password"} autoComplete="new-password" /></div>
              {saved && (changing || removed) && <Button size="sm" variant="ghost" onClick={() => { setChanging(false); set({ api_docs_password: original.api_docs_password }); }}>Cancel</Button>}
            </div>
          )}
          {tooShort && <span className="text-xs text-danger">At least 6 characters.</span>}
          {removed && <span className="text-xs text-warn">The password is removed when you save.</span>}
          <span className="text-xs text-muted">Stored only as a hash. Ten wrong tries from one address lock it for ten minutes.</span>
        </div>
      </Card>
      <Card icon="play" title="Try it" description="Readers send real requests from the page, with their own key.">
        <div className="flex flex-col gap-3">
          <Switch checked={options.try_it} onChange={(v) => setOptions({ try_it: v })} label="Let readers try calls" hint="Their key stays in their browser tab. The page never sees it." />
          {options.try_it && (
            <p className="m-0 text-ui-sm text-muted">If you limit which websites may call your API, add this dashboard's address there, or “Try it” is refused. <Link href={`${envHref(env, "settings")}?section=access`} className="text-brand-fg no-underline hover:underline">API access</Link></p>
          )}
        </div>
      </Card>
    </div>
  );
}

// ── Preview ──────────────────────────────────────────────────────────────────────────────────────────────────────────

export function PreviewTab({ env, editor }) {
  const [link] = useLink(env);
  const [reload, setReload] = useState(0);
  if (!editor.original.public_docs) return <Alert tone="info">Publish the reference (General) and save to preview it here.</Alert>;
  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center gap-2">
        <span className="text-ui-sm text-muted">What readers see, as of your last save.</span>
        <Button size="sm" variant="ghost" className="ml-auto" onClick={() => setReload(reload + 1)}><Icon name="refresh" size={13} />Reload</Button>
        <a href={link} target="_blank" rel="noreferrer" className={cn(buttonClass("secondary", "sm"), "no-underline")}>Open<Icon name="external" size={13} /></a>
      </div>
      <iframe key={reload} title="API reference preview" src={link} className="h-[760px] w-full rounded-card border border-line bg-canvas" />
    </div>
  );
}

/** The General tab, for older imports. */
export default function ApiDocsSettings(props) {
  return <GeneralTab {...props} />;
}
