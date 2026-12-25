import { router } from "@/app/core/nav";
import {
  Background, Controls, MiniMap, ReactFlow, ReactFlowProvider,
  addEdge, useEdgesState, useNodesInitialized, useNodesState, useReactFlow,
} from "@xyflow/react";
import { useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import Layout, { envHref } from "@/app/shell/Layout";
import { Icon } from "@/shared/components/icons";
import { Alert, Badge, Button, Field, Json, Segmented, Select, cn, useAction } from "@/shared/components/ui";
import { envPath, post, put } from "@/app/core/api";
import { hasMail, useEngine } from "@/app/core/engine";
import { arrange } from "@/features/flows/lib/flowLayout";
import TagInput from "@/features/flows/TagInput";
import FlowHistory from "@/features/flows/components/FlowHistory";
import { SqlBlockEditor } from "@/features/flows/SqlBlock";
import { BlockNode, BlocksContext, FAMILY_NAME, blockHandles, blockIcon, blockTone, portTone, toneOf } from "@/features/flows/BlockNode";
import { SmartField, SourcesContext, TestInput, TestRunAs, kindOf, labelOf, useSources, variablesFor } from "@/features/flows/fields";

const CATEGORY_ORDER = ["triggers", "control", "resources", "responses", "auth", "data", "code", "events", "jobs", "mail", "storage", "realtime", "cache", "integrations", "observability"];
const rank = (c) => (CATEGORY_ORDER.includes(c) ? CATEGORY_ORDER.indexOf(c) : 99);
const plain = (text) => (text || "").replace(/``/g, "");

export default function FlowEditor(props) {
  return (
    <ReactFlowProvider>
      <Editor {...props} />
    </ReactFlowProvider>
  );
}

function Editor({ env, flow, blocks }) {
  const mail = hasMail(useEngine());
  const byKey = useMemo(() => Object.fromEntries(blocks.map((b) => [b.key, b])), [blocks]);
  const sources = useSources(env);
  const isNew = !flow;
  const [meta, setMeta] = useState(() => ({
    name: flow?.name || "",
    description: flow?.description || "",
    enabled: flow?.enabled ?? true,
    timeout: flow?.timeout ?? 60,
    record_runs: flow?.record_runs ?? true,
    tags: flow?.tags || [],
  }));
  // Every flow opens already arranged, top to bottom: saved positions (or a flow made by code, with every block at the same spot) never
  // decide how it first looks. The Arrange button does it again after the person has moved things.
  const start = useMemo(() => {
    const first = (flow?.definition?.nodes || []).map(toCanvasNode);
    const joined = (flow?.definition?.edges || []).map(toCanvasEdge);
    const arranged = first.length > 0;
    return { nodes: arranged ? tidy(first, joined, byKey) : first, edges: joined, arranged };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const [nodes, setNodes, onNodesChange] = useNodesState(start.nodes);
  const [edges, setEdges, onEdgesChange] = useEdgesState(start.edges);
  const [selected, setSelected] = useState(null);
  const [problems, setProblems] = useState(null);
  const [runResult, setRunResult] = useState(null);
  const [panel, setPanel] = useState("flow");
  const [history, setHistory] = useState(false);
  const [run, busy] = useAction();
  const wrapper = useRef(null);
  const flowApi = useReactFlow();
  const base = envPath(env, "/flows");

  const trace = useMemo(() => {
    const map = {};
    for (const step of runResult?.trace || []) map[step.node] = step.error ? "failed" : "ran";
    return map;
  }, [runResult]);

  const definition = () => ({
    nodes: nodes.map((n) => ({ id: n.id, position: n.position, data: { block: n.data.block, config: n.data.config || {}, label: n.data.label || undefined } })),
    edges: edges.map((e) => ({ id: e.id, source: e.source, target: e.target, ...(e.sourceHandle && e.sourceHandle !== "next" ? { sourceHandle: e.sourceHandle } : {}) })),
  });

  const onConnect = useCallback((params) => {
    setEdges((eds) => addEdge(toCanvasEdge({ ...params, id: `${params.source}-${params.sourceHandle || "next"}-${params.target}` }), eds));
  }, [setEdges]);

  // The first arrangement had to guess how big each block is; once they are on screen, do it again with their real sizes.
  const measured = useNodesInitialized();
  const refined = useRef(false);
  useEffect(() => {
    if (!start.arranged || !measured || refined.current) return;
    refined.current = true;
    setNodes((ns) => tidy(ns, edges, byKey));
    window.requestAnimationFrame(() => flowApi.fitView({ padding: 0.2 }));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [measured]);

  const tidyUp = () => {
    setNodes((ns) => tidy(ns, edges, byKey));
    window.requestAnimationFrame(() => flowApi.fitView({ padding: 0.2, duration: 250 }));
  };

  const addBlock = (key, position) => {
    const block = byKey[key];
    const id = uniqueId(key.split(".").pop(), nodes);
    const config = Object.fromEntries((block.config || []).filter((c) => c.default !== undefined).map((c) => [c.name, c.default]));
    const node = toCanvasNode({ id, data: { block: key, config }, position: position || { x: 80 + nodes.length * 30, y: 80 + nodes.length * 60 } });
    setNodes((ns) => [...ns, node]);
    setSelected(id);
    setPanel("node");
  };

  const onDrop = (event) => {
    event.preventDefault();
    const key = event.dataTransfer.getData("application/pawabase-block");
    if (!key) return;
    addBlock(key, flowApi.screenToFlowPosition({ x: event.clientX, y: event.clientY }));
  };

  const updateNode = (id, patch) => {
    setNodes((ns) => ns.map((n) => (n.id === id ? { ...n, data: { ...n.data, ...patch } } : n)));
  };

  const renameNode = (id, next) => {
    if (!next || nodes.some((n) => n.id === next)) return;
    setNodes((ns) => ns.map((n) => (n.id === id ? { ...n, id: next } : n)));
    setEdges((es) => es.map((e) => ({ ...e, source: e.source === id ? next : e.source, target: e.target === id ? next : e.target })));
    setSelected(next);
  };

  const validate = async () => {
    const result = await run(() => post("/flows/validate", definition()));
    if (result) setProblems(result.problems);
    return result ? result.problems : null;
  };

  const save = async () => {
    const body = { ...meta, timeout: Number(meta.timeout), definition: definition() };
    const result = await run(() => (isNew ? post(base, body) : put(`${base}/${flow.name}`, body)), "Flow saved");
    if (result && isNew) router.visit(envHref(env, "flows", result.name));
  };

  const selectedNode = nodes.find((n) => n.id === selected);
  const nodeTypes = useMemo(() => ({ block: BlockNode }), []);

  return (
    <Layout title={meta.name || "New flow"} crumbs={[<a key="f" href={envHref(env, "flows")}>flows</a>, meta.name || "new"]} full flowPage>
      <BlocksContext.Provider value={{ byKey, trace }}>
        <div className="h-full min-h-0 w-full min-w-0 overflow-hidden grid grid-cols-[248px_minmax(0,_1fr)_352px] h-full min-h-0 w-full p-0! max-navigation:grid-cols-1">
          <Palette blocks={mail ? blocks : blocks.filter((b) => b.category !== "mail")} onAdd={addBlock} />
          <div className="relative min-h-0 min-w-0 overflow-hidden bg-canvas [&>.react-flow]:absolute [&>.react-flow]:inset-[44px_0_0_0]" ref={wrapper} onDrop={onDrop} onDragOver={(e) => { e.preventDefault(); e.dataTransfer.dropEffect = "move"; }}>
            <div className="flow-toolbar absolute z-[4] top-0 left-0 right-0 flex items-center justify-between gap-3 pointer-events-auto h-[44px] p-[0_10px_0_14px] bg-canvas border-b border-b-line">
              <div className="flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5 flow-toolbar-title pointer-events-auto min-w-0 p-0 bg-none border-0 rounded-none [&_b]:max-w-[220px] [&_b]:overflow-hidden [&_b]:text-ellipsis [&_b]:whitespace-nowrap">
                <Icon name="flowBlock" size={18} />
                <b>{meta.name || "Untitled flow"}</b>
                <Badge tone={meta.enabled ? "green" : ""}>{meta.enabled ? "enabled" : "disabled"}</Badge>
                {problems && (problems.length ? <Badge tone="red">{problems.length} problem(s)</Badge> : <Badge tone="green">valid</Badge>)}
              </div>
              <div className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5 flow-toolbar-actions pointer-events-auto gap-1.5 [&_button]:p-[0_10px] [&_button]:text-ui-sm [&_button]:h-control-sm">
                <Button onClick={tidyUp} title="Arrange the blocks neatly, top to bottom"><Icon name="layers" size={14} />Arrange</Button>
                <Button onClick={validate} disabled={busy}>Validate</Button>
                {!isNew && <Button onClick={() => setHistory(true)} title="Every time this flow ran"><Icon name="clock" size={14} />Runs</Button>}
                {!isNew && <Button onClick={() => setPanel("run")}>Test run</Button>}
                <Button variant="primary" onClick={save} disabled={busy || !meta.name}>Save</Button>
              </div>
            </div>
            <ReactFlow
              className="flow-theme"
              nodes={nodes}
              edges={edges}
              nodeTypes={nodeTypes}
              onNodesChange={onNodesChange}
              onEdgesChange={onEdgesChange}
              onConnect={onConnect}
              onNodeClick={(_, n) => { setSelected(n.id); setPanel("node"); }}
              onPaneClick={() => { setSelected(null); setPanel((p) => (p === "node" ? "flow" : p)); }}
              deleteKeyCode={["Backspace", "Delete"]}
              fitView
              proOptions={{ hideAttribution: true }}
              colorMode="system"
            >
              <Background gap={22} size={1.5} color="var(--color-line-strong)" />
              <Controls />
              <MiniMap pannable zoomable nodeBorderRadius={6} />
            </ReactFlow>
          </div>
          <aside className="min-h-0 min-w-0 overflow-x-hidden overflow-y-auto overscroll-contain bg-canvas overflow-auto border-l border-l-line max-navigation:hidden">
            <div className="px-3 pt-2 p-[0_14px]">
              <Segmented
                value={panel}
                onChange={setPanel}
                options={[["flow", "Flow"], ...(selectedNode ? [["node", "Block"]] : []), ...(!isNew ? [["run", "Run"]] : [])]}
              />
            </div>
            <div className="flex flex-col gap-3 [&.sm]:gap-1.5 [&.lg]:gap-5 px-3.5 pb-5">
              {panel === "flow" && <FlowSettings meta={meta} setMeta={setMeta} isNew={isNew} problems={problems} />}
              {panel === "node" && selectedNode && (
                <NodeInspector
                  key={selectedNode.id}
                  sources={sources}
                  node={selectedNode}
                  block={byKey[selectedNode.data.block]}
                  onChange={(patch) => updateNode(selectedNode.id, patch)}
                  onRename={(next) => renameNode(selectedNode.id, next)}
                  onDelete={() => { setNodes((ns) => ns.filter((n) => n.id !== selectedNode.id)); setEdges((es) => es.filter((e) => e.source !== selectedNode.id && e.target !== selectedNode.id)); setSelected(null); setPanel("flow"); }}
                  step={runResult?.trace?.filter((s) => s.node === selectedNode.id)}
                  nodes={nodes}
                  edges={edges}
                />
              )}
              {panel === "run" && !isNew && (
                <SourcesContext.Provider value={{ sources, variables: [] }}>
                  <RunPanel base={base} name={flow.name} nodes={nodes} result={runResult} onResult={setRunResult} />
                </SourcesContext.Provider>
              )}
            </div>
          </aside>
        </div>
      </BlocksContext.Provider>
      {history && <FlowHistory env={env} name={meta.name} onClose={() => setHistory(false)} />}
    </Layout>
  );
}

function Palette({ blocks, onAdd }) {
  const [filter, setFilter] = useState("");
  const groups = useMemo(() => {
    const q = filter.toLowerCase();
    const out = {};
    for (const b of blocks) {
      if (q && !`${b.key} ${b.title} ${b.description}`.toLowerCase().includes(q)) continue;
      (out[b.category] ||= []).push(b);
    }
    return Object.entries(out).sort(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b));
  }, [blocks, filter]);
  return (
    <aside className="bg-chrome min-h-0 min-w-0 overflow-x-hidden overflow-y-auto overscroll-contain w-[248px] shrink-0 flex flex-col bg-canvas border-r border-r-line z-[20] h-full min-h-0 max-navigation:hidden" aria-label="Blocks">
      <div className="subnav-head h-[var(--spacing-bar)] box-border flex items-center justify-between p-[0_12px_0_16px] border-b border-b-line text-base [&_b]:font-semibold">
        <b>Blocks</b>
        <span className="subnav-count text-2xs font-semibold text-faint">{blocks.length}</span>
      </div>
      <div className="flex h-control items-center gap-2 rounded-control border border-field-line bg-field px-2.5 text-faint focus-within:border-brand focus-within:ring-3 focus-within:ring-brand/15 [&_input]:h-full [&_input]:min-h-0 [&_input]:flex-1 [&_input]:border-0 [&_input]:bg-transparent [&_input]:p-0 [&_input]:shadow-none [&_input:focus]:ring-0 flex items-center gap-2 m-[12px_12px_4px] p-[0_10px] border border-line-strong rounded-sm bg-transparent text-faint [&_input]:flex-1 [&_input]:min-w-0 [&_input]:border-0 [&_input]:outline-none [&_input]:shadow-none [&_input]:bg-transparent [&_input]:p-[8px_0] [&_input]:text-ui [&:focus-within]:border-brand h-control">
        <Icon name="search" size={14} />
        <input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Search blocks…" aria-label="Search blocks" />
      </div>
      <nav className="flex flex-col gap-px flex-1 min-h-0 overflow-y-auto p-[8px_10px]">
        {groups.length === 0 && <p className="subnav-empty m-[16px_10px] text-muted text-ui">No blocks match.</p>}
        {groups.map(([category, items]) => (
          <div key={category} className=" m-[0_-10px] p-[4px_10px_8px] [&_+_.subnav-group]:mt-1.5 [&_+_.subnav-group]:border-t [&_+_.subnav-group]:border-t-line-strong [&_+_.subnav-group]:pt-1.5">
            <div className="block-palette-title flex items-center justify-between p-[10px_10px_6px] text-2xs font-semibold-plus uppercase tracking-[0.06em] text-muted [&::after]:hidden">
              <span>{category}</span>
              <span>{items.length}</span>
            </div>
            {items.map((b) => (
              <button
                key={b.key}
                type="button"
                draggable
                onDragStart={(e) => { e.dataTransfer.setData("application/pawabase-block", b.key); e.dataTransfer.effectAllowed = "move"; }}
                onDoubleClick={() => onAdd(b.key)}
                title={`${plain(b.description)} — drag onto the canvas, or double-click to add`}
                className="relative flex min-h-8 w-full items-center gap-2 rounded-control px-2.5 py-1.5 text-left text-body text-muted transition-colors hover:bg-hover hover:text-fg [&.active]:bg-press [&.active]:text-fg relative flex h-auto min-h-8 w-full cursor-grab items-center gap-2 rounded-sm border-0 bg-none p-[7px_10px] text-left font-inherit text-body font-medium text-muted shadow-none [&:hover]:bg-hover [&:hover]:text-fg [&:hover_.block-palette-icon]:text-brand"
              >
                <Icon name={blockIcon(b)} size={15} className="block-palette-icon shrink-0" style={{ color: toneOf(b) }} />
                <span className="flex-1 min-w-0 overflow-hidden text-ellipsis whitespace-nowrap">{b.title}</span>
                <span className="subnav-tag shrink-0 text-2xs text-faint rounded-xs">{b.key.split(".").pop()}</span>
              </button>
            ))}
          </div>
        ))}
      </nav>
    </aside>
  );
}

function FlowSettings({ meta, setMeta, isNew, problems }) {
  const set = (k) => (e) => setMeta({ ...meta, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });
  return (
    <>
      <Field label="Name" hint={isNew ? "Lower-case letters, digits, - and _." : "The name is permanent."}>
        <input value={meta.name} onChange={set("name")} disabled={!isNew} placeholder="checkout" />
      </Field>
      <Field label="Description"><input value={meta.description} onChange={set("description")} /></Field>
      <Field label="Tags" hint="Labels to group flows by. Press Enter to add one; search finds flows by tag."><TagInput tags={meta.tags || []} onChange={(tags) => setMeta({ ...meta, tags })} /></Field>
      <Field label="Timeout (seconds)"><input type="number" min="1" max="900" value={meta.timeout} onChange={set("timeout")} /></Field>
      <label className="cursor-pointer [&_input]:size-3.5 [&_input]:accent-brand [label&]:flex [label&]:items-center [label&]:gap-2 [label&]:text-fg [label&]:text-ui"><input type="checkbox" checked={meta.enabled} onChange={set("enabled")} /> Enabled</label>
      <label className="cursor-pointer [&_input]:size-3.5 [&_input]:accent-brand [label&]:flex [label&]:items-center [label&]:gap-2 [label&]:text-fg [label&]:text-ui"><input type="checkbox" checked={meta.record_runs} onChange={set("record_runs")} /> Record runs (with traces)</label>
      {problems?.length > 0 && <Alert tone="error"><ul style={{ margin: 0, paddingLeft: 18 }}>{problems.map((p, i) => <li key={i}>{p}</li>)}</ul></Alert>}
      <div className="text-xs font-book text-muted leading-[1.45]">
        Drag blocks from the left and connect handles. Every block except triggers has an <code>error</code> handle; connect it to handle failures.
        Config values accept templates like <code>{"{{ input.email }}"}</code>, <code>{"{{ steps.lookup.output.id }}"}</code> or <code>{"{{ auth.user_id }}"}</code>.
      </div>
    </>
  );
}

/** What each output means, for the sidebar's list of where a block goes next. */
const PORT_MEANING = {
  next: "Carries on", true: "When the rule holds", false: "When it doesn't", error: "When this block fails",
  missing: "When nothing is found", hit: "When the value is cached", miss: "When it isn't", each: "For every item",
  done: "After the last item", body: "Each time round the loop", attempt: "The steps to try", timeout: "When time runs out",
  allowed: "When the policy allows it", denied: "When it doesn't", anonymous: "When nobody is signed in",
  invalid: "When the input doesn't match", failed: "When the request fails", default: "When no case matches",
};

/** A titled part of the sidebar: a quiet label over its contents. */
function Section({ title, aside, children }) {
  return (
    <section className="flex flex-col gap-2.5 border-t border-line pt-3.5">
      <div className="flex items-baseline justify-between gap-2">
        <h4 className="m-0 font-mono text-2xs font-semibold tracking-[0.08em] text-faint uppercase">{title}</h4>
        {aside}
      </div>
      {children}
    </section>
  );
}

function NodeInspector({ node, block, onChange, onRename, onDelete, step, nodes, edges, sources }) {
  const [id, setId] = useState(node.id);
  const [copied, setCopied] = useState(false);
  const { byKey } = useContext(BlocksContext);
  const variables = useMemo(() => variablesFor(node.id, nodes, edges, sources), [node.id, nodes, edges, sources]);

  if (!block) return <Alert tone="error">Unknown block {node.data.block}</Alert>;
  const config = node.data.config || {};
  const setConfig = (name, value) => {
    const next = { ...config };
    if (value === undefined || value === "") delete next[name];
    else next[name] = value;
    onChange({ config: next });
  };
  const tone = blockTone(block, config);
  const outputs = [...blockHandles(block, config), ...(block.trigger || !(block.handles || []).length ? [] : ["error"])].filter((h, i, all) => all.indexOf(h) === i);
  const nameOf = (nid) => {
    const n = nodes.find((x) => x.id === nid);
    if (!n) return nid;
    return n.data.label || byKey[n.data.block]?.title || n.data.block;
  };
  const isSql = block.key === "db.query";
  const fields = (block.config || []).filter((spec) => !(isSql && (spec.name === "sql" || spec.name === "params")));
  const last = step?.[step.length - 1];
  const ref = `steps.${node.id}.output`;

  return (
    <SourcesContext.Provider value={{ sources, variables }}>
      <header className="flex flex-col gap-2.5 pt-1">
        <div className="flex items-center gap-2.5">
          <span className="grid size-10 shrink-0 place-items-center rounded-card border" style={{ color: tone, background: `color-mix(in srgb, ${tone} 13%, var(--color-surface))`, borderColor: `color-mix(in srgb, ${tone} 32%, transparent)` }}>
            <Icon name={blockIcon(block)} size={19} />
          </span>
          <span className="flex min-w-0 flex-col leading-tight">
            <b className="truncate text-heading font-semibold tracking-[-0.01em] text-fg">{node.data.label || block.title}</b>
            <span className="truncate text-caption text-faint">{block.trigger ? "Starts the flow" : FAMILY_NAME[block.category] || block.category}{node.data.label && node.data.label !== block.title ? ` · ${block.title}` : ""}</span>
          </span>
        </div>
        {block.description && <p className="m-0 text-xs leading-relaxed text-muted">{plain(block.description)}</p>}
        {!block.trigger && outputs.length > 0 && (
          <button type="button" onClick={() => { navigator.clipboard?.writeText(`{{ ${ref} }}`); setCopied(true); setTimeout(() => setCopied(false), 1400); }}
            className="group flex min-w-0 items-center gap-2 rounded-control border border-line-strong bg-sunken px-2.5 py-1.5 text-left transition-colors hover:border-line-hover" title="Copy, to use this block's result in a later block">
            <span className="shrink-0 text-2xs text-faint">Its result</span>
            <code className="min-w-0 flex-1 truncate font-mono text-caption text-brand-fg">{ref}</code>
            <Icon name={copied ? "check" : "copy"} size={12} className={copied ? "text-ok" : "text-faint group-hover:text-fg"} />
          </button>
        )}
      </header>

      <Section title="Settings">
        {isSql && <SqlBlockEditor config={config} onChange={(next) => onChange({ config: next })} sources={sources} />}
        {fields.length === 0 && !isSql && <p className="m-0 text-xs text-muted">Nothing to set: it works as it is.</p>}
        {fields.map((spec) => {
          const field = (
            <SmartField
              blockKey={block.key}
              spec={spec}
              value={config[spec.name]}
              config={config}
              id={`${node.id}-${spec.name}`}
              onChange={(v) => setConfig(spec.name, v)}
            />
          );
          if (kindOf(block.key, spec) === "boolean") return <div key={spec.name}>{field}</div>;
          const label = <span>{labelOf(spec, block.key)}{spec.required && <span style={{ color: "var(--color-danger)" }}> *</span>}</span>;
          return <Field key={spec.name} label={label} hint={plain(spec.description)}>{field}</Field>;
        })}
      </Section>

      {outputs.length > 0 && (
        <Section title="Where it goes">
          <ul className="m-0 flex list-none flex-col gap-1 p-0">
            {outputs.map((h) => {
              const targets = edges.filter((e) => e.source === node.id && (e.sourceHandle || "next") === h).map((e) => e.target);
              return (
                <li key={h} className="flex min-w-0 items-center gap-2 rounded-control px-1 py-1">
                  <i className="size-2 shrink-0 rounded-full" style={{ background: portTone(h) }} />
                  <span className="flex min-w-0 flex-1 flex-col leading-tight">
                    <span className="font-mono text-caption" style={{ color: h === "next" ? "var(--color-fg)" : portTone(h) }}>{h}</span>
                    <span className="truncate text-2xs text-faint">{PORT_MEANING[h] || "A case of the switch"}</span>
                  </span>
                  <span className={cn("max-w-[48%] shrink-0 truncate text-right text-2xs", targets.length ? "text-fg" : "text-faint italic")}>
                    {targets.length ? `→ ${targets.map(nameOf).join(", ")}` : h === "error" ? "stops the flow" : "not connected"}
                  </span>
                </li>
              );
            })}
          </ul>
        </Section>
      )}

      {last && (
        <Section title="Last run" aside={<span className="font-mono text-2xs text-faint">{last.duration_ms != null ? `${last.duration_ms} ms` : ""}</span>}>
          <div className={cn("flex items-center gap-2 rounded-control px-2.5 py-2 text-xs", last.error ? "bg-danger-soft text-danger" : "bg-ok-soft text-ok")}>
            <Icon name={last.error ? "x" : "check"} size={13} />
            <span className="min-w-0 flex-1 truncate">{last.error ? (typeof last.error === "string" ? last.error : last.error.message || "Failed") : `Went ${last.handle || "next"}`}</span>
          </div>
          {last.output !== undefined && <Json value={last.output} />}
          {step.length > 1 && <span className="text-2xs text-faint">Ran {step.length} times; the last is shown.</span>}
        </Section>
      )}

      <Section title="Name">
        <Field label="Id" hint="Later blocks read this block's result as steps.<id>.output.">
          <input value={id} onChange={(e) => setId(e.target.value)} onBlur={() => onRename(id)} className="font-mono" />
        </Field>
        <Field label="Label"><input value={node.data.label || ""} onChange={(e) => onChange({ label: e.target.value })} placeholder={block.title} /></Field>
      </Section>
      <div className="border-t border-line pt-3.5"><Button variant="danger" onClick={onDelete}><Icon name="trash" size={14} />Remove block</Button></div>
    </SourcesContext.Provider>
  );
}

function RunPanel({ base, name, nodes, result, onResult }) {
  const triggers = nodes.filter((n) => n.data.block?.startsWith("trigger."));
  const [input, setInput] = useState({});
  const [entry, setEntry] = useState("");
  const [asUser, setAsUser] = useState(null);
  const [run, busy] = useAction();
  return (
    <>
      <Field label="What to send it" hint="The fields come from what the flow reads from its input.">
        <TestInput nodes={nodes} value={input} onChange={setInput} />
      </Field>
      {triggers.length > 1 && (
        <Field label="Start from">
          <Select value={entry} onChange={(e) => setEntry(e.target.value)}>
            <option value="">first trigger</option>
            {triggers.map((t) => <option key={t.id}>{t.id}</option>)}
          </Select>
        </Field>
      )}
      <Field label="Run it as">
        <TestRunAs value={asUser} onChange={setAsUser} />
      </Field>
      <Button variant="primary" disabled={busy} onClick={async () => {
        const r = await run(() => post(`${base}/${name}/run`, { input, entry: entry || null, as_user: asUser || null }));
        if (r) onResult(r);
      }}>Run saved flow</Button>
      <div className="text-xs font-book text-muted leading-[1.45]">Runs the saved version. Save first to test changes.</div>
      {result && (
        <div className="flex flex-col gap-3 [&.sm]:gap-1.5 [&.lg]:gap-5" style={{ gap: 8 }}>
          <div className="min-w-0 flex items-center gap-2 [&.wrap]:flex-wrap [&.top]:items-start [td_&]:gap-1.5"><b>Result</b><Badge tone={result.status === "succeeded" ? "green" : "red"}>{result.status}</Badge></div>
          {result.error && <Alert tone="error">{result.error} {result.node && <>at <code>{result.node}</code></>}</Alert>}
          {result.response && <Json value={result.response} />}
          {result.result !== undefined && !result.response && <Json value={result.result} />}
          <h3>Trace</h3>
          {(result.trace || []).map((s, i) => (
            <div key={i} className={`trace-step border-l-2 border-l-line-strong p-[2px_0_8px_10px] text-xs ${s.error ? "border-l-danger!" : ""}`}>
              <div className="flex items-center justify-between gap-3"><code>{s.node}</code><span className="text-faint">{s.duration_ms} ms → {s.handle || "end"}</span></div>
              {s.error ? <div className="text-danger text-ui-sm font-medium">{s.error}</div> : <pre className="text-faint" style={{ fontSize: 11 }}>{typeof s.output === "string" ? s.output : JSON.stringify(s.output)}</pre>}
            </div>
          ))}
          {result.logs?.length > 0 && <><h3>Logs</h3><Json value={result.logs} /></>}
        </div>
      )}
    </>
  );
}

/** The blocks with new positions from :func:`arrange`, using the sizes they have on screen and the order of each block's outputs. */
function tidy(nodes, edges, byKey) {
  const handles = (id) => {
    const node = nodes.find((n) => n.id === id);
    const block = node && byKey[node.data.block];
    if (!block) return [];
    const list = blockHandles(block, node.data.config);
    if (!block.trigger && !list.includes("error")) list.push("error");
    return list;
  };
  const sizes = Object.fromEntries(nodes.filter((n) => n.measured?.width).map((n) => [n.id, { width: n.measured.width, height: n.measured.height }]));
  const positions = arrange(nodes, edges, sizes, handles);
  return nodes.map((n) => ({ ...n, position: positions[n.id] || n.position }));
}

function toCanvasNode(node) {
  return { id: node.id, type: "block", position: node.position || { x: 0, y: 0 }, data: { ...node.data } };
}

function toCanvasEdge(edge) {
  const handle = edge.sourceHandle || "next";
  return {
    ...edge,
    sourceHandle: handle,
    // the output's own colour (green for true, amber for false, red for errors); its name is on the block, so no label
    animated: handle === "each" || handle === "body",
    style: handle === "next" ? undefined : { stroke: portTone(handle), strokeDasharray: handle === "error" ? "5 4" : undefined },
  };
}

function uniqueId(base, nodes) {
  const clean = base.replace(/[^a-z0-9_]/gi, "_");
  let i = 1;
  while (nodes.some((n) => n.id === `${clean}${i === 1 ? "" : i}`)) i += 1;
  return `${clean}${i === 1 ? "" : i}`;
}
