// API → API reference: one place to read the environment's API and call it. It is the published reference page itself
// (docs/Reference.jsx) inside Studio: every endpoint has its page with parameters, an example answer, code in the SDKs and plain HTTP,
// and "Try it" sent through Studio (as anyone, or as one of your users). Studio adds what only the owner needs:
//   - the version switcher (v1 is the live API; released versions sit beside it),
//   - "Public docs page": share this reference as a public page (on or off, the link, what it shows, a password), in one panel,
//   - on a table, route or flow, whether the public page shows it and the note its readers get.

import { useEffect, useMemo, useState } from "react";
import Layout, { envHref } from "@/app/shell/Layout";
import { Button, ErrorNote, Loading, Select, Sheet, Switch, Textarea, buttonClass, cn } from "@/shared/components/ui";
import { Icon } from "@/shared/components/icons";
import { EnvSaveBar, useEnvSettings } from "@/features/settings/envSettings";
import { AccessTab, ContentTab, GeneralTab, SECTIONS, docsLink, useDocsOptions } from "@/features/settings/ApiDocsSettings";
import StudioTryIt, { TryContext } from "@/features/explorer/components/StudioTryIt";
import { router, usePage } from "@/app/core/nav";
import { envPath, useApi } from "@/app/core/api";
import Reference from "@/features/docs/Reference";

export const PUBLISH_TABS = [
  { value: "general", label: "Sharing" },
  { value: "content", label: "What it shows" },
  { value: "access", label: "Access" },
];
const PUBLISH_PANES = { general: GeneralTab, content: ContentTab, access: AccessTab };

/** Which owner setting a reference page stands for: a table, a route or a flow (the keys api_docs.hidden and notes use). */
export function settingKeyOf(page) {
  if (page.kind === "table") return { key: page.data.name, section: "tables", label: "table" };
  const data = page.data || {};
  if (page.kind === "endpoint" && data.kind === "route" && data.local && !data.table) return { key: `${data.method} ${data.local}`, section: "routes", label: "route" };
  if (page.kind === "endpoint" && data.kind === "flow") return { key: `flow:${data.name}`, section: "flows", label: "flow" };
  return null;
}

/** Under a table's, route's or flow's title: whether the published docs show it, and the note its readers get. */
export function PageTools({ target, editor, onPublish }) {
  const [options, setOptions] = useDocsOptions(editor);
  const note = options.notes[target.key] || "";
  const [writing, setWriting] = useState(false);
  const sectionOn = options.sections.includes(target.section);
  const shown = !options.hidden.includes(target.key);
  const sectionName = SECTIONS.find(([id]) => id === target.section)?.[1] || target.section;
  return (
    <div className="flex max-w-[720px] flex-col gap-2.5 rounded-card border border-dashed border-line-strong px-3.5 py-3">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <span className="flex items-center gap-1.5 text-xs font-medium text-faint"><Icon name="globe" size={13} />Public docs page</span>
        {sectionOn ? (
          <Switch size="sm" checked={shown} label="Show on the public page"
            onChange={(v) => setOptions({ hidden: v ? options.hidden.filter((h) => h !== target.key) : [...options.hidden, target.key] })} />
        ) : (
          <span className="text-ui-sm text-muted">{sectionName} aren't on the public page. <button type="button" onClick={() => onPublish("content")} className="border-0 bg-transparent p-0 text-ui-sm text-brand-fg hover:underline">Change</button></span>
        )}
        <button type="button" onClick={() => setWriting(!writing)} className="ml-auto flex items-center gap-1 border-0 bg-transparent p-0 text-xs text-muted hover:text-fg">
          <Icon name={writing ? "chevronDown" : "chevronRight"} size={12} />{note ? "Edit the note" : "Add a note for its readers"}
        </button>
      </div>
      {writing && <Textarea rows={3} maxLength={4000} value={note} onChange={(e) => setOptions({ notes: { ...options.notes, [target.key]: e.target.value } })} placeholder="Shown on its page, under the title: what it's for, limits, anything a reader should know." />}
    </div>
  );
}

/** The public page's state, in words, and the way into its settings. On: a link to open it as readers do. */
function PublicDocs({ env, editor, onOpen }) {
  const { envs } = usePage().props;
  const on = Boolean(editor.original.public_docs);
  const slug = (envs || []).find((e) => e.name === env)?.slug || env;
  const link = typeof window === "undefined" ? "" : docsLink(window.location.pathname, slug);
  return (
    <div className="flex items-center gap-1.5">
      <Button size="sm" onClick={() => onOpen("general")} title="Share this reference as a public page for the people building on your API">
        <Icon name="globe" size={14} />
        {on ? "Public docs page: on" : "Share as a public page"}
      </Button>
      {on && link && (
        <a href={link} target="_blank" rel="noreferrer" className={cn(buttonClass("ghost", "sm"), "no-underline")} title="Open the public page as readers see it">
          Open<Icon name="external" size={13} />
        </a>
      )}
    </div>
  );
}

function PublishSheet({ env, editor, tab, onTab, onClose, onSaved }) {
  const Pane = PUBLISH_PANES[tab] || GeneralTab;
  return (
    <Sheet icon="globe" title="Public docs page" subtitle="Anyone with the link can read this reference" tabs={PUBLISH_TABS} tabsPlacement="top" tab={tab} onTab={onTab} onClose={onClose}
      changes={editor.count} busy={editor.busy} onSave={async () => { await editor.save(); onSaved(); }} onDiscard={editor.discard} saveLabel="Save changes">
      {editor.ready ? <Pane env={env} editor={editor} /> : null}
    </Sheet>
  );
}

export default function Explorer({ env }) {
  const version = "v1"; // one live API: a project is one environment, so there are no other versions to switch between
  const reference = useApi(envPath(env, "/api-docs/reference"), { params: { version } });
  const editor = useEnvSettings(env);
  const [publish, setPublish] = useState(() => {
    try { const named = new URLSearchParams(window.location.search).get("publish"); return PUBLISH_PANES[named] ? named : null; } catch { return null; }
  });
  const [session, setSession] = useState(null);
  const tryContext = useMemo(() => ({ env, version, session, setSession }), [env, version, session]);

  useEffect(() => {
    // the address keeps the panel, so a link (⌘K → "Access") opens it
    try {
      const url = new URL(window.location.href);
      if (publish) url.searchParams.set("publish", publish); else url.searchParams.delete("publish");
      window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
    } catch { /* no address to keep */ }
  }, [publish]);

  const toolsFor = (page) => {
    const target = settingKeyOf(page);
    return target && editor.ready && version === "v1" ? <PageTools target={target} editor={editor} onPublish={setPublish} /> : null;
  };

  const toolbar = (
    <>
      <h1 className="m-0 text-title font-semibold tracking-[-0.02em] max-phone:hidden">API reference</h1>
    </>
  );
  const actions = editor.state.data ? <PublicDocs env={env} editor={editor} onOpen={setPublish} /> : null;

  let body;
  if (reference.error && !reference.data) {
    body = <div className="p-6"><ErrorNote error={reference.error} /></div>;
  } else if (!reference.data) {
    body = <Loading state={{ loading: true }}>{() => null}</Loading>;
  } else {
    body = (
      <TryContext.Provider value={tryContext}>
        <Reference key={version} reference={reference.data} embedded toolbar={toolbar} actions={actions} signedInLabel="Code as a signed-in user" TryPanel={StudioTryIt} tryOpen toolsFor={toolsFor} />
      </TryContext.Provider>
    );
  }

  return (
    <Layout title="API reference" full>
      {body}
      {publish && <PublishSheet env={env} editor={editor} tab={publish} onTab={setPublish} onClose={() => setPublish(null)} onSaved={reference.reload} />}
      {!publish && <EnvSaveBar editor={editor} onSave={async () => { await editor.save(); reference.reload(); }} message="Changes to the public docs page" />}
    </Layout>
  );
}
