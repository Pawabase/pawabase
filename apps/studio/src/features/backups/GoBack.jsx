import { useCallback, useEffect, useRef, useState } from "react";
import { fn } from "@/app/cloud/pawabase";
import { orgSlug } from "@/app/core/nav";
import { every } from "@/app/core/reads";
import { Alert, Button, buttonClass, Card, DotProgress, Field, Input, Modal, useAction, when } from "@/shared/components/ui";

/*
 * Going back to a moment: the project's database as it was at any minute that was kept. The project's own server does it (docker/vm/recovery.sh);
 * this only asks, and shows how far it is. Undo is the same thing: back to the minute before the restore.
 */

const MINUTE = 60000;
const ZONE = Intl.DateTimeFormat().resolvedOptions().timeZone;
/** What a date and time field holds, in this browser's time zone. */
const field = (at) => new Date(at - new Date(at).getTimezoneOffset() * MINUTE).toISOString().slice(0, 16);
const up = (iso) => Math.ceil(new Date(iso) / MINUTE) * MINUTE;
const down = (iso) => Math.floor(new Date(iso) / MINUTE) * MINUTE;
const full = (iso) => new Date(iso).toLocaleString([], { weekday: "short", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });

/** Whether *at* (ms) was kept, in one of the stretches. */
export const wasKept = (ranges, at) => ranges.some((r) => new Date(r.from) <= at && at <= new Date(r.to));

function PickMoment({ project, ranges, onClose, onStarted }) {
  const first = up(ranges[0].from), last = down(ranges[ranges.length - 1].to);
  const [text, setText] = useState(field(Math.max(first, last)));
  const [run, busy] = useAction();
  const at = text ? new Date(text).getTime() : NaN;
  const kept = wasKept(ranges, at);
  const go = async () => { if (await run(() => fn("recovery.restore", { project, at: new Date(at).toISOString() }))) onStarted(); };
  return (
    <Modal title="Go back to a moment" onClose={onClose}
      footer={<><Button onClick={onClose} disabled={busy}>Cancel</Button><Button variant="danger" disabled={busy || !kept} onClick={go}>Go back</Button></>}>
      <Field label="Date and time" hint={ZONE} error={text && !kept ? "That minute was not kept. Choose another." : undefined}>
        <Input type="datetime-local" step="60" value={text} min={field(first)} max={field(last)} onChange={(e) => setText(e.target.value)} />
      </Field>
      <p className="m-0 text-muted">Data, users and functions go back to how they were then. Uploaded files stay as they are. Your project is away for a moment at the end, and you can undo it.</p>
    </Modal>
  );
}

function Undo({ project, moment, onClose, onStarted }) {
  const [run, busy] = useAction();
  return (
    <Modal title="Undo the restore?" onClose={onClose}
      footer={<><Button onClick={onClose} disabled={busy}>Cancel</Button><Button variant="danger" disabled={busy} onClick={async () => { if (await run(() => fn("recovery.restore", { project, at: moment }))) onStarted(); }}>Undo</Button></>}>
      <p className="m-0 text-muted">Everything goes back to {full(moment)}, just before the restore. Changes made since then are replaced.</p>
    </Modal>
  );
}

function Last({ change, ranges, onUndo }) {
  if (change.state === "running") {
    return <div className="flex flex-col gap-2 text-ui text-muted">{change.step || "Getting ready"}<DotProgress active className="w-full" /></div>;
  }
  if (change.state === "failed") return <Alert tone="error">{change.error}</Alert>;
  const undo = change.undo && wasKept(ranges, new Date(change.undo).getTime());
  return (
    <div className="flex items-center justify-between gap-3">
      <span className="text-muted">Restored {when(change.finished_at)} to {full(change.moment)}.</span>
      {undo && <Button size="sm" onClick={onUndo}>Undo</Button>}
    </div>
  );
}

export default function GoBack({ project }) {
  const [seen, setSeen] = useState(null);
  const [dialog, setDialog] = useState(null);
  const going = useRef(false);
  const load = useCallback(async () => {
    try {
      const found = await fn("recovery.overview", { project });
      const running = found.change?.state === "running";
      if (going.current && !running && found.change?.state === "done") window.location.reload(); // everything read before it is old
      going.current = running;
      setSeen(found);
    } catch { /* the project may be away for a moment: what was last seen stays */ }
  }, [project]);
  useEffect(() => { load(); }, [load]);
  const waiting = seen?.change?.state === "running" || seen?.why_not === "starting";
  useEffect(() => (waiting ? every(seen?.why_not === "starting" ? 20000 : 4000, load) : undefined), [waiting, seen?.why_not, load]);
  if (!seen || seen.why_not === "unavailable") return null;

  const { why_not: whyNot, ranges, change } = seen;
  const started = () => { going.current = true; setDialog(null); load(); };
  const ready = !whyNot && ranges.length > 0;
  const about = {
    plan: "Take your database back to any minute. Comes with the Pro and Team plans.",
    version: "Take your database back to any minute. Update this project first, in Settings.",
    starting: "The first copy is being made. This takes a few minutes.",
  }[whyNot] || (ready ? `Any minute since ${full(ranges[0].from)}. Kept for ${seen.days} days.` : "");
  return (
    <Card title="Go back to a moment" description={about} bodyClassName={change ? undefined : "hidden"}
      actions={whyNot === "plan" ? (orgSlug() && <a className={buttonClass()} href={`/${orgSlug()}/billing/plans`}>See plans</a>)
        : <Button disabled={!ready || change?.state === "running"} onClick={() => setDialog("pick")}>Choose a moment</Button>}>
      {change && <Last change={change} ranges={ranges} onUndo={() => setDialog("undo")} />}
      {dialog === "pick" && <PickMoment project={project} ranges={ranges} onClose={() => setDialog(null)} onStarted={started} />}
      {dialog === "undo" && <Undo project={project} moment={new Date(change.undo).toISOString()} onClose={() => setDialog(null)} onStarted={started} />}
    </Card>
  );
}
