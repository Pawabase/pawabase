import { useInfiniteQuery } from "@tanstack/react-query";
import { FileText } from "lucide-react";
import { useState, type ReactNode } from "react";
import { logs, type Log } from "@/api/project";
import { moment, took } from "@/lib/format";
import { useUrl } from "@/lib/url";
import { Button, Empty, ErrorNote, Facts, Filter, Loading, Page, SearchBox, Segmented, Sheet, Table, Toolbar } from "@/ui";

const SERVICES = [{ value: "rest", label: "Data" }, { value: "auth", label: "Sign-in" }, { value: "functions", label: "Functions" }, { value: "webhooks", label: "Webhooks" }, { value: "realtime", label: "Realtime" }, { value: "storage", label: "Files" }, { value: "control", label: "Studio" }];
const tone = (status: number) => (status >= 500 ? "text-danger" : status >= 400 ? "text-warn" : "text-muted");
const HOURS: Record<string, number> = { hour: 1, day: 24, week: 168 };

export default function Logs() {
  const url = useUrl();
  const [open, setOpen] = useState<Log | null>(null);
  const [live, setLive] = useState<"off" | "on">("off");
  const names = ["q", "service", "status", "method", "level", "since"];
  const chosen = Object.fromEntries(names.map((name) => [name, url.get(name)]));
  const query = useInfiniteQuery({
    queryKey: ["logs", chosen],
    queryFn: ({ pageParam }) => logs({ ...chosen, since: HOURS[chosen.since!] ? new Date(Date.now() - HOURS[chosen.since!]! * 3_600_000).toISOString() : undefined, before: pageParam, limit: 50 }),
    initialPageParam: "", getNextPageParam: (last) => last.next ?? undefined,
    // following asks again for every page shown, so it stops once older ones are open
    refetchInterval: (state) => (live === "on" && (state.state.data?.pages.length ?? 0) <= 1 ? 5_000 : false),
  });
  const rows = query.data?.pages.flatMap((page) => page.data) ?? [];
  const filtered = names.some((name) => url.get(name));
  return (
    <Page title="Logs" actions={<Segmented label="Follow" value={live} onChange={setLive} options={[{ value: "off", label: "Paused" }, { value: "on", label: "Live" }]} />}>
      <Toolbar>
        <SearchBox value={url.get("q")} onChange={(next) => url.set({ q: next })} placeholder="Search logs" />
        <Filter any="Any part" value={url.get("service")} onChange={(next) => url.set({ service: next })} options={SERVICES} />
        <Filter any="Any level" value={url.get("level")} onChange={(next) => url.set({ level: next })} options={[{ value: "warning", label: "Refused and broken" }, { value: "error", label: "Broken" }]} />
        <Filter any="Any answer" value={url.get("status")} onChange={(next) => url.set({ status: next })} options={[{ value: "2xx", label: "2xx Worked" }, { value: "3xx", label: "3xx Sent on" }, { value: "4xx", label: "4xx Refused" }, { value: "5xx", label: "5xx Broke" }]} />
        <Filter any="Any method" value={url.get("method")} onChange={(next) => url.set({ method: next })} options={["GET", "POST", "PATCH", "PUT", "DELETE"]} />
        <Filter any="Any time" value={url.get("since")} onChange={(next) => url.set({ since: next })} options={[{ value: "hour", label: "Last hour" }, { value: "day", label: "Last day" }, { value: "week", label: "Last week" }]} />
      </Toolbar>
      <div className="shrink-0 overflow-hidden rounded-card border border-line">
        {query.error ? <div className="p-4"><ErrorNote error={query.error} retry={() => void query.refetch()} /></div> : !query.data ? <Loading rows={10} />
          : rows.length === 0 ? (filtered ? <Empty title="Nothing matches"><Button small onClick={() => url.set(Object.fromEntries(names.map((name) => [name, null])))}>Clear filters</Button></Empty> : <Empty icon={FileText} title="No logs yet" />)
          : (
            <>
              <Table rows={rows} id={(log) => log.id} onOpen={setOpen} columns={[
                { head: "When", cell: (log) => <span className="text-faint">{moment(log.at)}</span> },
                { head: "Answer", cell: (log) => <span className={tone(log.status)}>{log.status || "–"}</span> },
                { head: "Request", className: "max-w-72!", cell: (log) => <span className="font-mono text-xs"><span className="mr-2 inline-block w-12 text-faint">{log.method}</span>{log.path}</span> },
                { head: "Problem", className: "max-w-56!", cell: (log) => <span className="text-faint" title={log.error ?? undefined}>{log.error}</span> },
                { head: "Who", className: "max-w-44!", cell: (log) => <span className="text-muted">{log.actor ?? "–"}</span> },
                { head: "Took", right: true, cell: (log) => took(log.ms) },
              ]} />
              {query.hasNextPage && <div className="flex justify-center border-t border-line p-2"><Button small busy={query.isFetchingNextPage} onClick={() => void query.fetchNextPage()}>Show older</Button></div>}
            </>
          )}
      </div>
      {open && <Sheet title={`${open.method} ${open.path}`} onClose={() => setOpen(null)}><Facts items={[["When", moment(open.at)], ["Answer", <span className={tone(open.status)}>{open.status}</span>], ["Took", took(open.ms)], ["Part", SERVICES.find((one) => one.value === open.service)?.label ?? open.service], ["Who", open.actor ?? "Nobody signed in"], ["Address", open.ip ?? "–"], ...(open.error ? [["Problem", <span className="text-danger">{open.error}</span>] as [string, ReactNode]] : []), ["Device", open.agent ?? "–"], ["Request", <code className="text-xs">{open.request ?? open.id}</code>]]} /></Sheet>}
    </Page>
  );
}
