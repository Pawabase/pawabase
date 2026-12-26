import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { CalendarClock, Play, Plus } from "lucide-react";
import { useState } from "react";
import { changeTrigger, functions, replayFailed, runTrigger, schedules, stats, type Trigger } from "@/api/functions";
import { count, plural } from "@/lib/format";
import { useAction } from "@/lib/query";
import { saySchedule } from "@/lib/schedule";
import { useUrl } from "@/lib/url";
import { RunList, RunMark, RUN_STATES } from "@/runs/Runs";
import { Button, confirm, Empty, Filter, IconButton, List, Page, paged, SearchBox, Switch, Tabs, Time, Toolbar } from "@/ui";
import { TriggerSheet } from "./functions/triggers";

export default function Jobs() {
  const url = useUrl();
  const tab = url.get("tab") || "queue";
  const [adding, setAdding] = useState(false);
  const [fn, state, by, since] = [url.get("function"), url.get("state"), url.get("by"), url.get("since")];
  const fns = useQuery(functions({ per_page: 200 }));
  const now = useQuery({ ...stats, enabled: tab === "queue" });
  const again = useAction(() => replayFailed({ function: fn || undefined }), { refresh: [["runs"], ["job-stats"]], done: (made) => `${plural(made?.count ?? 0, "job")} started again` });
  const hours = { hour: 1, day: 24, week: 168 }[since];
  return (
    <Page
      title="Jobs" tabs={<Tabs value={tab} tabs={[{ value: "queue", label: "Queue" }, { value: "schedules", label: "Schedules" }]} onChange={(next) => url.set({ tab: next === "queue" ? null : next, function: null, state: null, by: null, since: null, run: null, q: null })} />}
      actions={tab === "schedules" ? <Button variant="primary" icon={Plus} onClick={() => setAdding(true)}>New schedule</Button> : <Button busy={again.busy} disabled={!now.data?.failed_today && state !== "failed"} onClick={async () => { if (await confirm({ title: "Run failed jobs again?", text: fn ? `Every failed job of ${fn}.` : "Every job that failed.", action: "Run again", variant: "primary" })) again.run(); }}>Run failed again</Button>}
    >
      {tab === "queue" ? (
        <>
          <Toolbar>
            <Filter any="Any function" value={fn} onChange={(next) => url.set({ function: next })} options={(fns.data?.data ?? []).map((one) => one.name)} />
            <Filter any="Any state" value={state} onChange={(next) => url.set({ state: next })} options={Object.entries(RUN_STATES).map(([value, [, label]]) => ({ value, label }))} />
            <Filter any="Started by" value={by} onChange={(next) => url.set({ by: next })} options={[{ value: "call", label: "A call" }, { value: "queue", label: "The queue" }, { value: "schedule", label: "A schedule" }, { value: "event", label: "An event" }]} />
            <Filter any="Any time" value={since} onChange={(next) => url.set({ since: next })} options={[{ value: "hour", label: "Last hour" }, { value: "day", label: "Last day" }, { value: "week", label: "Last week" }]} />
            {now.data && <span className="ml-auto text-ui text-faint tabular-nums">{count(now.data.waiting)} waiting, {count(now.data.running)} running{now.data.failed_today > 0 && <>, <span className="text-danger">{count(now.data.failed_today)} failed today</span></>}</span>}
          </Toolbar>
          <RunList names={["function", "state", "by", "since"]} query={{ function: fn, state, started_by: by, since: hours && new Date(Math.floor(Date.now() / 60_000) * 60_000 - hours * 3_600_000).toISOString() }} />
        </>
      ) : <Schedules />}
      {adding && <TriggerSheet only="schedule" onClose={() => setAdding(false)} />}
    </Page>
  );
}
function Schedules() {
  const url = useUrl();
  const go = useNavigate();
  const query = useQuery(schedules);
  const [q, on] = [url.get("q").toLowerCase(), url.get("on")];
  const flip = useAction((one: Trigger) => changeTrigger(one.function!, one.id, { enabled: !one.enabled }), { refresh: [["schedules"]] });
  const run = useAction((one: Trigger) => runTrigger(one.function!, one.id), { refresh: [["runs"], ["schedules"]], done: "Started" });
  return (
    <>
      <Toolbar><SearchBox value={url.get("q")} onChange={(next) => url.set({ q: next })} placeholder="Search by function" /><Filter any="On or off" value={on} onChange={(next) => url.set({ on: next })} options={[{ value: "yes", label: "On" }, { value: "no", label: "Off" }]} /></Toolbar>
      <List query={paged(query, url.page, (one) => (one.function ?? "").includes(q) && (!on || (on === "yes") === one.enabled))} filters={["q", "on"]} id={(one) => one.id} onOpen={(one) => void go({ to: "/functions/$name", params: { name: one.function! }, search: { tab: "triggers" } as never })} empty={<Empty icon={CalendarClock} title="No schedules yet" text="Run a function at set times." />} columns={[
        { head: "Function", cell: (one) => <span className="font-medium">{one.function}</span> },
        { head: "When", cell: (one) => <span>{saySchedule(one)}{one.cron && one.timezone && one.timezone !== "UTC" && <span className="ml-2 text-faint">{one.timezone}</span>}</span> },
        { head: "Next", cell: (one) => (one.enabled ? <Time at={one.next_at} /> : <span className="text-faint">–</span>) },
        { head: "Last run", cell: (one) => (one.last_run ? <span className="flex items-center gap-3"><RunMark state={one.last_run.state} /><span className="text-faint"><Time at={one.last_run.at} /></span></span> : <span className="text-faint">–</span>) },
        { head: "On", cell: (one) => <Switch label={<span className="sr-only">On</span>} checked={one.enabled} onChange={() => flip.run(one)} /> },
        { head: "", right: true, className: "w-12", cell: (one) => <IconButton small icon={Play} label="Run now" busy={run.busy && run.given === one} onClick={() => run.run(one)} /> },
      ]} />
    </>
  );
}
