// Field lists for schemas, resources and route inputs, edited as rows that
// expand into their constraints. Keys the editor does not know about are
// carried through untouched.
import { useState } from "react";
import { Text, TextalignLeft, Hashtag, Math as MathIcon, ToggleOn, ArrowDown2, TaskSquare, Calendar, Timer1, Key, FingerScan, Sms, Link21, Code1, Task, Hierarchy, DocumentCode2, MagicStar, Link2 } from "iconsax-react";
import { Select, Field, IconButton, JsonInput, Popover, Segmented, Switch, TagInput } from "@/shared/components/ui";
import { Icon } from "@/shared/components/icons";
import { RefSelect } from "@/features/definitions/refs";
import { usePage } from "@/app/core/nav";
import { envPath, useApi } from "@/app/core/api";
import { needsPostgres, useEngine } from "@/app/core/engine";

export const FIELD_TYPES = [
  ["string", "Text (short)", Text],
  ["text", "Text (long)", TextalignLeft],
  ["integer", "Integer", Hashtag],
  ["number", "Number", MathIcon],
  ["boolean", "Yes / no", ToggleOn],
  ["choice", "Choice", ArrowDown2],
  ["multichoice", "Multiple choice", TaskSquare],
  ["datetime", "Date & time", Timer1],
  ["date", "Date", Calendar],
  ["uuid", "UUID", Key],
  ["ulid", "ULID", FingerScan],
  ["email", "Email", Sms],
  ["url", "URL", Link21],
  ["json", "JSON", Code1],
  ["array", "List", Task],
  ["object", "Object", Hierarchy],
  ["ref", "Schema reference", DocumentCode2],
  ["vector", "Vector (AI)", MagicStar],
];
// A column that points at a row of another table. It is a column (the foreign key) plus a `belongs_to` entry in the table's relations: the editor
// makes and keeps both together, so a table's links are chosen the same way as any other type. Only a table's own columns offer it (`links`).
const RELATION_TYPE = ["relation", "Relation", Link2];
const TYPE = Object.fromEntries([...FIELD_TYPES, RELATION_TYPE].map((t) => [t[0], t]));
const KEY_TYPES = { ulid: "ulid", uuid: "uuid", integer: "integer" };

function typesFor(links) {
  if (!links) return FIELD_TYPES;
  const at = FIELD_TYPES.findIndex((t) => t[0] === "json");
  return [...FIELD_TYPES.slice(0, at), RELATION_TYPE, ...FIELD_TYPES.slice(at)];
}

/** `customers` -> `customer`: the stem of the foreign key and of the relation's name. */
const singular = (name) => String(name || "").replace(/ies$/, "y").replace(/s$/, "");

function FieldTypeIcon({ type }) {
  const [, label, TypeIcon] = TYPE[type] || TYPE.string;
  return <span className="field-type-icon grid h-[22px] w-[22px] shrink-0 place-items-center text-muted" role="img" aria-label={label} title={label}><TypeIcon size={18} color="currentColor" variant="TwoTone" className="block h-[18px] w-[18px] shrink-0" aria-hidden="true" /></span>;
}

const isText = (t) => ["string", "text", "email", "url"].includes(t);
const isNum = (t) => ["integer", "number"].includes(t);
const isScalar = (t) => ["string", "integer", "number"].includes(t);

// Choice and multiple choice are stored as a string/number with `enum`, or an
// array whose items carry the `enum` — they are display types, not stored types.
function displayOf(field) {
  const type = field.type || "string";
  if ("enum" in field && isScalar(type)) return "choice";
  if (type === "array" && field.items && "enum" in field.items) return "multichoice";
  return type;
}

function convertType(field, value) {
  const next = { ...field };
  if (value === "choice") {
    next.type = isNum(field.type) ? field.type : "string";
    if (!Array.isArray(next.enum)) next.enum = [];
    delete next.items;
    return next;
  }
  if (value === "multichoice") {
    const options = Array.isArray(field.items?.enum) && field.items.enum.length ? field.items.enum : (Array.isArray(field.enum) ? field.enum : []);
    next.type = "array";
    next.items = { type: "string", enum: options };
    delete next.enum;
    delete next.pattern;
    delete next.min_length;
    delete next.max_length;
    delete next.minimum;
    delete next.maximum;
    return next;
  }
  delete next.enum;
  if (value !== "array") delete next.items;
  if (value !== "object") delete next.fields;
  if (value !== "ref") delete next.schema;
  if (value !== "vector") { delete next.dimensions; delete next.embed; }
  if (value === "vector") { next.dimensions = field.dimensions || 1536; delete next.default; }
  next.type = value;
  return next;
}

function toNumber(text) {
  return text === "" ? undefined : Number(text);
}

function setKey(field, key, value) {
  const next = { ...field };
  if (value === undefined || value === "" || value === null || (Array.isArray(value) && value.length === 0) || value === false) delete next[key];
  else next[key] = value;
  return next;
}

// Flags worth showing on a collapsed row: the ones that change how the column
// behaves in the API. Unique already implies an index, so it wins over Indexed.
function flagsOf(field) {
  const out = [];
  if (field.nullable) out.push("Nullable");
  if (field.unique) out.push("Unique");
  else if (field.indexed) out.push("Indexed");
  if (field.read_only) out.push("Read only");
  if (field.write_only) out.push("Write only");
  return out;
}

function DefaultInput({ field, onChange }) {
  const t = displayOf(field);
  const base = field.type || "string";
  const has = "default" in field;
  if (t === "boolean") {
    return (
      <Segmented
        options={[["", "None"], ["true", "Yes"], ["false", "No"]]}
        value={has ? String(field.default) : ""}
        onChange={(v) => onChange(v === "" ? setKey(field, "default") : { ...field, default: v === "true" })}
      />
    );
  }
  if (t === "choice") {
    return (
      <Select value={has ? String(field.default ?? "") : ""} onChange={(e) => onChange(e.target.value === "" ? setKey(field, "default") : { ...field, default: isNum(base) ? Number(e.target.value) : e.target.value })}>
        <option value="">No default</option>
        {(field.enum || []).map((option) => <option key={String(option)} value={String(option)}>{String(option)}</option>)}
      </Select>
    );
  }
  if (t === "multichoice") {
    return <JsonInput value={has ? field.default : undefined} rows={3} placeholder='["option"] or none' onChange={(v) => onChange(v === undefined || v === null ? setKey(field, "default") : { ...field, default: v })} />;
  }
  if (["json", "array", "object", "ref"].includes(t)) {
    return <JsonInput value={has ? field.default : undefined} rows={3} placeholder="No default" onChange={(v) => onChange(v === undefined || v === null ? setKey(field, "default") : { ...field, default: v })} />;
  }
  return (
    <input
      type={isNum(base) ? "number" : "text"}
      value={has ? String(field.default ?? "") : ""}
      placeholder="No default"
      onChange={(e) => onChange(e.target.value === "" ? setKey(field, "default") : { ...field, default: isNum(base) ? Number(e.target.value) : e.target.value })}
    />
  );
}

/** The column type menu: every type at once, in two columns, so none is hidden below a scroll. */
function TypePicker({ kind, types, onPick }) {
  const engine = useEngine();
  const type = TYPE[kind] || TYPE.string;
  return (
    <Popover
      label="Column type"
      width={500}
      maxHeight={640}
      className="w-[142px] min-w-0 max-tablet:w-[132px] max-compact:[grid-area:2/2/auto/-1] max-compact:w-full flex-none"
      trigger={({ ref, ...rest }) => (
        <button ref={ref} type="button" className="flex w-full items-center justify-between gap-1.5 rounded-control border border-field-line bg-field py-[7px] pr-[9px] pl-2.5 text-ui whitespace-nowrap text-fg transition-colors hover:border-field-line-hover aria-expanded:border-brand [&_svg]:size-[13px] [&_svg]:shrink-0 [&_svg]:text-muted" {...rest}>
          <span className="min-w-0 truncate">{type[1]}</span>
          <Icon name="chevronDown" />
        </button>
      )}
    >
      {({ close }) => (
        <div className="grid grid-cols-2 gap-px p-1.5 max-phone:grid-cols-1">
          {types.map(([value, label]) => { const missing = needsPostgres(value, engine); return (
            <button
              key={value}
              type="button"
              role="menuitem"
              disabled={missing}
              aria-current={kind === value || undefined}
              className="flex min-h-9 w-full items-center gap-2.5 rounded-chip px-2 py-1.5 text-left text-fg transition-colors hover:bg-hover focus-visible:bg-hover focus-visible:outline-none aria-[current=true]:bg-press disabled:cursor-not-allowed disabled:opacity-55 disabled:hover:bg-transparent"
              onClick={() => { onPick(value); close(); }}
            >
              <FieldTypeIcon type={value} />
              <span className="min-w-0 flex-1 truncate text-ui font-medium-plus">{label}</span>
              {kind === value ? <Icon name="check" size={14} className="shrink-0 text-brand" /> : missing ? <small className="shrink-0 text-caption text-faint">Needs Postgres</small> : <small className="shrink-0 font-mono text-caption text-faint">{value}</small>}
            </button>
          ); })}
        </div>
      )}
    </Popover>
  );
}

function VectorOptions({ field, onChange }) {
  return (
    <Field label="Numbers per vector" hint="How many numbers each vector holds. Send your own vectors; search finds the closest ones." className="span">
      <input type="number" min="1" max="16000" value={field.dimensions ?? ""} onChange={(e) => onChange({ ...field, dimensions: e.target.value === "" ? "" : Number(e.target.value) })} style={{ maxWidth: 180 }} />
    </Field>
  );
}

function FieldDetails({ field, onChange, schemas, depth, indexable, siblings = [], relation, onRelate, resources = [] }) {
  const t = relation ? "relation" : displayOf(field);
  const base = field.type || "string";
  return (
    <div className="field-card-body border-t border-t-line p-3.5 flex flex-col gap-3.5 bg-canvas rounded-[0_0_var(--radius-control)_var(--radius-control)]">
      <div className="form-grid grid grid-cols-2 gap-[14px_16px] [&_.span]:col-span-full max-navigation:grid-cols-1">
        {t === "relation" && (
          <>
            <Field label="Links to" hint="Each value in this column is the id of a row in that table." className="span">
              <RefSelect options={resources} value={relation?.resource} allowEmpty={false} placeholder="Choose a table" onChange={(v) => onRelate({ resource: v })} />
            </Field>
            <Field label="Relation name" hint={`Include the linked row with ?expand=${relation?.name || "name"}`} className="span">
              <input className="font-mono text-ui-sm" value={relation?.name || ""} placeholder="customer" onChange={(e) => onRelate({ name: e.target.value })} />
            </Field>
          </>
        )}
        <Field label="Description" optional className="span">
          <input value={field.description || ""} placeholder="Shown in the API docs" onChange={(e) => onChange(setKey(field, "description", e.target.value))} />
        </Field>
        {t !== "multichoice" && t !== "vector" && t !== "relation" && <Field label="Default"><DefaultInput field={field} onChange={onChange} /></Field>}
        {t === "vector" && <VectorOptions field={field} onChange={onChange} siblings={siblings} />}
        <Field label="Example" optional>
          <input value={field.example ?? ""} onChange={(e) => onChange(setKey(field, "example", e.target.value))} />
        </Field>
        {t === "choice" && (
          <Field label="Options" hint="The values people can pick. Press Enter after each one." className="span">
            <TagInput
              value={(field.enum || []).map(String)}
              placeholder="draft, published, archived"
              onChange={(values) => onChange({ ...field, enum: isNum(base) ? values.map(Number).filter((n) => !Number.isNaN(n)) : values })}
            />
          </Field>
        )}
        {t === "multichoice" && (
          <Field label="Options" hint="The values people can tick. Press Enter after each one." className="span">
            <TagInput
              value={(field.items?.enum || []).map(String)}
              placeholder="red, green, blue"
              onChange={(values) => onChange({ ...field, items: { type: "string", ...(field.items || {}), enum: values } })}
            />
          </Field>
        )}
        {isText(base) && t !== "choice" && (
          <>
            <Field label="Min length" optional><input type="number" min="0" value={field.min_length ?? ""} onChange={(e) => onChange(setKey(field, "min_length", toNumber(e.target.value)))} /></Field>
            <Field label="Max length" optional><input type="number" min="0" value={field.max_length ?? ""} onChange={(e) => onChange(setKey(field, "max_length", toNumber(e.target.value)))} /></Field>
          </>
        )}
        {base === "string" && t === "string" && (
          <Field label="Pattern" optional hint="A regular expression the value must match." className="span">
            <input className="font-mono text-ui-sm" value={field.pattern || ""} placeholder="^[a-z0-9-]+$" onChange={(e) => onChange(setKey(field, "pattern", e.target.value))} />
          </Field>
        )}
        {isNum(base) && t !== "choice" && (
          <>
            <Field label="Minimum" optional><input type="number" value={field.minimum ?? ""} onChange={(e) => onChange(setKey(field, "minimum", toNumber(e.target.value)))} /></Field>
            <Field label="Maximum" optional><input type="number" value={field.maximum ?? ""} onChange={(e) => onChange(setKey(field, "maximum", toNumber(e.target.value)))} /></Field>
          </>
        )}
        {t === "string" && (
          <Field label="Allowed values" optional hint="Restrict the values this text accepts. Leave empty to allow any value." className="span">
            <TagInput
              value={(field.enum || []).map(String)}
              placeholder="draft, published, archived"
              onChange={(values) => onChange(setKey(field, "enum", values))}
            />
          </Field>
        )}
        {(t === "integer" || t === "number") && (
          <Field label="Allowed values" optional hint="Restrict the numbers this column accepts. Leave empty to allow any." className="span">
            <TagInput
              value={(field.enum || []).map(String)}
              placeholder="1, 2, 5, 10"
              onChange={(values) => onChange(setKey(field, "enum", values.map(Number).filter((n) => !Number.isNaN(n))))}
            />
          </Field>
        )}
        {t === "ref" && (
          <Field label="Schema" className="span">
            <RefSelect options={schemas} value={field.schema} allowEmpty={false} placeholder="Choose a schema" onChange={(v) => onChange(setKey(field, "schema", v))} />
          </Field>
        )}
        {t === "array" && (
          <Field label="Item type" className="span">
            <div className="list-row flex items-center gap-2 [&_>_input]:flex-1 [&_>_input]:min-w-0 [&_>_[data-popover]]:flex-1 [&_>_[data-popover]]:min-w-0">
              <Select value={field.items?.type || "json"} onChange={(e) => onChange({ ...field, items: { ...(field.items || {}), type: e.target.value } })}>
                {FIELD_TYPES.filter(([v]) => !["array", "choice", "multichoice"].includes(v)).map(([v, label]) => <option key={v} value={v}>{label}</option>)}
              </Select>
              {field.items?.type === "ref" && (
                <RefSelect options={schemas} value={field.items?.schema} allowEmpty={false} placeholder="Schema" onChange={(v) => onChange({ ...field, items: { ...field.items, schema: v } })} />
              )}
            </div>
          </Field>
        )}
      </div>
      <div className="min-w-0 flex-wrap flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ gap: 20 }}>
        <Switch size="sm" checked={field.nullable} onChange={(v) => onChange(setKey(field, "nullable", v))} label="Nullable" />
        <Switch size="sm" checked={field.read_only} onChange={(v) => onChange(setKey(field, "read_only", v))} label="Read only" />
        {indexable && !["object", "json", "array", "ref", "vector"].includes(base) && (
          <>
            <Switch size="sm" checked={field.indexed || field.unique} disabled={!!field.unique} onChange={(v) => onChange(setKey(field, "indexed", v))} label="Indexed" />
            <Switch size="sm" checked={field.unique} onChange={(v) => onChange(setKey(field, "unique", v))} label="Unique" />
          </>
        )}
        <Switch size="sm" checked={field.write_only} onChange={(v) => onChange(setKey(field, "write_only", v))} label="Write only" />
      </div>
      {t === "object" && (
        <div className="flex flex-col gap-3 [&.sm]:gap-1.5 [&.lg]:gap-5 nested">
          <span className="eyebrow text-2xs font-bold uppercase tracking-[0.09em] text-faint">Nested fields</span>
          <FieldsEditor value={field.fields || []} onChange={(fields) => onChange({ ...field, fields })} schemas={schemas} depth={depth + 1} />
        </div>
      )}
    </div>
  );
}

export function FieldsEditor({ value = [], onChange, schemas = [], depth = 0, addLabel = "Add field", empty, indexable = false, interactive = false, links }) {
  const [open, setOpen] = useState(null);
  const [focusAt, setFocusAt] = useState(null);
  const [dragAt, setDragAt] = useState(null);
  const [overAt, setOverAt] = useState(null);
  // `links` ({ relations, resources, idTypes, apply }) is given for a table's own columns: a column then may link to another table.
  const types = typesFor(links);
  const relationAt = (field) => (links && field.name ? links.relations.findIndex((r) => (r.type || "belongs_to") === "belongs_to" && r.field === field.name) : -1);
  const kindOf = (field) => (relationAt(field) >= 0 ? "relation" : displayOf(field));
  const commit = (fields, relations) => (links && relations ? links.apply(fields, relations) : onChange(fields));
  const without = (relations, at) => (at >= 0 ? relations.filter((_, k) => k !== at) : undefined);
  const update = (i, field) => {
    const at = relationAt(value[i]);
    const renamed = at >= 0 && field.name !== value[i].name;  // the relation follows its column's name
    commit(value.map((f, j) => (j === i ? field : f)), renamed ? links.relations.map((r, k) => (k === at ? { ...r, field: field.name } : r)) : undefined);
  };
  const choose = (i, kind) => {
    const field = value[i];
    const at = relationAt(field);
    if (kind === "relation") {
      if (at >= 0) return;
      const name = field.name || "relation_id";
      commit(value.map((f, j) => (j === i ? { ...convertType(field, "ulid"), name } : f)), [...links.relations, { name: singular(name.replace(/_id$/, "")) || "relation", resource: "", field: name, type: "belongs_to" }]);
      setOpen(i);  // open its details: the table it links to is the next thing to choose
      return;
    }
    commit(value.map((f, j) => (j === i ? convertType(field, kind) : f)), without(links?.relations || [], at));
  };
  const relate = (i, change) => {
    const field = value[i];
    const at = relationAt(field);
    if (at < 0) return;
    const before = links.relations[at];
    const next = { ...before, ...change };
    let column = field;
    if (change.resource) {
      const stem = singular(change.resource);
      if (!field.name || field.name === "relation_id" || field.name === `${singular(before.resource)}_id`) { column = { ...column, name: `${stem}_id` }; next.field = column.name; }
      if (!before.name || before.name === "relation" || before.name === singular(before.resource)) next.name = stem;
      if (KEY_TYPES[links.idTypes?.[change.resource]]) column = { ...column, type: KEY_TYPES[links.idTypes[change.resource]] };  // the key type of the table it links to
    }
    commit(value.map((f, j) => (j === i ? column : f)), links.relations.map((r, k) => (k === at ? next : r)));
  };
  const remove = (i) => {
    commit(value.filter((_, j) => j !== i), without(links?.relations || [], relationAt(value[i])));
    setOpen(null);
  };
  const pillsOf = (field) => {
    const at = relationAt(field);
    return [...(at >= 0 ? [`links to ${links.relations[at].resource || "…"}`] : []), ...flagsOf(field)];
  };
  const move = (i, by) => {
    const next = [...value];
    [next[i], next[i + by]] = [next[i + by], next[i]];
    onChange(next);
    if (open === i) setOpen(i + by);
  };
  const add = () => {
    onChange([...value, { name: "", type: "string" }]);
    setOpen(null);
    setFocusAt(value.length);
  };
  const reorder = (from, to) => {
    if (from === null || from === to) return;
    const next = [...value];
    const [moved] = next.splice(from, 1);
    next.splice(to, 0, moved);
    onChange(next);
    setOpen(null);
  };
  const counts = value.reduce((acc, f) => (f.name ? { ...acc, [f.name]: (acc[f.name] || 0) + 1 } : acc), {});
  const duplicated = (f) => !!f.name && counts[f.name] > 1;
  return (
    <div className="list-rows flex flex-col gap-2">
      {value.length === 0 && empty && <div className="text-xs font-book text-muted leading-[1.45]">{empty}</div>}
      {value.map((field, i) => {
        const type = TYPE[kindOf(field)] || TYPE.string;
        const isOpen = open === i;
        const bad = !!field.name && (duplicated(field) || !/^[A-Za-z_][A-Za-z0-9_]*$/.test(field.name));
        const nameInput = (
          <input
            className={`font-mono text-ui-sm ${bad ? "invalid" : ""}`}
            value={field.name}
            placeholder="field_name"
            autoFocus={interactive ? i === focusAt : (!field.name && i === value.length - 1)}
            onChange={(e) => update(i, { ...field, name: e.target.value })}
            onKeyDown={interactive ? (e) => {
              if (e.key === "Enter") { e.preventDefault(); add(); }
              else if (e.key === "Escape") setOpen(null);
            } : undefined}
          />
        );
        return (
          <div
            key={i}
            className={`field-card border border-line rounded-sm bg-surface [&.open]:border-line-strong [&.open]:shadow-none [&_.nested]:pl-3 [&_.nested]:border-l-2 [&_.nested]:border-l-line [&.dragging]:opacity-45 [&.drop-here]:border-brand [&.drop-here]:shadow-[inset_0_2px_0_var(--color-brand)] ${isOpen ? "open" : ""} ${dragAt === i ? "dragging" : ""} ${dragAt !== null && overAt === i && dragAt !== i ? "drop-here" : ""}`}
            onDragOver={interactive ? (e) => { e.preventDefault(); if (overAt !== i) setOverAt(i); } : undefined}
            onDrop={interactive ? (e) => { e.preventDefault(); setOverAt(null); setDragAt(null); reorder(dragAt, i); } : undefined}
          >
            {interactive ? (
              <div className="field-card-row grid-cols-[22px_220px_142px_minmax(0,1fr)_64px]! max-tablet:grid-cols-[22px_minmax(0,1fr)_132px_64px]! max-compact:grid-cols-[22px_minmax(0,1fr)_64px]! [&>:last-child]:justify-self-end grid gap-2 items-center p-[8px_8px_8px_10px] [&_input]:p-[7px_10px] [&_[data-popover]]:p-[7px_10px] [&_[data-popover]]:pr-[40px]">
                <button
                  type="button"
                  className="drag-handle flex-none w-[22px] h-[30px] p-0 border-0 rounded-sm bg-none text-faint cursor-grab grid place-items-center [&:hover]:text-fg [&:hover]:bg-sunken [&:active]:cursor-grabbing [&_.icon]:w-[15px] [&_.icon]:h-[15px]"
                  aria-label={`Reorder column ${field.name || i + 1}`}
                  title="Drag to reorder, or use the arrow keys"
                  draggable
                  onDragStart={(e) => { setDragAt(i); e.dataTransfer.effectAllowed = "move"; }}
                  onDragEnd={() => { setDragAt(null); setOverAt(null); }}
                  onKeyDown={(e) => {
                    if (e.key === "ArrowUp") { e.preventDefault(); move(i, -1); }
                    else if (e.key === "ArrowDown") { e.preventDefault(); move(i, 1); }
                  }}
                >
                  <Icon name="chevronsUpDown" />
                </button>
                <div className="flex min-w-0 items-center gap-2 [&_input]:w-full [&_input]:min-w-0">
                  <FieldTypeIcon type={type[0]} />
                  {nameInput}
                </div>
                <TypePicker kind={kindOf(field)} types={types} onPick={(kind) => choose(i, kind)} />
                <div className="max-tablet:col-[2/-1] max-tablet:min-h-5 max-compact:[grid-area:3/2/auto/-1] flex flex-wrap items-center gap-[5px] min-w-0">
                  <button
                    type="button"
                    className={`flag-pill p-[2px_7px] border border-line rounded-full bg-sunken text-muted text-2xs font-semibold whitespace-nowrap [&.toggle]:border-dashed [&.toggle]:bg-none [&.toggle]:text-faint [&.toggle]:font-inherit [&.toggle]:text-2xs [&.toggle]:font-semibold [&.toggle]:cursor-pointer [&.toggle:hover]:border-line-strong [&.toggle:hover]:text-fg [&.toggle.on]:border-solid [&.toggle.on]:border-brand [&.toggle.on]:bg-brand-soft [&.toggle.on]:text-brand-fg toggle ${field.required ? "on" : ""}`}
                    aria-pressed={!!field.required}
                    title="Reject rows that omit this column"
                    onClick={() => update(i, setKey(field, "required", !field.required))}
                  >
                    Required
                  </button>
                  {pillsOf(field).map((flag) => <span key={flag} className="flag-pill p-[2px_7px] border border-line rounded-full bg-sunken text-muted text-2xs font-semibold whitespace-nowrap [&.toggle]:border-dashed [&.toggle]:bg-none [&.toggle]:text-faint [&.toggle]:font-inherit [&.toggle]:text-2xs [&.toggle]:font-semibold [&.toggle]:cursor-pointer [&.toggle:hover]:border-line-strong [&.toggle:hover]:text-fg [&.toggle.on]:border-solid [&.toggle.on]:border-brand [&.toggle.on]:bg-brand-soft [&.toggle.on]:text-brand-fg">{flag}</span>)}
                </div>
                <div className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ gap: 0 }}>
                  <IconButton icon={isOpen ? "chevronUp" : "settings"} label={isOpen ? "Collapse" : "More options"} onClick={() => setOpen(isOpen ? null : i)} />
                  <IconButton icon="trash" label="Remove field" onClick={() => remove(i)} />
                </div>
              </div>
            ) : (
              <div className="field-card-row grid grid-cols-[22px_minmax(0,_1.3fr)_minmax(0,_1fr)_auto_auto] gap-2 items-center p-[8px_8px_8px_10px] [&_input]:p-[7px_10px] [&_[data-popover]]:p-[7px_10px] [&_[data-popover]]:pr-[40px] max-navigation:grid-cols-[22px_1fr_1fr_auto_auto]">
                <div className="reorder flex flex-col [&_button]:border-0 [&_button]:bg-none [&_button]:text-faint [&_button]:p-0 [&_button]:h-3 [&_button]:cursor-pointer [&_button]:grid [&_button]:place-items-center [&_button:hover]:text-fg [&_button:disabled]:opacity-[0.3] [&_button:disabled]:cursor-default [&_.icon]:w-3.5 [&_.icon]:h-3.5">
                  <button type="button" aria-label="Move up" disabled={i === 0} onClick={() => move(i, -1)}><Icon name="chevronUp" /></button>
                  <button type="button" aria-label="Move down" disabled={i === value.length - 1} onClick={() => move(i, 1)}><Icon name="chevronDown" /></button>
                </div>
                <div className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ gap: 8 }}>
                  <FieldTypeIcon type={type[0]} />
                  {nameInput}
                </div>
                <Select value={kindOf(field)} onChange={(e) => choose(i, e.target.value)}>
                  {types.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
                </Select>
                <label className="cursor-pointer [&_input]:size-3.5 [&_input]:accent-brand [label&]:flex [label&]:items-center [label&]:gap-2 [label&]:text-fg [label&]:text-ui" style={{ fontSize: 12.5, fontWeight: 600 }}>
                  <input type="checkbox" checked={!!field.required} onChange={(e) => update(i, setKey(field, "required", e.target.checked))} />
                  Required
                </label>
                <div className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5" style={{ gap: 0 }}>
                  <IconButton icon={isOpen ? "chevronUp" : "settings"} label={isOpen ? "Collapse" : "More options"} onClick={() => setOpen(isOpen ? null : i)} />
                  <IconButton icon="trash" label="Remove field" onClick={() => remove(i)} />
                </div>
              </div>
            )}
            {interactive && duplicated(field) && <div className="field-warn p-[0_12px_10px_34px] text-danger text-xs">“{field.name}” is used by more than one column.</div>}
            {isOpen && <FieldDetails field={field} schemas={schemas} depth={depth} indexable={indexable} siblings={value} onChange={(f) => update(i, f)} relation={links?.relations[relationAt(field)]} onRelate={(change) => relate(i, change)} resources={links?.resources} />}
          </div>
        );
      })}
      <button type="button" className="add-row border-[1.5px] border-line-strong border-dashed bg-none rounded-sm p-2.5 text-muted font-inherit font-semibold text-ui cursor-pointer flex items-center justify-center gap-1.5 [&:hover]:border-brand [&:hover]:text-brand-fg [&:hover]:bg-brand-soft [&_.icon]:w-4 [&_.icon]:h-4" onClick={add}><Icon name="plus" />{addLabel}</button>
    </div>
  );
}
