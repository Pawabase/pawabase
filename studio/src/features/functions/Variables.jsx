import { useState } from "react";
import { Icon } from "@/shared/components/icons";
import { Button, EmptyState, Field, Modal, Table, useAction, when } from "@/shared/components/ui";
import { del, put, useApi } from "@/app/core/api";

/** What functions find in `env`: names only, a value is never shown again. */
export default function Variables({ adding, onAdd, onAdded }) {
  const values = useApi("/function-values");
  const [replacing, setReplacing] = useState(null);
  const [run] = useAction();
  const close = () => { setReplacing(null); onAdded(); };
  return <>
    <Table
      framed
      state={values}
      rows={values.data?.data}
      search="variables"
      text={(v) => v.name}
      filters={[{ any: "Any time", of: (v) => (Date.now() - new Date(v.updated_at) < 7 * 86_400_000 ? "week" : "older"), options: [["week", "In the last week"], ["older", "Before that"]] }]}
      empty={<EmptyState title="No variables yet" action={<Button onClick={onAdd}><Icon name="plus" size={14} />New variable</Button>}>Keys and settings your functions read from <code>env</code>. Never shown again once saved.</EmptyState>}
      columns={[
        { label: "Name", sort: (v) => v.name, render: (v) => <code>{v.name}</code> },
        { label: "Changed", sort: (v) => v.updated_at, render: (v) => when(v.updated_at) },
        { label: "", align: "right", render: (v) => <span className="inline-flex gap-1.5">
          <Button size="sm" onClick={() => setReplacing(v.name)}>Replace</Button>
          <Button size="sm" variant="danger" onClick={async () => { if (confirm(`Delete ${v.name}? Functions that read it will find nothing.`) && await run(() => del(`/function-values/${v.name}`), "Deleted")) values.reload(); }}>Delete</Button>
        </span> },
      ]}
    />
    {(adding || replacing) && <VariableForm name={replacing} onClose={close} onSaved={() => { close(); values.reload(); }} />}
  </>;
}

/** Sets one. *given* is replaced; *wanted* only fills in the name of a new one. */
export function VariableForm({ name: given, wanted, onClose, onSaved }) {
  const [name, setName] = useState(given || wanted || "");
  const [value, setValue] = useState("");
  const [run, busy] = useAction();
  const save = async () => { if (await run(() => put(`/function-values/${name}`, { value }), "Saved")) onSaved(); };
  return (
    <Modal title={given ? `Replace ${given}` : "New variable"} onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={busy} disabled={!name || !value || busy} onClick={save}>Save</Button></>}>
      <Field label="Name"><input autoFocus={!given} disabled={Boolean(given)} value={name} onChange={(e) => setName(e.target.value.toUpperCase().replace(/[^A-Z0-9_]/g, "_"))} placeholder="STRIPE_KEY" /></Field>
      <Field label="Value" hint={`Your code reads it as env.${name || "NAME"}`}><textarea rows={3} value={value} onChange={(e) => setValue(e.target.value)} /></Field>
    </Modal>
  );
}
