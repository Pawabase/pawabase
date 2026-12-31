// Who may do what with one table: the Access tab of Data → Tables.
//
// A table is reachable through the API only when it has a resource, and each of the resource's five operations has its own policy:
// a built-in, one of the environment's named policies, a role or permission, a rule on the record's own fields, or several of them
// together. This tab keeps that whole policy system, adds one-click set-ups, and warns about choices that open a table too far.

import { Link } from "@/app/core/nav";
import { useEffect, useState } from "react";
import { Alert, Badge, Button, Field, SaveBar, Select, Skeleton, Spinner, useAction, useToast } from "@/shared/components/ui";
import { ResourceForm, problem } from "@/features/definitions/forms";
import { useRefs } from "@/features/definitions/refs";
import { editable } from "@/app/core/kinds";
import { envPath, post, put, useApi } from "@/app/core/api";
import { envHref } from "@/app/shell/Layout";

const OPS = ["list", "get", "create", "update", "delete"];
const WRITES = ["create", "update", "delete"];
const NAMES = { list: "See the list", get: "Open one record", create: "Add records", update: "Edit records", delete: "Delete records" };
const BUILTIN = ["public", "authenticated", "owner", "mfa", "service", "deny"];
const ALL = (policy) => Object.fromEntries(OPS.map((op) => [op, { enabled: true, policy }]));

/** The common set-ups. Each is a full set of five operations, so choosing one is a complete answer, not a partial edit. */
const PRESETS = [
  ["private", "Private: secret keys and Studio only", ALL("service")],
  ["members", "Signed-in users can read and change", ALL("authenticated")],
  ["public-read", "Anyone reads, signed-in users change", { ...ALL("authenticated"), list: { enabled: true, policy: "public" }, get: { enabled: true, policy: "public" } }],
  ["owner", "Each user sees and changes their own records", { ...ALL("owner"), create: { enabled: true, policy: "authenticated" } }],
];

const same = (a, b) => OPS.every((op) => !!a?.[op]?.enabled === !!b[op].enabled && JSON.stringify(a?.[op]?.policy ?? null) === JSON.stringify(b[op].policy ?? null));

function quickSetOf(operations) {
  const preset = PRESETS.find(([, , ops]) => same(operations, ops));
  if (preset) return preset[0];
  const first = operations?.list?.policy;
  if (typeof first === "string" && OPS.every((op) => operations?.[op]?.enabled && operations[op].policy === first)) return `policy:${first}`;
  return "custom";
}

/** What is worth a second look in the current choices, in order of how much it matters. */
function warnings(operations, known) {
  const out = [];
  for (const op of OPS) {
    const setting = operations?.[op];
    if (!setting?.enabled) continue;
    const policy = setting.policy;
    if (policy === "public" && WRITES.includes(op)) out.push(["red", `Anyone on the internet, signed in or not, can ${NAMES[op].toLowerCase()}.`]);
    else if (typeof policy === "string" && !policy.includes(":") && !BUILTIN.includes(policy) && !known.includes(policy)) out.push(["red", `“${policy}” is not a policy in this environment, so “${NAMES[op]}” will be refused when you save.`]);
    else if ((policy === null || policy === undefined) && WRITES.includes(op)) out.push(["amber", `${NAMES[op]} has no rule of its own, so any signed-in user can. Pick one to be explicit.`]);
  }
  if (OPS.every((op) => !operations?.[op]?.enabled)) out.push(["blue", "Every action is off, so this table is not served through the API. Only Studio and secret keys reach it."]);
  return out;
}

const CHOICES = [
  ["private", "Nobody else", "Only your secret keys and Studio."],
  ["owner", "Each person, their own rows", "Signed-in people see and change what belongs to them."],
  ["members", "Everyone who is signed in", "They can read and change every row."],
  ["public-read", "Anyone can read", "Changing it still takes signing in."],
];

/** The column that most likely says whose a row is. */
export function likelyOwner(fields) {
  const could = fields.filter((f) => !f.read_only && ["string", "text", "uuid", "ulid", "reference", "relation"].includes(f.type)).map((f) => f.name);
  const usual = ["owner_id", "user_id", "author_id", "created_by", "owner", "account_id", "profile_id"].find((name) => could.includes(name));
  return { could, usual };
}

/** The one question about a table that came in by itself. */
function WhoCanUseIt({ table, fields, owner, busy, onAnswer }) {
  const { could, usual } = likelyOwner(fields);
  const [choice, setChoice] = useState("private");
  const [column, setColumn] = useState(owner || usual || "");
  const save = () => onAnswer(PRESETS.find(([k]) => k === choice)[2], choice === "owner" ? column : null);
  return (
    <div className="mx-auto w-[min(100%,560px)] px-4 py-10">
      <h2 className="text-title font-semibold">Who can use {table}?</h2>
      <p className="mt-1 text-ui-sm text-muted">Now only your secret keys can. You can change this at any time, for each action by itself.</p>
      <div className="mt-5 flex flex-col overflow-hidden rounded-control border border-line" role="radiogroup" aria-label={`Who can use ${table}`}>
        {CHOICES.map(([key, name, hint]) => {
          const off = key === "owner" && !could.length;
          return (
            <label key={key} className={`flex items-start gap-3 px-4 py-3 [&+&]:border-t [&+&]:border-line ${off ? "opacity-50" : "cursor-pointer"} ${choice === key ? "bg-sunken" : ""}`}>
              <input type="radio" name="who" className="mt-1" value={key} checked={choice === key} disabled={off} onChange={() => setChoice(key)} />
              <span className="min-w-0 flex-1">
                <span className="block text-ui font-medium">{name}</span>
                <span className="block text-ui-sm text-muted">{off ? "It needs a column that holds the person's id." : hint}</span>
                {key === "owner" && choice === "owner" && (
                  <span className="mt-2 flex items-center gap-2 text-ui-sm"><span className="shrink-0">Whose a row is</span>
                    <Select value={column} onChange={(e) => setColumn(e.target.value)} aria-label="Column that says whose a row is">
                      <option value="">Pick a column</option>
                      {could.map((f) => <option key={f} value={f}>{f}</option>)}
                    </Select>
                  </span>
                )}
              </span>
            </label>
          );
        })}
      </div>
      <Button variant="primary" className="mt-4" disabled={busy || (choice === "owner" && !column)} onClick={save}>Save</Button>
    </div>
  );
}

export default function TableAccess({ env, table, resource, onDefine, onChanged }) {
  const path = resource ? envPath(env, `/resources/${resource}`) : null;
  const item = useApi(path);
  const refs = useRefs(env);
  const toast = useToast();
  const [draft, setDraft] = useState(null);
  const [baseline, setBaseline] = useState(null);
  const [run, busy] = useAction();
  useEffect(() => { if (item.data) { const next = editable(item.data); setDraft(next); setBaseline(next); } }, [item.data]);

  if (!resource) {
    return (
      <div className="tbl-state flex flex-col items-center justify-center gap-3 p-[48px_16px] text-muted text-ui text-center">
        <Badge>Not in the API</Badge>
        <span style={{ maxWidth: 420 }}><b className="font-mono text-ui-sm">{table}</b> has no API of its own yet, so your app's users can't reach it. Only Studio and secret keys can.</span>
        <Button variant="primary" onClick={onDefine}>Put it in the API</Button>
      </div>
    );
  }
  if (!item.data || !draft) return <Skeleton rows={5} />;

  const problems = item.data.problems || [];
  // a table made with SQL comes in by itself, closed: the one thing left to say is who may use it
  if (!Object.keys(item.data.operations || {}).length) {
    const answer = async (preset, owner) => {
      const next = { ...editable(item.data), operations: preset, ...(owner ? { owner_field: owner } : {}) };
      if (await run(() => put(path, next), "Access saved")) { item.reload(); onChanged?.(); }
    };
    return <WhoCanUseIt table={table} fields={item.data.fields || []} owner={item.data.owner_field} busy={busy} onAnswer={answer} />;
  }

  const operations = draft.operations || {};
  const quick = quickSetOf(operations);
  const dirty = JSON.stringify(draft.operations || {}) !== JSON.stringify(baseline?.operations || {});
  const issue = problem("resources", draft);
  const notes = warnings(operations, refs.policies);
  const apply = (preset) => setDraft((d) => ({ ...d, operations: { ...(d.operations || {}), ...Object.fromEntries(OPS.map((op) => [op, { ...(d.operations?.[op] || {}), ...preset[op] }])) } }));
  const choose = (key) => {
    if (key === "custom") return;
    if (key.startsWith("policy:")) apply(ALL(key.slice(7)));
    else apply(PRESETS.find(([k]) => k === key)[2]);
  };
  const save = async () => { if (await run(() => put(path, draft), "Access saved")) { item.reload(); onChanged?.(); } };
  // A rule written in place becomes a named policy the whole environment can reuse, and the action switches to point at it.
  const savePolicy = async (name, condition, use) => {
    const saved = await run(() => post(envPath(env, "/policies"), { name, description: `Saved from ${table}`, condition }));
    if (!saved) return false;
    refs.reload();
    use(name);
    toast(`Saved policy ${name}`);
    return true;
  };

  // Full-text search is a list-operation setting: the fields ?q= matches, which
  // is also what the table browser's search box uses. Text fields only.
  const textFields = (draft.fields || []).filter((f) => ["string", "text"].includes(f.type));
  const searchFields = operations.list?.search?.fields || [];
  const toggleSearchField = (name) => setDraft((d) => {
    const current = d.operations?.list?.search?.fields || [];
    const next = current.includes(name) ? current.filter((f) => f !== name) : [...current, name];
    return { ...d, operations: { ...(d.operations || {}), list: { ...(d.operations?.list || {}), search: next.length ? { fields: next } : null } } };
  });

  return (
    <div className="resource-settings flex-none w-full min-h-[min-content] p-[0_var(--spacing-gutter)_48px] max-mobile:p-[0_16px_32px]">
      <div className="w-[min(100%,_720px)] m-[0_auto]">
        <div className="flex items-center justify-between gap-4 min-h-[68px] border-t border-t-line">
          <div className="flex flex-col gap-0.5"><b>Access</b><span className="text-muted">Who can see and change <b className="font-mono text-ui-sm">{table}</b> through your API.</span></div>
          <div className="min-w-0 flex items-center gap-2">
            <span className="text-xs font-book text-muted leading-[1.45]">{issue}</span>
            <SaveBar count={dirty ? 1 : 0} busy={busy} canSave={!issue} saveLabel="Save access" message="Unsaved changes to access" onSave={save} onDiscard={() => setDraft(baseline)} />
          </div>
        </div>

        {problems.length > 0 && (
          <Alert tone="error" className="mb-4">
            <b>These rules let nobody in</b>
            <ul className="m-0 mt-1 flex list-none flex-col gap-1 p-0">
              {problems.map((p) => <li key={p.operation}><b>{NAMES[p.operation]}</b>: {p.message}</li>)}
            </ul>
            <p className="m-0 mt-2">Pick another rule for them below, or put the column back.</p>
          </Alert>
        )}

        <Field label="Quick set" hint="Fills in all five actions at once. You can still change each one below.">
          <Select value={quick} onChange={(e) => choose(e.target.value)} aria-label="Quick access set">
            <optgroup label="Set-ups">{PRESETS.map(([k, name]) => <option key={k} value={k}>{name}</option>)}</optgroup>
            {refs.policies.length > 0 && <optgroup label="Use one policy for everything">{refs.policies.map((name) => <option key={name} value={`policy:${name}`}>{name}</option>)}</optgroup>}
            {quick === "custom" && <option value="custom">Custom (set per action)</option>}
          </Select>
        </Field>

        <div style={{ marginTop: 8 }}>
          <ResourceForm body={draft} patch={(changes) => setDraft((d) => ({ ...d, ...changes }))} refs={refs} isNew={false} mode="access" onSavePolicy={savePolicy} />
        </div>

        <div style={{ marginTop: 16 }}>
          <Field
            label="Full-text search"
            hint={operations.list?.enabled
              ? "Text fields that ?q= searches on the list route. The table browser gets a search box over the same fields."
              : "Enable “See the list” above to let callers search this table."}
          >
            {operations.list?.enabled && (
              <div className="flex flex-col gap-1.5">
                {textFields.map((f) => (
                  <label key={f.name} className="min-w-0 flex items-center gap-2 text-ui cursor-pointer">
                    <input type="checkbox" checked={searchFields.includes(f.name)} onChange={() => toggleSearchField(f.name)} />
                    <span className="font-mono text-ui-sm">{f.name}</span>
                    <span className="text-xs font-book text-muted leading-[1.45]">{f.type}</span>
                  </label>
                ))}
                {textFields.length === 0 && <span className="text-xs font-book text-muted leading-[1.45]">No text fields to search yet.</span>}
                {searchFields.length === 0 && textFields.length > 0 && <span className="text-xs font-book text-muted leading-[1.45]">Off — pick fields to turn search on.</span>}
              </div>
            )}
          </Field>
        </div>

        {notes.length > 0 && (
          <div className="flex flex-col gap-2" style={{ marginTop: 12 }}>
            {notes.map(([tone, text], i) => <Alert key={i} tone={tone === "red" ? "error" : tone === "amber" ? "warn" : "info"}>{text}</Alert>)}
          </div>
        )}

        <p className="text-xs font-book text-muted leading-[1.45]" style={{ marginTop: 16 }}>
          Secret keys and Studio always get through. Reusable rules live under <Link href={envHref(env, "policies")}>Policies</Link>; once saved there they appear in every list above.
        </p>
      </div>
    </div>
  );
}
