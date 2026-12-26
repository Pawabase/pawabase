import { useQuery } from "@tanstack/react-query";
import { Mail, Send } from "lucide-react";
import { useState } from "react";
import { resetTemplate, saveTemplate, template, templates, testEmail, type Template } from "@/api/auth";
import { useSession } from "@/api/session";
import { useAction } from "@/lib/query";
import { useUrl } from "@/lib/url";
import { Button, CodeEditor, confirm, Dialog, Empty, ErrorNote, Field, Input, Loading, Page, Segmented, Textarea } from "@/ui";
import { UserTabs } from "./tabs";

const NAMES: Record<string, string> = { verify: "Confirm email", recovery: "Reset password", magic: "Email link", email_code: "Email code", mfa_code: "Second step code", email_change: "New email address", email_changed: "Email was changed", password_changed: "Password was changed", account_exists: "Already has an account", invitation: "Invitation", test: "Test" };
const say = (name: string) => NAMES[name] ?? name.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());

export default function Emails() {
  const url = useUrl();
  const list = useQuery(templates);
  const [testing, setTesting] = useState(false);
  const open = url.get("email") || list.data?.[0]?.name || "";
  return (
    <Page fill title="Users" tabs={<UserTabs />} actions={<Button icon={Send} onClick={() => setTesting(true)}>Send a test</Button>}>
      {list.error ? <div className="p-6"><ErrorNote error={list.error} retry={() => void list.refetch()} /></div> : !list.data ? <Loading /> : list.data.length === 0 ? <Empty icon={Mail} title="No emails to change" /> : (
        <div className="flex min-h-0 flex-1 max-md:flex-col">
          <nav aria-label="Emails" className="flex w-52 shrink-0 flex-col gap-px border-r border-line p-2 max-md:w-full max-md:flex-row max-md:overflow-x-auto max-md:border-r-0 max-md:border-b">
            {list.data.map((one) => <button key={one.name} type="button" aria-current={one.name === open || undefined} onClick={() => url.set({ email: one.name })} className="h-control-sm shrink-0 rounded-control px-2 text-left text-ui text-muted hover:bg-hover aria-[current]:bg-press aria-[current]:text-fg">{say(one.name)}</button>)}
          </nav>
          <Editor key={open} name={open} />
        </div>
      )}
      {testing && <Test onClose={() => setTesting(false)} />}
    </Page>
  );
}
function Editor({ name }: { name: string }) {
  const { data, error } = useQuery(template(name));
  return error ? <div className="p-6"><ErrorNote error={error} /></div> : data ? <Form key={`${data.subject}${data.html}${data.text}`} start={data} /> : <Loading />;
}
function Form({ start }: { start: Template }) {
  const [subject, setSubject] = useState(start.subject);
  const [html, setHtml] = useState(start.html);
  const [text, setText] = useState(start.text);
  const [view, setView] = useState<"look" | "code" | "text">("look");
  const save = useAction(() => saveTemplate(start.name, { subject, html, text }), { refresh: [["templates"]], done: "Saved" });
  const reset = useAction(() => resetTemplate(start.name), { refresh: [["templates"]], done: "The original is back" });
  const words = start.variables ?? [...new Set([...`${start.subject}${start.html}`.matchAll(/\{\{\s*([\w.]+)/g)].map((found) => found[1]!))];
  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      <div className="flex shrink-0 flex-wrap items-end gap-3 border-b border-line p-4">
        <Field label="Subject" className="min-w-56 flex-1"><Input value={subject} onChange={(event) => setSubject(event.target.value)} /></Field>
        <div className="flex"><Segmented label="Show" value={view} onChange={setView} options={[{ value: "look", label: "Preview" }, { value: "code", label: "HTML" }, { value: "text", label: "Plain text" }]} /></div>
        {start.changed && <Button busy={reset.busy} onClick={async () => { if (await confirm({ title: "Use the original email?", text: "Your version of this email is lost.", action: "Use original" })) reset.run(); }}>Use original</Button>}
        <Button variant="primary" busy={save.busy} disabled={!subject || !text.trim() || (subject === start.subject && html === start.html && text === start.text)} onClick={() => save.run()}>Save</Button>
      </div>
      {view === "text" ? <div className="flex min-h-60 flex-1 flex-col p-4"><Textarea mono aria-label="Email as plain text" className="flex-1 resize-none" value={text} onChange={(event) => setText(event.target.value)} /></div>
        : view === "code" ? <CodeEditor label="Email as HTML" language="html" className="min-h-60 flex-1" value={html} onChange={setHtml} onRun={() => save.run()} />
        : <iframe title="Preview" sandbox="" referrerPolicy="no-referrer" className="min-h-60 flex-1 bg-white [color-scheme:light]" srcDoc={html} />}
      {words.length > 0 && <p className="shrink-0 border-t border-line px-4 py-2 text-xs text-faint">Filled in when sent: {words.map((word) => <code key={word} className="mr-2 text-xs">{`{{${word}}}`}</code>)}</p>}
    </div>
  );
}
function Test({ onClose }: { onClose: () => void }) {
  const [to, setTo] = useState(useSession()?.admin.email ?? "");
  const send = useAction(() => testEmail({ to }), { done: `Sent to ${to}`, after: onClose });
  return <Dialog title="Send a test email" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={send.busy} disabled={!to.includes("@")} onClick={() => send.run()}>Send</Button></>}><Field label="To"><Input autoFocus type="email" value={to} onChange={(event) => setTo(event.target.value)} /></Field></Dialog>;
}
