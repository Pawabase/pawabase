import { every } from "@/app/core/reads";
import { Fragment, useEffect, useState } from "react";
import { usePage } from "@/app/core/nav";
import { apiUrl, fn } from "@/app/cloud/pawabase";
import Layout from "@/app/shell/Layout";
import { Glyph, WithCode } from "@/features/connect/Glyph";
import { cloudOnly, WHY } from "@/shared/components/CloudOnly";
import { Alert, Badge, Button, Card, CodeBlock, copyToClipboard, CopyText, PageHead, Select, Table, useAction, when } from "@/shared/components/ui";
import { Icon } from "@/shared/components/icons";
import { cn } from "@/shared/ui/cn";
import { sideMenuItemClass } from "@/shared/ui/navigation";
import { agentOf, GROUPS, onlyHere, setupPrompt } from "./clients";

const REMEMBER = "pawabase.agents.client";
/** The refusal as a person reads it: what follows the first sentence is advice for the agent. */
const reason = (error) => (error || "").split(/\.\s/)[0];
const ACCESS = { look: "Look only", build: "Build" };

function lastAgent() {
  try { return localStorage.getItem(REMEMBER); } catch { return null; }
}

/** Every agent, in groups. A menu on the left; one select on a phone. */
function Picker({ value, onChange }) {
  return (
    <>
      <div className="hidden max-mobile:block">
        <Select value={value} onChange={(e) => onChange(e.target.value)} aria-label="Agent">
          {GROUPS.flatMap((g) => g.agents).map((a) => <option key={a.id} value={a.id}>{a.label}</option>)}
        </Select>
      </div>
      <nav aria-label="Agents" className="flex flex-col gap-0.5 max-mobile:hidden">
        {GROUPS.map((group) => (
          <Fragment key={group.title}>
            <span className="px-2.5 pt-3 pb-1 text-caption text-faint first:pt-0">{group.title}</span>
            {group.agents.map((a) => (
              <Button key={a.id} variant="ghost" className={cn(sideMenuItemClass, "justify-start")} aria-current={a.id === value ? "page" : undefined} onClick={() => onChange(a.id)}>
                <Glyph {...a} /><span className="truncate">{a.label}</span>
              </Button>
            ))}
          </Fragment>
        ))}
      </nav>
    </>
  );
}

/** What to do for one agent: one thing to copy, how sign-in starts, and the rest folded away. */
function Setup({ agent, url }) {
  const more = agent.more?.(url) || [];
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <div className="flex items-start gap-3">
        <Glyph {...agent} size={24} className="size-7 text-fg" />
        <div className="min-w-0">
          <h3 className="m-0 text-base leading-snug font-semibold">{agent.label}</h3>
          <p className="m-0 mt-0.5 text-ui text-muted"><WithCode text={agent.where} /></p>
        </div>
      </div>
      <CodeBlock code={agent.code(url)} label={`setup for ${agent.label}`} />
      <p className="m-0 text-ui text-muted"><WithCode text={agent.then} /></p>
      {agent.hosted && onlyHere(url) && <Alert tone="warn">{agent.label} runs on its own servers and can't reach an address on this computer.</Alert>}
      <details className="group border-t border-line pt-3">
        <summary className="flex w-fit cursor-pointer list-none items-center gap-1.5 text-ui text-muted hover:text-fg [&::-webkit-details-marker]:hidden">
          <Icon name="chevronRight" size={14} className="transition-transform group-open:rotate-90" />More ways and details
        </summary>
        <div className="flex flex-col gap-4 pt-3.5">
          {more.map((way) => (
            <div key={way.label} className="flex min-w-0 flex-col gap-1.5">
              <span className="text-ui-sm text-muted">{way.label}</span>
              <CodeBlock code={way.code} label={way.label} />
            </div>
          ))}
          <dl className="m-0 grid grid-cols-[90px_minmax(0,1fr)] gap-x-4 gap-y-2.5 text-ui-sm [&_dd]:m-0 [&_dt]:text-muted">
            <dt>Address</dt><dd><CopyText text={url} label="address" /></dd>
            <dt>Sign-in</dt><dd>Your Pawabase account, in the browser. You choose there if it may only look, or build too.</dd>
          </dl>
        </div>
      </details>
    </div>
  );
}

/** Connect an agent to this project, see which are connected, and every call they make. */
function Agents() {
  const { studioProject: project, runtime } = usePage().props;
  const url = apiUrl(`/mcp/v1/${project}`);
  const [client, setClient] = useState(() => agentOf(lastAgent()).id);
  const [agents, setAgents] = useState({ rows: [], loading: true });
  const [calls, setCalls] = useState({ rows: [], loading: true });
  const [run, busy] = useAction();
  const [copied, setCopied] = useState(false);

  const reload = () => Promise.all([
    fn("integrations.connections.list", { project }).then((a) => setAgents({ rows: a.connections || [], loading: false }), (error) => setAgents((now) => ({ ...now, loading: false, error }))),
    fn("projects.activity", { project, prefix: "mcp.tool", limit: 100 }).then((a) => setCalls({ rows: a.activity || [], loading: false }), (error) => setCalls((now) => ({ ...now, loading: false, error }))),
  ]);
  useEffect(() => { reload(); return every(30000, reload); }, [project]);  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!copied) return undefined;
    const t = setTimeout(() => setCopied(false), 1500);
    return () => clearTimeout(t);
  }, [copied]);

  const choose = (id) => {
    setClient(id);
    try { localStorage.setItem(REMEMBER, id); } catch { /* storage off: the choice just doesn't stick */ }
  };
  const disconnect = async (c) => {
    if (!window.confirm(`Disconnect ${c.app.name}? Its access stops at once.`)) return;
    await run(() => fn("integrations.connections.revoke", { connection: c.id }), "Disconnected");
    reload();
  };
  const stateOf = (list) => ({ reload, data: { data: list.rows }, loading: list.loading, error: list.error });

  return (
    <Layout title="Agents">
      <PageHead title="Agents" description="Let an agent work on this project. It signs in with your Pawabase account, no key needed." />
      <div className="mx-auto flex w-full max-w-[920px] flex-col gap-4">
        <Card flush title="Connect an agent" actions={<Button size="sm" onClick={async () => setCopied(await copyToClipboard(setupPrompt(url, runtime?.project?.name)))}><Icon name={copied ? "check" : "copy"} />Copy setup prompt</Button>}>
          <div className="grid grid-cols-[210px_minmax(0,1fr)] max-mobile:grid-cols-1">
            <div className="border-r border-line p-3 max-mobile:border-r-0 max-mobile:border-b max-mobile:p-4"><Picker value={client} onChange={choose} /></div>
            <div className="min-w-0 p-5 max-mobile:p-4"><Setup key={client} agent={agentOf(client)} url={url} /></div>
          </div>
        </Card>
        <Card flush title="Connected">
          <Table
            state={stateOf(agents)}
            rows={agents.rows}
            search="agents"
            text={(c) => `${c.app.name} ${c.connected_by || ""}`}
            filters={[{ any: "Any access", of: (c) => c.access, options: Object.entries(ACCESS) }]}
            empty="No agents connected yet."
            columns={[
              { label: "Agent", render: (c) => <span className="font-medium">{c.app.name}</span> },
              { label: "Access", render: (c) => ACCESS[c.access] },
              { label: "Connected by", render: (c) => c.connected_by || "—" },
              { label: "Last used", render: (c) => (c.last_used_at ? <span className="whitespace-nowrap" title={c.last_used_at}>{when(c.last_used_at)}</span> : <span className="text-faint">Not yet</span>) },
              { label: "", render: (c) => <span className="flex justify-end"><Button size="sm" variant="ghost" disabled={busy} onClick={() => disconnect(c)}>Disconnect</Button></span> },
            ]}
          />
        </Card>
        <Card flush title="Calls">
          <Table
            state={stateOf(calls)}
            rows={calls.rows}
            search="calls"
            text={(r) => `${r.meta?.tool || ""} ${r.meta?.agent || ""} ${r.by || ""} ${reason(r.meta?.error)}`}
            filters={[
              { any: "Any result", of: (r) => (r.meta?.ok ? "done" : "refused"), options: [["done", "Done"], ["refused", "Refused"]] },
              { any: "Any agent", of: (r) => r.meta?.agent || "A script" },
              { any: "Any call", of: (r) => r.meta?.tool },
            ]}
            empty="No calls yet."
            columns={[
              { label: "When", render: (r) => <span className="whitespace-nowrap" title={r.at}>{when(r.at)}</span> },
              { label: "Call", render: (r) => <code>{r.meta?.tool}</code> },
              { label: "Agent", render: (r) => r.meta?.agent || <span className="text-faint">A script</span> },
              { label: "By", render: (r) => r.by || <span className="text-faint">—</span> },
              { label: "Result", render: (r) => (r.meta?.ok ? "Done" : <Badge tone="red">Refused</Badge>) },
              { label: "Why", render: (r) => <span className="text-ui-sm text-muted">{reason(r.meta?.error)}</span> },
            ]}
          />
        </Card>
      </div>
    </Layout>
  );
}

export default cloudOnly(Agents, { title: "Agents", why: WHY.agents });
