import { useState } from "react";
import { tryFunction, type Problem } from "@/api/functions";
import { ApiError } from "@/api/http";
import { pretty, took } from "@/lib/format";
import { useAction } from "@/lib/query";
import { LogLines } from "@/runs/Runs";
import { Button, Code, ErrorNote, Field, Input, Select, State, Textarea } from "@/ui";

/** Calls the function as it is in the editor, deployed or not. */
export function TryPanel({ name, source, onProblems }: { name: string; source?: string; onProblems: (problems: Problem[]) => void }) {
  const [form, setForm] = useState({ method: "POST", path: "/", body: '{\n  "name": "Ada"\n}', headers: "", as_user: "" });
  const call = useAction(() => {
    const text = form.body.trim();
    let body: unknown = null;
    if (text && form.method !== "GET") { try { body = JSON.parse(text) as unknown; } catch { body = text; } }
    const headers = Object.fromEntries(form.headers.split("\n").map((line) => /^([^:]+):(.*)$/.exec(line)).filter((found) => found !== null).map((found) => [found[1]!.trim().toLowerCase(), found[2]!.trim()]));
    return tryFunction(name, { method: form.method, path: form.path, headers, body, as_user: form.as_user.trim() || undefined, source }).catch((error: unknown) => { if (error instanceof ApiError && Array.isArray(error.details)) onProblems(error.details as Problem[]); throw error; });
  }, { form: true });
  const set = (change: Partial<typeof form>) => setForm({ ...form, ...change });
  const answer = call.data;
  return (
    <div className="flex h-full min-h-0 flex-col gap-3 overflow-y-auto p-4">
      <div className="flex gap-1.5"><div className="w-28 shrink-0"><Select label="Method" value={form.method} onChange={(method) => set({ method })} options={["GET", "POST", "PUT", "PATCH", "DELETE"]} /></div><Input aria-label="Path" className="font-mono text-xs" value={form.path} onChange={(event) => set({ path: event.target.value })} /><Button variant="primary" busy={call.busy} onClick={() => call.run()}>Try</Button></div>
      {form.method !== "GET" && <Field label="Body"><Textarea mono rows={5} value={form.body} onChange={(event) => set({ body: event.target.value })} /></Field>}
      <details className="text-ui"><summary className="cursor-pointer text-faint hover:text-fg">More</summary><div className="mt-3 flex flex-col gap-3">
        <Field label="As user" optional><Input placeholder="User id" value={form.as_user} onChange={(event) => set({ as_user: event.target.value })} /></Field>
        <Field label="Headers" optional hint="One on each line, name: value"><Textarea mono rows={3} value={form.headers} onChange={(event) => set({ headers: event.target.value })} /></Field>
      </div></details>
      {call.error ? <ErrorNote error={call.error} /> : answer && (
        <div className="flex flex-col gap-3 border-t border-line pt-3">
          <div className="flex justify-between text-ui"><State tone={answer.status < 400 ? "ok" : "danger"}>{answer.status}</State><span className="text-faint tabular-nums">{took(answer.ms)}</span></div>
          <Code className="max-h-72">{pretty(answer.body) ?? ""}</Code>
          {answer.error && <p className="text-ui text-danger">{answer.error}</p>}
          {answer.logs?.length > 0 && <LogLines lines={answer.logs} />}
        </div>
      )}
    </div>
  );
}
