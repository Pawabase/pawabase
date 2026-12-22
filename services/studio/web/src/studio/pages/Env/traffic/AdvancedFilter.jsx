import { useState } from "react";
import { Icon } from "../../../components/icons";
import { Button, Input, Popover, Select } from "../../../components/ui";

const FIELDS = [
  ["path", "Path", "text"], ["route", "Route", "text"], ["method", "Method", "text"], ["status", "Status", "number"], ["service", "Service", "text"], ["message", "Message", "text"],
  ["level", "Level", "text"], ["action", "Action", "text"], ["user", "User", "text"], ["role", "Role", "text"], ["key", "Key", "text"], ["ip", "Address", "text"], ["country", "Country", "text"],
  ["agent", "Client", "text"], ["request_id", "Request", "text"], ["duration", "Took", "number"], ["origin", "Service time", "number"], ["in", "Data received", "number"], ["out", "Data sent", "number"],
];
const TEXT_OPS = [["is", "is"], ["not", "is not"], ["any", "is any of"], ["none", "is none of"], ["contains", "contains"], ["omits", "does not contain"], ["starts", "starts with"], ["ends", "ends with"]];
const NUMBER_OPS = [["is", "is"], ["not", "is not"], [">", "is more than"], [">=", "is at least"], ["<", "is less than"], ["<=", "is at most"]];
/** Fields measured in something: the units to pick from (the first is the default) and how many of the search's own unit (ms, bytes) each is. */
const UNITS = {
  duration: [["ms", 1], ["seconds", 1000], ["minutes", 60000]],
  origin: [["ms", 1], ["seconds", 1000], ["minutes", 60000]],
  in: [["bytes", 1], ["KB", 1024], ["MB", 1048576]],
  out: [["bytes", 1], ["KB", 1024], ["MB", 1048576]],
};
const q = (v) => (/\s/.test(v) ? `"${v}"` : v);

/** The search terms an operator and a value stand for. ``-`` in front excludes. */
export function terms(field, op, raw, unit) {
  let value = raw.trim();
  if (!value) return [];
  const scale = (UNITS[field] || []).find(([name]) => name === unit)?.[1];
  if (scale && scale !== 1 && Number.isFinite(Number(value))) value = String(Number(value) * scale);
  const list = value.split(",").map((v) => v.trim()).filter(Boolean);
  switch (op) {
    case "is": return [`${field}:${q(value)}`];
    case "not": return [`-${field}:${q(value)}`];
    case "any": return [`${field}:${list.join(",")}`];
    case "none": return list.map((v) => `-${field}:${q(v)}`);
    case "contains": return [`${field}:${q(`*${value}*`)}`];
    case "omits": return [`-${field}:${q(`*${value}*`)}`];
    case "starts": return [`${field}:${q(`${value}*`)}`];
    case "ends": return [`${field}:${q(`*${value}`)}`];
    default: return [`${field}:${op}${value}`];
  }
}

function Panel({ onAdd, close }) {
  const [field, setField] = useState("path");
  const [op, setOp] = useState("is");
  const [value, setValue] = useState("");
  const [unit, setUnit] = useState("");
  const units = UNITS[field];
  const kind = FIELDS.find(([k]) => k === field)[2];
  const ops = kind === "number" ? NUMBER_OPS : TEXT_OPS;
  // the form sits inside the filter bar's own form (a portal still bubbles events): the bar must not also submit
  const add = (e) => { e.preventDefault(); e.stopPropagation(); const next = terms(field, op, value, unit || units?.[0][0]); if (next.length) { onAdd(next); close(); } };
  const hint = op === "any" || op === "none" ? "Separate values with commas" : kind === "number" ? "A number" : "A value";
  return (
    <form className="flex w-[320px] flex-col gap-2 p-3" onSubmit={add}>
      <Select aria-label="Field" value={field} onChange={(e) => { setField(e.target.value); setOp("is"); setUnit(""); }}>{FIELDS.map(([k, label]) => <option key={k} value={k}>{label}</option>)}</Select>
      <Select aria-label="Condition" value={op} onChange={(e) => setOp(e.target.value)}>{ops.map(([k, label]) => <option key={k} value={k}>{label}</option>)}</Select>
      <div className="flex gap-2">
        <Input value={value} onChange={(e) => setValue(e.target.value)} placeholder={hint} aria-label="Value" autoFocus spellCheck={false} />
        {units && <div className="w-[120px] shrink-0"><Select aria-label="Unit" value={unit || units[0][0]} onChange={(e) => setUnit(e.target.value)}>{units.map(([name]) => <option key={name} value={name}>{name}</option>)}</Select></div>}
      </div>
      <Button type="submit" disabled={!value.trim()}>Add filter</Button>
    </form>
  );
}

/** Adds a condition to the search: any field, with "is not", "is none of", "contains", and number comparisons. */
export default function AdvancedFilter({ onAdd }) {
  return (
    <Popover label="Add a filter" width={344} align="start" trigger={(props) => <Button {...props}><Icon name="plus" size={14} />Filter</Button>}>
      {({ close }) => <Panel onAdd={onAdd} close={close} />}
    </Popover>
  );
}
