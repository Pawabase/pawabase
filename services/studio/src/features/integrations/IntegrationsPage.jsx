import { useMemo, useState } from "react";
import { Link } from "@/app/core/nav";
import Layout, { envHref } from "@/app/shell/Layout";
import { Icon } from "@/shared/components/icons";
import { Badge, EmptyState, Loading, PageHead, Segmented } from "@/shared/components/ui";
import { logoUrl } from "@/shared/components/ProviderLogo";
import { envPath, useApi } from "@/app/core/api";
import Bachs from "@/features/integrations/Bachs";
import Sendly from "@/features/integrations/Sendly";

/** An integration's own page, by its key. One entry per integration; the grid below reads the server's catalogue. */
const DETAIL = { bachs: Bachs, sendly: Sendly };

const CATEGORY = { payments: "Payments", messaging: "Messaging" };
const categoryOf = (key) => CATEGORY[key] || `${key.charAt(0).toUpperCase()}${key.slice(1)}`;

/** Where an integration stands here, in a word. */
function State({ item }) {
  if (!item.installed) return <Badge>Not installed</Badge>;
  if (!item.connected) return <Badge tone="warn" dot>Needs a key</Badge>;
  return <Badge tone={item.mode === "live" ? "warn" : "ok"} dot>{item.mode === "live" ? "Live" : "Sandbox"}</Badge>;
}

/** One integration as a tile: the flat tray with its details on the raised panel, like every card in Studio. The whole tile opens it. */
function Tile({ env, item }) {
  const logo = logoUrl(item.key);
  return (
    <Link
      href={envHref(env, "integrations", item.key)}
      className="group flex min-w-0 flex-col rounded-xl border border-edge bg-surface p-1.5 text-fg no-underline transition-colors hover:border-line-strong focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
    >
      <div className="flex flex-1 flex-col gap-4 rounded-lg bg-panel p-5 shadow-panel">
        <div className="flex items-start justify-between gap-3">
          <span aria-hidden="true" className="grid size-16 shrink-0 place-items-center overflow-hidden rounded-xl border border-line-strong bg-sunken transition-transform duration-300 group-hover:scale-[1.04]">
            {logo ? <img src={logo} alt="" width={64} height={64} className="block size-full object-cover" /> : <Icon name="link" size={26} />}
          </span>
          <State item={item} />
        </div>
        <div className="flex min-w-0 flex-col gap-1">
          <h3 className="m-0 text-title leading-snug font-semibold tracking-[-0.015em]">{item.name}</h3>
          <span className="text-caption font-medium text-faint">{categoryOf(item.category)}</span>
        </div>
        <p className="m-0 text-ui leading-relaxed text-muted">{item.summary}</p>
        {item.tags?.length > 0 && (
          <ul className="m-0 mt-auto flex list-none flex-wrap gap-1.5 p-0">
            {item.tags.map((tag) => <li key={tag} className="rounded-full border border-line px-2.5 py-0.5 text-caption leading-[18px] text-muted">{tag}</li>)}
          </ul>
        )}
      </div>
      <div className="flex items-center justify-between gap-3 px-3.5 pt-2.5 pb-2 text-ui-sm">
        <span className="text-faint">{item.installed ? "Installed" : "Not set up yet"}</span>
        <span className="inline-flex items-center gap-1 font-medium text-fg">
          {item.installed ? "Manage" : "Set up"}
          <Icon name="chevronRight" size={14} className="transition-transform duration-200 group-hover:translate-x-0.5" />
        </span>
      </div>
    </Link>
  );
}

function List({ env }) {
  const list = useApi(envPath(env, "/integrations"));
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState("all");
  const items = list.data?.data || [];
  const kinds = useMemo(() => [...new Set(items.map((i) => i.category))], [items]);
  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return items.filter((i) => (kind === "all" || i.category === kind) && (!q || `${i.name} ${i.summary} ${categoryOf(i.category)} ${(i.tags || []).join(" ")}`.toLowerCase().includes(q)));
  }, [items, query, kind]);
  const filtering = items.length >= 4;
  return (
    <Layout title="Integrations">
      <PageHead title="Integrations" description="Connect a service once and use it without writing the code. Everything an integration adds is an ordinary table, flow or route you can read and change." />
      <div className="mx-auto flex w-full max-w-[1100px] flex-col gap-4 pb-6">
        {filtering && (
          <div className="flex flex-wrap items-center gap-3">
            <div className="relative flex max-w-80 flex-[1_1_240px] items-center [&>svg]:pointer-events-none [&>svg]:absolute [&>svg]:left-2.5 [&>svg]:text-faint [&_input]:pl-8">
              <Icon name="search" size={14} />
              <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search integrations" aria-label="Search integrations" />
            </div>
            {kinds.length > 1 && <Segmented options={[["all", "All"], ...kinds.map((k) => [k, categoryOf(k)])]} value={kind} onChange={setKind} />}
          </div>
        )}
        <Loading state={list}>
          {() => shown.length === 0 ? (
            <EmptyState icon="link" title="No integration matches">{query || kind !== "all" ? "Nothing matches that." : "There are none to connect yet."}</EmptyState>
          ) : (
            <ul className="m-0 grid list-none grid-cols-1 gap-4 p-0 md:grid-cols-2 xl:grid-cols-3">
              {shown.map((item) => <li key={item.key} className="flex min-w-0 [&>a]:w-full"><Tile env={env} item={item} /></li>)}
            </ul>
          )}
        </Loading>
      </div>
    </Layout>
  );
}

export default function Integrations({ env, integration }) {
  if (!integration) return <List env={env} />;
  const Page = DETAIL[integration];
  if (Page) return <Page env={env} />;
  return (
    <Layout title="Integrations" crumbs={[<a key="i" href={envHref(env, "integrations")}>integrations</a>, integration]}>
      <PageHead title="Integration not found" description={`There is no integration called “${integration}”.`} />
      <EmptyState icon="link" title="No such integration"><a className="underline" href={envHref(env, "integrations")}>See the integrations you can connect</a></EmptyState>
    </Layout>
  );
}
