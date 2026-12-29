import { useState } from "react";
import { Badge, Button, Card, Empty, Field, Input, Select, Switch, TagInput, useAction } from "@/shared/components/ui";
import { del, patch, useApi } from "@/app/core/api";
import { ACCESS, variablesIn } from "@/features/functions/access";
import { VariableForm } from "@/features/functions/Variables";

/** Who may call it, what its code may use, and the packages and variables it needs. */
export default function Settings({ fn, reload, onDeleted, attempt }) {
  const [run, busy] = useAction();
  const access = ACCESS.find(([key]) => key === fn.access);
  const save = async (change, said = "Saved") => { if (await run(() => patch(`/functions/${fn.name}`, change), said)) reload(); };
  const remove = async () => { if (confirm(`Delete ${fn.name}? Its code, versions, triggers and runs go with it, and this cannot be undone.`) && await run(() => del(`/functions/${fn.name}`), "Deleted")) onDeleted(); };
  return (
    <div className="mx-auto flex w-full max-w-[760px] flex-col gap-4">
      <Card title="Access">
        <Field label="Who can call it" hint={access?.[2]}>
          <Select disabled={busy} value={fn.access} onChange={(e) => save({ access: e.target.value })}>{ACCESS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}</Select>
        </Field>
        {fn.access === "user" && <Field label="Only people with one of these roles" hint="Leave it empty for everyone who is signed in."><TagInput value={fn.roles} onChange={(roles) => save({ roles })} placeholder="manager" /></Field>}
      </Card>
      <Card title="Permissions" bodyClassName="gap-4">
        <Switch disabled={busy} checked={fn.admin} onChange={(admin) => save({ admin })} label="Full access to data" hint="The code gets admin, which reads and writes every table past its policies." />
        <Switch disabled={busy} checked={fn.sql} onChange={(sql) => save({ sql })} label="SQL" hint="The code gets sql, which runs queries on your tables." />
      </Card>
      <Needs source={[fn.source, ...Object.values(fn.files ?? {})].join("\n")} />
      <Packages fn={fn} reload={reload} attempt={attempt} />
      <Card title="Delete function" actions={<Button variant="danger" size="sm" disabled={busy} onClick={remove}>Delete</Button>}>
        <p className="m-0 text-ui text-muted">Its code, versions, triggers and runs go with it.</p>
      </Card>
    </div>
  );
}

/** The variables its code reads, and whether each has a value. */
function Needs({ source }) {
  const values = useApi("/function-values");
  const [setting, setSetting] = useState(null);
  const names = variablesIn(source);
  const there = new Set((values.data?.data || []).map((v) => v.name));
  return (
    <Card title="Variables" description="Those the code reads. Every function shares the same ones." flush>
      {names.length === 0 ? <Empty>It reads none.</Empty> : names.map((name) => (
        <div key={name} className="flex min-h-11 items-center gap-3 border-b border-line px-4 py-1.5 last:border-b-0">
          <code className="min-w-0 flex-1 truncate">{name}</code>
          {values.data && !there.has(name) && <Badge tone="warn">No value</Badge>}
          <Button size="sm" disabled={!values.data} onClick={() => setSetting(name)}>{there.has(name) ? "Replace" : "Set"}</Button>
        </div>
      ))}
      {setting && <VariableForm name={there.has(setting) ? setting : null} wanted={setting} onClose={() => setSetting(null)} onSaved={() => { setSetting(null); values.reload(); }} />}
    </Card>
  );
}

/** The npm packages the code imports. They are found in the code; here their versions are changed. */
function Packages({ fn, reload, attempt }) {
  const [changing, setChanging] = useState(null);
  const [version, setVersion] = useState("");
  const [busy, setBusy] = useState(false);
  const packages = Object.entries(fn.packages);
  const save = async (name, wanted) => {
    setBusy(true);
    if (await attempt("packages", () => patch(`/functions/${fn.name}`, { packages: { [name]: wanted } }))) { setChanging(null); reload(); }
    setBusy(false);
  };
  return (
    <Card title="Packages" description="Import any npm package in the code, and it is here after the next deploy." flush>
      {packages.length === 0 ? <Empty>It uses none.</Empty> : <div>
        {packages.map(([name, now]) => (
          <div key={name} className="flex min-h-11 items-center gap-2 border-b border-line px-4 py-1.5 last:border-b-0">
            <span className="min-w-0 flex-1 truncate text-ui font-medium-plus">{name}</span>
            {changing === name ? <>
              <Input autoFocus aria-label={`Version of ${name}`} className="w-[120px] font-mono" value={version} onChange={(e) => setVersion(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && version.trim()) save(name, version.trim()); }} />
              <Button size="sm" onClick={() => setChanging(null)}>Cancel</Button>
              <Button size="sm" variant="primary" busy={busy} disabled={!version.trim() || busy} onClick={() => save(name, version.trim())}>Use it</Button>
            </> : <>
              <code className="text-ui-sm text-muted">{now}</code>
              <Button size="sm" disabled={busy} onClick={() => { setChanging(name); setVersion(now); }}>Change</Button>
              <Button size="sm" disabled={busy} onClick={() => save(name, "latest")}>Update</Button>
            </>}
          </div>
        ))}
      </div>}
    </Card>
  );
}
