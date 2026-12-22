// Ask AI: a reader's questions about this API, answered from the published reference by an AI the reader brings: they pick a
// provider, paste their key and choose a model, right here. The key lives only in this panel's memory and goes with each question;
// nothing stores it. Closing the panel (or the page) forgets the key and the conversation.

import { useEffect, useRef, useState } from "react";
import { Button, PasswordField, Select, cn, copyToClipboard } from "@/shared/ui";
import { Icon } from "@/shared/components/icons";
import { highlight } from "@/shared/ui/code";
import { inlineMarks } from "@/features/docs/model";

const SUGGESTIONS = ["How do I sign a user in?", "How do I list rows with a filter?", "Show me a create with the JavaScript SDK"];
const FENCE_LANGUAGE = { js: "ts", javascript: "ts", ts: "ts", typescript: "ts", tsx: "ts", jsx: "ts", bash: "bash", sh: "bash", shell: "bash", curl: "bash", json: "json" };

/** An answer's pieces: prose paragraphs and fenced code, `[kind, text, language?]`. */
export function answerParts(text) {
  const parts = [];
  const fence = /```([\w+-]*)\n([\s\S]*?)```/g;
  let last = 0;
  for (const match of String(text || "").matchAll(fence)) {
    if (match.index > last) parts.push(["prose", text.slice(last, match.index)]);
    parts.push(["code", match[2].replace(/\n$/, ""), match[1].toLowerCase()]);
    last = match.index + match[0].length;
  }
  if (last < String(text || "").length) parts.push(["prose", String(text).slice(last)]);
  return parts.filter(([kind, value]) => kind === "code" || value.trim());
}

function Inline({ text }) {
  return inlineMarks(text).map(([kind, part], i) => (
    kind === "code" ? <code key={i} className="rounded-chip bg-sunken px-1 py-px font-mono text-[0.92em] text-fg">{part}</code>
      : kind === "bold" ? <strong key={i} className="font-semibold text-fg">{part}</strong> : part
  ));
}

function Snippet({ code, language }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="relative min-w-0 overflow-hidden rounded-control border border-line bg-sunken">
      <button type="button" aria-label="Copy" onClick={async () => { if (await copyToClipboard(code)) { setCopied(true); setTimeout(() => setCopied(false), 1500); } }}
        className={cn("absolute top-1 right-1 grid size-7 place-items-center rounded-control border-0 bg-transparent hover:bg-hover", copied ? "text-ok" : "text-muted")}>
        <Icon name={copied ? "check" : "copy"} size={13} />
      </button>
      <pre className="m-0 overflow-x-auto py-2.5 pr-10 pl-3 font-mono text-xs leading-[1.6] whitespace-pre text-fg">{highlight(FENCE_LANGUAGE[language] || "", code)}</pre>
    </div>
  );
}

function Answer({ text }) {
  return (
    <div className="flex min-w-0 flex-col gap-2 text-ui leading-[1.6] text-fg">
      {answerParts(text).map(([kind, value, language], i) => kind === "code"
        ? <Snippet key={i} code={value} language={language} />
        : value.trim().split(/\n\s*\n/).map((p, j) => <p key={`${i}-${j}`} className="m-0 whitespace-pre-line"><Inline text={p.trim()} /></p>))}
    </div>
  );
}

/** The first step: a provider, the reader's key, and a model the key can use. Nothing here is saved anywhere. */
function Connect({ api, onReady }) {
  const [providers, setProviders] = useState([]);
  const [provider, setProvider] = useState("");
  const [key, setKey] = useState("");
  const [models, setModels] = useState(null);
  const [model, setModel] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    api.providers().then((list) => { setProviders(list); setProvider((p) => p || list[0]?.id || ""); }).catch((e) => setError(e.message));
  }, [api]);
  const check = async () => {
    setBusy(true);
    setError("");
    try {
      const found = await api.models(provider, key);
      setModels(found);
      setModel(found[0]?.id || "");
      if (!found.length) setError("This key can't use any chat models.");
    } catch (e) {
      setModels(null);
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="flex flex-col gap-4 pt-2" onSubmit={(e) => { e.preventDefault(); if (models?.length && model) onReady({ provider, key, model }); else check(); }}>
      <div className="flex flex-col gap-1.5">
        <p className="m-0 text-body font-semibold">Use your own AI</p>
        <p className="m-0 text-ui-sm leading-[1.55] text-muted">Answers come from this reference, written by a model you choose with your own key. Your key is only used while this panel is open: it isn't saved, and closing the panel forgets it.</p>
      </div>
      <label className="flex flex-col gap-1.5 text-ui-sm font-medium">Provider
        <Select value={provider} onChange={(e) => { setProvider(e.target.value); setModels(null); }} aria-label="Provider">
          {providers.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
        </Select>
      </label>
      <label className="flex flex-col gap-1.5 text-ui-sm font-medium">API key
        <PasswordField value={key} onChange={(e) => { setKey(e.target.value.trim()); setModels(null); }} placeholder="Paste your key" autoComplete="off" aria-label="Your API key" />
      </label>
      {models?.length > 0 && (
        <label className="flex flex-col gap-1.5 text-ui-sm font-medium">Model
          <Select value={model} onChange={(e) => setModel(e.target.value)} aria-label="Model" menuWidth={340}>
            {models.map((m) => <option key={m.id} value={m.id}>{m.label && m.label !== m.id ? `${m.label} · ${m.id}` : m.id}</option>)}
          </Select>
        </label>
      )}
      {error && <p className="m-0 rounded-control bg-danger-soft px-3 py-2 text-ui-sm text-danger">{error}</p>}
      <Button type="submit" variant="primary" busy={busy} disabled={!provider || !key}>{models?.length ? "Start" : "Check the key"}</Button>
    </form>
  );
}

/** *api*: `{ providers(), models(provider, key), ask(question, history, session) }` (entry.jsx). */
export default function Assistant({ title, api, onClose }) {
  const [session, setSession] = useState(null); // { provider, key, model }: in memory only
  const [turns, setTurns] = useState([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const list = useRef(null);
  useEffect(() => { list.current?.scrollTo({ top: list.current.scrollHeight, behavior: "smooth" }); }, [turns]);
  const forget = () => { setSession(null); setTurns([]); setError(""); };

  const send = async (question) => {
    const q = String(question || "").trim();
    if (!q || busy) return;
    setError("");
    setText("");
    const history = turns.slice(-8);
    setTurns((t) => [...t, { role: "user", text: q }]);
    setBusy(true);
    try {
      const answer = await api.ask(q, history, session);
      setTurns((t) => [...t, { role: "assistant", text: answer }]);
    } catch (e) {
      setError(e?.message || "The assistant couldn't answer just now.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <aside className="fixed top-[52px] right-0 bottom-0 z-40 flex w-[420px] max-w-full animate-fade flex-col border-l border-line bg-canvas shadow-sheet">
      <div className="flex h-12 shrink-0 items-center gap-2 border-b border-line px-3.5">
        <Icon name="sparkle" size={15} className="text-brand-fg" />
        <span className="text-ui font-semibold">Ask about {title}</span>
        <div className="ml-auto flex items-center gap-1">
          {session && <Button size="sm" variant="ghost" onClick={forget} title="Forget your key and this conversation">Forget key</Button>}
          <Button size="icon-sm" variant="ghost" aria-label="Close" onClick={onClose}><Icon name="x" size={15} /></Button>
        </div>
      </div>
      <div ref={list} className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-4 py-4">
        {!session && <Connect api={api} onReady={setSession} />}
        {session && turns.length === 0 && (
          <div className="flex flex-col gap-3 pt-4">
            <p className="m-0 text-body font-semibold">Questions about this API?</p>
            <p className="m-0 text-ui-sm leading-[1.55] text-muted">Answers come from this reference only, with code for the SDKs. Check anything important against the reference.</p>
            <div className="flex flex-col gap-1.5 pt-1">
              {SUGGESTIONS.map((s) => (
                <button key={s} type="button" onClick={() => send(s)} className="rounded-control border border-line bg-transparent px-3 py-2 text-left text-ui-sm text-muted transition-colors hover:bg-hover hover:text-fg">{s}</button>
              ))}
            </div>
          </div>
        )}
        {turns.map((t, i) => t.role === "user"
          ? <div key={i} className="ml-auto max-w-[85%] rounded-card bg-press px-3 py-2 text-ui whitespace-pre-line text-fg">{t.text}</div>
          : <Answer key={i} text={t.text} />)}
        {busy && <div className="flex items-center gap-2 text-ui-sm text-muted"><span className="size-1.5 animate-pulse rounded-full bg-brand" />Thinking…</div>}
        {error && <p className="m-0 rounded-control bg-danger-soft px-3 py-2 text-ui-sm text-danger">{error}</p>}
      </div>
      {session && <form className="flex shrink-0 items-end gap-2 border-t border-line p-3" onSubmit={(e) => { e.preventDefault(); send(text); }}>
        <textarea rows={2} value={text} maxLength={2000} onChange={(e) => setText(e.target.value)} placeholder="Ask a question…" aria-label="Your question"
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(text); } }} className="min-h-0 flex-1 resize-none text-ui" />
        <Button type="submit" variant="primary" size="sm" busy={busy} disabled={!text.trim()} aria-label="Send"><Icon name="send" size={14} /></Button>
      </form>}
      {session && <p className="m-0 shrink-0 px-3 pb-2.5 text-2xs text-faint">{session.model} with your key, used only while this panel is open. AI can be wrong.</p>}
    </aside>
  );
}
