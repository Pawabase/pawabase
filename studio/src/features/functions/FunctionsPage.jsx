import { useEffect, useState } from "react";
import Layout from "@/app/shell/Layout";
import { Icon } from "@/shared/components/icons";
import { Alert, Button, EmptyState, Field, Modal, PageHead, SectionTabs, Select, Table, useAction, when } from "@/shared/components/ui";
import { post, useApi } from "@/app/core/api";
import { FUNCTION_GROUPS } from "@/app/core/sidebarSections";
import Events from "@/features/functions/Events";
import { ACCESS } from "@/features/functions/access";
import FunctionView from "@/features/functions/FunctionView";
import Schedule from "@/features/functions/Schedule";
import Triggers from "@/features/functions/Triggers";
import Variables from "@/features/functions/Variables";
import Runs from "@/features/runs/Runs";

/** Each view's name, and what its button makes. */
const VIEWS = { functions: ["Functions", "New function"], values: ["Variables", "New variable"], schedules: ["Schedules", "New schedule"], events: ["Events", "Send an event"], runs: ["Runs"] };

/** The headings functions stand under, by what starts them or by who may call them. */
const GROUPS = {
  start: { of: (f) => (f.schedules ? "schedule" : f.events ? "event" : f.webhooks ? "webhook" : "call"), options: [["call", "Called at their address"], ["event", "Started by events"], ["schedule", "On a schedule"], ["webhook", "Started by webhooks"]] },
  access: { of: (f) => f.access, options: ACCESS.map(([key, label]) => [key, label]) },
};
const GROUPED = "pawabase.functions.grouped";

const address = () => new URLSearchParams(window.location.search);

/** What the address asks for: a function (`?name=`), or one of the other views (`?view=events`). */
function useAddress() {
  const [at, setAt] = useState(address);
  useEffect(() => {
    const read = () => setAt(address());
    const moves = ["popstate", "locationchange"]; // back and forward; a link to this same page, such as the sidebar's
    moves.forEach((move) => window.addEventListener(move, read));
    return () => moves.forEach((move) => window.removeEventListener(move, read));
  }, []);
  const go = (params) => {
    const url = new URL(window.location.href);
    url.search = new URLSearchParams(params).toString();
    window.history.pushState(window.history.state, "", url);
    setAt(address());
  };
  return [at, go];
}

const counted = (n, name) => `${n} ${name}${n === 1 ? "" : "s"}`;

export default function Functions() {
  const [at, go] = useAddress();
  const name = at.get("name");
  if (name) return <FunctionView key={name} name={name} tab={at.get("tab")} onTab={(tab) => go({ name, ...(tab !== "overview" && { tab }) })} onBack={() => go({})} />;
  if (/^\d+$/.test(at.get("schedule") || "")) return <Schedule key={at.get("schedule")} id={at.get("schedule")} onBack={() => go({ view: "schedules" })} />;
  return <Everything key={at.get("view")} view={VIEWS[at.get("view")] ? at.get("view") : "functions"} go={go} />;
}

function Everything({ view, go }) {
  const functions = useApi("/functions", { interval: 30_000 });
  const [adding, setAdding] = useState(false);
  const [grouped, setGrouped] = useState(() => { try { return localStorage.getItem(GROUPED) ?? "start"; } catch { return "start"; } });
  const group = (by) => { setGrouped(by); try { localStorage.setItem(GROUPED, by); } catch { /* lasts for this page */ } };
  const [title, makes] = VIEWS[view];
  if ([502, 503].includes(functions.error?.status)) {
    return (
      <Layout title="Functions">
        <PageHead title="Functions" />
        <EmptyState title="Functions isn't running in this project">It is a service of its own, and this project was set up without it.</EmptyState>
      </Layout>
    );
  }
  return (
    <Layout title="Functions">
      <SectionTabs groups={FUNCTION_GROUPS} value={view} onChange={(next) => go(next === "functions" ? {} : { view: next })} />
      <PageHead
        title={title}
        actions={makes && <Button variant="primary" onClick={() => setAdding(true)}>{makes}</Button>}
      />
      {functions.data && !functions.data.ready && <Alert className="mb-4">Functions is starting. Calls work in a moment.</Alert>}
      {view === "schedules" && <Triggers onOpen={(schedule) => go({ view: "schedules", schedule })} adding={adding} onAdd={() => setAdding(true)} onAdded={() => setAdding(false)} />}
      {view === "runs" && <Runs kind="work" empty="What schedules, events, webhooks and your code's queue start shows here." />}
      {view === "events" && <Events sending={adding} onSent={() => setAdding(false)} />}
      {view === "values" && <Variables adding={adding} onAdd={() => setAdding(true)} onAdded={() => setAdding(false)} />}
      {view === "functions" && <>
        <Table
          framed
          state={functions}
          rows={functions.data?.data}
          search="functions"
          text={(f) => f.name}
          onRowClick={(f) => go({ name: f.name })}
          groups={GROUPS[grouped]}
          actions={<div className="w-[180px]"><Select aria-label="Group by" value={grouped} onChange={(e) => group(e.target.value)}><option value="start">By what starts them</option><option value="access">By who can call</option><option value="none">Not grouped</option></Select></div>}
          filters={[
            { any: "Any caller", of: (f) => f.access, options: ACCESS.map(([key, label]) => [key, label]) },
            { any: "Any result", of: (f) => (f.failures ? "failed" : f.calls ? "ok" : "quiet"), options: [["failed", "With failures"], ["ok", "No failures"], ["quiet", "Not called"]] },
          ]}
          empty={<EmptyState title="No functions yet" action={<Button onClick={() => setAdding(true)}><Icon name="plus" size={14} />New function</Button>}>Write JavaScript or TypeScript and call it at its own address, or run it when something happens.</EmptyState>}
          columns={[
            { label: "Name", key: "name", sort: (f) => f.name, render: (f) => <span className="font-medium-plus">{f.name}</span> },
            { label: "Who can call", sort: (f) => f.access, render: (f) => ACCESS.find(([key]) => key === f.access)?.[1] },
            { label: "Triggers", render: (f) => <span className="text-muted">{[f.events && counted(f.events, "event"), f.schedules && counted(f.schedules, "schedule"), f.webhooks && counted(f.webhooks, "webhook")].filter(Boolean).join(", ") || "—"}</span> },
            { label: "Runs, 24 hours", sort: (f) => f.calls, align: "right", render: (f) => f.calls.toLocaleString() },
            { label: "Failed", sort: (f) => f.failures, align: "right", render: (f) => <span className={f.failures ? "text-danger" : "text-faint"}>{f.failures.toLocaleString()}</span> },
            { label: "Average time", sort: (f) => f.ms || 0, align: "right", render: (f) => (f.ms == null ? <span className="text-faint">—</span> : `${Math.round(f.ms)} ms`) },
            { label: "Deployed", sort: (f) => f.deployed_at, render: (f) => when(f.deployed_at) },
          ]}
        />
        {adding && <NewFunction onClose={() => setAdding(false)} onMade={(made) => { setAdding(false); go({ name: made, tab: "code" }); }} />}
      </>}
    </Layout>
  );
}

function NewFunction({ onClose, onMade }) {
  const [name, setName] = useState("");
  const [access, setAccess] = useState("key");
  const [run, busy] = useAction();
  const valid = /^[a-z][a-z0-9-]{0,62}$/.test(name);
  const make = async () => { if (await run(() => post("/functions", { name, access }), "Function deployed")) onMade(name); };
  return (
    <Modal title="New function" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={busy} disabled={!valid || busy} onClick={make}>Create</Button></>}>
      <Field label="Name" error={name && !valid ? "Start with a letter; then small letters, digits and dashes." : undefined}>
        <input autoFocus value={name} onChange={(e) => setName(e.target.value.toLowerCase().replace(/[\s_]+/g, "-"))} onKeyDown={(e) => { if (e.key === "Enter" && valid && !busy) make(); }} placeholder="send-receipt" />
      </Field>
      <Field label="Who can call it" hint={ACCESS.find(([key]) => key === access)[2]}>
        <Select value={access} onChange={(e) => setAccess(e.target.value)}>{ACCESS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}</Select>
      </Field>
    </Modal>
  );
}
