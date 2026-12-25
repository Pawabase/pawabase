/** The settings of a flow block, as things to pick rather than things to type.
 *
 *  A block's config says only a field's name and type. Here each one gets what it really is: a table, a model, an agent, a field of the
 *  chosen table, a condition, rows of keys and values. Every text box can take a value from the flow (what came in, the signed-in user, an
 *  earlier step) through its { } button, so nobody has to remember template syntax. Anything a picker can't show stays editable as text
 *  or JSON, so nothing written by hand or by code is lost. */
import { createContext, useContext, useMemo, useRef, useState } from "react";
import { PolicyPicker } from "@/features/definitions/PolicyPicker";
import { Icon } from "@/shared/components/icons";
import { IconButton, JsonInput, Popover, Select, Switch, TagInput } from "@/shared/components/ui";
import { envPath, useApi } from "@/app/core/api";
import { hasMail, useEngine } from "@/app/core/engine";

// ── what the environment has ─────────────────────────────────────────────

export const SourcesContext = createContext({ sources: {}, variables: [] });

const rows = (state) => {
  const data = state.data?.data ?? state.data;
  return Array.isArray(data) ? data : [];
};

/** Everything a flow's settings can point at, loaded once for the editor. */
export function useSources(env) {
  const resources = useApi(envPath(env, "/resources"), { params: { limit: 500 } });
  const flows = useApi(envPath(env, "/flows"));
  const buckets = useApi(envPath(env, "/buckets"));
  const templates = useApi(hasMail(useEngine()) ? envPath(env, "/mail-templates") : null);
  const policies = useApi(envPath(env, "/policies"));
  const secrets = useApi(envPath(env, "/secrets"));
  const hooks = useApi(envPath(env, "/inbound-hooks"));
  const channels = useApi(envPath(env, "/realtime-channels"));
  const roles = useApi(`/roles`, { service: "auth" });
  const all = [resources, flows, buckets, templates, policies, secrets, hooks, channels, roles];
  return useMemo(() => ({
    resources: rows(resources),
    flows: rows(flows),
    buckets: rows(buckets),
    templates: rows(templates),
    policies: rows(policies),
    secrets: rows(secrets),
    hooks: rows(hooks),
    channels: rows(channels),
    roles: rows(roles),
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }), all.map((s) => s.data));
}

// ── values from the flow ─────────────────────────────────────────────────

const INPUT_PATH = /(?:\{\{\s*|\$)input\.([A-Za-z0-9_.]+)/g;
const SYSTEM_FIELDS = ["id", "created_at", "updated_at"];

/** The input keys a flow already uses somewhere, so they can be picked again (and filled in when testing). */
export function inputKeys(nodes) {
  const found = new Set();
  const walk = (value) => {
    if (typeof value === "string") for (const match of value.matchAll(INPUT_PATH)) found.add(match[1]);
    else if (value && typeof value === "object") Object.values(value).forEach(walk);
  };
  nodes.forEach((n) => walk(n.data.config));
  return [...found].sort();
}

/** Every value a block can use, in groups: what came in, who asked, and what the steps before it made. */
export function variablesFor(nodeId, nodes, edges, sources) {
  const before = [];
  const seen = new Set();
  const visit = (id) => {
    for (const edge of edges) {
      if (edge.target === id && !seen.has(edge.source)) {
        seen.add(edge.source);
        before.push(edge.source);
        visit(edge.source);
      }
    }
  };
  visit(nodeId);
  const input = [{ path: "input", label: "Everything that came in" }];
  const http = nodes.find((n) => n.data.block === "trigger.http");
  if (http) {
    for (const [, param] of String(http.data.config?.path || "").matchAll(/\{([A-Za-z0-9_]+)\}/g)) input.push({ path: `input.params.${param}`, label: `From the address: ${param}` });
    input.push({ path: "input.body", label: "The request body" }, { path: "input.query", label: "The query string" });
  }
  for (const key of inputKeys(nodes)) if (!input.some((v) => v.path === `input.${key}`)) input.push({ path: `input.${key}` });
  const steps = [];
  for (const id of before) {
    const node = nodes.find((n) => n.id === id);
    if (!node || node.data.block?.startsWith("trigger.")) continue;
    steps.push({ path: `steps.${id}.output`, label: `What ${id} made` });
    const resource = sources.resources?.find((r) => r.name === node.data.config?.resource);
    if (resource && ["resource.get", "resource.create", "resource.update"].includes(node.data.block)) {
      for (const field of [...SYSTEM_FIELDS.slice(0, 1), ...(resource.fields || []).map((f) => f.name)]) steps.push({ path: `steps.${id}.output.${field}` });
    }
  }
  return [
    { title: "What came in", items: input },
    { title: "Who asked", items: [{ path: "auth.user_id", label: "Their user id" }, { path: "auth.email", label: "Their email" }, { path: "auth.roles", label: "Their roles" }] },
    ...(steps.length ? [{ title: "Earlier steps", items: steps }] : []),
  ];
}

const template = (path) => `{{ ${path} }}`;
const WHOLE = /^\{\{\s*([^{}]+?)\s*\}\}$/;

/** A small menu of the flow's values. */
export function ValueMenu({ onPick, condition = false, label = "Use a value from the flow" }) {
  const { variables } = useContext(SourcesContext);
  return (
    <Popover
      trigger={(props) => <button type="button" className="absolute top-1/2 right-[5px] inline-flex h-6 -translate-y-1/2 items-center justify-center rounded-chip border border-line-strong bg-surface px-[7px] font-mono text-2xs leading-none font-semibold whitespace-nowrap text-muted transition-colors hover:border-brand hover:text-brand aria-expanded:border-brand aria-expanded:text-brand" title={label} aria-label={label} {...props}>{"{ }"}</button>}
      align="end"
      width={300}
      label={label}
    >
      {({ close }) => (
        <div className="grid max-h-[340px] gap-2.5 overflow-auto p-1.5 [&_small]:block [&_small]:px-2 [&_small]:pt-0.5 [&_small]:pb-1 [&_small]:text-caption [&_small]:font-semibold [&_small]:text-faint [&_button]:grid [&_button]:w-full [&_button]:gap-px [&_button]:rounded-chip [&_button]:px-2 [&_button]:py-1.5 [&_button]:text-left [&_button:hover]:bg-sunken [&_code]:text-xs [&_code]:break-all [&_code]:text-fg [&_span]:text-caption [&_span]:text-muted">
          {variables.map((group) => (
            <div key={group.title}>
              <small>{group.title}</small>
              {group.items.map((item) => (
                <button key={item.path} type="button" onClick={() => { onPick(condition ? `$${item.path}` : template(item.path)); close(); }}>
                  <code>{item.path}</code>
                  {item.label && <span>{item.label}</span>}
                </button>
              ))}
            </div>
          ))}
        </div>
      )}
    </Popover>
  );
}

// ── basic fields ─────────────────────────────────────────────────────────

/** Text that can take a value from the flow at the cursor. */
export function TextField({ value, onChange, multiline = false, rows: lines = 4, placeholder, mono = false }) {
  const ref = useRef(null);
  const insert = (text) => {
    const el = ref.current;
    const current = value ?? "";
    const at = el && document.activeElement === el ? el.selectionStart : current.length;
    const end = el && document.activeElement === el ? el.selectionEnd : current.length;
    onChange(current.slice(0, at) + text + current.slice(end));
    requestAnimationFrame(() => { if (el) { el.focus(); el.setSelectionRange(at + text.length, at + text.length); } });
  };
  const props = { ref, value: value ?? "", placeholder, onChange: (e) => onChange(e.target.value), className: mono ? "ff-mono" : "" };
  return (
    <div className={`relative flex min-w-0 flex-1 items-stretch [&>input]:min-w-0 [&>input]:flex-1 [&>input]:pr-10 [&>textarea]:min-w-0 [&>textarea]:flex-1 [&>textarea]:pr-10 ${multiline ? "[&_[aria-haspopup]]:top-1.5 [&_[aria-haspopup]]:translate-y-0" : ""}`}>
      {multiline ? <textarea rows={lines} {...props} /> : <input {...props} />}
      <ValueMenu onPick={insert} />
    </div>
  );
}

/** One of a list; anything else typed stays editable as text. */
function PickField({ value, onChange, options, empty = "Choose…", none }) {
  const known = options.some(([v]) => v === value);
  const [typing, setTyping] = useState(Boolean(value) && !known);
  if (typing) {
    return (
      <div className="flex min-w-0 items-center gap-1.5 [&>*]:min-w-0 [&>*]:flex-1 [&>[data-link]]:flex-none [&>button]:flex-none">
        <TextField value={value} onChange={(v) => onChange(v || undefined)} />
        {options.length > 0 && <button type="button" data-link className="p-0 text-xs whitespace-nowrap text-muted underline underline-offset-2 hover:text-fg" onClick={() => { setTyping(false); onChange(undefined); }}>Pick</button>}
      </div>
    );
  }
  return (
    <div className="flex min-w-0 items-center gap-1.5 [&>*]:min-w-0 [&>*]:flex-1 [&>[data-link]]:flex-none [&>button]:flex-none">
      <Select value={known ? value : ""} onChange={(e) => (e.target.value === "\u0000" ? setTyping(true) : onChange(e.target.value || undefined))}>
        <option value="">{options.length ? empty : none || "Nothing here yet"}</option>
        {options.map(([v, label]) => <option key={v} value={v}>{label || v}</option>)}
        <option value={"\u0000"}>Type it or use a value…</option>
      </Select>
    </div>
  );
}

/** Text with suggestions to pick from, for names that can also be new. */
function SuggestField({ value, onChange, suggestions, placeholder, id }) {
  return (
    <div className="relative flex min-w-0 flex-1 items-stretch [&>input]:min-w-0 [&>input]:flex-1 [&>input]:pr-10 [&>textarea]:min-w-0 [&>textarea]:flex-1 [&>textarea]:pr-10">
      <input list={id} value={value ?? ""} placeholder={placeholder} onChange={(e) => onChange(e.target.value || undefined)} />
      <datalist id={id}>{suggestions.map((s) => <option key={s} value={s} />)}</datalist>
    </div>
  );
}

const asText = (v) => (v === undefined || v === null ? "" : typeof v === "string" ? v : JSON.stringify(v));

/** Read text back as what it was: a number stays a number, true stays true. Templates and words stay text. */
function typed(text, kind, was) {
  if (text === "") return undefined;
  const numeric = /^-?\d+(\.\d+)?$/.test(text);
  if ((kind === "integer" || kind === "number") && numeric) return Number(text);
  if (kind === "boolean" && (text === "true" || text === "false")) return text === "true";
  if (!kind && was !== undefined && typeof was !== "string") {
    try { return JSON.parse(text); } catch { return text; }
  }
  return text;
}

/** Rows of name and value. A key list (a table's fields) turns the names into a dropdown. Nested values fall back to JSON. */
function PairsField({ value, onChange, keys, keyLabel = "Name", valueLabel = "Value", addLabel = "Add" }) {
  const flat = value === undefined || (value && typeof value === "object" && !Array.isArray(value) && Object.values(value).every((v) => v === null || typeof v !== "object"));
  const [raw, setRaw] = useState(!flat);
  const [list, setList] = useState(() => Object.entries(flat && value ? value : {}).map(([k, v]) => [k, asText(v)]));
  if (raw) return <JsonField value={value} onChange={onChange} back={() => { setRaw(false); setList(Object.entries(value && typeof value === "object" && !Array.isArray(value) ? value : {}).map(([k, v]) => [k, asText(v)])); }} />;
  const commit = (next) => {
    setList(next);
    const out = {};
    for (const [k, v] of next) {
      if (!k.trim()) continue;
      const kind = keys?.find((f) => f.name === k)?.type;
      const parsed = typed(v, kind, value?.[k]);
      if (parsed !== undefined) out[k] = parsed;
    }
    onChange(Object.keys(out).length ? out : undefined);
  };
  const free = (keys || []).filter((f) => !list.some(([k]) => k === f.name));
  return (
    <div className="flex flex-col gap-1.5">
      {list.map(([k, v], i) => (
        <div key={i} className="grid grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)_auto] items-center gap-1.5">
          {keys ? (
            <Select value={k} onChange={(e) => commit(list.map((r, j) => (j === i ? [e.target.value, r[1]] : r)))}>
              {!keys.some((f) => f.name === k) && <option value={k}>{k || keyLabel}</option>}
              {keys.filter((f) => f.name === k || !list.some(([n]) => n === f.name)).map((f) => <option key={f.name} value={f.name}>{f.name}</option>)}
            </Select>
          ) : (
            <input value={k} placeholder={keyLabel} onChange={(e) => commit(list.map((r, j) => (j === i ? [e.target.value, r[1]] : r)))} />
          )}
          <TextField value={v} placeholder={valueLabel} onChange={(text) => commit(list.map((r, j) => (j === i ? [r[0], text] : r)))} />
          <IconButton icon="x" label="Remove" onClick={() => commit(list.filter((_, j) => j !== i))} />
        </div>
      ))}
      <div className="flex items-center justify-between gap-2">
        {keys && free.length === 0 && list.length > 0 ? null : (
          <button type="button" className="inline-flex items-center gap-[5px] rounded-chip border border-dashed border-line-strong px-[9px] py-[5px] text-ui-sm font-medium text-muted transition-colors hover:border-brand hover:text-fg" onClick={() => setList([...list, [keys ? free[0]?.name || "" : "", ""]])}><Icon name="plus" size={13} />{addLabel}</button>
        )}
        <button type="button" data-link className="p-0 text-xs whitespace-nowrap text-muted underline underline-offset-2 hover:text-fg" onClick={() => setRaw(true)}>Edit as JSON</button>
      </div>
    </div>
  );
}

/** A table's record as one row per field: fill in the ones to set, from the flow or by hand. */
function RecordField({ value, onChange, resource, updating = false }) {
  const fields = (resource.fields || []).filter((f) => f.name && f.type !== "vector" && !f.read_only);
  const current = value && typeof value === "object" && !Array.isArray(value) ? value : {};
  const extra = Object.keys(current).filter((k) => !fields.some((f) => f.name === k));
  if ((value !== undefined && (typeof value !== "object" || Array.isArray(value))) || extra.length) {
    return <PairsField value={value} onChange={onChange} keys={fields} keyLabel="Field" addLabel="Add a field" />;
  }
  const set = (name, text, kind) => {
    const next = { ...current };
    const parsed = typed(text, kind, current[name]);
    if (parsed === undefined) delete next[name];
    else next[name] = parsed;
    onChange(Object.keys(next).length ? next : undefined);
  };
  return (
    <div className="flex flex-col gap-2">
      {fields.map((f) => (
        <label key={f.name} className="grid gap-1 [&>span]:flex [&>span]:items-baseline [&>span]:justify-between [&>span]:gap-2 [&_b]:text-ui-sm [&_b]:font-semibold [&_b]:text-fg [&_i]:ml-0.5 [&_i]:not-italic [&_i]:text-danger [&_small]:text-caption [&_small]:text-faint">
          <span><b>{f.name}{f.required && <i>*</i>}</b><small>{f.type || "string"}</small></span>
          {f.type === "boolean" ? (
            <Select value={asText(current[f.name])} onChange={(e) => set(f.name, e.target.value, "boolean")}>
              <option value="">{updating ? "Keep it" : "Leave empty"}</option><option value="true">Yes</option><option value="false">No</option>
            </Select>
          ) : (
            <TextField value={asText(current[f.name])} onChange={(text) => set(f.name, text, f.type)} placeholder={f.required && !updating ? "Required" : updating ? "Leave empty to keep it" : "Leave empty to skip"} />
          )}
        </label>
      ))}
      {fields.length === 0 && <p className="text-ui-sm text-muted">This table has no fields to set.</p>}
    </div>
  );
}

/** Any JSON, with a way back to the friendlier editor when there is one. */
function JsonField({ value, onChange, back }) {
  return (
    <div className="flex flex-col gap-1.5 [&_[aria-haspopup]]:static [&_[aria-haspopup]]:translate-y-0">
      <JsonInput value={value} rows={5} onChange={(v) => onChange(v ?? undefined)} />
      <div className="flex items-center justify-between gap-2">
        <ValueMenu onPick={(t) => onChange(t)} label="Use a value from the flow instead" />
        {back && <button type="button" data-link className="p-0 text-xs whitespace-nowrap text-muted underline underline-offset-2 hover:text-fg" onClick={back}>Back to rows</button>}
      </div>
    </div>
  );
}

/** A value passed along whole: usually an earlier step's output. Pick it, or write it out. */
function ValueField({ value, onChange }) {
  const { variables } = useContext(SourcesContext);
  const whole = typeof value === "string" ? value.match(WHOLE)?.[1] : null;
  const [writing, setWriting] = useState(value !== undefined && !whole);
  const options = variables.flatMap((g) => g.items.map((i) => [i.path, i.label ? `${i.path} · ${i.label}` : i.path]));
  if (writing) {
    return (
      <div className="flex flex-col gap-1.5 [&_[aria-haspopup]]:static [&_[aria-haspopup]]:translate-y-0">
        <JsonInput value={value} rows={5} onChange={(v) => onChange(v ?? undefined)} />
        <div className="flex items-center justify-between gap-2"><button type="button" data-link className="p-0 text-xs whitespace-nowrap text-muted underline underline-offset-2 hover:text-fg" onClick={() => { setWriting(false); onChange(undefined); }}>Pick a value instead</button></div>
      </div>
    );
  }
  return (
    <div className="flex min-w-0 items-center gap-1.5 [&>*]:min-w-0 [&>*]:flex-1 [&>[data-link]]:flex-none [&>button]:flex-none">
      <Select value={whole || ""} onChange={(e) => (e.target.value === "\u0000" ? setWriting(true) : onChange(e.target.value ? template(e.target.value) : undefined))}>
        <option value="">Choose a value…</option>
        {whole && !options.some(([v]) => v === whole) && <option value={whole}>{whole}</option>}
        {options.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
        <option value={"\u0000"}>Write it out (JSON)…</option>
      </Select>
    </div>
  );
}

/** Words, values or addresses as chips. A value from the flow can go in too. */
function ListField({ value, onChange, placeholder, suggestions = [], single = false }) {
  const list = Array.isArray(value) ? value.map(asText) : value === undefined || value === "" ? [] : [asText(value)];
  const commit = (next) => onChange(next.length === 0 ? undefined : single && next.length === 1 ? next[0] : next);
  return (
    <div className="flex items-start gap-1.5 [&>:first-child]:min-w-0 [&>:first-child]:flex-1 [&_[aria-haspopup]]:static [&_[aria-haspopup]]:h-control [&_[aria-haspopup]]:translate-y-0">
      <TagInput value={list} onChange={commit} placeholder={placeholder} suggestions={suggestions} />
      <ValueMenu onPick={(t) => commit([...list, t])} />
    </div>
  );
}

function ChecksField({ value, onChange, options }) {
  const list = Array.isArray(value) ? value : [];
  const toggle = (id) => {
    const next = list.includes(id) ? list.filter((v) => v !== id) : [...list, id];
    onChange(next.length ? next : undefined);
  };
  return (
    <div className="flex flex-wrap gap-1.5 [&_label]:inline-flex [&_label]:cursor-pointer [&_label]:items-center [&_label]:gap-1.5 [&_label]:rounded-full [&_label]:border [&_label]:border-line-strong [&_label]:px-[9px] [&_label]:py-1 [&_label]:text-ui-sm [&_label]:text-muted">
      {options.map(([id, label]) => (
        <label key={id} className={list.includes(id) ? "border-brand! bg-brand-soft! text-fg!" : ""}><input type="checkbox" checked={list.includes(id)} onChange={() => toggle(id)} />{label}</label>
      ))}
    </div>
  );
}

// ── conditions ───────────────────────────────────────────────────────────

const OPS = [
  ["eq", "is"], ["ne", "is not"], ["gt", "is more than"], ["gte", "is at least"], ["lt", "is less than"], ["lte", "is at most"],
  ["contains", "contains"], ["starts_with", "starts with"], ["ends_with", "ends with"], ["in", "is one of"], ["not_in", "is none of"],
  ["matches", "matches the pattern"], ["exists", "has a value"], ["empty", "is empty"], ["truthy", "is true"],
];
const UNARY = new Set(["exists", "empty", "truthy"]);
const BINARY = new Set(OPS.map(([op]) => op).filter((op) => !UNARY.has(op)));

/** A condition as rows, when it's the simple kind: one or more checks joined by all or any. */
export function conditionRows(condition) {
  if (condition === undefined) return { join: "all", rows: [{ left: "", op: "eq", right: "" }] };
  const one = (c) => {
    if (!c || typeof c !== "object" || Array.isArray(c)) return null;
    const entries = Object.entries(c);
    if (entries.length !== 1) return null;
    const [op, arg] = entries[0];
    if (UNARY.has(op) && typeof arg === "string") return { left: arg, op, right: "" };
    if (BINARY.has(op) && Array.isArray(arg) && arg.length === 2 && typeof arg[0] === "string" && (arg[1] === null || typeof arg[1] !== "object" || Array.isArray(arg[1]))) {
      return { left: arg[0], op, right: Array.isArray(arg[1]) ? arg[1].join(", ") : asText(arg[1]) };
    }
    return null;
  };
  if (condition && typeof condition === "object") {
    const [[key, arg] = []] = Object.entries(condition);
    if ((key === "all" || key === "any") && Array.isArray(arg) && Object.keys(condition).length === 1) {
      const parsed = arg.map(one);
      if (parsed.every(Boolean) && parsed.length) return { join: key, rows: parsed };
    }
  }
  const single = one(condition);
  return single ? { join: "all", rows: [single] } : null;
}

const literal = (text, op) => {
  if (op === "in" || op === "not_in") return text.split(",").map((t) => t.trim()).filter(Boolean).map((t) => literal(t, "eq"));
  if (text.startsWith("$")) return text;
  if (/^-?\d+(\.\d+)?$/.test(text)) return Number(text);
  if (text === "true" || text === "false") return text === "true";
  if (text === "null") return null;
  return text;
};

/** Rows back to the condition language the server runs. */
export function conditionFrom({ join, rows: list }) {
  const parts = list.filter((r) => r.left).map((r) => (UNARY.has(r.op) ? { [r.op]: r.left } : { [r.op]: [r.left, literal(r.right, r.op)] }));
  if (!parts.length) return undefined;
  return parts.length === 1 ? parts[0] : { [join]: parts };
}

function Operand({ value, onChange, placeholder }) {
  return (
    <div className="relative flex min-w-0 flex-1 items-stretch [&>input]:min-w-0 [&>input]:flex-1 [&>input]:pr-10 [&>textarea]:min-w-0 [&>textarea]:flex-1 [&>textarea]:pr-10">
      <input value={value} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} />
      <ValueMenu condition onPick={(path) => onChange(path)} />
    </div>
  );
}

function ConditionField({ value, onChange }) {
  const parsed = conditionRows(value);
  const [raw, setRaw] = useState(!parsed);
  const [state, setState] = useState(parsed || { join: "all", rows: [{ left: "", op: "eq", right: "" }] });
  if (raw) return <JsonField value={value} onChange={onChange} back={conditionRows(value) ? () => { setState(conditionRows(value)); setRaw(false); } : undefined} />;
  const commit = (next) => { setState(next); onChange(conditionFrom(next)); };
  const setRow = (i, patch) => commit({ ...state, rows: state.rows.map((r, j) => (j === i ? { ...r, ...patch } : r)) });
  return (
    <div className="flex flex-col gap-2">
      {state.rows.length > 1 && (
        <div className="flex items-center gap-2 text-ui-sm text-muted [&>:last-child]:flex-1">
          Pass when
          <Select value={state.join} onChange={(e) => commit({ ...state, join: e.target.value })}>
            <option value="all">all of these are true</option>
            <option value="any">any of these is true</option>
          </Select>
        </div>
      )}
      {state.rows.map((row, i) => (
        <div key={i} className="flex flex-col gap-1.5 rounded-control border border-line-strong bg-surface p-2">
          <Operand value={row.left} onChange={(left) => setRow(i, { left })} placeholder="Pick a value with { }" />
          <div className="flex min-w-0 items-center gap-1.5 [&>*]:min-w-0 [&>*]:flex-1 [&>[data-link]]:flex-none [&>button]:flex-none">
            <Select value={row.op} onChange={(e) => setRow(i, { op: e.target.value })}>
              {OPS.map(([op, label]) => <option key={op} value={op}>{label}</option>)}
            </Select>
            {state.rows.length > 1 && <IconButton icon="x" label="Remove" onClick={() => commit({ ...state, rows: state.rows.filter((_, j) => j !== i) })} />}
          </div>
          {!UNARY.has(row.op) && <Operand value={row.right} onChange={(right) => setRow(i, { right })} placeholder={row.op === "in" || row.op === "not_in" ? "a, b, c" : "A value, or { } for one from the flow"} />}
        </div>
      ))}
      <div className="flex items-center justify-between gap-2">
        <button type="button" className="inline-flex items-center gap-[5px] rounded-chip border border-dashed border-line-strong px-[9px] py-[5px] text-ui-sm font-medium text-muted transition-colors hover:border-brand hover:text-fg" onClick={() => commit({ ...state, rows: [...state.rows, { left: "", op: "eq", right: "" }] })}><Icon name="plus" size={13} />Add a check</button>
        <button type="button" data-link className="p-0 text-xs whitespace-nowrap text-muted underline underline-offset-2 hover:text-fg" onClick={() => setRaw(true)}>Edit as JSON</button>
      </div>
    </div>
  );
}

// ── schema, sort, schedule, access ───────────────────────────────────────

const FIELD_TYPES = ["string", "text", "integer", "number", "boolean", "email", "url", "date", "datetime", "uuid", "ulid", "json", "array", "object"];

/** A list of fields to check data against: a name, a type, and whether it must be there. */
function SchemaField({ value, onChange }) {
  const list = Array.isArray(value) ? value : [];
  if (value !== undefined && !Array.isArray(value)) return <JsonField value={value} onChange={onChange} />;
  const commit = (next) => onChange(next.length ? next : undefined);
  const set = (i, patch) => commit(list.map((f, j) => (j === i ? { ...f, ...patch } : f)));
  return (
    <div className="flex flex-col gap-1.5">
      {list.map((f, i) => (
        <div key={i} className="grid grid-cols-[minmax(0,1fr)_92px_auto_auto] items-center gap-1.5">
          <input value={f.name || ""} placeholder="Field name" onChange={(e) => set(i, { name: e.target.value })} />
          <Select value={f.type || "string"} onChange={(e) => set(i, { type: e.target.value })}>
            {FIELD_TYPES.map((t) => <option key={t} value={t}>{t}</option>)}
          </Select>
          <label className="inline-flex items-center gap-[5px] text-xs whitespace-nowrap text-muted"><input type="checkbox" checked={Boolean(f.required)} onChange={(e) => set(i, { required: e.target.checked || undefined })} />Required</label>
          <IconButton icon="x" label="Remove" onClick={() => commit(list.filter((_, j) => j !== i))} />
        </div>
      ))}
      <div className="flex items-center justify-between gap-2">
        <button type="button" className="inline-flex items-center gap-[5px] rounded-chip border border-dashed border-line-strong px-[9px] py-[5px] text-ui-sm font-medium text-muted transition-colors hover:border-brand hover:text-fg" onClick={() => commit([...list, { name: "", type: "string" }])}><Icon name="plus" size={13} />Add a field</button>
      </div>
    </div>
  );
}

function SortField({ value, onChange, resource }) {
  const text = asText(value);
  const descending = text.startsWith("-");
  const field = descending ? text.slice(1) : text;
  const options = [...SYSTEM_FIELDS, ...(resource?.fields || []).map((f) => f.name)].filter((v, i, a) => a.indexOf(v) === i);
  const set = (name, down) => onChange(name ? `${down ? "-" : ""}${name}` : undefined);
  return (
    <div className="flex min-w-0 items-center gap-1.5 [&>*]:min-w-0 [&>*]:flex-1 [&>[data-link]]:flex-none [&>button]:flex-none">
      <Select value={field} onChange={(e) => set(e.target.value, descending)}>
        <option value="">Don't sort</option>
        {!options.includes(field) && field && <option value={field}>{field}</option>}
        {options.map((f) => <option key={f} value={f}>{f}</option>)}
      </Select>
      {field && (
        <Select value={descending ? "down" : "up"} onChange={(e) => set(field, e.target.value === "down")}>
          <option value="up">Smallest first</option>
          <option value="down">Largest first</option>
        </Select>
      )}
    </div>
  );
}

const SCHEDULES = [
  ["* * * * *", "Every minute"], ["*/5 * * * *", "Every 5 minutes"], ["*/15 * * * *", "Every 15 minutes"], ["0 * * * *", "Every hour"],
  ["0 9 * * *", "Every day at 9:00"], ["0 0 * * *", "Every day at midnight"], ["0 9 * * 1", "Every Monday at 9:00"], ["0 0 1 * *", "The 1st of every month"],
];

function CronField({ value, onChange }) {
  const known = SCHEDULES.some(([c]) => c === value);
  const [custom, setCustom] = useState(Boolean(value) && !known);
  return (
    <div className="flex flex-col gap-1.5">
      <Select value={custom ? "custom" : value || ""} onChange={(e) => { if (e.target.value === "custom") setCustom(true); else { setCustom(false); onChange(e.target.value || undefined); } }}>
        <option value="">Choose when…</option>
        {SCHEDULES.map(([c, label]) => <option key={c} value={c}>{label}</option>)}
        <option value="custom">Something else (cron)…</option>
      </Select>
      {custom && <input className="font-mono text-ui-sm" value={value || ""} placeholder="m h day month weekday, e.g. 30 8 * * 1-5" onChange={(e) => onChange(e.target.value || undefined)} />}
    </div>
  );
}

/** Who may do something: a built-in, one of the environment's policies, a role or team, or rules of its own; with who it lets through. */
function PolicyField({ value, onChange, required }) {
  const { sources } = useContext(SourcesContext);
  const named = sources.policies || [];
  const rules = Object.fromEntries(named.filter((p) => p.condition !== undefined).map((p) => [p.name, p.condition]));
  return (
    <PolicyPicker
      value={value ?? null}
      onChange={(next) => onChange(next === null ? undefined : next)}
      policies={named.map((p) => p.name)}
      rules={rules}
      allowNull={!required}
      nullLabel="Leave unset"
    />
  );
}

// ── which field is what ──────────────────────────────────────────────────

const LABELS = {
  id: "Record id", ttl: "Keep for (seconds)", top_k: "Passages to use", max_distance: "Closest only (max distance)", max_tokens: "Longest answer (tokens)",
  as_user: "Hold it to the user who started the flow", owner_id: "Only for this user", on_invalid: "When it doesn't match", offset_seconds: "Shift by (seconds)",
  base_delay: "Wait between tries (seconds)", group_by: "Group by", ignore_null: "Skip empty values", content_type: "Content type", expires_in: "Expires in (seconds)",
  max_iterations: "Most rounds", user_id: "User id", every: "Or every (seconds)", json: "Answer in JSON", url: "Address (URL)",
};
const BLOCK_LABELS = { "http.request": { params: "Query parameters" }, "db.query": { sql: "SQL", params: "Parameters" } };
export const labelOf = (spec, blockKey) => spec.label || BLOCK_LABELS[blockKey]?.[spec.name] || LABELS[spec.name] || (spec.name.charAt(0).toUpperCase() + spec.name.slice(1)).replace(/_/g, " ");

const KEY_VALUE = new Set(["payload", "headers", "values", "params", "input", "tags", "data", "fields"]);
const PASSED_ALONG = new Set(["value", "items", "objects", "record", "body", "content", "messages", "vector", "transformer", "template", "operations", "params", "input", "policy"]);

/** What kind of editor a block's field needs. */
export function kindOf(blockKey, spec) {
  const { name, type } = spec;
  if (spec.enum) return "enum";
  if (spec.widget === "condition") return "condition";
  if (type === "boolean") return "boolean";
  if (type === "integer" || type === "number") return "number";
  if (name === "resource") return "resource";
  if (name === "flow") return "flow";
  if (name === "bucket") return "bucket";
  if (name === "hook") return "hook";
  if (name === "channel") return "channel";
  if (name === "queue") return "queue";
  if (name === "cron") return "cron";
  if (name === "event") return "event";
  if (name === "policy") return "policy";
  if (blockKey === "mail.send" && name === "template") return "mailTemplate";
  if (blockKey === "mail.send" && name === "to") return "recipients";
  if (blockKey === "secret.get" && name === "name") return "secret";
  if (blockKey === "auth.require" && name === "role") return "role";
  if (blockKey === "trigger.resource" && name === "operations") return "operations";
  if (blockKey === "resource.list" && name === "sort") return "sort";
  if (name === "filters") return "filters";
  if ((blockKey === "resource.create" || blockKey === "resource.update") && name === "data") return "record";
  if (blockKey === "validate.schema" && name === "fields") return "schema";
  if (type === "array") return "list";
  if (type === "json" || type === "object") {
    if (blockKey === "transform.rename" && name === "fields") return "pairs";
    if (KEY_VALUE.has(name) && !["db.query", "policy.check"].includes(blockKey)) return "pairs";
    if (PASSED_ALONG.has(name)) return "value";
    return "value";
  }
  if (spec.widget === "code") return "code";
  if (type === "text") return "longText";
  return "text";
}

/** One field of a block, as the right editor for what it is. */
export function SmartField({ blockKey, spec, value, onChange, config, id }) {
  const { sources } = useContext(SourcesContext);
  const kind = kindOf(blockKey, spec);
  const resource = sources.resources?.find((r) => r.name === config?.resource);
  const names = (list, label = (x) => x.name) => (list || []).map((x) => [x.name, label(x)]);
  switch (kind) {
    case "enum":
      return <Select value={value ?? ""} onChange={(e) => onChange(e.target.value || undefined)}><option value="">Default</option>{spec.enum.map((o) => <option key={o} value={o}>{o}</option>)}</Select>;
    case "boolean":
      return <Switch checked={!!value} onChange={(on) => onChange(on || undefined)} label={labelOf(spec, blockKey)} hint={spec.description} />;
    case "number":
      return <input type="number" value={value ?? ""} onChange={(e) => onChange(e.target.value === "" ? undefined : Number(e.target.value))} placeholder={spec.default !== undefined ? String(spec.default) : ""} />;
    case "condition":
      return <ConditionField value={value} onChange={onChange} />;
    case "resource":
      return <PickField value={value} onChange={onChange} options={names(sources.resources)} empty="Choose a table…" none="No tables yet" />;
    case "flow":
      return <PickField value={value} onChange={onChange} options={names(sources.flows)} empty="Choose a flow…" none="No other flows yet" />;
    case "bucket":
      return <PickField value={value} onChange={onChange} options={names(sources.buckets)} empty="Choose a bucket…" none="No buckets yet" />;
    case "hook":
      return <PickField value={value} onChange={onChange} options={names(sources.hooks)} empty="Choose a webhook…" none="No incoming webhooks yet" />;
    case "secret":
      return <PickField value={value} onChange={onChange} options={names(sources.secrets)} empty="Choose a secret…" none="No secrets yet" />;
    case "role":
      return <PickField value={value} onChange={onChange} options={names(sources.roles)} empty="Choose a role…" none="No roles yet" />;
    case "mailTemplate":
      return <PickField value={value} onChange={onChange} options={names(sources.templates, (t) => t.subject ? `${t.name} · ${t.subject}` : t.name)} empty="Write it here instead" none="No mail templates yet" />;
    case "channel":
      return <SuggestField id={`${id}-channels`} value={value} onChange={onChange} suggestions={(sources.channels || []).map((c) => c.name)} placeholder="orders" />;
    case "queue":
      return <SuggestField id={`${id}-queues`} value={value} onChange={onChange} suggestions={["default"]} placeholder="default" />;
    case "event": {
      const events = [...(sources.resources || []).flatMap((r) => ["created", "updated", "deleted"].map((e) => `${r.name}.${e}`))];
      return <SuggestField id={`${id}-events`} value={value} onChange={onChange} suggestions={events} placeholder="order.paid" />;
    }
    case "cron":
      return <CronField value={value} onChange={onChange} />;
    case "policy":
      return <PolicyField value={value} onChange={onChange} required={spec.required} />;
    case "operations":
      return <ChecksField value={value} onChange={onChange} options={[["create", "Added"], ["update", "Changed"], ["delete", "Deleted"]]} />;
    case "sort":
      return <SortField value={value} onChange={onChange} resource={resource} />;
    case "filters":
      return <PairsField value={value} onChange={onChange} keys={resource ? [...SYSTEM_FIELDS.slice(0, 1).map((n) => ({ name: n })), ...(resource.fields || [])] : undefined} keyLabel="Field" valueLabel="Equals" addLabel="Add a filter" />;
    case "record":
      return resource ? <RecordField value={value} onChange={onChange} resource={resource} updating={blockKey === "resource.update"} /> : <PairsField value={value} onChange={onChange} keyLabel="Field" addLabel="Add a field" />;
    case "schema":
      return <SchemaField value={value} onChange={onChange} />;
    case "recipients":
      return <ListField value={value} onChange={onChange} placeholder="name@example.com" single />;
    case "list":
      return <ListField value={value} onChange={onChange} placeholder="Type and press Enter" />;
    case "pairs":
      return <PairsField value={value} onChange={onChange} keyLabel={blockKey === "transform.rename" ? "Old name" : "Name"} valueLabel={blockKey === "transform.rename" ? "New name" : "Value"} />;
    case "value":
      return <ValueField value={value} onChange={onChange} />;
    case "code":
      return <TextField value={value} onChange={(v) => onChange(v || undefined)} multiline rows={6} mono />;
    case "longText":
      return <TextField value={value} onChange={(v) => onChange(v || undefined)} multiline />;
    default:
      return <TextField value={value} onChange={(v) => onChange(v || undefined)} />;
  }
}

// ── testing a flow ───────────────────────────────────────────────────────

const getPath = (value, path) => path.split(".").reduce((v, k) => (v && typeof v === "object" ? v[k] : undefined), value);
function setPath(value, path, next) {
  const keys = path.split(".");
  const out = { ...(value && typeof value === "object" && !Array.isArray(value) ? value : {}) };
  let at = out;
  keys.slice(0, -1).forEach((k) => { at[k] = { ...(at[k] && typeof at[k] === "object" ? at[k] : {}) }; at = at[k]; });
  if (next === undefined) delete at[keys[keys.length - 1]];
  else at[keys[keys.length - 1]] = next;
  return out;
}

/** The input paths to ask for: the deepest ones a flow reads (body.email rather than body). */
export function testPaths(nodes) {
  const keys = inputKeys(nodes);
  return keys.filter((k) => !keys.some((other) => other !== k && other.startsWith(`${k}.`)));
}

/** What to send a test run, as a form of the input the flow reads; JSON when it's more than that. */
export function TestInput({ nodes, value, onChange }) {
  const paths = useMemo(() => testPaths(nodes), [nodes]);
  const [raw, setRaw] = useState(!paths.length);
  if (raw) {
    return (
      <div className="flex flex-col gap-1.5 [&_[aria-haspopup]]:static [&_[aria-haspopup]]:translate-y-0">
        <JsonInput value={value} rows={6} onChange={(v) => onChange(v ?? {})} />
        {paths.length > 0 && <div className="flex items-center justify-between gap-2"><button type="button" data-link className="p-0 text-xs whitespace-nowrap text-muted underline underline-offset-2 hover:text-fg" onClick={() => setRaw(false)}>Fill in a form instead</button></div>}
      </div>
    );
  }
  const set = (path, text) => {
    const parsed = text === "" ? undefined : /^-?\d+(\.\d+)?$/.test(text) ? Number(text) : text === "true" || text === "false" ? text === "true" : text;
    onChange(setPath(value, path, parsed));
  };
  return (
    <div className="flex flex-col gap-2">
      {paths.map((path) => (
        <label key={path} className="grid gap-1 [&>span]:flex [&>span]:items-baseline [&>span]:justify-between [&>span]:gap-2 [&_b]:text-ui-sm [&_b]:font-semibold [&_b]:text-fg [&_i]:ml-0.5 [&_i]:not-italic [&_i]:text-danger [&_small]:text-caption [&_small]:text-faint">
          <span><b>{path}</b></span>
          <input value={asText(getPath(value, path))} onChange={(e) => set(path, e.target.value)} />
        </label>
      ))}
      <div className="flex items-center justify-between gap-2"><button type="button" data-link className="p-0 text-xs whitespace-nowrap text-muted underline underline-offset-2 hover:text-fg" onClick={() => setRaw(true)}>Edit as JSON</button></div>
    </div>
  );
}

/** Who a test run acts as: your server, or a signed-in user. */
export function TestRunAs({ value, onChange }) {
  const { sources } = useContext(SourcesContext);
  const asUser = value && value.authenticated;
  return (
    <div className="flex flex-col gap-1.5">
      <Select value={asUser ? "user" : ""} onChange={(e) => onChange(e.target.value ? { authenticated: true, user_id: "", roles: [] } : null)}>
        <option value="">Your server (full access)</option>
        <option value="user">A signed-in user</option>
      </Select>
      {asUser && (
        <>
          <input value={value.user_id || ""} placeholder="Their user id" onChange={(e) => onChange({ ...value, user_id: e.target.value })} />
          <TagInput value={value.roles || []} onChange={(roles) => onChange({ ...value, roles })} placeholder="Their roles" suggestions={(sources.roles || []).map((r) => r.name)} />
        </>
      )}
    </div>
  );
}
