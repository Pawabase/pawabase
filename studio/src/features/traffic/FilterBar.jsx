import { useEffect, useMemo, useState } from "react";
import { Icon } from "@/shared/components/icons";
import { Button, Select } from "@/shared/components/ui";
import { build, parse } from "@/features/traffic/filters";

const NAMES = { route: "Route", ip: "Address", key: "Key", country: "Country", agent: "Client", request_id: "Request", role: "Role", user: "User", action: "Action", status: "Status", method: "Method", duration: "Took", origin: "Service time", in: "Data received", out: "Data sent" };
const MEASURES = { duration: "time", origin: "time", in: "size", out: "size" };
const OPS = { ">": "more than ", ">=": "at least ", "<": "less than ", "<=": "at most " };
/** A number in the unit that reads best: 1500 ms as 1.5 s, 2097152 bytes as 2 MB. */
function measured(field, value) {
  const found = /^(>=|<=|>|<)?(-?\d+(?:\.\d+)?)$/.exec(value);
  if (!found || !MEASURES[field]) return value;
  const [, op = "", raw] = found, n = Number(raw);
  const text = MEASURES[field] === "time" ? (n >= 60000 ? `${+(n / 60000).toFixed(2)} min` : n >= 1000 ? `${+(n / 1000).toFixed(2)} s` : `${n} ms`) : (n >= 1048576 ? `${+(n / 1048576).toFixed(2)} MB` : n >= 1024 ? `${+(n / 1024).toFixed(1)} KB` : `${n} bytes`);
  return `${OPS[op] || ""}${text}`;
}
const shown = (tag) => { const [field, ...rest] = tag.replace(/^-/, "").split(":"); return `${tag.startsWith("-") ? "Not " : ""}${NAMES[field] || field}: ${measured(field, rest.join(":").replaceAll('"', ""))}`; };

/**
 * One line of filters: a search box, a menu for each thing worth narrowing by, and the page's own controls on the right. *menus* is ``[[field, "Any status", [[value, label]]]]``.
 * Anything else the search holds (a country picked on the map, a route) shows as a tag that can be taken off.
 */
export default function FilterBar({ value, onChange, menus, placeholder, before, children }) {
  const fields = useMemo(() => menus.map(([field]) => field), [menus]);
  const now = parse(value, fields);
  const [words, setWords] = useState(now.words);
  useEffect(() => setWords(now.words), [now.words]);
  const change = (next) => onChange(build({ ...now, words, ...next }));
  // typing searches by itself a moment after the last key; Enter does not wait
  useEffect(() => {
    if (words.trim() === now.words.trim()) return undefined;
    const timer = setTimeout(() => onChange(build({ ...now, words })), 450);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [words]);
  return (
    <div className="flex flex-col gap-2">
      <form className="flex flex-wrap items-center gap-2" onSubmit={(e) => { e.preventDefault(); change({}); }}>
        <label className="flex h-control w-[min(340px,100%)] items-center gap-2 rounded-control border border-field-line bg-field px-2.5 text-faint focus-within:border-brand focus-within:ring-3 focus-within:ring-brand/15 [&_input]:h-full [&_input]:min-h-0 [&_input]:min-w-0 [&_input]:flex-1 [&_input]:border-0 [&_input]:bg-transparent [&_input]:p-0 [&_input]:text-ui [&_input]:shadow-none [&_input:focus]:ring-0 [&_input:focus]:shadow-none">
          <Icon name="search" size={14} />
          <input value={words} onChange={(e) => { setWords(e.target.value); if (!e.target.value) change({ words: "" }); }} placeholder={placeholder} spellCheck={false} aria-label="Search" />
        </label>
        {before}
        {menus.map(([field, any, options]) => {
          const picked = now.menus[field] || "";
          const all = picked && !options.some(([v]) => v === picked) ? [...options, [picked, picked]] : options;
          return (
            <div key={field} className="w-[150px]">
              <Select aria-label={any} value={picked} onChange={(e) => change({ menus: { ...now.menus, [field]: e.target.value } })}>
                <option value="">{any}</option>{all.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
              </Select>
            </div>
          );
        })}
        <span className="min-w-0 flex-1" />
        {children}
      </form>
      {now.tags.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          {now.tags.map((tag) => <Button key={tag} size="sm" type="button" title="Remove this filter" onClick={() => change({ tags: now.tags.filter((t) => t !== tag) })}>{shown(tag)} ×</Button>)}
        </div>
      )}
    </div>
  );
}
