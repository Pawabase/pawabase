import { useEffect, useState } from "react";
import Layout from "@/app/shell/Layout";
import { Icon } from "@/shared/components/icons";
import { Alert, Button, EmptyState, Field, Modal, PageHead, PageTabs, Select, Table, useAction, when } from "@/shared/components/ui";
import { del, post, put, useApi } from "@/app/core/api";
import Events from "@/features/functions/Events";
import FunctionView, { ACCESS } from "@/features/functions/FunctionView";
import Schedule from "@/features/functions/Schedule";
import Triggers from "@/features/functions/Triggers";
import Runs from "@/features/runs/Runs";

// Each view with what its button makes
const VIEWS = [["functions", "Functions", "New function"], ["schedules", "Schedules", "New schedule"], ["runs", "Runs"], ["events", "Events", "Send an event"], ["values", "Values", "New value"]];

const address = () => new URLSearchParams(window.location.search);

/** What the address asks for: a function (`?name=`), or one of the other views (`?view=events`). */
function useAddress() {
  const [at, setAt] = useState(address);
  useEffect(() => {
    const read = () => setAt(address());
    window.addEventListener("popstate", read);
    return () => window.removeEventListener("popstate", read);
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
  if (name) return <FunctionView key={name} name={name} onBack={() => go({})} />;
  if (/^\d+$/.test(at.get("schedule") || "")) return <Schedule key={at.get("schedule")} id={at.get("schedule")} onBack={() => go({ view: "schedules" })} />;
  return <Everything key={at.get("view")} view={VIEWS.some(([key]) => key === at.get("view")) ? at.get("view") : "functions"} go={go} />;
}

function Everything({ view, go }) {
  const functions = useApi("/functions", { interval: 30_000 });
  const [adding, setAdding] = useState(false);
  const makes = VIEWS.find(([key]) => key === view)[2];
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
      <PageHead
        title="Functions"
        actions={makes && <Button variant="primary" onClick={() => setAdding(true)}>{makes}</Button>}
      />
      <PageTabs className="mb-4" value={view} onChange={(next) => go(next === "functions" ? {} : { view: next })} tabs={VIEWS.map(([value, label]) => ({ value, label }))} />
      {functions.data && !functions.data.ready && <Alert className="mb-4">Functions is starting. Calls work in a moment.</Alert>}
      {view === "schedules" && <Triggers onOpen={(schedule) => go({ view: "schedules", schedule })} adding={adding} onAdd={() => setAdding(true)} onAdded={() => setAdding(false)} />}
      {view === "runs" && <Runs kind="work" empty="What schedules, events, webhooks and your code's queue start shows here." />}
      {view === "events" && <Events sending={adding} onSent={() => setAdding(false)} />}
      {view === "values" && <Values adding={adding} onAdd={() => setAdding(true)} onAdded={() => setAdding(false)} />}
      {view === "functions" && <>
        <Table
          framed
          state={functions}
          rows={functions.data?.data}
          search="functions"
          text={(f) => f.name}
          onRowClick={(f) => go({ name: f.name })}
          filters={[
            { any: "Any caller", of: (f) => f.access, options: ACCESS.map(([key, label]) => [key, label]) },
            { any: "Any start", of: (f) => [f.events ? "event" : null, f.schedules ? "schedule" : null].filter(Boolean), options: [["event", "By events"], ["schedule", "By the clock"]] },
            { any: "Any result", of: (f) => (f.failures ? "failed" : f.calls ? "ok" : "quiet"), options: [["failed", "With failures"], ["ok", "No failures"], ["quiet", "Not called"]] },
          ]}
          empty={<EmptyState title="No functions yet" action={<Button onClick={() => setAdding(true)}><Icon name="plus" size={14} />New function</Button>}>Write JavaScript or TypeScript and call it at its own address, or run it when something happens.</EmptyState>}
          columns={[
            { label: "Name", key: "name", sort: (f) => f.name, render: (f) => <span className="font-medium-plus">{f.name}</span> },
            { label: "Who can call", sort: (f) => f.access, render: (f) => ACCESS.find(([key]) => key === f.access)?.[1] },
            { label: "Also runs", render: (f) => <span className="text-muted">{[f.events && counted(f.events, "event"), f.schedules && counted(f.schedules, "schedule")].filter(Boolean).join(", ") || "—"}</span> },
            { label: "Calls, 24 hours", sort: (f) => f.calls, align: "right", render: (f) => f.calls.toLocaleString() },
            { label: "Failed", sort: (f) => f.failures, align: "right", render: (f) => <span className={f.failures ? "text-danger" : "text-faint"}>{f.failures.toLocaleString()}</span> },
            { label: "Average time", sort: (f) => f.ms || 0, align: "right", render: (f) => (f.ms == null ? <span className="text-faint">—</span> : `${Math.round(f.ms)} ms`) },
            { label: "Deployed", sort: (f) => f.deployed_at, render: (f) => when(f.deployed_at) },
          ]}
        />
        {adding && <NewFunction onClose={() => setAdding(false)} onMade={(made) => { setAdding(false); go({ name: made }); }} />}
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

/** What functions find in `env`: names only, a value is never shown again. */
function Values({ adding, onAdd, onAdded }) {
  const values = useApi("/function-values");
  const [replacing, setReplacing] = useState(null);
  const [run] = useAction();
  const close = () => { setReplacing(null); onAdded(); };
  return <>
    <Table
      framed
      state={values}
      rows={values.data?.data}
      search="values"
      text={(v) => v.name}
      filters={[{ any: "Any time", of: (v) => (Date.now() - new Date(v.updated_at) < 7 * 86_400_000 ? "week" : "older"), options: [["week", "In the last week"], ["older", "Before that"]] }]}
      empty={<EmptyState title="No values yet" action={<Button onClick={onAdd}><Icon name="plus" size={14} />New value</Button>}>Keys and settings your functions read from <code>env</code>. Never shown again once saved.</EmptyState>}
      columns={[
        { label: "Name", sort: (v) => v.name, render: (v) => <code>{v.name}</code> },
        { label: "Changed", sort: (v) => v.updated_at, render: (v) => when(v.updated_at) },
        { label: "", align: "right", render: (v) => <span className="inline-flex gap-1.5">
          <Button size="sm" onClick={() => setReplacing(v.name)}>Replace</Button>
          <Button size="sm" variant="danger" onClick={async () => { if (confirm(`Delete ${v.name}? Functions that read it will find nothing.`) && await run(() => del(`/function-values/${v.name}`), "Deleted")) values.reload(); }}>Delete</Button>
        </span> },
      ]}
    />
    {(adding || replacing) && <ValueForm name={replacing} onClose={close} onSaved={() => { close(); values.reload(); }} />}
  </>;
}

function ValueForm({ name: given, onClose, onSaved }) {
  const [name, setName] = useState(given || "");
  const [value, setValue] = useState("");
  const [run, busy] = useAction();
  const save = async () => { if (await run(() => put(`/function-values/${name}`, { value }), "Saved")) onSaved(); };
  return (
    <Modal title={given ? `Replace ${given}` : "New value"} onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={busy} disabled={!name || !value || busy} onClick={save}>Save</Button></>}>
      <Field label="Name"><input autoFocus={!given} disabled={Boolean(given)} value={name} onChange={(e) => setName(e.target.value.toUpperCase().replace(/[^A-Z0-9_]/g, "_"))} placeholder="STRIPE_KEY" /></Field>
      <Field label="Value" hint={`Your code reads it as env.${name || "NAME"}`}><textarea rows={3} value={value} onChange={(e) => setValue(e.target.value)} /></Field>
    </Modal>
  );
}
