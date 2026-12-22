import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { EditorState } from "@codemirror/state";
import { EditorView, lineNumbers, highlightActiveLine, highlightActiveLineGutter, drawSelection, dropCursor, rectangularSelection, crosshairCursor, highlightSpecialChars, keymap } from "@codemirror/view";
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { bracketMatching, foldGutter, foldKeymap, indentOnInput } from "@codemirror/language";
import { closeBrackets, closeBracketsKeymap, completionKeymap } from "@codemirror/autocomplete";
import { highlightSelectionMatches, searchKeymap } from "@codemirror/search";
import { lintGutter, lintKeymap, setDiagnostics } from "@codemirror/lint";
import Layout, { envHref } from "@/app/shell/Layout";
import { Icon } from "@/shared/components/icons";
import { Link } from "@/app/core/nav";
import { dashboardPage } from "@/app/core/codeView";
import { Badge, Button, cn, Segmented, useToast } from "@/shared/components/ui";
import { envPath, get, post } from "@/app/core/api";
import { pwaExtensions } from "@/features/code/lib/pwaLang";
import { applyEdits, context, index, references, rename } from "@/features/code/lib/pwaIndex";
import { pwaNavigation, reindex } from "@/features/code/lib/pwaNav";
import { hasEdits, keepWorkspace, pullCode, versionOf, workspaceOf } from "@/features/code/lib/pwaWorkspace";

const NAME = /^[A-Za-z0-9_-]{1,64}$/;
/** Above this much code, checking is asked for with a button: every check uploads and reads all of it. */
const BIG = 600_000;
const MARK = { create: ["+", "text-ok"], update: ["~", "text-warn"], delete: ["−", "text-danger"] };

/** Calls `fn` once `wait` ms after the last call. */
function useDebounced(fn, wait) {
  const timer = useRef(null);
  const latest = useRef(fn);
  latest.current = fn;
  useEffect(() => () => clearTimeout(timer.current), []);
  return useCallback((...args) => {
    clearTimeout(timer.current);
    timer.current = setTimeout(() => latest.current(...args), wait);
  }, [wait]);
}

// `flows_orders` reads as "orders" with its kind stepped back, so a column of them can be scanned.
const KIND_FILES = /^(access|ai|api|dashboards|events|flows|mail|operations|realtime|settings|storage|tables)_(.+)$/;

function FileName({ name }) {
  const stem = name.replace(/\.pwa$/, "");
  const [, kind, rest] = KIND_FILES.exec(stem) || [];
  return kind ? <><span className="font-normal text-faint">{kind}_</span>{rest}</> : stem;
}

function Files({ names, current, naming, setNaming, create, open, remove, dirty, errors }) {
  return (
    <section aria-label="Files" className="flex min-h-0 flex-1 flex-col">
      <div className="flex h-10 flex-none items-center justify-between pr-2 pl-4">
        <span className="text-ui-sm font-medium text-muted">Files</span>
        <button type="button" className="grid size-7 place-items-center rounded-control border-0 bg-transparent text-muted hover:bg-hover hover:text-fg" title="New file" aria-label="New file" onClick={() => setNaming("")}><Icon name="plus" size={14} /></button>
      </div>
      <div className="min-h-0 flex-1 overflow-auto px-2 pb-3">
        {naming !== null && (
          <form className="pb-1" onSubmit={(e) => { e.preventDefault(); create(naming); }}>
            <input autoFocus value={naming} onChange={(e) => setNaming(e.target.value)} onKeyDown={(e) => e.key === "Escape" && setNaming(null)} onBlur={() => !naming && setNaming(null)} placeholder="orders" className="h-control w-full text-ui-sm" aria-label="New file name" />
          </form>
        )}
        {names.map((name) => (
          <div key={name} className={cn("group flex h-8 items-center rounded-control", current === name ? "bg-hover" : "hover:bg-hover")}>
            <button type="button" className="flex h-full min-w-0 flex-1 items-center gap-2 border-0 bg-transparent px-2 text-left" title={name} aria-current={current === name ? "true" : undefined} onClick={() => open(name)}>
              <span className={cn("min-w-0 truncate text-ui", current === name ? "font-medium text-fg" : "text-muted")}><FileName name={name} /></span>
              {dirty(name) && <span className="size-1.5 flex-none rounded-full bg-brand" title="Edited, not deployed" />}
            </button>
            {errors(name) > 0 && <span className="mr-2 text-ui-sm font-medium text-danger group-hover:hidden" title={`${errors(name)} to fix`}>{errors(name)}</span>}
            <button type="button" className="mr-1 hidden size-6 flex-none place-items-center rounded-control border-0 bg-transparent text-faint hover:text-danger group-focus-within:grid group-hover:grid" title={`Remove ${name}`} aria-label={`Remove ${name}`} onClick={() => remove(name)}><Icon name="trash" size={13} /></button>
          </div>
        ))}
      </div>
    </section>
  );
}

/** Every declaration and step of the project, to jump to by name. */
function Palette({ idx, onPick, onClose }) {
  const [query, setQuery] = useState("");
  const [at, setAt] = useState(0);
  const all = idx.decls.flatMap((d) => [
    { label: d.name || d.kind, hint: d.kind, file: d.file, from: d.nameFrom, to: d.nameTo, line: d.line },
    ...d.steps.map((s) => ({ label: `${d.name} › ${s.name}`, hint: s.block, file: d.file, from: s.from, to: s.nameTo, line: s.line })),
  ]);
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const found = all.filter((item) => words.every((w) => `${item.hint} ${item.label}`.toLowerCase().includes(w))).slice(0, 60);
  const pick = (item) => item && (onPick(item), onClose());
  const keys = (event) => {
    if (event.key === "Escape") onClose();
    else if (event.key === "ArrowDown") (event.preventDefault(), setAt((n) => Math.min(n + 1, found.length - 1)));
    else if (event.key === "ArrowUp") (event.preventDefault(), setAt((n) => Math.max(n - 1, 0)));
    else if (event.key === "Enter") (event.preventDefault(), pick(found[at]));
  };
  return (
    <div className="absolute inset-0 z-30 flex justify-center bg-overlay pt-12" onMouseDown={onClose}>
      <div className="flex h-fit max-h-[70%] w-[560px] max-w-[90%] animate-fade flex-col overflow-hidden rounded-card border border-line-strong bg-float shadow-xl" onMouseDown={(e) => e.stopPropagation()}>
        <input autoFocus value={query} onChange={(e) => (setQuery(e.target.value), setAt(0))} onKeyDown={keys} placeholder="Go to a flow, table, route, function…" aria-label="Go to symbol" className="h-10 rounded-none border-0 border-b border-line bg-transparent px-3 text-ui" />
        <div className="min-h-0 overflow-auto py-1">
          {!found.length && <p className="m-0 px-3 py-2 text-ui-sm text-muted">Nothing by that name.</p>}
          {found.map((item, i) => (
            <button key={`${item.file}:${item.from}`} type="button" ref={i === at ? (el) => el?.scrollIntoView({ block: "nearest" }) : null} className={cn("flex w-full items-center gap-2.5 border-0 px-3 py-1.5 text-left text-ui-sm", i === at ? "bg-hover" : "bg-transparent")} onMouseMove={() => setAt(i)} onClick={() => pick(item)}>
              <span className="min-w-0 truncate font-mono text-fg">{item.label}</span>
              <span className="text-2xs text-faint">{item.hint}</span>
              <span className="ml-auto flex-none font-mono text-2xs text-faint">{item.file}:{item.line}</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}

function RenameBox({ from, onDone, onClose }) {
  const [name, setName] = useState(from);
  return (
    <div className="absolute inset-0 z-30 flex justify-center bg-overlay pt-12" onMouseDown={onClose}>
      <form className="h-fit w-[380px] animate-fade rounded-card border border-line-strong bg-float p-3 shadow-xl" onMouseDown={(e) => e.stopPropagation()} onSubmit={(e) => { e.preventDefault(); onDone(name.trim()); }}>
        <label className="mb-1.5 block text-ui-sm text-muted">Rename <code>{from}</code> everywhere</label>
        <input autoFocus value={name} onChange={(e) => setName(e.target.value)} onFocus={(e) => e.target.select()} onKeyDown={(e) => e.key === "Escape" && onClose()} className="h-control w-full font-mono text-ui-sm" />
      </form>
    </div>
  );
}

/**
 * The environment written as .pwa code: what is in the dashboard is what is in these files, and
 * deploying makes the environment match them.
 */
export default function Code({ env }) {
  const base = envPath(env);
  const toast = useToast();
  // What was here when this view was last left, if it was open before.
  const [kept] = useState(() => workspaceOf(base));
  const [saved, setSaved] = useState(() => kept?.saved || {}); // file → text, as the environment is now
  const [buffers, setBuffers] = useState(() => kept?.buffers || {}); // file → text, as edited
  const [revision, setRevision] = useState(kept?.revision ?? null);
  const [current, setCurrent] = useState(kept?.current ?? null);
  const [report, setReport] = useState(kept?.report ?? null);
  const [outdated, setOutdated] = useState(false); // changed elsewhere while there are edits here
  const [checking, setChecking] = useState(false);
  const [panel, setPanel] = useState("plan");
  const [deploys, setDeploys] = useState(null);
  const [confirm, setConfirm] = useState(false);
  // Values typed for the files' variables. Held in this tab only, and sent with a check or a deploy.
  const [values, setValues] = useState(() => kept?.values || {});
  const given = useRef(values);
  given.current = values;
  const [busy, setBusy] = useState(kept ? "" : "load");
  const [naming, setNaming] = useState(null);
  const [failure, setFailure] = useState(null);
  const [cursor, setCursor] = useState(0);
  const [wanted, setWanted] = useState(null); // the symbol whose uses are listed
  const [palette, setPalette] = useState(false);
  const [renaming, setRenaming] = useState(null);
  const host = useRef(null);
  const view = useRef(null);
  const states = useRef({});
  const live = useRef({ buffers: {}, current: null });
  live.current = { buffers, current };
  const actions = useRef({});
  const shown = useRef(null);
  const checkId = useRef(0);
  const version = useRef(kept?.version ?? null); // the environment's version the files were read at
  const checked = useRef(kept?.checked ?? null); // the files the report is about

  const dirty = (name) => buffers[name] !== saved[name];
  const removed = Object.keys(saved).filter((n) => !(n in buffers));
  const anyDirty = removed.length > 0 || Object.keys(buffers).some(dirty);

  // ── load ───────────────────────────────────────────────────────────────
  const show = useCallback((files, nextRevision) => {
    states.current = {};
    shown.current = null;
    setSaved(files);
    setBuffers(files);
    setRevision(nextRevision);
    setCurrent((c) => (c in files ? c : Object.keys(files).sort()[0] || null));
  }, []);

  const load = useCallback(async ({ quietly = false } = {}) => {
    if (!quietly) setBusy("load");
    setFailure(null);
    try {
      const result = await pullCode(base);
      version.current = result.version;
      checked.current = null;
      setOutdated(false);
      show(result.files, result.revision);
    } catch (error) {
      if (!quietly) setFailure(error.message);
    } finally {
      if (!quietly) setBusy("");
    }
  }, [base, show]);

  // The first visit reads the environment. Later ones only ask whether its version moved.
  useEffect(() => {
    if (!workspaceOf(base)) {
      load();
      return;
    }
    versionOf(base)
      .then((now) => {
        if (now === version.current) return;
        if (hasEdits(workspaceOf(base))) setOutdated(true);
        else load({ quietly: true });
      })
      .catch(() => {});
  }, [base, load]);

  useEffect(() => {
    if (revision === null) return;
    keepWorkspace(base, { saved, buffers, revision, current, report, values, version: version.current, checked: checked.current });
  }, [base, saved, buffers, revision, current, report, values]);

  // ── the editor ─────────────────────────────────────────────────────────
  const deployRef = useRef(null);
  const ctx = useMemo(() => ({
    base,
    files: () => live.current.buffers,
    file: () => live.current.current || "",
    onChange: (text) => {
      const name = live.current.current;
      if (name) setBuffers((b) => (b[name] === text ? b : { ...b, [name]: text }));
    },
    onDeploy: () => deployRef.current?.(),
    onCursor: (pos) => setCursor(pos),
    onOpen: (name, from, to) => actions.current.jump(name, from, to),
    onReferences: (key) => (setWanted(key), setPanel("references")),
    onRename: (key, allowed) => actions.current.askRename(key, allowed),
    onPalette: () => setPalette(true),
  }), [base]);

  const extensions = useMemo(() => [
    lineNumbers(), highlightActiveLineGutter(), highlightSpecialChars(), history(), foldGutter(), drawSelection(), dropCursor(),
    EditorState.allowMultipleSelections.of(true), indentOnInput(), bracketMatching(), closeBrackets(), rectangularSelection(),
    crosshairCursor(), highlightActiveLine(), highlightSelectionMatches(), lintGutter(),
    keymap.of([...closeBracketsKeymap, ...defaultKeymap, ...searchKeymap, ...historyKeymap, ...foldKeymap, ...completionKeymap, ...lintKeymap, indentWithTab]),
    pwaExtensions(ctx),
    pwaNavigation(ctx),
  ], [ctx]);

  const applyDiagnostics = useCallback(() => {
    const v = view.current;
    const name = live.current.current;
    if (!v || !name) return;
    const doc = v.state.doc;
    const mine = [...(report?.errors || []), ...(report?.warnings || [])].filter((p) => p.file === name);
    v.dispatch(setDiagnostics(v.state, mine.map((p) => {
      const line = doc.line(Math.max(1, Math.min(p.line || 1, doc.lines)));
      return { from: line.from + (line.text.length - line.text.trimStart().length), to: line.to, severity: p.severity, message: p.help ? `${p.message} — ${p.help}` : p.message };
    })));
  }, [report]);

  const place = useCallback(() => {
    const v = view.current;
    const name = live.current.current;
    if (!v || !name || live.current.buffers[name] === undefined) return;
    if (shown.current && shown.current !== name) states.current[shown.current] = v.state;
    if (shown.current !== name) {
      states.current[name] ||= EditorState.create({ doc: live.current.buffers[name], extensions });
      v.setState(states.current[name]);
      shown.current = name;
      applyDiagnostics();
    }
  }, [extensions, applyDiagnostics]);

  // One view; each file keeps its own state (and undo history).
  const mount = useCallback((element) => {
    host.current = element;
    if (element && !view.current) {
      view.current = new EditorView({ parent: element, state: EditorState.create({ doc: "", extensions }) });
      place();
    } else if (!element && view.current) {
      view.current.destroy();
      view.current = null;
      shown.current = null;
    }
  }, [extensions]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { place(); }, [current, saved, place]);
  useEffect(() => { applyDiagnostics(); }, [applyDiagnostics]);

  // ── checking: every change is checked and planned against the environment ─
  const check = useDebounced(async () => {
    const id = ++checkId.current;
    const files = live.current.buffers;
    if (!Object.keys(files).length) return;
    setChecking(true);
    try {
      const result = await post(`${base}/code/plan`, { files, variables: given.current });
      if (id === checkId.current) {
        checked.current = files;
        setReport(result);
      }
    } catch (error) {
      if (id === checkId.current) setReport({ ok: false, errors: [{ file: "", line: 1, severity: "error", message: error.message }], warnings: [], changes: [] });
    } finally {
      if (id === checkId.current) setChecking(false);
    }
  }, 900);
  useEffect(() => {
    // Coming back to the same text needs no second check.
    if (buffers === checked.current) return;
    setConfirm(false);
    // A large project is checked when first opened and then when asked.
    if (Object.values(buffers).reduce((sum, text) => sum + text.length, 0) > BIG && checked.current !== null) return;
    check();
  }, [buffers, check]);

  const setValue = (name, value) => {
    setValues((all) => {
      const next = { ...all, [name]: value };
      if (!value) delete next[name];
      return next;
    });
    given.current = { ...given.current, [name]: value };
    if (!value) delete given.current[name];
    check();
  };

  // ── finding things ─────────────────────────────────────────────────────
  const big = useMemo(() => Object.values(buffers).reduce((sum, text) => sum + text.length, 0) > BIG, [buffers]);
  // The index follows the text a moment behind: rebuilding it inside a keystroke is what made typing stall.
  const [idx, setIdx] = useState(() => index(buffers));
  const indexed = useRef(buffers);
  useEffect(() => {
    if (buffers === indexed.current) return undefined;
    const timer = setTimeout(() => {
      indexed.current = buffers;
      setIdx(index(buffers));
    }, Object.keys(idx.files).length ? (big ? 600 : 150) : 0);
    return () => clearTimeout(timer);
  }, [buffers, big]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { view.current?.dispatch({ effects: reindex.of(null) }); }, [idx]);

  const jump = (name, from, to = from) => {
    if (!(name in live.current.buffers)) return;
    setCurrent(name);
    requestAnimationFrame(() => {
      const v = view.current;
      if (!v) return;
      const anchor = Math.min(from, v.state.doc.length);
      v.dispatch({ selection: { anchor, head: Math.min(to, v.state.doc.length) }, effects: EditorView.scrollIntoView(anchor, { y: "center" }) });
      v.focus();
    });
  };
  const openAt = (name, line) => {
    const text = live.current.buffers[name];
    if (text === undefined) return;
    jump(name, text.split("\n").slice(0, Math.max(0, (line || 1) - 1)).join("\n").length + ((line || 1) > 1 ? 1 : 0));
  };
  const askRename = (key, allowed) => {
    if (!allowed) return toast("Only steps can be renamed here: renaming anything else would delete it and create a new one", "error");
    setRenaming(key);
  };
  actions.current = { jump, askRename };

  const doRename = (name) => {
    const key = renaming;
    setRenaming(null);
    const old = key.split(/[:/]/).pop();
    if (!name || name === old) return;
    if (!/^[A-Za-z_]\w*$/.test(name)) return toast("Use letters, numbers and _", "error");
    const edits = rename(index(live.current.buffers), key, name);
    setBuffers((b) => {
      const next = { ...b };
      for (const [file, list] of Object.entries(edits)) next[file] = applyEdits(b[file], list);
      return next;
    });
    // The open editors take the same edits, keeping their undo history.
    for (const [file, list] of Object.entries(edits)) {
      if (file === live.current.current && view.current) view.current.dispatch({ changes: list });
      else delete states.current[file];
    }
    toast(`Renamed ${old} to ${name}`);
  };

  // ── deploy, history ─────────────────────────────────────────────
  const errors = report?.errors || [];
  const warnings = report?.warnings || [];
  const changes = report?.changes || [];
  const destructive = changes.filter((c) => c.destructive);
  const stale = outdated || Boolean(report && revision && report.revision !== revision);

  const deploy = async () => {
    setBusy("deploy");
    try {
      const result = await post(`${base}/code/deploy`, { files: buffers, revision, allow_destructive: confirm, variables: values });
      version.current = await versionOf(base).catch(() => null);
      checked.current = null;
      show(result.files, result.revision);
      setDeploys(null);
      const shownOnce = Object.entries(result.revealed || {});
      toast(result.applied.length ? `Deployed ${result.applied.length} ${result.applied.length === 1 ? "change" : "changes"}` : "Saved");
      if (shownOnce.length) window.alert(`Copy these now, they are shown once:\n\n${shownOnce.map(([k, v]) => `${k}: ${v}`).join("\n")}`);
    } catch (error) {
      const detail = error.body?.detail || error.body || {};
      if (detail.errors?.length) setReport((r) => ({ ...r, ok: false, errors: detail.errors }));
      toast(detail.message || error.message, "error");
    } finally {
      setBusy("");
    }
  };
  const unchecked = big && buffers !== checked.current;
  const planned = unchecked ? [] : changes; // an older plan says nothing about newer text
  const blocked = !report || !report.ok || checking || unchecked || stale || (destructive.length > 0 && !confirm) || !(anyDirty || planned.length);
  deployRef.current = () => { if (!blocked) deploy(); else setPanel(errors.length ? "problems" : "plan"); };

  const openHistory = async () => {
    setPanel("history");
    try {
      setDeploys((await get(`${base}/code/history`)).data);
    } catch (error) {
      toast(error.message, "error");
    }
  };

  const rollback = async (entry) => {
    if (!window.confirm("Put the environment back to how it was before this deploy? Things added by it are deleted.")) return;
    setBusy("deploy");
    try {
      const result = await post(`${base}/code/history/${entry.id}/rollback`, { allow_destructive: true });
      version.current = await versionOf(base).catch(() => null);
      checked.current = null;
      setOutdated(false);
      show(result.files, result.revision);
      setDeploys((await get(`${base}/code/history`)).data);
      toast("Rolled back");
    } catch (error) {
      toast(error.body?.detail?.message || error.body?.message || error.message, "error");
    } finally {
      setBusy("");
    }
  };

  const reload = () => {
    if (anyDirty && !window.confirm("Throw away your undeployed edits and load the environment again?")) return;
    load();
  };

  const createFile = (raw) => {
    const stem = raw.trim().replace(/\.pwa$/, "");
    const name = `${stem}.pwa`;
    if (!NAME.test(stem)) return toast("Use letters, numbers, - and _", "error");
    if (name in buffers) return toast(`${name} already exists`, "error");
    setBuffers((b) => ({ ...b, [name]: "" }));
    setCurrent(name);
    setNaming(null);
  };

  const removeFile = (name) => {
    if (!window.confirm(`Remove ${name}? What it declares is deleted when you deploy.`)) return;
    setBuffers(({ [name]: _gone, ...rest }) => rest);
    delete states.current[name];
    if (current === name) setCurrent(Object.keys(buffers).find((n) => n !== name) || null);
  };

  const names = Object.keys(buffers).sort();
  const path = current ? context(idx, current, cursor) : [];
  const uses = wanted ? references(idx, wanted) : [];
  const countFor = (name) => errors.filter((p) => p.file === name).length;

  return (
    <Layout title="Code" full flowPage>
    <div className="relative flex h-full min-h-0 flex-col bg-canvas text-fg">
      <header className="flex h-12 flex-none items-center gap-3 border-b border-line bg-chrome px-3">
        <Link href={envHref(env, dashboardPage())} title="Back to the dashboard" className="inline-flex h-control items-center gap-1.5 rounded-control border border-line px-2.5 text-ui-sm font-medium text-muted no-underline transition-colors hover:bg-hover hover:text-fg">
          <Icon name="chevronLeft" size={13} />Dashboard
        </Link>
        <span className="text-ui font-semibold">Code</span>
        <span className="hidden text-ui-sm text-faint lg:inline">This environment, written as code</span>
        <div className="flex-1" />
        <button type="button" className="hidden h-control items-center gap-2 rounded-control border border-line bg-transparent px-2.5 text-ui-sm text-muted hover:bg-hover hover:text-fg md:flex" onClick={() => setPalette(true)}>
          <Icon name="search" size={13} />Go to… <kbd className="text-2xs text-faint">⌘P</kbd>
        </button>
        {anyDirty && <Badge tone="brand">undeployed edits</Badge>}
        {unchecked && <Button size="sm" onClick={() => check()} disabled={checking} title="This project is large: check it when you are ready">{checking ? "Checking…" : "Check changes"}</Button>}
        <Button size="sm" variant="ghost" onClick={reload} disabled={busy !== ""}><Icon name="refresh" size={14} />Reload</Button>
        <Button size="sm" variant="ghost" onClick={openHistory}>History</Button>
        <Button size="sm" variant="primary" disabled={blocked || busy !== ""} onClick={deploy} title="Deploy (⌘S)">{busy === "deploy" ? "Deploying…" : `Deploy${planned.length ? ` ${planned.length}` : ""}`}</Button>
      </header>

      <div className="flex min-h-0 flex-1">
        <aside className="flex w-52 flex-none flex-col border-r border-line bg-chrome">
          <Files
            names={names}
            current={current}
            naming={naming}
            setNaming={setNaming}
            create={createFile}
            open={setCurrent}
            remove={removeFile}
            dirty={dirty}
            errors={countFor}
          />
        </aside>

        <main className="flex min-w-0 flex-1 flex-col">
          <div className="flex h-8 flex-none items-center gap-1.5 overflow-hidden border-b border-line bg-surface px-3 text-ui-sm whitespace-nowrap text-muted">
            {current && <span className="font-mono">{current}</span>}
            {path.map((p) => (
              <button key={`${p.kind}${p.label}`} type="button" className="flex items-center gap-1.5 border-0 bg-transparent p-0 text-ui-sm text-muted hover:text-fg" onClick={() => jump(current, p.pos)}>
                <Icon name="chevronRight" size={11} />
                <span className="font-mono">{p.label}</span>
              </button>
            ))}
            <span className="ml-auto hidden text-2xs text-faint xl:inline">⌘click definition · ⇧F12 uses · F2 rename · ⌘S deploy</span>
          </div>
          <div className="relative min-h-0 flex-1">
            {failure ? (
              <div className="absolute inset-0 grid place-items-center text-ui text-danger">{failure}</div>
            ) : busy === "load" ? (
              <div className="absolute inset-0 grid place-items-center text-ui text-muted">Reading the environment…</div>
            ) : (
              <>
                <div ref={mount} className={cn("absolute inset-0", !current && "invisible")} />
                {!current && <div className="absolute inset-0 grid place-items-center text-ui text-muted">This environment is empty. Add a file and declare a resource or a flow.</div>}
              </>
            )}
          </div>
          <section className="flex h-60 flex-none flex-col border-t border-line bg-surface">
            <div className="flex h-10 flex-none items-center gap-3 border-b border-line px-3">
              <Segmented
                value={panel}
                onChange={(next) => (next === "history" ? openHistory() : setPanel(next))}
                options={[["plan", `Plan${planned.length ? ` (${planned.length})` : ""}`], ["problems", `Problems${errors.length + warnings.length ? ` (${errors.length + warnings.length})` : ""}`], ["references", `Uses${wanted ? ` (${uses.filter((u) => !u.declaration).length})` : ""}`], ["history", "History"]]}
              />
              <div className="flex-1" />
              <span className="text-2xs text-muted">
                {checking ? "Checking…" : unchecked ? "Not checked yet" : errors.length ? <span className="text-danger">✕ {errors.length} to fix</span> : report?.ok ? <span className="text-ok">✓ checks out</span> : null}
              </span>
            </div>
            <div className="min-h-0 flex-1 overflow-auto">
              {panel === "plan" && (
                <div className="py-1">
                  {!!report?.variables?.length && (
                    <div className="flex flex-wrap gap-x-4 gap-y-2 border-b border-line px-3 pb-2.5 pt-1.5">
                      {report.variables.map((v) => (
                        <label key={v.name} className="flex items-center gap-2 text-ui-sm" title={v.description}>
                          <span className="font-mono text-muted">{v.name}</span>
                          <input
                            className="h-control w-56 rounded-control border border-line bg-transparent px-2.5 text-ui-sm text-fg outline-none focus:border-line-strong"
                            type={v.secret ? "password" : "text"}
                            autoComplete="off"
                            value={values[v.name] || ""}
                            placeholder={v.secret ? (v.set ? "already set" : "needed") : v.default || (v.set ? "as last deployed" : "needed")}
                            onChange={(e) => setValue(v.name, e.target.value)}
                          />
                        </label>
                      ))}
                    </div>
                  )}
                  {stale && <p className="m-0 px-3 py-2 text-ui-sm text-warn">Someone changed this environment since you opened it. Reload before deploying.</p>}
                  {unchecked && <p className="m-0 px-3 py-2 text-ui-sm text-muted">Edited since the last check. Press Check changes to see what a deploy would do.</p>}
                  {!unchecked && !!errors.length && <p className="m-0 px-3 py-2 text-ui-sm text-muted">Fix the problems to see what a deploy would change.</p>}
                  {!unchecked && !errors.length && !changes.length && <p className="m-0 px-3 py-2 text-ui-sm text-muted">The environment matches the code.</p>}
                  {planned.map((c, i) => (
                    <button key={i} type="button" className="flex w-full items-start gap-2.5 border-0 bg-transparent px-3 py-1 text-left text-ui-sm hover:bg-hover" onClick={() => c.file && openAt(c.file, c.line)}>
                      <span className={cn("w-3 flex-none font-mono", MARK[c.action][1])}>{MARK[c.action][0]}</span>
                      <span className="flex-none text-muted">{c.kind}</span>
                      <span className="font-mono text-fg">{c.key}</span>
                      <span className="min-w-0 truncate text-2xs text-faint">{c.loses?.join("; ") || c.fields?.join(", ") || (c.rows ? `${c.rows} sample rows` : "")}</span>
                    </button>
                  ))}
                  {!unchecked && destructive.length > 0 && (
                    <label className="mt-1 flex items-center gap-2 border-t border-line px-3 py-2 text-ui-sm text-danger">
                      <input type="checkbox" checked={confirm} onChange={(e) => setConfirm(e.target.checked)} />
                      I know {destructive.length} of these {destructive.length === 1 ? "deletes something or loses data" : "delete things or lose data"}
                    </label>
                  )}
                </div>
              )}
              {panel === "problems" && (
                <div className="py-1">
                  {!errors.length && !warnings.length && <p className="m-0 px-3 py-2 text-ui-sm text-muted">No problems.</p>}
                  {[...errors, ...warnings].map((p, i) => (
                    <button key={i} type="button" className="flex w-full items-start gap-2.5 border-0 bg-transparent px-3 py-1 text-left text-ui-sm hover:bg-hover" onClick={() => openAt(p.file, p.line)}>
                      <span className={cn("flex-none", p.severity === "error" ? "text-danger" : "text-warn")}>{p.severity === "error" ? "✕" : "⚠"}</span>
                      <span className="min-w-0 flex-1">{p.message}{p.help && <span className="text-muted"> — {p.help}</span>}</span>
                      <span className="flex-none font-mono text-2xs text-faint">{p.file}:{p.line}</span>
                    </button>
                  ))}
                </div>
              )}
              {panel === "references" && (
                <div className="py-1">
                  {!wanted && <p className="m-0 px-3 py-2 text-ui-sm text-muted">Press ⇧F12 on a name, or click “uses” beside a declaration, to see where it is used.</p>}
                  {wanted && <p className="m-0 px-3 py-1 font-mono text-2xs text-faint">{wanted.replace(":", " ")}</p>}
                  {uses.map((u) => (
                    <button key={`${u.file}:${u.from}`} type="button" className="flex w-full items-center gap-3 border-0 bg-transparent px-3 py-1 text-left text-ui-sm hover:bg-hover" onClick={() => jump(u.file, u.from, u.to)}>
                      <span className="w-40 flex-none truncate font-mono text-2xs text-faint">{u.file}:{u.line}</span>
                      <span className="min-w-0 flex-1 truncate font-mono">{u.text}</span>
                      {u.declaration && <span className="flex-none text-2xs text-brand-fg">declared here</span>}
                    </button>
                  ))}
                </div>
              )}
              {panel === "history" && (
                <div className="py-1">
                  {deploys && !deploys.length && <p className="m-0 px-3 py-2 text-ui-sm text-muted">No deploys yet.</p>}
                  {deploys?.map((d) => (
                    <div key={d.id} className="flex items-center gap-3 px-3 py-1.5 text-ui-sm">
                      <span className="text-muted">{d.at ? new Date(d.at).toLocaleString() : ""}</span>
                      <span className="min-w-0 flex-1 truncate text-faint">{d.note || d.changes.map((c) => `${MARK[c.action][0]} ${c.kind} ${c.key}`).join(", ") || "files only"}</span>
                      <Button size="sm" variant="ghost" disabled={busy !== ""} onClick={() => rollback(d)}>Roll back</Button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </section>
        </main>
      </div>
      {palette && <Palette idx={idx} onPick={(item) => jump(item.file, item.from, item.to)} onClose={() => setPalette(false)} />}
      {renaming && <RenameBox from={renaming.split(/[:/]/).pop()} onDone={doRename} onClose={() => setRenaming(null)} />}
    </div>
    </Layout>
  );
}
