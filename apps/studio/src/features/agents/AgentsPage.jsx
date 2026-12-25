import { cloudOnly, WHY } from "@/shared/components/CloudOnly";
import { useEffect, useState } from "react";
import { usePage } from "@/app/core/nav";
import Layout from "@/app/shell/Layout";
import { Icon } from "@/shared/components/icons";
import { cn } from "@/shared/ui/cn";
import { Alert, Badge, Button, Card, Choices, CodeBlock, CopyText, Field, PageHead, Segmented, Table, useAction, when } from "@/shared/components/ui";
import { apiUrl, fn } from "@/app/cloud/pawabase";
import { CLIENTS, PLACEHOLDER, snippet, WHERE } from "@/features/connect/mcp";

/** What an MCP client may do, from the server's own key presets. */
const ACCESS = [
  ["look", "Look only", "Reads tables, flows, runs, logs and settings. Changes nothing.", ["project:read"]],
  ["build", "Build with me", "Also changes the project: tables, rows, flows, templates, buckets and webhooks. Needs an admin role. Anything permanent asks first.", ["project:read", "project:write"]],
];
/** The refusal as a person reads it: what follows the first sentence is advice for the client. */
const reason = (error) => (error || "").split(/\.\s/)[0];

/** One numbered step: a ring with the number (a tick once done), a line down to the next, and the step's own content beside it. */
function Step({ n, title, hint, done, last, children }) {
  return (
    <li className="grid grid-cols-[28px_minmax(0,1fr)] gap-x-4">
      <div className="flex flex-col items-center">
        <span className={cn("grid size-7 shrink-0 place-items-center rounded-full border text-ui-sm font-semibold transition-colors", done ? "border-ok/40 bg-ok-soft text-ok" : "border-line-strong bg-sunken text-muted")}>
          {done ? <Icon name="check" size={14} /> : n}
        </span>
        {!last && <span aria-hidden="true" className="mt-1.5 w-px flex-1 bg-line" />}
      </div>
      <div className={cn("flex min-w-0 flex-col gap-3", last ? "pb-0" : "pb-7")}>
        <div className="pt-[3px]">
          <h3 className="m-0 text-base leading-snug font-semibold tracking-[-0.01em]">{title}</h3>
          {hint && <p className="m-0 mt-0.5 text-ui-sm text-muted">{hint}</p>}
        </div>
        {children}
      </div>
    </li>
  );
}

/** Connect an MCP client to this environment, and see every call it makes. */
function Mcp({ env }) {
  const { studioProject: project } = usePage().props;
  const url = apiUrl(`/mcp/v1/${project}`);
  const options = ACCESS.map(([id, label, description]) => [id, label, description]);
  const [access, setAccess] = useState("look");
  const [name, setName] = useState("Claude");
  const [client, setClient] = useState("claude");
  const [made, setMade] = useState(null);
  const [run, busy] = useAction();
  const [rows, setRows] = useState([]);
  const [state, setState] = useState({ loading: true });
  const reload = () => fn("projects.activity", { project, prefix: "mcp", limit: 100 }).then((a) => { setRows(a.activity || []); setState({ loading: false }); }).catch((error) => setState({ loading: false, error }));
  useEffect(() => { reload(); const t = setInterval(reload, 15000); return () => clearInterval(t); }, [project]);
  const create = async () => {
    const scopes = ACCESS.find(([id]) => id === access)[3];
    const token = await run(() => fn("integrations.tokens.create", { name, scopes }), "Token created");
    if (token) setMade(token);
  };
  const key = made?.token || PLACEHOLDER;
  const activity = { reload, data: { data: rows }, loading: state.loading, error: state.error };
  return (
    <Layout title="MCP">
      <PageHead title="MCP" description="Connect Claude, Cursor, Codex or any MCP client. Each one gets its own token, and every call is recorded." />
      <div className="mx-auto flex w-full max-w-[920px] flex-col gap-4">
        <Card icon="mcp" title="Connect a client" description="Anything permanent, like deleting a table or sending email, stops and asks first.">
          <ol className="m-0 flex list-none flex-col p-0">
            <Step n={1} done={Boolean(made)} title="Create a token" hint="One token per client, so its calls are easy to tell apart.">
              <Field label="Name">
                <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Claude" disabled={Boolean(made)} className="max-w-sm" />
              </Field>
              {options.length > 0 && (
                <Field label="Access">
                  <Choices label="Access" columns={1} value={access} onChange={(next) => !made && setAccess(next)} options={options} />
                </Field>
              )}
              {made ? (
                <div className="flex flex-col gap-2.5">
                  <Alert tone="warn">The token is in the command below and is shown only once. Copy it before you leave this page.</Alert>
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge tone="green">{made.name || name}</Badge>
                    <Button size="sm" onClick={() => setMade(null)}>Make another</Button>
                  </div>
                </div>
              ) : (
                <div><Button variant="primary" disabled={busy || !name.trim()} onClick={create}>Create token</Button></div>
              )}
            </Step>
            <Step n={2} done={Boolean(made)} title="Use this address" hint="Streamable HTTP, with the token sent as a Bearer token.">
              <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-4 gap-y-1 rounded-control border border-line bg-sunken px-3 py-2">
                <span className="text-ui-sm text-muted">MCP address</span>
                <CopyText text={url} label="MCP address" className="min-w-0 font-mono text-ui-sm" />
              </div>
            </Step>
            <Step n={3} last title="Add it to your client" hint={made ? WHERE[client] : "Pick your client. The command shows your token once you create one."}>
              <Segmented options={CLIENTS} value={client} onChange={setClient} />
              <div className={cn("min-w-0 transition-opacity", !made && "opacity-70")}>
                <CodeBlock code={snippet(client, url, key)} label="MCP setup" />
              </div>
            </Step>
          </ol>
        </Card>
        <Card flush icon="audit" title="Calls" description={rows.length ? `${rows.length} recent` : undefined} actions={<Button size="sm" onClick={activity.reload}>Refresh</Button>}>
              <Table
                state={activity}
                rows={rows}
                search="calls"
                text={(r) => `${r.meta?.tool || ""} ${r.by || ""} ${reason(r.meta?.error) || ""}`}
                filters={[{ any: "Any result", of: (r) => (r.meta?.ok ? "done" : "refused"), options: [["done", "Done"], ["refused", "Refused"]] }]}
                empty="No calls yet."
                columns={[
                  { label: "When", render: (r) => <span className="whitespace-nowrap" title={r.at}>{when(r.at)}</span> },
                  { label: "Call", render: (r) => <code>{r.meta?.tool}</code> },
                  { label: "By", render: (r) => r.by || <span className="text-faint">—</span> },
                  { label: "Result", render: (r) => (r.meta?.ok ? <Badge tone="green">Done</Badge> : <Badge tone="red">Refused</Badge>) },
                  { label: "Why", render: (r) => <span className="text-ui-sm text-muted">{reason(r.meta?.error)}</span> },
                ]}
              />
        </Card>
      </div>
    </Layout>
  );
}

export default cloudOnly(Mcp, { title: "The MCP server", why: WHY.mcp });
