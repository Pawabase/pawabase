import { useState } from "react";
import { Badge, Button, cn, Empty, Input, KeyValue, Select, Textarea } from "@/shared/components/ui";
import { post } from "@/app/core/api";
import { AskPawa } from "@/features/pawa/AskPawa";
import { Facts, Logs, timeOf } from "@/features/runs/parts";

const METHODS = ["POST", "GET", "PUT", "PATCH", "DELETE"];

function pretty(text) {
  try { return JSON.stringify(JSON.parse(text), null, 2); } catch { return text || "(empty)"; }
}

/** The head of one half: its name, its own small tabs, and what stands at the end. */
function Head({ title, tabs, value, onChange, children }) {
  return (
    <div className="flex h-10 flex-none items-center gap-3 border-b border-line px-4">
      <h2 className="m-0 text-ui font-semibold">{title}</h2>
      <div role="tablist" aria-label={title} className="flex h-full gap-3">
        {tabs.map(([key, label]) => <button key={key} type="button" role="tab" aria-selected={value === key} onClick={() => onChange(key)} className={cn("h-full cursor-pointer border-0 bg-transparent p-0 text-ui-sm hover:text-fg", value === key ? "text-fg shadow-[inset_0_-2px_var(--color-fg)]" : "text-muted")}>{label}</button>)}
      </div>
      <div className="ml-auto flex items-center gap-2.5 text-ui-sm">{children}</div>
    </div>
  );
}

/** Runs the code in the editor, deployed or not: the request on top, what came back and what it logged below. */
export default function TryIt({ name, code, attempt, busy, onAnswer }) {
  const [method, setMethod] = useState("POST");
  const [path, setPath] = useState("");
  const [body, setBody] = useState('{\n  "name": "Ada"\n}');
  const [headers, setHeaders] = useState({});
  const [asks, setAsks] = useState("body");
  const [answer, setAnswer] = useState(null);
  const [part, setPart] = useState("body");
  const run = async () => {
    const got = await attempt("try", () => post(`/functions/${name}/try`, { ...code, method, path, headers, body: method === "GET" ? "" : body }));
    if (got) { setAnswer(got); onAnswer({ request: { method, path, ...(method !== "GET" && { body }) }, status: got.status, body: got.body, logs: got.logs }); }
  };
  const count = (n) => (n ? ` ${n}` : "");
  return (
    <aside aria-label="Try it" className="flex w-[400px] flex-none flex-col overflow-auto border-l border-line max-tablet:w-full max-tablet:border-t max-tablet:border-l-0">
      <Head title="Request" value={asks} onChange={setAsks} tabs={[["body", "Body"], ["headers", `Headers${count(Object.keys(headers).length)}`]]}>
        <Button size="sm" variant="primary" busy={busy === "try"} disabled={Boolean(busy)} onClick={run}>Run</Button>
      </Head>
      <div className="flex flex-none flex-col gap-3 border-b border-line p-4">
        <div className="flex gap-2">
          <Select aria-label="Method" value={method} onChange={(e) => setMethod(e.target.value)} className="w-[104px] flex-none" menuWidth={120}>{METHODS.map((m) => <option key={m}>{m}</option>)}</Select>
          <Input value={path} onChange={(e) => setPath(e.target.value)} placeholder="/path?query" aria-label="Path after the function's address" className="font-mono" />
        </div>
        {asks === "headers" ? <KeyValue value={headers} onChange={setHeaders} keyLabel="Name" addLabel="Add a header" />
          : method === "GET" ? <p className="m-0 text-ui-sm text-muted">A GET request has no body.</p>
          : <Textarea rows={7} value={body} onChange={(e) => setBody(e.target.value)} aria-label="Body" className="font-mono" />}
      </div>
      <Head title="Response" value={part} onChange={setPart} tabs={[["body", "Body"], ["headers", "Headers"], ["logs", `Logs${count(answer?.logs.length)}`]]}>
        {answer && <><span className="text-muted">{timeOf(answer.ms)}</span><Badge tone={answer.status < 400 ? "ok" : "danger"}>{answer.status}</Badge></>}
      </Head>
      <div className="min-h-[120px] flex-1 p-4">
        {!answer ? <Empty>Run it to see what comes back.</Empty>
          : part === "logs" ? <Logs lines={answer.logs} />
          : part === "headers" ? <Facts rows={Object.entries(answer.headers)} />
          : <pre className="m-0 font-mono text-xs leading-relaxed whitespace-pre-wrap wrap-anywhere">{pretty(answer.body)}</pre>}
        {answer?.status >= 400 && <AskPawa className="mt-4" message={`Trying this answered ${answer.status}. Why, and how do I fix it?`}>Ask Pawa why</AskPawa>}
      </div>
    </aside>
  );
}
