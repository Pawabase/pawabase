import { useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { cancelRun, replayRun, run, runs, type LogLine, type RunState } from "@/api/functions";
import type { Query } from "@/api/http";
import { pretty, took } from "@/lib/format";
import { useAction, useList } from "@/lib/query";
import { useUrl } from "@/lib/url";
import { Button, Code, Empty, ErrorNote, Facts, List, Loading, Sheet, State, Time, type Tone } from "@/ui";
import { ListChecks } from "lucide-react";

export const RUN_STATES: Record<RunState, [Tone, string]> = { waiting: ["quiet", "Waiting"], running: ["info", "Running"], done: ["ok", "Done"], failed: ["danger", "Failed"], cancelled: ["quiet", "Cancelled"] };
const STARTED: Record<string, string> = { call: "A call", queue: "The queue", schedule: "A schedule", event: "An event", studio: "Studio", replay: "Run again", webhook: "A webhook" };
export const startedBy = (by: string) => STARTED[by] ?? STARTED[by.split(":")[0]!] ?? by;
const KINDS: Record<string, string> = { mail: "Email", webhook: "Webhook" };
export const RunMark = ({ state }: { state: RunState }) => <State tone={RUN_STATES[state]?.[0] ?? "quiet"}>{RUN_STATES[state]?.[1] ?? state}</State>;

/** Calls and jobs, newest first. */
export function RunList({ query: filters, named = true, empty = "Nothing has run yet", names }: { query: Query; named?: boolean; empty?: string; names: string[] }) {
  const url = useUrl();
  const query = useList(runs({ ...filters, page: url.page }));
  return (
    <>
      <List query={query} filters={names} id={(one) => one.id} onOpen={(one) => url.set({ run: one.id, page: url.page })} empty={<Empty icon={ListChecks} title={empty} />} columns={[
        { head: "When", cell: (one) => <Time at={one.created_at} /> },
        ...(named ? [{ head: "What", cell: (one: { target: string; kind: string }) => <span><span className="font-medium">{one.target}</span>{KINDS[one.kind] && <span className="ml-2 text-faint">{KINDS[one.kind]}</span>}</span> }] : []),
        { head: "State", cell: (one) => <RunMark state={one.state} /> },
        { head: "Started by", cell: (one) => <span className="text-muted">{startedBy(one.started_by)}</span> },
        { head: "Tries", right: true, cell: (one) => `${one.attempts} of ${one.max_attempts}` },
        { head: "Took", right: true, cell: (one) => took(one.duration_ms) },
        { head: "Problem", className: "max-w-52!", cell: (one) => <span className="text-faint" title={one.error ?? undefined}>{one.error}</span> },
      ]} />
      {url.get("run") && <RunSheet key={url.get("run")} id={url.get("run")} onClose={() => url.set({ run: null, page: url.page })} onOther={(id) => url.set({ run: id, page: url.page })} />}
    </>
  );
}
export function LogLines({ lines }: { lines: LogLine[] }) {
  const tone: Record<string, string> = { error: "text-danger", warn: "text-warn" };
  return <pre className="max-h-72 overflow-auto rounded-control border border-line bg-chrome px-3.5 py-3 text-xs leading-[1.65] whitespace-pre-wrap">{lines.map((line, i) => <div key={i} className={tone[line.level]}>{line.message}</div>)}</pre>;
}
export function RunSheet({ id, onClose, onOther }: { id: string; onClose: () => void; onOther?: (id: string) => void }) {
  const { data, error } = useQuery(run(id));
  const refresh = [["runs"], ["run", id], ["job-stats"], ["overview"]];
  const [again, setAgain] = useState(false);
  const replay = useAction(() => replayRun(id), { refresh, done: "Started again", after: (made) => { setAgain(true); if (made?.id && made.id !== id) onOther?.(made.id); } });
  const cancel = useAction(() => cancelRun(id), { refresh, done: "Cancelled" });
  return (
    <Sheet wide title={data?.target ?? "Run"} onClose={onClose} actions={data && (data.state === "waiting" || data.state === "running" ? <Button small busy={cancel.busy} onClick={() => cancel.run()}>Cancel</Button> : data.kind !== "call" && <Button small busy={replay.busy} disabled={again} onClick={() => replay.run()}>Run again</Button>)}>
      {error ? <ErrorNote error={error} /> : !data ? <Loading /> : (
        <>
          <Facts items={[
            ["State", <RunMark state={data.state} />], ["Started by", startedBy(data.started_by)], ["Tries", `${data.attempts} of ${data.max_attempts}`], ["Asked", <Time at={data.created_at} />],
            ...(data.state === "waiting" && data.due_at ? [["Runs", <Time at={data.due_at} />] as [string, ReactNode]] : []), ...(data.finished_at ? [["Finished", <Time at={data.finished_at} />] as [string, ReactNode]] : []), ["Took", took(data.duration_ms)], ["Id", <code className="text-xs">{data.id}</code>],
          ]} />
          {data.error && <Part title="Problem"><pre className="rounded-control bg-danger/[0.08] px-3.5 py-3 text-xs whitespace-pre-wrap text-danger">{data.error}</pre></Part>}
          <Part title="Logs">{data.logs?.length ? <LogLines lines={data.logs} /> : <p className="text-ui text-faint">It wrote nothing.</p>}</Part>
          {data.kind !== "call" && <Part title="Given"><Code className="max-h-72">{pretty(data.payload) ?? "null"}</Code></Part>}
          {data.result !== null && data.result !== undefined && <Part title="Answered"><Code className="max-h-72">{pretty(data.result)}</Code></Part>}
        </>
      )}
    </Sheet>
  );
}
export const Part = ({ title, children }: { title: string; children: ReactNode }) => <section className="flex min-w-0 flex-col gap-2"><h3 className="text-ui font-medium">{title}</h3>{children}</section>;
