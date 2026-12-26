import { useState } from "react";
import { Badge, Button, Card, CodeBlock, Empty, ErrorNote, Segmented, Skeleton, when } from "@/shared/components/ui";
import { useApi } from "@/app/core/api";
import { ACCESS } from "@/features/functions/access";
import { wordsOf } from "@/features/functions/Triggers";
import { causeOf } from "@/features/runs/Runs";
import { Facts, Timeline } from "@/features/runs/parts";

const DAYS = [["24", "24 hours"], ["168", "7 days"]];

/** How an app calls it, with what it has to send to be let in. */
function example(way, url, access) {
  const sent = [access !== "public" && ["apikey", "YOUR_KEY"], access === "user" && ["Authorization", "Bearer USER_TOKEN"], ["Content-Type", "application/json"]].filter(Boolean);
  if (way === "curl") return [`curl -X POST ${url}`, ...sent.map(([name, value]) => `  -H "${name}: ${value}"`), `  -d '{"name": "Ada"}'`].join(" \\\n");
  return `const reply = await fetch("${url}", {\n  method: "POST",\n  headers: {\n${sent.map(([name, value]) => `    ${/^\w+$/.test(name) ? name : `"${name}"`}: "${value}",\n`).join("")}  },\n  body: JSON.stringify({ name: "Ada" }),\n});`;
}

const row = "flex min-h-11 w-full items-center gap-3 border-0 border-b border-line bg-transparent px-4 py-2 text-left text-ui last:border-b-0";

/** How it is doing, how to call it, what starts it, and what failed last. */
export default function Overview({ fn, url, onTab }) {
  const [hours, setHours] = useState("24");
  const [way, setWay] = useState("curl");
  const triggers = useApi("/triggers", { params: { function: fn.name }, interval: 30_000 });
  const incoming = useApi("/incoming-webhooks", { interval: 60_000 });
  const failures = useApi(`/functions/${fn.name}/runs`, { params: { result: "failed", limit: 5 }, interval: 15_000 });
  const webhooks = (incoming.data?.data || []).filter((one) => one.function === fn.name);
  const starts = [...(triggers.data?.data || []).map((t) => [t.id, wordsOf(t), t.kind === "event" ? "Event" : "Schedule", t.enabled]), ...webhooks.map((w) => [`w${w.name}`, w.name, "Webhook", w.enabled])];
  const allowed = [fn.admin && "Every table, past its policies", fn.sql && "SQL"].filter(Boolean).join(", ");
  return (
    <div className="mx-auto flex w-full max-w-[1080px] flex-col gap-4">
      <Timeline path={`/functions/${fn.name}`} hours={hours} onHours={setHours} spans={DAYS} className="" />
      <div className="grid grid-cols-[minmax(0,3fr)_minmax(0,2fr)] items-start gap-4 max-tablet:grid-cols-1">
        <div className="flex min-w-0 flex-col gap-4">
          <Card title="Call it" actions={<Segmented value={way} onChange={setWay} options={[["curl", "curl"], ["js", "JavaScript"]]} />}>
            <CodeBlock code={example(way, url, fn.access)} label="example" language={way === "js" ? "ts" : "bash"} />
          </Card>
          <Card title="Latest failures" flush actions={<Button size="sm" onClick={() => onTab("runs")}>All runs</Button>}>
            {failures.error ? <div className="p-4"><ErrorNote error={failures.error} /></div> : !failures.data ? <Skeleton /> : !failures.data.data.length ? <Empty>Nothing failed.</Empty> : failures.data.data.map((r) => (
              <div key={r.id} className={row}>
                <Badge tone="danger">{r.status}</Badge>
                <span className="min-w-0 flex-1 truncate" title={r.logs.at(-1)?.[1]}>{r.logs.at(-1)?.[1] || (r.started_by === "call" ? `${r.method} ${r.path}` : causeOf(r))}</span>
                <span className="flex-none text-ui-sm text-muted">{when(r.at)}</span>
              </div>
            ))}
          </Card>
        </div>
        <div className="flex min-w-0 flex-col gap-4">
          <Card title="Details">
            <Facts rows={[
              ["Version", fn.version],
              ["Deployed", when(fn.deployed_at)],
              ["Created", when(fn.created_at)],
              ["Who can call", `${ACCESS.find(([key]) => key === fn.access)?.[1]}${fn.access === "user" && fn.roles.length ? ` (${fn.roles.join(", ")})` : ""}`],
              ["May also use", allowed],
              ["Packages", Object.keys(fn.packages).join(", ")],
            ]} />
          </Card>
          <Card title="Triggers" flush actions={<Button size="sm" onClick={() => onTab("triggers")}>Manage</Button>}>
            {starts.length ? starts.map(([key, name, kind, on]) => (
              <div key={key} className={row}>
                <span className="min-w-0 flex-1 truncate font-medium-plus">{name}</span>
                <span className="flex-none text-ui-sm text-muted">{on ? kind : `${kind}, off`}</span>
              </div>
            )) : <Empty>It runs when it is called.</Empty>}
          </Card>
        </div>
      </div>
    </div>
  );
}
