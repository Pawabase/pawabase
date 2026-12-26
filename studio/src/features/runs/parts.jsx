import { useState } from "react";
import { Badge, Button, cn, Empty, Field, JsonInput, Modal, Segmented, useAction, when } from "@/shared/components/ui";
import { useApi } from "@/app/core/api";

const STATES = {
  waiting: ["Waiting", "neutral"], running: ["Running", "info"], done: ["Done", "ok"], failed: ["Failed", "danger"], stopped: ["Stopped", "neutral"], skipped: ["Skipped", "warn"],
  refused: ["Refused", "danger"], kept: ["Kept", "neutral"],
};
export const nameOfState = (state) => STATES[state]?.[0] || state;

export function State({ state, attempts }) {
  return state === "waiting" && attempts > 0 ? <Badge tone="warn">Trying again</Badge> : <Badge tone={STATES[state]?.[1] || "neutral"}>{nameOfState(state)}</Badge>;
}

export const timeOf = (ms) => (ms == null ? <span className="text-faint">—</span> : `${ms < 10 ? Math.round(ms * 10) / 10 : Math.round(ms).toLocaleString()} ms`);

/** Names with a value each, those without one left out. */
export function Facts({ rows }) {
  return <dl className="m-0 grid grid-cols-[120px_1fr] gap-x-4 gap-y-2 text-ui">{rows.filter(([, value]) => value != null && value !== "").map(([label, value]) => <div key={label} className="contents"><dt className="text-muted">{label}</dt><dd className="m-0 min-w-0 wrap-anywhere">{value}</dd></div>)}</dl>;
}

export function Logs({ lines }) {
  if (!lines?.length) return <p className="m-0 text-ui-sm text-muted">Nothing was logged.</p>;
  return (
    <div className="flex flex-col gap-1 font-mono text-xs leading-relaxed">
      {lines.map(([level, text], i) => <div key={i} className={cn("whitespace-pre-wrap wrap-anywhere", level === "error" ? "text-danger" : level === "warn" ? "text-warn" : "text-fg")}>{text}</div>)}
    </div>
  );
}

/** Every try of a run, the latest first and open: what a function logged, or what an address answered. */
export function Tries({ tries }) {
  if (!tries.length) return <Empty>It has not been tried.</Empty>;
  return (
    <div className="rounded-lg border border-line">
      {tries.map((t, i) => ({ ...t, n: i + 1 })).toReversed().map((t, i) => {
        const bad = t.error || t.failed || t.status >= 400;
        return (
          <details key={t.n} open={i === 0} className="border-b border-line text-ui last:border-b-0">
            <summary className="flex cursor-pointer items-center gap-3 px-3 py-2">
              <span className="text-muted tabular-nums">{t.n}</span>
              <span className={cn("min-w-0 flex-1 truncate", bad && "text-danger")}>{t.error || `It answered ${t.status}.`}</span>
              <span className="flex-none text-ui-sm text-muted">{timeOf(t.ms)}, {when(t.at)}</span>
            </summary>
            <div className="px-3 pb-3">
              {t.logs ? <Logs lines={t.logs} /> : t.answer ? <pre className="m-0 max-h-48 overflow-auto font-mono text-xs whitespace-pre-wrap wrap-anywhere text-muted">{t.answer}</pre> : <p className="m-0 text-ui-sm text-muted">Nothing came back with it.</p>}
            </div>
          </details>
        );
      })}
    </div>
  );
}

/** The same run with other data. `send(data)` starts it. */
export function WithChanges({ title = "Replay with changes", action = "Replay", data, send, onClose }) {
  const [value, setValue] = useState(data ?? {});
  const [run, busy] = useAction();
  return (
    <Modal title={title} onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={busy} disabled={busy} onClick={async () => { if (await run(() => send(value), "Started")) onClose(); }}>{action}</Button></>}>
      <Field label="Data"><JsonInput rows={18} value={value} onChange={setValue} /></Field>
    </Modal>
  );
}

const BARS = 48;
export const SPANS = [["24", "24 hours"], ["168", "7 days"], ["720", "30 days"]];

/** How many ran and failed, a bar for each stretch of time, and how long they took where that is known. */
export function Timeline({ path, params, hours, onHours, spans = SPANS, className = "mb-4" }) {
  const got = useApi(`${path}/timeline`, { params: { ...params, hours }, interval: 15_000 });
  const step = got.data?.step || 1800;
  const at = Object.fromEntries((got.data?.data || []).map((bar) => [bar.t, bar]));
  const last = Math.floor(Date.now() / 1000 / step) * step;
  const bars = Array.from({ length: BARS }, (_, i) => at[last - (BARS - 1 - i) * step] || { t: last - (BARS - 1 - i) * step, total: 0, failed: 0 });
  const sum = (key) => bars.reduce((all, bar) => all + bar[key], 0);
  const most = Math.max(1, ...bars.map((bar) => bar.total));
  const failed = sum("failed");
  return (
    <div className={cn("rounded-lg border border-line px-4 pt-3 pb-3.5", className)}>
      <div className="mb-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-ui tabular-nums">
        <span>{sum("total").toLocaleString()} <span className="text-muted">runs</span></span>
        <span className={failed ? "text-danger" : ""}>{failed.toLocaleString()} <span className={failed ? "" : "text-muted"}>failed</span></span>
        {got.data?.middle != null && <span>{timeOf(got.data.middle)} <span className="text-muted">typical</span></span>}
        {got.data?.slow != null && <span>{timeOf(got.data.slow)} <span className="text-muted">slowest 5%</span></span>}
        <div className="ml-auto"><Segmented value={hours} onChange={onHours } options={spans} /></div>
      </div>
      <div className="flex h-14 items-end gap-[3px]" role="img" aria-label={`${sum("total")} runs, ${failed} failed`}>
        {bars.map((bar) => (
          <div key={bar.t} className="flex h-full min-w-0 flex-1 flex-col justify-end" title={`${new Date(bar.t * 1000).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" })}: ${bar.total} runs${bar.failed ? `, ${bar.failed} failed` : ""}`}>
            {bar.total === 0 ? <span className="h-0.5 rounded-full bg-line" /> : <span className="flex min-h-1 flex-col overflow-hidden rounded-[2px] bg-line-strong" style={{ height: `${(bar.total / most) * 100}%` }}>
              {bar.failed > 0 && <span className="min-h-0.5 bg-danger" style={{ height: `${(bar.failed / bar.total) * 100}%` }} />}
            </span>}
          </div>
        ))}
      </div>
    </div>
  );
}
