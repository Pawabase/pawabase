import { useQuery } from "@tanstack/react-query";
import { Link, type LinkProps } from "@tanstack/react-router";
import type { ReactNode } from "react";
import { overview } from "@/api/project";
import { bytes, count, took, plural } from "@/lib/format";
import { useConnection } from "@/lib/connection";
import { connectSnippets } from "@/lib/snippets";
import { Bars } from "@/ui/chart";
import { Card, Copyable, ErrorNote, Field, Loading, Page, Snippets } from "@/ui";

export default function Overview() {
  const { data, error, refetch } = useQuery(overview);
  const { url, key } = useConnection();
  if (error && !data) return <Page title="Overview"><ErrorNote error={error} retry={() => void refetch()} /></Page>;
  if (!data) return <Page title="Overview"><Loading /></Page>;
  const all = data.requests.reduce((sum, minute) => sum + minute.count, 0);
  const bad = data.requests.reduce((sum, minute) => sum + minute.errors, 0);
  const slow = all ? data.requests.reduce((sum, minute) => sum + minute.ms * minute.count, 0) / all : null;
  return (
    <Page title="Overview">
      <Card title="Requests in the last hour" actions={<span className="flex gap-4 text-ui text-faint tabular-nums"><span>{count(all)} in all</span>{bad > 0 && <span className="text-danger">{count(bad)} failed</span>}<span>{took(slow)} on average</span></span>}>
        <Bars unit="requests" data={data.requests.map((minute) => ({ at: minute.minute, total: minute.count, bad: minute.errors, note: minute.count ? took(minute.ms) : undefined }))} />
      </Card>
      <div className="grid shrink-0 grid-cols-2 gap-px overflow-hidden rounded-card border border-line bg-line lg:grid-cols-4">
        <Figure to="/users" label="Users" value={count(data.users)} />
        <Figure to="/tables" label="Database" value={bytes(data.database.bytes)} note={plural(data.database.tables, "table")} />
        <Figure to="/files" label="Files" value={bytes(data.files.bytes)} note={plural(data.files.count, "file")} />
        <Figure to="/jobs" label="Jobs" value={count(data.jobs.waiting + data.jobs.running)} note={data.jobs.failed_today ? <span className="text-danger">{count(data.jobs.failed_today)} failed today</span> : "waiting or running"} />
      </div>
      <Card title="Connect your app">
        <div className="grid gap-4 md:grid-cols-2">
          <Field label="Address"><Copyable text={url} /></Field>
          <Field label="Publishable key">{key ? <Copyable text={key} /> : <Link to="/settings" search={{ tab: "keys" } as never} className="text-ui underline underline-offset-4">Make a key</Link>}</Field>
        </div>
        <Snippets items={connectSnippets(url, key ?? "YOUR_KEY")} />
      </Card>
    </Page>
  );
}
function Figure({ to, label, value, note }: { to: LinkProps["to"]; label: string; value: string; note?: ReactNode }) {
  return <Link to={to} className="flex flex-col gap-0.5 bg-canvas px-4 py-3.5 hover:bg-chrome"><span className="text-ui text-faint">{label}</span><span className="text-display leading-tight font-semibold tabular-nums">{value}</span><span className="text-xs text-faint">{note ?? " "}</span></Link>;
}
