import { useState } from "react";
import { Badge, Button, Empty } from "@/shared/components/ui";
import { statusTone, useTW } from "@/features/traffic/api";
import { Pane, Stack } from "@/features/analytics/Pane";
import { ms, number, serviceName } from "@/features/analytics/shared";

/** The newest requests as they arrive, and how many came in the last few seconds. */
export default function Live({ env, onFind }) {
  const [paused, setPaused] = useState(false);
  const feed = useTW(env, "/v1/stream", { q: "show:request", limit: 60, minutes: 15 }, { interval: paused ? 0 : 2000 });
  const rows = feed.data?.data || [];
  const now = Date.now();
  const recent = rows.filter((r) => now - new Date(r.ts).getTime() < 10000);
  const failing = rows.filter((r) => r.status >= 500).length;
  return (
    <Stack>
      <Pane className="md:col-span-6" bodyClass="flex flex-wrap items-center justify-between gap-4 py-4">
        <div className="flex items-center gap-6">
          <span className="flex items-center gap-2 text-title font-medium"><span className={`size-2.5 rounded-full ${paused ? "bg-faint" : "bg-ok animate-pulse"}`} />{paused ? "Paused" : "Live"}</span>
          <span className="text-ui text-muted">{number(recent.length)} requests in the last 10 s · {number(failing)} failed of the newest {rows.length}</span>
        </div>
        <Button size="sm" onClick={() => setPaused(!paused)}>{paused ? "Resume" : "Pause"}</Button>
      </Pane>
      <Pane className="md:col-span-6" title="Newest requests" flush>
        {rows.length === 0 ? <Empty>No requests in the last 15 minutes.</Empty> : (
          <ul className="m-0 flex max-h-[560px] list-none flex-col overflow-auto p-0">
            {rows.map((r) => (
              <li key={`${r.kind}-${r.id}`}>
                <button type="button" onClick={() => onFind(r.request_id ? `request_id:${r.request_id}` : `path:${r.path}`)} className="grid w-full cursor-pointer grid-cols-[84px_64px_52px_minmax(0,1fr)_88px_110px] items-center gap-3 border-0 border-b border-line bg-transparent px-5 py-2 text-left text-ui hover:bg-hover">
                  <span className="text-muted tabular-nums">{new Date(r.ts).toLocaleTimeString([], { hour12: false })}</span>
                  <Badge tone={statusTone(r.status)}>{r.status}</Badge>
                  <b className="font-mono text-ui-sm">{r.method}</b>
                  <span className="truncate font-mono text-ui-sm" title={r.path}>{r.path}</span>
                  <span className="text-right text-muted tabular-nums">{ms(r.duration_ms)}</span>
                  <span className="truncate text-right text-muted">{serviceName(r.source)}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </Pane>
    </Stack>
  );
}
