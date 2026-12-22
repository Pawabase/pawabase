import { useEffect, useState } from "react";
import { dataNavigation } from "@/app/core/dataNavigation";
import { envHref } from "@/app/shell/Layout";
import { envPath, useApi } from "@/app/core/api";
import { Icon } from "@/shared/components/icons";
import { Popover } from "@/shared/components/ui";

// Pawabase keeps rollback data in parked/internal tables. They are not user
// tables and must not be offered as importable resources in Studio.
const INTERNAL_TABLE_PREFIXES = ["pb_", "perm_", "_pbm_", "sqlite_", "aerich", "tortoise"];
const isInternalTable = (table) => INTERNAL_TABLE_PREFIXES.some((prefix) => table.startsWith(prefix));

function useLocationSearch() {
  const [search, setSearch] = useState(() => (typeof window === "undefined" ? "" : window.location.search));
  useEffect(() => {
    const sync = () => setSearch(window.location.search);
    window.addEventListener("locationchange", sync);
    window.addEventListener("popstate", sync);
    return () => {
      window.removeEventListener("locationchange", sync);
      window.removeEventListener("popstate", sync);
    };
  }, []);
  return search;
}

/** Put the schema on the address so the sidebar and the table editor stay on the same one. */
export function chooseSchema(name, own) {
  const url = new URL(window.location.href);
  if (!name || name === own) url.searchParams.delete("schema");
  else url.searchParams.set("schema", name);
  url.searchParams.delete("table");
  window.history.replaceState({}, "", `${url.pathname}${url.search}`);
  window.dispatchEvent(new Event("locationchange"));
}

// A link to the Tables page focused on one table.
export function tablesHref(env, table, schema, own) {
  const base = envHref(env, "tables");
  const params = new URLSearchParams();
  params.set("table", table);
  if (schema && own && schema !== own) params.set("schema", schema);
  return `${base}?${params}`;
}

/** Query string for a table that is not in the schema Pawabase manages. */
export function schemaParams(schema, own) {
  if (!schema || !own || schema === own) return undefined;
  return { schema };
}

/** Every schema in the database, and the tables of the one that is selected. Locked schemas can be read, not changed. */
export function useDataSubnav(env, active) {
  const overview = useApi(env ? envPath(env, "/database") : null);
  const search = useLocationSearch();
  const asked = new URLSearchParams(search).get("schema") || "";
  const schemas = overview.data?.schemas || [];
  const own = overview.data?.schema || "public";
  const selected = schemas.some((item) => item.name === asked) ? asked : own;
  const current = schemas.find((item) => item.name === selected);
  const locked = Boolean(current?.locked);
  const tables = (overview.data?.tables || []).filter((table) => {
    if (table.schema && table.schema !== selected) return false;
    if (!locked && isInternalTable(table.name)) return false;
    return true;
  });
  return {
    subnav: dataNavigation(env, active),
    tables,
    schemas,
    schema: selected,
    own,
    locked,
    loading: overview.loading,
    reload: overview.reload,
  };
}

/** The schema list. A lock sits beside every schema that cannot be changed. */
export function SchemaPicker({ schemas, value, own, onChange }) {
  if (schemas.length < 2) return null;
  const current = schemas.find((item) => item.name === value);
  return (
    <Popover
      label="Schema"
      width={220}
      trigger={(props) => (
        <button type="button" className="flex h-8 w-full items-center gap-2 rounded-control border border-line bg-surface px-2.5 text-left text-ui-sm text-fg hover:bg-hover" {...props}>
          <span className="min-w-0 flex-1 truncate font-mono">{value}</span>
          {current?.locked && <Icon name="lock" size={13} className="shrink-0 text-faint" />}
          <Icon name="chevronDown" size={13} className="shrink-0 text-faint" />
        </button>
      )}
    >
      {({ close }) => (
        <div className="flex flex-col gap-px p-1" role="listbox" aria-label="Schemas">
          {schemas.map((item) => (
            <button
              key={item.name}
              type="button"
              role="option"
              aria-selected={item.name === value}
              className={`flex w-full items-center gap-2 rounded-control border-0 px-2.5 py-2 text-left text-ui-sm hover:bg-hover ${item.name === value ? "bg-press" : "bg-transparent"}`}
              onClick={() => { close(false); onChange(item.name, own); }}
            >
              <span className="min-w-0 flex-1 truncate font-mono">{item.name}</span>
              {item.locked && <Icon name="lock" size={13} className="shrink-0 text-faint" title="Read only" />}
            </button>
          ))}
        </div>
      )}
    </Popover>
  );
}
