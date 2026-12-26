import { useQuery } from "@tanstack/react-query";
import { Plus, ShieldCheck, Trash2 } from "lucide-react";
import { useState } from "react";
import { changePolicy, createPolicy, deletePolicy, policies, type Policy } from "@/api/policies";
import { describe, type Condition } from "@/lib/policy";
import { plural } from "@/lib/format";
import { useAction } from "@/lib/query";
import { useUrl } from "@/lib/url";
import { ConditionEditor, unfinished } from "@/policy/ConditionEditor";
import { TryPanel } from "@/policy/TryPanel";
import { Button, confirm, Empty, Field, Filter, IconButton, Input, List, Page, paged, SearchBox, Sheet, Toolbar } from "@/ui";

export default function Policies() {
  const url = useUrl();
  const query = useQuery(policies);
  const open = url.get("policy");
  const [q, used] = [url.get("q").toLowerCase(), url.get("used")];
  const chosen = query.data?.find((policy) => policy.name === open);
  const create = <Button variant="primary" icon={Plus} onClick={() => url.set({ policy: "+", page: url.page })}>New policy</Button>;
  return (
    <Page title="Policies" actions={create}>
      <Toolbar>
        <SearchBox value={url.get("q")} onChange={(next) => url.set({ q: next })} placeholder="Search policies" />
        <Filter any="Used or not" value={used} onChange={(next) => url.set({ used: next })} options={[{ value: "yes", label: "In use" }, { value: "no", label: "Not in use" }]} />
      </Toolbar>
      <List
        query={paged(query, url.page, (policy) => (!q || `${policy.name} ${policy.description}`.toLowerCase().includes(q)) && (!used || (used === "yes") === policy.used_by.length > 0))}
        filters={["q", "used"]} id={(policy) => policy.name} onOpen={(policy) => url.set({ policy: policy.name, page: url.page })}
        empty={<Empty icon={ShieldCheck} title="No policies yet" text="Name a set of conditions once and use it for tables, files and channels." />}
        columns={[
          { head: "Name", cell: (policy) => <span className="font-medium">{policy.name}</span> },
          { head: "Who", cell: (policy) => <span className="text-muted" title={describe(policy.condition)}>{describe(policy.condition)}</span> },
          { head: "Description", cell: (policy) => <span className="text-faint">{policy.description}</span> },
          { head: "Used", right: true, cell: (policy) => <span className="text-muted" title={policy.used_by.join("\n")}>{policy.used_by.length ? plural(policy.used_by.length, "place") : "–"}</span> },
        ]}
      />
      {(open === "+" || chosen) && <PolicySheet key={open} policy={chosen} onClose={() => url.set({ policy: null, page: url.page })} />}
    </Page>
  );
}
function PolicySheet({ policy, onClose }: { policy?: Policy; onClose: () => void }) {
  const [name, setName] = useState(policy?.name ?? "");
  const [description, setDescription] = useState(policy?.description ?? "");
  const [condition, setCondition] = useState<Condition>(policy?.condition ?? { all: [{ authenticated: true }] });
  const refresh = [["policies"], ["tables"], ["buckets"]];
  const save = useAction(() => { const body = { description, condition }; return policy ? changePolicy(policy.name, body) : createPolicy({ name: name.trim(), ...body }); }, { form: true, refresh, done: "Saved", after: onClose });
  const drop = useAction(() => deletePolicy(policy!.name), { refresh, done: "Deleted", after: onClose });
  const missing = unfinished(condition);
  return (
    <Sheet
      wide title={policy ? policy.name : "New policy"} onClose={onClose} onSubmit={() => save.run()} busy={save.busy} error={save.error} disabled={!name.trim() || !!missing}
      actions={policy && <IconButton icon={Trash2} label={policy.used_by.length ? "In use, so it cannot be deleted" : "Delete"} disabled={policy.used_by.length > 0} busy={drop.busy} onClick={async () => { if (await confirm({ title: `Delete ${policy.name}?`, action: "Delete" })) drop.run(); }} />}
    >
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Name"><Input disabled={!!policy} placeholder="team_members" value={name} onChange={(event) => setName(event.target.value.replace(/\s+/g, "_").toLowerCase())} /></Field>
        <Field label="Description" optional><Input value={description} onChange={(event) => setDescription(event.target.value)} /></Field>
      </div>
      <section className="flex flex-col gap-2"><h3 className="text-ui font-medium">Allowed when</h3><ConditionEditor value={condition} onChange={setCondition} self={policy?.name} />{missing && <p className="text-xs text-faint">{missing}</p>}</section>
      {!!policy?.used_by.length && <section className="flex flex-col gap-1.5"><h3 className="text-ui font-medium">Used by</h3><p className="text-ui text-muted">{policy.used_by.join(", ")}</p></section>}
      <section className="flex flex-col gap-3 border-t border-line pt-5"><h3 className="text-ui font-medium">Try it</h3><TryPanel policy={condition} disabled={!!missing} /></section>
    </Sheet>
  );
}
