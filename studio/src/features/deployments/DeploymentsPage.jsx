import { useCallback, useEffect, useState } from "react";
import { fn, who } from "@/app/cloud/pawabase";
import { every } from "@/app/core/reads";
import Layout from "@/app/shell/Layout";
import { cloudOnly, WHY } from "@/shared/components/CloudOnly";
import { Icon } from "@/shared/components/icons";
import { Alert, Badge, Button, Card, cn, CodeBlock, EmptyState, Loading, Modal, PageHead, Sheet, Switch, Table, useAction, when } from "@/shared/components/ui";
import { ConnectGithub, GithubMark, RepositoryPicker, repositoryInput, useGithub } from "@/features/deployments/Repository";
import { actionsOf, changes, isOpen, kindText, stateOf, took } from "@/features/deployments/words";

/*
 * Deployments. A repository on GitHub holds the project's functions and migrations, and Pawabase Cloud brings the project up to date with every
 * push. This page connects one, shows what each push did, and lets someone approve, try again or go back.
 */

const LAYOUT = `pawabase/
  functions/hello.ts
  functions/signup/index.ts
  migrations/001_posts.sql
  pawabase.toml`;
const CHOICES = [
  ["deploy", "Deploy every push", "Turn off to deploy only when you press Deploy now."],
  ["checks", "Check pull requests", "A check and a comment say what merging would change."],
  ["approve", "Wait for approval", "A push is checked, and goes out once an admin approves it."],
  ["rehearse", "Try migrations of pull requests", "They run on this project's database and are taken back right away."],
  ["prune", "Delete functions that leave the repository", "Off: they stay until you delete them here."],
  ["overwrite", "Replace changes made in Studio", "Off: a deployment stops when a function was edited here."],
];
const short = (sha) => sha.slice(0, 7);
const isManager = () => ["owner", "admin"].includes(who()?.role);

function Connect({ project, github, onDone, onClose }) {
  const [value, setValue] = useState(null);
  const [run, busy] = useAction();
  const go = async () => { if (await run(() => fn("deployments.connect", { project, ...repositoryInput(value) }), "Repository connected")) onDone(); };
  const footer = github.account && <div className="mt-5 flex justify-end gap-2">{onClose && <Button onClick={onClose}>Cancel</Button>}<Button variant="primary" busy={busy} disabled={busy || !value?.ready} onClick={go}>Connect and deploy</Button></div>;
  return (
    <Card className="max-w-[680px]">
      <h2 className="text-base font-semibold">Deploy from GitHub</h2>
      <p className="mt-1 mb-4 text-ui text-muted">Keep functions and migrations in a repository. Every push brings this project up to date.</p>
      {github.account ? <RepositoryPicker github={github} value={value} onChange={setValue} none={false} /> : <ConnectGithub github={github} />}
      {footer}
      {!value && <div className="mt-5"><p className="mb-2 text-ui-sm text-muted">What Pawabase looks for:</p><CodeBlock code={LAYOUT} label="folders" /></div>}
    </Card>
  );
}

function Options({ project, link, onClose, onChanged, onMove }) {
  const [asking, setAsking] = useState(false);
  const [run, busy] = useAction();
  const set = async (name, on) => { if (await run(() => fn("deployments.configure", { project, settings: { [name]: on } }))) onChanged(); };
  const leave = async () => { if (await run(() => fn("deployments.disconnect", { project }), "Repository disconnected")) { onChanged(); onClose(); } };
  return (
    <Sheet title="Deployment settings" subtitle={`${link.name}, branch ${link.branch}`} icon="settings" onClose={onClose}>
      <div className="flex flex-col gap-4">
        {CHOICES.map(([name, label, hint]) => <Switch key={name} size="sm" checked={link.settings[name]} disabled={busy} label={label} hint={hint} onChange={(on) => set(name, on)} />)}
        <div className="mt-2 flex flex-wrap gap-2 border-t border-line pt-5">
          <Button onClick={onMove}>Change repository or branch</Button>
          <Button variant="danger" onClick={() => setAsking(true)}>Disconnect</Button>
        </div>
      </div>
      {asking && (
        <Modal size="small" title="Disconnect the repository?" onClose={() => setAsking(false)} footer={<><Button onClick={() => setAsking(false)}>Cancel</Button><Button variant="danger" disabled={busy} onClick={leave}>Disconnect</Button></>}>
          <p className="m-0 text-muted">Pushes to {link.name} are no longer deployed. Functions and tables stay as they are.</p>
        </Modal>
      )}
    </Sheet>
  );
}

const MARK = { done: ["check", "text-ok"], failed: ["x", "text-danger"], running: ["clock", "text-muted animate-pulse"] };
const TONE = { good: "text-fg", bad: "text-danger", warn: "text-warn", plain: "text-muted" };

function Step({ step }) {
  const [icon, tone] = MARK[step.state] || MARK.running;
  return (
    <li className="flex gap-3">
      <Icon name={icon} size={16} className={cn("mt-0.5 shrink-0", tone)} />
      <div className="min-w-0 flex-1">
        <span className="text-ui font-medium">{step.label}</span>
        {step.lines.map((line, i) => <p key={i} className={cn("m-0 mt-1 text-ui-sm break-words", TONE[line.tone])}>{line.text}</p>)}
      </div>
    </li>
  );
}

const ACTIONS = {
  approve: ["Approve and deploy", "deployments.approve", "Approved", "primary"], cancel: ["Cancel it", "deployments.cancel", "Cancelled"],
  back: ["Go back to this one", "deployments.back", "Going back"], again: ["Deploy again", "deployments.start", "Deploying", "primary"],
  replace: ["Replace and deploy", "deployments.start", "Deploying", "danger"],
};

function One({ project, row, about, onClose, onChanged }) {
  const [full, setFull] = useState(null);
  const [run, busy] = useAction();
  const { id, state } = row;
  const load = useCallback(() => fn("deployments.get", { project, deployment: id }).then(setFull).catch(() => {}), [project, id]);
  useEffect(() => { load(); }, [load, state]);
  const moving = isOpen(row);
  useEffect(() => (moving ? every(1500, load) : undefined), [moving, load]);
  const d = full || row;
  const [label, tone] = stateOf(d);
  const act = async (name) => {
    const [, action, said] = ACTIONS[name];
    const input = action === "deployments.start" ? { project, overwrite: name === "replace" } : { project, deployment: id };
    if (await run(() => fn(action, input), said)) { onChanged(); if (name !== "approve") onClose(); }
  };
  const actions = actionsOf(d, about);
  const back = actions.includes("back");
  return (
    <Sheet title={d.message || short(d.sha)} subtitle={`${kindText(d)}, ${when(d.created_at)}`} icon="gitBranch" onClose={onClose}
      footer={actions.length > 0 && <>{back && <span className="mr-auto max-w-[260px] text-ui-sm text-muted">Functions go back. The database stays as it is.</span>}{actions.map((name) => <Button key={name} variant={ACTIONS[name][3]} disabled={busy} onClick={() => act(name)}>{ACTIONS[name][0]}</Button>)}</>}>
      <div className="flex flex-col gap-5">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-ui text-muted">
          <Badge tone={tone}>{label}</Badge>
          <a href={d.url} target="_blank" rel="noopener noreferrer" className="font-mono text-ui-sm text-fg underline underline-offset-2">{short(d.sha)}</a>
          <span>{d.branch}</span>{d.author && <span>by {d.author}</span>}{took(d) && <span>in {took(d)}</span>}
        </div>
        {d.error && <Alert tone="error">{d.error}{d.summary?.undone ? " Functions were put back as they were." : ""}</Alert>}
        {d.summary?.problems?.some((p) => p.file) && (
          <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
            {d.summary.problems.filter((p) => p.file).map((p, i) => <li key={i} className="text-ui-sm"><span className="font-mono text-fg">{p.file}{p.line ? `:${p.line}` : ""}</span><br /><span className="text-muted">{p.message}</span></li>)}
          </ul>
        )}
        {changes(d).map(([title, names]) => <div key={title}><h3 className="mb-1 text-ui-sm text-muted">{title}</h3><p className="m-0 font-mono text-ui-sm break-words">{names.join(", ")}</p></div>)}
        {full?.steps.length > 0 && <ol className="m-0 flex list-none flex-col gap-4 border-t border-line p-0 pt-5">{full.steps.map((step) => <Step key={step.key} step={step} />)}</ol>}
      </div>
    </Sheet>
  );
}

function Deployments({ env: project }) {
  const github = useGithub();
  const [state, setState] = useState({ data: null, error: null, loading: true });
  const [open, setOpen] = useState(() => new URLSearchParams(window.location.search).get("open"));
  const [dialog, setDialog] = useState(null);
  const [run, busy] = useAction();
  const load = useCallback(async () => {
    try {
      setState({ data: await fn("deployments.list", { project }), error: null, loading: false });
    } catch (error) {
      setState((now) => ({ ...now, error, loading: false }));
    }
  }, [project]);
  useEffect(() => { load(); }, [load]);
  const { link, deployments: rows = [], live, offered } = state.data || {};
  const moving = rows.some(isOpen);
  // A push comes by itself: look for one now and then, and closely while something is going on.
  useEffect(() => (link ? every(moving ? 2000 : 15000, load) : undefined), [link, moving, load]);
  const manager = isManager();
  const about = { live, newest: rows.find((d) => d.kind !== "pull")?.id, manager };
  const waiting = rows.find((d) => d.state === "waiting");
  const shown = rows.find((d) => d.id === open);
  const deploy = async () => { if (await run(() => fn("deployments.start", { project }), "Deploying")) load(); };

  return (
    <Layout title="Deployments">
      <PageHead
        title="Deployments"
        description={link ? <span className="inline-flex flex-wrap items-center gap-1.5"><GithubMark size={14} /><a href={link.url} target="_blank" rel="noopener noreferrer" className="text-fg underline underline-offset-2">{link.name}</a>{`branch ${link.branch}${link.folder ? `, folder ${link.folder}` : ""}`}</span> : "Functions and migrations from a repository, with every push."}
        actions={link && manager && <><Button onClick={() => setDialog("options")}>Settings</Button><Button variant="primary" disabled={busy || moving} onClick={deploy}>Deploy now</Button></>}
      />
      <Loading state={state}>
        {() => (!offered ? <EmptyState title="Not available yet">Deploying from GitHub is not switched on for this Pawabase Cloud.</EmptyState>
          : dialog === "move" || (!link && manager) ? <Connect project={project} github={github} onClose={link && (() => setDialog(null))} onDone={() => { setDialog(null); load(); }} />
            : !link ? <EmptyState title="No repository yet">An owner or admin can connect one.</EmptyState> : (
              <div className="flex flex-col gap-5">
                {link.problem && <Alert tone="error"><span className="flex flex-wrap items-center justify-between gap-3">{link.problem}<Button size="sm" onClick={github.install}>Open GitHub</Button></span></Alert>}
                {waiting && <Alert tone="warn"><span className="flex flex-wrap items-center justify-between gap-3">{waiting.message || short(waiting.sha)} is waiting for approval.<Button size="sm" onClick={() => setOpen(waiting.id)}>Look at it</Button></span></Alert>}
                <Table
                  framed rows={rows} search="deployments" onRowClick={(d) => setOpen(d.id)}
                  text={(d) => `${d.message} ${d.sha} ${d.author} ${d.branch} ${kindText(d)}`}
                  filters={[{ any: "All", of: (d) => (d.kind === "pull" ? "pull" : "deploy"), options: [["deploy", "Deployments"], ["pull", "Pull requests"]] }]}
                  empty={<EmptyState title="Nothing deployed yet">Push to {link.branch}, or press Deploy now.</EmptyState>}
                  columns={[
                    { label: "Change", render: (d) => <span className="flex min-w-0 flex-col"><span className="max-w-[420px] truncate text-fg">{d.message || short(d.sha)}</span><small className="text-ui-sm text-muted">{short(d.sha)}{d.author ? ` by ${d.author}` : ""}</small></span> },
                    { label: "From", render: kindText },
                    { label: "Status", render: (d) => <span className="flex items-center gap-2"><Badge tone={stateOf(d)[1]}>{stateOf(d)[0]}</Badge>{d.id === live && <small className="text-ui-sm text-muted">Live</small>}</span> },
                    { label: "Took", render: took },
                    { label: "When", render: (d) => when(d.created_at) },
                  ]}
                />
              </div>
            ))}
      </Loading>
      {dialog === "options" && link && <Options project={project} link={link} onClose={() => setDialog(null)} onChanged={load} onMove={() => setDialog("move")} />}
      {shown && <One key={shown.id} project={project} row={shown} about={about} onClose={() => setOpen(null)} onChanged={load} />}
    </Layout>
  );
}

export default cloudOnly(Deployments, { title: "Deployments", why: WHY.deployments });
