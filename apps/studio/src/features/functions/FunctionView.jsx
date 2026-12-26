import { useEffect, useRef, useState } from "react";
import Layout from "@/app/shell/Layout";
import { Icon } from "@/shared/components/icons";
import { Badge, Button, cn, CopyText, Empty, ErrorNote, Field, Input, PageTabs, Segmented, Select, Skeleton, Table, Textarea, useAction, useToast, when } from "@/shared/components/ui";
import { del, patch, post, useApi } from "@/app/core/api";
import { connectionNow } from "@/app/core/host";
import Editor from "@/features/functions/Editor";

export const ACCESS = [
  ["key", "Your apps", "Any call with one of this project's keys."],
  ["user", "Signed-in users", "Only someone signed in to your app. The code gets who they are."],
  ["public", "Anyone", "No key needed, so other services can call it. Check who is calling in the code."],
];
const TABS = [{ value: "code", label: "Code" }, { value: "runs", label: "Runs" }, { value: "settings", label: "Settings" }];
const METHODS = ["POST", "GET", "PUT", "PATCH", "DELETE"];

/** One function: its code with a place to try it, its runs, and who may call it. */
export default function FunctionView({ name, onBack }) {
  const loaded = useApi(`/functions/${name}`);
  const [tab, setTab] = useState("code");
  const [source, setSource] = useState(null); // as edited; null until something is typed
  const [problems, setProblems] = useState(null);
  const [busy, setBusy] = useState("");
  const toast = useToast();
  const deployed = loaded.data;
  const edited = source !== null && source !== deployed?.source;
  const url = `${connectionNow()?.apiUrl || ""}/functions/v1/${name}`;

  useEffect(() => {
    if (!edited) return undefined;
    const warn = (event) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [edited]);

  /** Run *work*; what the builder could not read is marked in the code, anything else is said. */
  const attempt = async (what, work) => {
    if (busy) return null;
    setBusy(what);
    try {
      const answer = await work();
      setProblems(null);
      return answer;
    } catch (error) {
      const found = error.body?.error?.details ?? error.body?.details ?? error.body?.detail;
      if (error.status === 422 && Array.isArray(found)) { setProblems(found); setTab("code"); } else toast(error.message, "error");
      return null;
    } finally {
      setBusy("");
    }
  };
  const deploy = async () => {
    if (!edited) return;
    if (await attempt("deploy", () => patch(`/functions/${name}`, { source }))) { toast("Deployed"); loaded.reload(); }
  };
  const leave = () => { if (!edited || confirm("Leave without deploying your changes?")) onBack(); };

  return (
    <Layout title={name} full>
      <div className="flex h-full min-h-0 flex-col bg-canvas text-fg">
        <header className="flex min-h-14 flex-none flex-wrap items-center gap-x-3 gap-y-1 border-b border-line px-4 py-2">
          <Button size="sm" variant="ghost" onClick={leave}><Icon name="chevronLeft" size={13} />Functions</Button>
          <h1 className="text-body font-semibold">{name}</h1>
          <CopyText text={url} label="address" className="min-w-0 text-ui-sm text-muted max-phone:hidden" />
          <div className="ml-auto flex items-center gap-2">
            {edited && <span className="text-ui-sm text-muted">Not deployed</span>}
            <Button variant="primary" busy={busy === "deploy"} disabled={!edited || Boolean(busy)} onClick={deploy} title="Deploy (⌘S)">Deploy</Button>
          </div>
        </header>
        <PageTabs tabs={TABS} value={tab} onChange={setTab} className="px-4" inset="none" />
        {loaded.error ? <div className="p-4"><ErrorNote error={loaded.error} /></div> : !deployed ? <div className="p-4"><Skeleton /></div> : <>
          {/* the editor stays there under the other tabs, so what was typed and its undo history are kept */}
          <div className={cn("flex min-h-0 flex-1 max-tablet:flex-col", tab !== "code" && "hidden")}>
            <div className="flex min-h-[260px] min-w-0 flex-1 flex-col">
              <div className="relative min-h-0 flex-1"><Editor value={deployed.source} onChange={setSource} onSave={deploy} problems={problems} /></div>
              {problems?.length > 0 && (
                <ul className="m-0 max-h-32 flex-none list-none overflow-auto border-t border-line px-4 py-2 text-ui-sm text-danger">
                  {problems.map((p, i) => <li key={i}>{p.line ? `Line ${p.line}: ` : ""}{p.message}</li>)}
                </ul>
              )}
            </div>
            <Try name={name} url={url} source={edited ? source : undefined} attempt={attempt} busy={busy} />
          </div>
          {tab === "runs" && <Runs name={name} />}
          {tab === "settings" && <Settings fn={deployed} reload={loaded.reload} onDeleted={onBack} />}
        </>}
      </div>
    </Layout>
  );
}

/** Runs the code in the editor, deployed or not, and shows what came back and what it logged. */
function Try({ name, url, source, attempt, busy }) {
  const [method, setMethod] = useState("POST");
  const [path, setPath] = useState("");
  const [body, setBody] = useState('{\n  "name": "Ada"\n}');
  const [answer, setAnswer] = useState(null);
  const [part, setPart] = useState("answer");
  const run = async () => {
    const got = await attempt("try", () => post(`/functions/${name}/try`, { source, method, path, body: method === "GET" ? "" : body }));
    if (got) setAnswer(got);
  };
  return (
    <aside aria-label="Try it" className="flex w-[380px] flex-none flex-col overflow-auto border-l border-line max-tablet:w-full max-tablet:border-t max-tablet:border-l-0" title={url}>
      <div className="flex flex-col gap-3 border-b border-line p-4">
        <div className="flex gap-2">
          <Select aria-label="Method" value={method} onChange={(e) => setMethod(e.target.value)} className="w-[104px] flex-none" menuWidth={120}>{METHODS.map((m) => <option key={m}>{m}</option>)}</Select>
          <Input value={path} onChange={(e) => setPath(e.target.value)} placeholder="/path?query" aria-label="Path after the function's address" className="font-mono" />
          <Button busy={busy === "try"} disabled={Boolean(busy)} onClick={run}>Run</Button>
        </div>
        {method !== "GET" && <Textarea rows={5} value={body} onChange={(e) => setBody(e.target.value)} aria-label="Body" />}
      </div>
      {answer ? (
        <div className="flex min-h-0 flex-1 flex-col gap-3 p-4">
          <div className="flex items-center gap-2.5 text-ui-sm">
            <Badge tone={answer.status < 400 ? "ok" : "danger"}>{answer.status}</Badge>
            <span className="text-muted">{answer.ms < 10 ? answer.ms : Math.round(answer.ms)} ms</span>
            <div className="ml-auto"><Segmented value={part} onChange={setPart} options={[["answer", "Answer"], ["logs", `Logs${answer.logs.length ? ` ${answer.logs.length}` : ""}`]]} /></div>
          </div>
          {part === "answer" ? <pre className="m-0 font-mono text-xs leading-relaxed whitespace-pre-wrap wrap-anywhere">{pretty(answer.body)}</pre> : <Logs lines={answer.logs} />}
        </div>
      ) : <Empty>Run it to see the answer and what it logs.</Empty>}
    </aside>
  );
}

function pretty(text) {
  try { return JSON.stringify(JSON.parse(text), null, 2); } catch { return text || "(empty)"; }
}

function Logs({ lines }) {
  if (!lines?.length) return <p className="m-0 text-ui-sm text-muted">Nothing was logged.</p>;
  return (
    <div className="flex flex-col gap-1 font-mono text-xs leading-relaxed">
      {lines.map(([level, text], i) => <div key={i} className={cn("whitespace-pre-wrap wrap-anywhere", level === "error" ? "text-danger" : level === "warn" ? "text-warn" : "text-fg")}>{text}</div>)}
    </div>
  );
}

function Runs({ name }) {
  const [result, setResult] = useState("");
  const runs = useApi(`/functions/${name}/runs`, { params: { result, limit: 200 }, interval: 10_000 });
  const [open, setOpen] = useState(null);
  const rows = runs.data?.data;
  const shown = rows?.find((r) => r.id === open);
  const panel = useRef(null);
  useEffect(() => { if (shown) panel.current?.scrollIntoView({ block: "nearest" }); }, [shown]);
  return (
    <div className="flex min-h-0 flex-1 overflow-auto max-tablet:flex-col">
      <div className="min-w-0 flex-1 p-4">
        <Table
          framed
          state={runs}
          rows={rows}
          search="runs"
          text={(r) => `${r.path} ${r.status} ${r.logs.map((l) => l[1]).join(" ")}`}
          filters={[{ any: "Any method", of: (r) => r.method }]}
          tools={<div className="w-[150px]"><Select aria-label="Result" value={result} onChange={(e) => setResult(e.target.value)}><option value="">Any result</option><option value="failed">Failed</option><option value="ok">Worked</option></Select></div>}
          onRowClick={(r) => setOpen(r.id === open ? null : r.id)}
          empty={<EmptyRuns result={result} />}
          columns={[
            { label: "When", sort: (r) => r.id, render: (r) => when(r.at) },
            { label: "Method", key: "method" },
            { label: "Path", render: (r) => <code>{r.path}</code> },
            { label: "Status", sort: (r) => r.status, render: (r) => <span className={r.failed || r.status >= 500 ? "text-danger" : ""}>{r.status}</span> },
            { label: "Time", sort: (r) => r.ms, align: "right", render: (r) => `${r.ms < 10 ? r.ms : Math.round(r.ms)} ms` },
            { label: "Last line logged", render: (r) => <span className="block max-w-[320px] truncate text-muted">{r.logs.at(-1)?.[1] || ""}</span> },
          ]}
        />
      </div>
      {shown && (
        <aside ref={panel} aria-label="Run" className="w-[380px] flex-none border-l border-line p-4 max-tablet:w-full max-tablet:border-t max-tablet:border-l-0">
          <div className="mb-3 flex items-center justify-between"><h2 className="text-body font-semibold">{shown.method} {shown.path}</h2><Button size="sm" variant="ghost" onClick={() => setOpen(null)}>Close</Button></div>
          <Logs lines={shown.logs} />
        </aside>
      )}
    </div>
  );
}

const EmptyRuns = ({ result }) => <Empty>{result ? "No runs like that." : "It hasn't been called yet."}</Empty>;

function Settings({ fn, reload, onDeleted }) {
  const [run, busy] = useAction();
  const access = ACCESS.find(([key]) => key === fn.access);
  return (
    <div className="min-h-0 flex-1 overflow-auto p-4">
      <div className="flex max-w-[560px] flex-col gap-6">
        <Field label="Who can call it" hint={access?.[2]}>
          <Select disabled={busy} value={fn.access} onChange={async (e) => { const next = e.target.value; if (await run(() => patch(`/functions/${fn.name}`, { access: next }), "Saved")) reload(); }}>
            {ACCESS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </Select>
        </Field>
        <p className="m-0 text-ui-sm text-muted">Version {fn.version}, deployed {when(fn.deployed_at)}.</p>
        <div className="flex items-center justify-between gap-4 border-t border-line pt-5">
          <span className="text-ui text-muted">Deletes the code and its runs.</span>
          <Button variant="danger" disabled={busy} onClick={async () => { if (confirm(`Delete ${fn.name}? Its code and runs go with it, and this cannot be undone.`) && await run(() => del(`/functions/${fn.name}`), "Deleted")) onDeleted(); }}>Delete function</Button>
        </div>
      </div>
    </div>
  );
}
