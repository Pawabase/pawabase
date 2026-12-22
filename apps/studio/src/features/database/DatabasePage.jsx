import { router } from "@/app/core/nav";
import { useState } from "react";
import Layout from "@/app/shell/Layout";
import { useDataSubnav } from "@/app/shell/DataNav";
import SqlEditor from "@/features/sql/SqlEditor";
import { Badge, badgeVariants, Button, Card, formatCell, Loading, PageHead, Table, truncate } from "@/shared/components/ui";
import { envPath, useApi } from "@/app/core/api";

/** The SQL page of Data: run queries against the environment's database, with a builder for people who would rather click. */
export default function Database({ env }) {
  const base = envPath(env, "/database");
  const overview = useApi(base);
  const { subnav } = useDataSubnav(env, "database");
  return (
    <Layout title="SQL" subnav={subnav} full>
      <PageHead
        title="SQL"
        description="Query and change your data. Tables are created and changed in Tables."
      />
      <Loading state={overview}>
        {(data) => <SqlEditor key={env} env={env} base={base} tables={(data.tables || []).filter((table) => !table.schema || table.schema === (data.schema || "public"))} dialect={data.dialect} />}
      </Loading>
    </Layout>
  );
}

const PAGE = 50;

function cell(value) {
  if (value === null || value === undefined || value === "") return <span className="text-faint">—</span>;
  if (typeof value === "boolean") return value ? "yes" : "no";
  if (typeof value === "object") { const text = JSON.stringify(value); return <code title={text}>{truncate(text, 80)}</code>; }
  const text = String(value);
  return <span title={text.length > 40 ? text : undefined}>{text}</span>;
}

export function TableView({ base, table }) {
  const [offset, setOffset] = useState(0);
  const info = useApi(`${base}/tables/${table}`);
  const rows = useApi(`${base}/tables/${table}/rows`, { params: { limit: PAGE, offset } });
  const total = info.data?.rows;
  const count = rows.data?.data?.length || 0;
  return (
    <section className="rounded-card border border-line-strong bg-surface p-4 bg-[color-mix(in_srgb,_var(--color-surface)_58%,_var(--color-canvas))] rounded-md p-4 [&.flush]:p-0 [&.flush]:overflow-hidden [&.sunken]:bg-raised [a&]:transition-[background_0.12s,_border-color_0.12s] [a&:hover]:transform-[none]! [a&:hover]:shadow-none border border-line shadow-none [a&:hover]:bg-hover [a&:hover]:border-line-strong [&.flush_tr:last-child_td]:border-b-0 [&.dimmed]:opacity-70 [&.dimmed:hover]:opacity-100 p-0">
      <div className="db-head flex items-center justify-between gap-3 p-[14px_20px] flex-wrap [&_h2]:m-0 [&_h2]:text-title [&_h2]:font-mono [&_h2]:wrap-anywhere [&_.sub]:text-ui-sm [&_.sub]:text-muted [&_.sub]:mt-0.5">
        <div>
          <h2>{table}</h2>
          <div className="sub">{total !== undefined ? `${total.toLocaleString()} row${total === 1 ? "" : "s"}` : "…"}{info.data?.columns ? ` · ${info.data.columns.length} columns` : ""}</div>
        </div>
        <div className="db-pager flex items-center gap-3 text-ui-sm text-muted justify-between min-h-12 p-[0_var(--spacing-gutter)] border-t border-t-line">
          <span>{count ? `${offset + 1}–${offset + count}${total !== undefined ? ` of ${total.toLocaleString()}` : ""}` : "no rows"}</span>
          <Button size="sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Prev</Button>
          <Button size="sm" disabled={count < PAGE || (total !== undefined && offset + count >= total)} onClick={() => setOffset(offset + PAGE)}>Next</Button>
        </div>
      </div>
      {info.data?.columns && (
        <div className="db-cols flex gap-1.5 p-[10px_20px] border-t border-t-line overflow-x-auto [scrollbar-width:thin] [&_.badge]:shrink-0 [&_.badge]:font-mono [&_.badge]:font-medium [&_.badge_b]:font-bold [&_.badge_b]:text-fg [&_.badge_b]:mr-[3px]">
          {info.data.columns.map((c) => <span key={c.name} className={badgeVariants({ tone: "neutral" })} title={JSON.stringify(c)}><b>{c.name}</b>{c.type}{c.primary_key ? " · key" : ""}</span>)}
        </div>
      )}
      <Loading state={rows} empty="The table is empty.">
        {(data) => {
          const cols = Object.keys(data.data[0] || {});
          return (
            <div className="db-grid max-h-[68vh] overflow-auto border-t border-t-line [&_table]:w-[max-content] [&_table]:min-w-[100%] [&_th]:sticky [&_th]:top-0 [&_th]:z-[1] [&_th]:bg-surface [&_th]:whitespace-nowrap [&_th]:shadow-none [&_th]:p-[9px_16px] [&_td]:p-[9px_16px] [&_td]:max-w-[320px] [&_td]:overflow-hidden [&_td]:text-ellipsis [&_td]:whitespace-nowrap [&_td]:text-ui [&_td_code]:text-xs">
              <table>
                <thead><tr>{cols.map((c) => <th key={c}>{c}</th>)}</tr></thead>
                <tbody>{data.data.map((r, i) => <tr key={r.id ?? i}>{cols.map((c) => <td key={c} className={typeof r[c] === "number" ? "text-right tabular-nums" : undefined}>{cell(r[c])}</td>)}</tr>)}</tbody>
              </table>
            </div>
          );
        }}
      </Loading>
    </section>
  );
}
