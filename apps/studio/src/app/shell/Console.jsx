import { router } from "@/app/core/nav";
import { useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "@/shared/components/icons";
import { del, get, patch, post, envPath } from "@/app/core/api";
import { runHttp } from "@/app/core/httpcommand";
import { startTour } from "@/app/core/tour";

const SECTIONS = [
  "overview", "database", "tables", "schemas", "policies", "routes", "explorer",
  "flows", "subscriptions", "schedules", "webhooks", "inbound-hooks", "mail-templates",
  "users", "storage", "realtime", "versions", "traffic", "logs", "audit", "jobs", "events", "observability", "keys", "secrets", "settings",
];

const READ_COMMANDS = [
  ["resources", "List table definitions", "resources"], ["schemas", "List schemas", "schemas"],
  ["policies", "List policies", "policies"],
  ["routes", "List custom routes", "routes"],
  ["subscriptions", "List event subscriptions", "subscriptions"], ["schedules", "List schedules", "schedules"],
  ["webhooks", "List webhooks", "webhooks"], ["inbound-hooks", "List inbound hooks", "inbound-hooks"],
  ["mail-templates", "List mail templates", "mail-templates"], ["storage", "List storage buckets", "buckets"],
  ["keys", "List API keys", "keys"], ["secrets", "List secret names", "secrets"], ["versions", "List API versions", "versions"],
];

const COMMANDS = [
  ["help", "Show every command and example"], ["clear", "Clear console output"], ["close", "Close the console"],
  ["status", "Show the current environment"], ["tour", "Open the Studio guide"], ["blocks", "List available Flow blocks"],
  ["flows", "List flows"], ["flows run <name> [json] --confirm", "Run a Flow now"], ["flows runs [name]", "List recent Flow runs"],
  ["data list <resource> [limit]", "List resource records"], ["data get <resource> <id>", "Read one record"],
  ["data create <resource> <json> --confirm", "Create a record"], ["data update <resource> <id> <json> --confirm", "Update a record"],
  ["data delete <resource> <id> --confirm", "Delete a record"], ["events", "List recent events"],
  ["events emit <name> <json> --confirm", "Emit a platform event"], ["jobs", "List jobs"],
  ["jobs retry <id> --confirm", "Retry a failed job"], ...SECTIONS.map((section) => [`open ${section}`, `Open ${section.replaceAll("-", " ")}`]),
  ...READ_COMMANDS.map(([name, description]) => [name, description]), ["users [search]", "List application users"],
  ["roles", "List application roles"], ["organizations", "List application organizations"],
  ["http get <path> [key==value] [--headers {…}]", "Call your API like curl: --as anon|user, --expect 200, --save <name>"],
  ["http post <path> key=value done:=true [-d json]", "Send data (key=value, key:=json, -H 'Name: v', -X METHOD); writes need --confirm"],
  ["http run <name> | http saved", "Replay or list saved requests"], ["login <email> <password>", "Make http requests as an application user"],
  ["whoami", "Show who http requests are made as"], ["logout", "Go back to anonymous requests"],
  ["realtime channels", "List active realtime channels"], ["realtime connections", "List realtime connections"], ["realtime activity", "Show realtime activity"],
];

function parseJson(text, fallback = {}) {
  if (!text?.trim()) return fallback;
  return JSON.parse(text);
}

function commandLine(command) {
  return command.replace(/\s+--confirm$/, "").trim();
}

function scalar(value) {
  if (value === null || value === undefined) return "—";
  if (typeof value === "object") return Array.isArray(value) ? `[${value.length} items]` : "{…}";
  return String(value);
}

function terminalOutput(value) {
  if (typeof value === "string") return value;
  if (value === null || value === undefined) return "OK";
  const rows = Array.isArray(value) ? value : value.data;
  if (Array.isArray(rows)) {
    if (!rows.length) return "No results.";
    const columns = [...new Set(rows.flatMap((row) => Object.keys(row || {})))].slice(0, 6);
    const width = Object.fromEntries(columns.map((column) => [column, Math.max(column.length, ...rows.slice(0, 20).map((row) => scalar(row?.[column]).slice(0, 28).length))]));
    const line = (row) => columns.map((column) => scalar(row?.[column]).slice(0, 28).padEnd(width[column])).join("  ");
    return `${line(Object.fromEntries(columns.map((column) => [column, column])))}\n${columns.map((column) => "─".repeat(width[column])).join("  ")}\n${rows.slice(0, 20).map(line).join("\n")}${rows.length > 20 ? `\n… ${rows.length - 20} more result(s)` : ""}`;
  }
  if (typeof value === "object") return Object.entries(value).map(([key, item]) => `${key}: ${scalar(item)}`).join("\n");
  return String(value);
}

const HELP_TEXT = ["PawaBase Console — commands", "", ...COMMANDS.map(([name, description]) => `  ${name.padEnd(44)} ${description}`), "", "Tip: press Tab to complete a command. Add --confirm to commands that run or change state."].join("\n");

const newTab = (id) => ({ id, name: `terminal ${id}`, input: "", lines: [], busy: false, history: [], historyIndex: -1 });

export default function Console({ env }) {
  const [open, setOpen] = useState(false);
  const [tabs, setTabs] = useState(() => [newTab(1)]);
  const [active, setActive] = useState(1);
  const [counter, setCounter] = useState(1);
  const [maximized, setMaximized] = useState(false);
  const [searching, setSearching] = useState(false);
  const [query, setQuery] = useState("");
  const [match, setMatch] = useState(0);
  const tab = tabs.find((item) => item.id === active) || tabs[0];
  const patchTab = (id, fn) => setTabs((items) => items.map((item) => (item.id === id ? { ...item, ...fn(item) } : item)));
  const { input, lines, busy, history, historyIndex } = tab;
  const setInput = (value) => patchTab(tab.id, () => ({ input: value }));
  const setHistoryIndex = (value) => patchTab(tab.id, () => ({ historyIndex: value }));
  const addTab = () => {
    const id = counter + 1;
    setCounter(id);
    setTabs((items) => [...items, newTab(id)]);
    setActive(id);
    setOpen(true);
  };
  const closeTab = (id) => {
    if (tabs.length === 1) { setOpen(false); setTabs([newTab(counter + 1)]); setActive(counter + 1); setCounter(counter + 1); return; }
    const rest = tabs.filter((item) => item.id !== id);
    setTabs(rest);
    if (active === id) setActive(rest[rest.length - 1].id);
  };
  const inputRef = useRef(null);
  const outputRef = useRef(null);
  const base = env ? envPath(env) : null;
  const suggestions = useMemo(() => {
    const query = input.toLowerCase().trim();
    return COMMANDS.filter(([name, description]) => !query || `${name} ${description}`.toLowerCase().includes(query)).slice(0, 7);
  }, [input]);

  useEffect(() => {
    const onKey = (event) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "j") {
        event.preventDefault();
        setOpen((value) => !value);
      }
      if (event.key === "Escape") setOpen(false);
    };
    // The top bar's terminal button asks for the dock the same way the shortcut does.
    const toggle = () => setOpen((value) => !value);
    window.addEventListener("keydown", onKey);
    window.addEventListener("pawabase:console", toggle);
    return () => { window.removeEventListener("keydown", onKey); window.removeEventListener("pawabase:console", toggle); };
  }, []);

  useEffect(() => { if (open) setTimeout(() => inputRef.current?.focus(), 0); }, [open]);
  useEffect(() => {
    if (open && outputRef.current) outputRef.current.scrollTop = outputRef.current.scrollHeight;
  }, [lines, open]);
  if (!env) return null;

  const requireConfirmation = (raw) => {
    if (!raw.includes("--confirm")) throw new Error("This command changes data. Run it again with --confirm.");
  };
  const run = async (raw) => {
    const trimmed = raw.trim();
    if (!trimmed || busy) return;
    const id = tab.id;
    const append = (command, output, error = false) => patchTab(id, (t) => ({ lines: [...t.lines, { command, output: terminalOutput(output), error }] }));
    patchTab(id, (t) => ({ input: "", historyIndex: -1, history: [trimmed, ...t.history.filter((item) => item !== trimmed)].slice(0, 50) }));
    if (trimmed === "clear") { patchTab(id, () => ({ lines: [] })); return; }
    if (trimmed === "close") { setOpen(false); return; }
    if (trimmed === "help") { append(trimmed, HELP_TEXT); return; }
    if (trimmed === "tour") { setOpen(false); startTour(); return; }
    if (trimmed === "status") { append(trimmed, { environment: env }); return; }
    if (["hello", "hi", "hey"].includes(trimmed.toLowerCase())) { append(trimmed, "PawaBase Console ready. Type help to see 42 commands."); return; }
    if (/^(http|login|logout|whoami)(\s|$)/i.test(trimmed)) {
      try {
        patchTab(id, () => ({ busy: true }));
        append(trimmed, await runHttp(trimmed, { env, post }));
      } catch (error) { append(trimmed, error.message || String(error), true); } finally { patchTab(id, () => ({ busy: false })); }
      return;
    }
    const clean = commandLine(trimmed);
    const [first, second, third] = clean.split(/\s+/, 3);
    try {
      patchTab(id, () => ({ busy: true }));
      let output;
      if (first === "open" && SECTIONS.includes(second)) {
        router.visit(second === "overview" ? "/" : `/${second}`);
        output = { opened: second };
      } else if (clean === "blocks") output = await get("/blocks");
      else if (READ_COMMANDS.some(([name]) => name === clean)) {
        const [, , path] = READ_COMMANDS.find(([name]) => name === clean);
        output = await get(`${base}/${path}`);
      } else if (first === "users") output = await get(`/users`, { service: "auth", params: second ? { search: second } : {} });
      else if (clean === "roles") output = await get(`/roles`, { service: "auth" });
      else if (clean === "organizations") output = await get(`/orgs`, { service: "auth" });
      else if (first === "realtime" && ["channels", "connections", "activity"].includes(second || "activity")) output = await get(`/${second || "activity"}`, { service: "realtime" });
      else if (clean === "flows") output = await get(`${base}/flows`);
      else if (first === "flows" && second === "runs") output = await get(`${base}/flow-runs`, { params: third ? { flow: third } : {} });
      else if (first === "flows" && second === "run") {
        requireConfirmation(trimmed);
        const rest = clean.replace(/^flows\s+run\s+/, ""); const space = rest.indexOf(" ");
        output = await post(`${base}/flows/${space < 0 ? rest : rest.slice(0, space)}/run`, { input: parseJson(space < 0 ? "" : rest.slice(space + 1)) });
      } else if (first === "data" && second === "list") {
        const [resource, limit] = clean.replace(/^data\s+list\s+/, "").split(/\s+/, 2);
        output = await get(`${base}/resources/${resource}/records`, { params: { per_page: limit || 50 } });
      } else if (first === "data" && second === "get") {
        const [resource, id] = clean.replace(/^data\s+get\s+/, "").split(/\s+/, 2); output = await get(`${base}/resources/${resource}/records/${id}`);
      } else if (first === "data" && ["create", "update", "delete"].includes(second)) {
        requireConfirmation(trimmed);
        const rest = clean.replace(/^data\s+\w+\s+/, ""); const [resource, id, ...json] = rest.split(/\s+/);
        if (second === "create") output = await post(`${base}/resources/${resource}/records`, parseJson([id, ...json].join(" ")));
        if (second === "update") output = await patch(`${base}/resources/${resource}/records/${id}`, parseJson(json.join(" ")));
        if (second === "delete") output = await del(`${base}/resources/${resource}/records/${id}`);
      } else if (clean === "events") output = await get(`${base}/events`);
      else if (first === "events" && second === "emit") {
        requireConfirmation(trimmed); const rest = clean.replace(/^events\s+emit\s+/, ""); const space = rest.indexOf(" ");
        output = await post(`${base}/events`, { name: space < 0 ? rest : rest.slice(0, space), payload: parseJson(space < 0 ? "" : rest.slice(space + 1)) });
      } else if (clean === "jobs") output = await get(`${base}/jobs`);
      else if (first === "jobs" && second === "retry") { requireConfirmation(trimmed); output = await post(`${base}/jobs/${third}/retry`); }
      else throw new Error("Unknown command. Run help to see available commands.");
      append(trimmed, output ?? { ok: true });
    } catch (error) { append(trimmed, error.message || String(error), true); } finally { patchTab(id, () => ({ busy: false })); }
  };

  const needle = query.trim().toLowerCase();
  const matches = needle ? lines.flatMap((line, index) => [line.command, line.output].some((text) => text.toLowerCase().includes(needle)) ? [index] : []) : [];
  const focusMatch = (next) => {
    if (!matches.length) return;
    const at = (next + matches.length) % matches.length;
    setMatch(at);
    outputRef.current?.querySelector(`[data-line="${matches[at]}"]`)?.scrollIntoView({ block: "center" });
  };
  const mark = (text) => {
    if (!needle) return text;
    const parts = [];
    let rest = text;
    let at = rest.toLowerCase().indexOf(needle);
    while (at >= 0) {
      parts.push(rest.slice(0, at), <mark key={parts.length}>{rest.slice(at, at + needle.length)}</mark>);
      rest = rest.slice(at + needle.length);
      at = rest.toLowerCase().indexOf(needle);
    }
    parts.push(rest);
    return parts;
  };
  return (
    <div className={`dock shrink-0 flex flex-col bg-surface border-t border-t-line-strong [&.open_.dock-btn]:bg-sunken [&.max_.term]:h-[min(78vh,_calc(100vh_-_160px))] min-h-[var(--spacing-dock)] ${open ? "open" : ""} ${maximized ? "max" : ""}`}>
      {open && (
        <section className="flex h-[min(340px,42vh)] flex-col bg-(--term-bg) font-mono text-ui-sm text-(--term-text) [--term-bg:#121316] [--term-blue:#8FB8E8] [--term-green:#8CC98F] [--term-line:#1a1f27] [--term-muted:#70757D] [--term-panel:#121316] [--term-red:#E0705C] [--term-text:#FCF8F5] [&_pre]:m-[2px_0_0] [&_pre]:whitespace-pre-wrap [&_pre]:text-[var(--term-text)] [&_pre]:text-ui-sm [&_pre.term-err]:text-[var(--term-red)] [&_mark]:bg-[#70757D] [&_mark]:text-white [&_mark]:rounded-xs [&_mark]:shadow-none [scrollbar-color:#1a1f27_transparent]" aria-label="Pawabase terminal">
          <div className="term-head flex items-stretch justify-between bg-[var(--term-panel)] border-b border-b-(--term-line) min-h-[35px] font-sans">
            <div className="term-tabs flex items-stretch min-w-0 overflow-x-auto [&_>_.term-icon]:m-[auto_6px] [&::-webkit-scrollbar]:h-2 [&::-webkit-scrollbar]:w-2.5" role="tablist">
              {tabs.map((item) => (
                <div key={item.id} role="tab" aria-selected={item.id === tab.id} className={`term-tab flex items-center gap-[7px] p-[0_8px_0_14px] text-[var(--term-muted)] text-ui-sm cursor-pointer border-r border-r-(--term-line) whitespace-nowrap border-t-2 border-t-transparent [&:hover]:text-[var(--term-text)] [&:hover]:bg-[#1a1f27] [&.on]:bg-[var(--term-bg)] [&.on]:text-white [&.on]:border-t-[#FCF8F5] [&_button]:grid [&_button]:place-items-center [&_button]:w-6 [&_button]:h-6 [&_button]:m-[auto_0] [&_button]:border-0 [&_button]:rounded-sm [&_button]:bg-none [&_button]:text-[var(--term-muted)] [&_button]:cursor-pointer [&_button]:p-0 [&_button:hover]:bg-[#1a1f27] [&_button:hover]:text-white ${item.id === tab.id ? "on" : ""}`} onClick={() => setActive(item.id)}>
                  <Icon name="terminal" size={13} />
                  <span>{item.name}</span>
                  <button type="button" aria-label={`Close ${item.name}`} onClick={(event) => { event.stopPropagation(); closeTab(item.id); }}><Icon name="x" size={12} /></button>
                </div>
              ))}
              <button type="button" className="term-icon grid place-items-center w-6 h-6 m-[auto_0] border-0 rounded-sm bg-none text-[var(--term-muted)] cursor-pointer p-0 [&:hover]:bg-[#1a1f27] [&:hover]:text-white [&.on]:bg-[#1a1f27] [&.on]:text-white" onClick={addTab} title="New terminal" aria-label="New terminal"><Icon name="plus" size={15} /></button>
            </div>
            <div className="term-tools flex items-center gap-0.5 pr-2">
              <button type="button" className={`term-icon grid place-items-center w-6 h-6 m-[auto_0] border-0 rounded-sm bg-none text-[var(--term-muted)] cursor-pointer p-0 [&:hover]:bg-[#1a1f27] [&:hover]:text-white [&.on]:bg-[#1a1f27] [&.on]:text-white ${searching ? "on" : ""}`} onClick={() => { setSearching((value) => !value); setQuery(""); }} title="Search" aria-label="Search terminal"><Icon name="search" size={15} /></button>
              <button type="button" className="term-icon grid place-items-center w-6 h-6 m-[auto_0] border-0 rounded-sm bg-none text-[var(--term-muted)] cursor-pointer p-0 [&:hover]:bg-[#1a1f27] [&:hover]:text-white [&.on]:bg-[#1a1f27] [&.on]:text-white" onClick={() => patchTab(tab.id, () => ({ lines: [] }))} title="Clear" aria-label="Clear terminal"><Icon name="trash" size={15} /></button>
              <button type="button" className="term-icon grid place-items-center w-6 h-6 m-[auto_0] border-0 rounded-sm bg-none text-[var(--term-muted)] cursor-pointer p-0 [&:hover]:bg-[#1a1f27] [&:hover]:text-white [&.on]:bg-[#1a1f27] [&.on]:text-white" onClick={() => setMaximized((value) => !value)} title={maximized ? "Restore size" : "Maximize"} aria-label={maximized ? "Restore size" : "Maximize terminal"}><Icon name={maximized ? "minimize" : "maximize"} size={15} /></button>
              <button type="button" className="term-icon grid place-items-center w-6 h-6 m-[auto_0] border-0 rounded-sm bg-none text-[var(--term-muted)] cursor-pointer p-0 [&:hover]:bg-[#1a1f27] [&:hover]:text-white [&.on]:bg-[#1a1f27] [&.on]:text-white" onClick={() => setOpen(false)} title="Close (Esc)" aria-label="Close terminal"><Icon name="x" size={15} /></button>
            </div>
          </div>
          {searching && (
            <div className="[&_input]:h-auto [&_input]:min-h-0 [&_input]:rounded-chip [&_input]:border [&_input]:border-(--term-line) [&_input]:bg-[#1a1f27] [&_input]:px-2 [&_input]:py-[3px] [&_input]:text-(--term-text) [&_input:focus]:border-[#FCF8F5] [&_input:focus]:ring-0 flex items-center gap-2 p-[6px_12px] bg-[var(--term-panel)] border-b border-b-(--term-line) text-[var(--term-muted)] font-sans text-xs [&_input]:flex-1 [&_input]:min-w-0 [&_input]:max-w-[320px] [&_input]:border border-(--term-line) [&_input]:rounded-xs [&_input]:bg-[#1a1f27] [&_input]:text-[var(--term-text)] [&_input]:p-[3px_8px] [&_input]:font-inherit [&_input]:outline-none [&_input]:shadow-none [&_input:focus]:border-[#FCF8F5] [&_input:focus]:shadow-none">
              <Icon name="search" size={14} />
              <input autoFocus value={query} onChange={(event) => { setQuery(event.target.value); setMatch(0); }} onKeyDown={(event) => { if (event.key === "Enter") focusMatch(match + (event.shiftKey ? -1 : 1)); if (event.key === "Escape") { setSearching(false); setQuery(""); } }} placeholder="Find in output" spellCheck={false} />
              <span>{needle ? (matches.length ? `${match + 1} of ${matches.length}` : "No results") : ""}</span>
              <button type="button" className="term-icon grid place-items-center w-6 h-6 m-[auto_0] border-0 rounded-sm bg-none text-[var(--term-muted)] cursor-pointer p-0 [&:hover]:bg-[#1a1f27] [&:hover]:text-white [&.on]:bg-[#1a1f27] [&.on]:text-white" onClick={() => focusMatch(match - 1)} aria-label="Previous match"><Icon name="chevronUp" size={14} /></button>
              <button type="button" className="term-icon grid place-items-center w-6 h-6 m-[auto_0] border-0 rounded-sm bg-none text-[var(--term-muted)] cursor-pointer p-0 [&:hover]:bg-[#1a1f27] [&:hover]:text-white [&.on]:bg-[#1a1f27] [&.on]:text-white" onClick={() => focusMatch(match + 1)} aria-label="Next match"><Icon name="chevronDown" size={14} /></button>
            </div>
          )}
          <div ref={outputRef} className="term-out flex-1 overflow-auto p-[10px_16px] leading-[1.55] bg-[var(--term-bg)] [&::-webkit-scrollbar]:h-2 [&::-webkit-scrollbar]:w-2.5 [&::-webkit-scrollbar-thumb]:bg-[#1a1f27]" onClick={() => !window.getSelection()?.toString() && inputRef.current?.focus()}>
            {!lines.length && <pre className="term-hello text-[#FCF8F5]!">{"Pawabase terminal\nType help for commands. Tab completes. Up arrow recalls history.\n\n"}</pre>}
            {lines.map((line, index) => (
              <div key={index} data-line={index} className="term-entry mb-2.5">
                <div className="term-cmd text-[var(--term-text)]"><span className="term-ps text-[var(--term-green)] [&_b]:font-semibold"><b>pawabase</b>@{env}</span><span className="term-path text-[var(--term-blue)] ml-1.5"> ~</span> $ {mark(line.command)}</div>
                <pre className={line.error ? "term-err" : ""}>{mark(line.output)}</pre>
              </div>
            ))}
          </div>
          <div className="[&_input]:h-auto [&_input]:min-h-0 [&_input]:rounded-none [&_input]:border-0 [&_input]:bg-transparent [&_input]:p-0 [&_input]:text-(--term-text) [&_input]:shadow-none [&_input:focus]:ring-0 [&_input:focus]:shadow-none [&_.term-path]:ml-0 flex gap-2 items-center p-[8px_16px] bg-[var(--term-bg)] border-t border-t-(--term-line) [&_input]:flex-1 [&_input]:min-w-0 [&_input]:border-0 [&_input]:outline-none [&_input]:shadow-none [&_input]:appearance-none [&_input]:p-0 [&_input]:rounded-none [&_input]:bg-transparent [&_input]:text-[var(--term-text)] [&_input]:font-inherit [&_input]:caret-[#70757D]">
            <span className="term-ps text-[var(--term-green)] [&_b]:font-semibold"><b>pawabase</b>@{env}</span><span className="term-path text-[var(--term-blue)] ml-1.5">~</span><span>$</span>
            <input
              ref={inputRef}
              value={input}
              onChange={(event) => setInput(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") run(input);
                if (event.key === "ArrowUp") { event.preventDefault(); const next = Math.min(historyIndex + 1, history.length - 1); setHistoryIndex(next); setInput(history[next] || ""); }
                if (event.key === "ArrowDown") { event.preventDefault(); const next = Math.max(historyIndex - 1, -1); setHistoryIndex(next); setInput(next < 0 ? "" : history[next] || ""); }
                if (event.key === "Tab") { event.preventDefault(); if (suggestions.length) setInput(suggestions[0][0]); }
                if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "f") { event.preventDefault(); setSearching(true); }
              }}
              placeholder={busy ? "running…" : ""}
              disabled={busy}
              spellCheck={false}
              autoComplete="off"
            />
          </div>
        </section>
      )}
      <div className="dockbar flex items-center gap-3 h-[38px] p-[0_12px] text-ui-sm text-muted border-t border-t-line bg-canvas">
        <button type="button" data-tour="terminal" className="dock-btn shrink-0 inline-flex items-center gap-2 h-[26px] p-[0_10px] border-0 rounded-sm bg-none text-fg font-inherit font-semibold text-ui-sm cursor-pointer [&:hover]:bg-sunken [&_kbd]:font-mono [&_kbd]:text-2xs [&_kbd]:text-faint" aria-expanded={open} onClick={() => setOpen((value) => !value)} title="Terminal (⌘/Ctrl J)">
          <Icon name="terminal" size={15} />
          <span>Terminal</span>
          <kbd className="max-phone:hidden">⌘J</kbd>
        </button>
        <span className="dock-env ml-auto min-w-0 truncate font-mono text-xs" title={env}>{env}</span>
        <button type="button" className="dock-chevron grid place-items-center w-[26px] h-[26px] border-0 rounded-full bg-none text-muted cursor-pointer [&:hover]:bg-sunken [&:hover]:text-fg" onClick={() => setOpen((value) => !value)} aria-label={open ? "Collapse terminal" : "Expand terminal"}>
          <Icon name={open ? "chevronDown" : "chevronUp"} size={15} />
        </button>
      </div>
    </div>
  );
}
