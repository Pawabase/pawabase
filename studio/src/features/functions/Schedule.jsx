import { useState } from "react";
import Layout from "@/app/shell/Layout";
import { Icon } from "@/shared/components/icons";
import { Alert, Button, EmptyState, ErrorNote, PageHead, Skeleton, useAction } from "@/shared/components/ui";
import { patch, post, useApi } from "@/app/core/api";
import { TriggerForm, wordsOf } from "@/features/functions/Triggers";
import Runs from "@/features/runs/Runs";
import { WithChanges } from "@/features/runs/parts";

/** One schedule: when it runs next, and every run it had. */
export default function Schedule({ id, onBack }) {
  const path = `/triggers/${id}`;
  const got = useApi(path, { interval: 15_000 });
  const [open, setOpen] = useState(null); // "edit" or "data"
  const [run, busy] = useAction();
  const schedule = got.data;
  const time = (seconds) => new Date(seconds * 1000).toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: schedule.timezone });
  const change = async (work, said) => { if (await run(work, said)) got.reload(); };
  return (
    <Layout title={schedule ? wordsOf(schedule) : "Schedule"}>
      <div><Button size="sm" variant="ghost" className="mb-1 -ml-2" onClick={onBack}><Icon name="chevronLeft" size={13} />Schedules</Button></div>
      {got.error?.status === 404 ? <EmptyState title="This schedule is gone" action={<Button onClick={onBack}>All schedules</Button>} /> : got.error ? <ErrorNote error={got.error} /> : !schedule ? <Skeleton /> : <>
        <PageHead
          title={wordsOf(schedule)}
          actions={<>
            <Button onClick={() => setOpen("edit")}>Edit</Button>
            <Button onClick={() => setOpen("data")}>Run with other data</Button>
            <Button variant="primary" busy={busy} disabled={busy} onClick={() => change(() => post(`${path}/run`), "Started")}>Run now</Button>
          </>}
        />
        {!schedule.enabled && <Alert className="mb-4 flex items-center justify-between gap-3">
          <span>This schedule is off.</span>
          <Button size="sm" disabled={busy} onClick={() => change(() => patch(path, { enabled: true }), "Turned on")}>Turn on</Button>
        </Alert>}
        <dl className="mt-0 mb-4 grid grid-cols-[120px_1fr] gap-x-4 gap-y-2 text-ui">
          <dt className="text-muted">Function</dt><dd className="m-0">{schedule.function}</dd>
          {schedule.upcoming.length > 0 && <><dt className="text-muted">Next runs</dt><dd className="m-0 flex flex-wrap gap-x-5 gap-y-1 tabular-nums">{schedule.upcoming.map((at) => <span key={at}>{time(at)}</span>)}</dd></>}
          <dt className="text-muted">Time zone</dt><dd className="m-0">{schedule.timezone}</dd>
        </dl>
        <Runs kind="work" only={{ trigger: id }} empty="Each time it runs shows here, with what the function logged." />
        {open === "edit" && <TriggerForm trigger={schedule} onClose={() => setOpen(null)} onSaved={() => { setOpen(null); got.reload(); }} />}
        {open === "data" && <WithChanges title="Run with other data" action="Run" data={schedule.data} send={async (data) => { await post(`${path}/run`, { data }); return true; }} onClose={() => setOpen(null)} />}
      </>}
    </Layout>
  );
}
