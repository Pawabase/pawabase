import { useEffect, useRef, useState } from "react";
import Layout from "@/app/shell/Layout";
import { Icon } from "@/shared/components/icons";
import { Button, cn, CopyText, ErrorNote, PageTabs, Skeleton, useToast } from "@/shared/components/ui";
import { patch, useApi } from "@/app/core/api";
import { connectionNow } from "@/app/core/host";
import Editor from "@/features/functions/Editor";
import { AskPawa } from "@/features/pawa/AskPawa";
import { usePawaPage } from "@/features/pawa/lib/state";
import Files, { MAIN } from "@/features/functions/Files";
import { formatted } from "@/features/functions/format";
import FunctionRuns from "@/features/functions/FunctionRuns";
import Overview from "@/features/functions/Overview";
import Settings from "@/features/functions/Settings";
import Triggers from "@/features/functions/Triggers";
import TryIt from "@/features/functions/TryIt";
import Versions from "@/features/functions/Versions";

const TABS = [["overview", "Overview"], ["code", "Code"], ["triggers", "Triggers"], ["runs", "Runs"], ["versions", "Versions"], ["settings", "Settings"]].map(([value, label]) => ({ value, label }));

const same = (a, b) => Object.keys(a).length === Object.keys(b).length && Object.entries(a).every(([file, code]) => b[file] === code);

/** One function. `tab` is the part the address names. */
export default function FunctionView({ name, tab: asked, onTab: setTab, onBack }) {
  const loaded = useApi(`/functions/${name}`);
  const latest = useRef({});
  const tab = TABS.some(({ value }) => value === asked) ? asked : "overview";
  const [draft, setDraft] = useState(null); // the files as edited, the main one among them; null until something changes
  const [path, setPath] = useState(MAIN); // the file in the editor
  const [problems, setProblems] = useState(null);
  const [busy, setBusy] = useState("");
  const [adding, setAdding] = useState(false);
  const toast = useToast();
  const tools = useRef(null);
  const tried = useRef(null); // the last answer of a try, for Pawa
  const was = useRef(null); // the live code this page last settled on
  const [laid, setLaid] = useState(null); // the deployed code, laid out to be read: that alone is not a change
  const deployed = loaded.data;
  const text = deployed?.source;
  useEffect(() => {
    if (text === undefined) return undefined;
    let here = true;
    const settle = (code) => {
      if (!here) return;
      setLaid(code);
      const next = { ...deployed.files, [MAIN]: code };
      const before = was.current;
      was.current = next;
      if (!before || same(before, next)) return;
      // The live code was changed under this page (by Pawa, a restore, someone else, or this page's own deploy). The editor follows,
      // unless it holds changes of its own.
      const { draft: mine } = latest.current;
      if (mine && !same(mine, before) && !same(mine, next)) { toast("The live code changed. Your own changes are still in the editor."); return; }
      setDraft(null);
      tools.current?.put(next);
    };
    formatted(text).then((made) => settle(made?.code ?? text), () => settle(text));
    return () => { here = false; };
  }, [deployed]); // eslint-disable-line react-hooks/exhaustive-deps -- read again only when the live code was
  const live = laid === null ? null : { ...deployed?.files, [MAIN]: laid };
  const docs = draft ?? live ?? {};
  const paths = Object.keys(docs).filter((file) => file !== MAIN).sort();
  const open = path in docs ? path : MAIN;
  const edited = Boolean(draft && live) && (Object.keys(draft).length !== Object.keys(live).length
    || Object.entries(draft).some(([file, code]) => code !== live[file] && !(file === MAIN && code === text)));
  latest.current = { draft };
  const sent = () => { const { [MAIN]: source, ...files } = docs; return { source, files }; };
  const url = `${connectionNow()?.apiUrl || ""}/functions/v1/${name}`;

  useEffect(() => {
    if (!edited) return undefined;
    const warn = (event) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [edited]);

  /** Run *work*; what the builder could not read is marked in the code, anything else is said. */
  const attempt = async (what, work) => {
    if (busy) return null;
    setBusy(what);
    try {
      const answer = await work();
      setProblems(null);
      return answer;
    } catch (error) {
      const found = error.body?.error?.details ?? error.body?.details ?? error.body?.detail;
      if (error.status === 422 && Array.isArray(found)) { setProblems(found); setTab("code"); setPath(found[0]?.file ?? MAIN); } else toast(error.message, "error");
      return null;
    } finally {
      setBusy("");
    }
  };
  const change = (next) => setDraft((was) => next(was ?? live));
  const write = (file, code) => change((all) => (file in all ? { ...all, [file]: code } : all));
  const add = (file) => { change((all) => ({ ...all, [file]: file.endsWith(".json") ? "{}\n" : "" })); setPath(file); };
  const rename = (from, to) => { change(({ [from]: code, ...all }) => ({ ...all, [to]: code })); if (open === from) setPath(to); };
  const remove = (file) => change(({ [file]: _gone, ...all }) => all);
  // a problem names its file; with none it is in the main one
  const inFile = (problem) => problem.file ?? MAIN;
  const deploy = async () => {
    if (!edited) return;
    const done = await attempt("deploy", async () => {
      const file = tools.current.open();
      const code = await tools.current.format();
      const { [MAIN]: source, ...files } = { ...docs, [file]: code };
      return patch(`/functions/${name}`, { source, files });
    });
    if (done) { toast("Deployed"); loaded.reload(); }
  };
  /** The editor starts again from the code that is live now. */
  const restored = async (now) => {
    setDraft(null);
    setProblems(null);
    setLaid(null);
    const made = await formatted(now.source).catch(() => null);
    setLaid(made?.code ?? now.source);
    loaded.reload();
  };
  /** Code Pawa wrote goes into the editor as a draft. */
  const take = ({ files }) => {
    change((all) => ({ ...all, ...files }));
    tools.current?.put(files);
    setProblems(null);
    setTab("code");
    setPath(files[open] === undefined ? Object.keys(files)[0] : open);
  };
  const stopped = problems?.length > 0;
  usePawaPage(!live ? null : {
    label: tab === "code" ? `${name}, ${open}${edited ? ", with your changes" : ""}` : `the function ${name}`,
    asks: stopped ? ["Fix what stopped the deploy", "Explain this problem"]
      : tab === "code" ? ["Explain this code", "Find mistakes in it", "Write a better version"]
      : tab === "triggers" ? ["What starts this function?", "Run it every morning at 9"]
      : tab === "versions" ? ["What changed in the last version?"]
      : ["What does this function do?", "Did it fail lately, and why?", "Show me how to call it from my app"],
    read: () => ({ function: { name, tab, file: open, files: docs, edited, problems: problems ?? [], selection: tab === "code" ? tools.current?.selection() ?? "" : "", ...(tried.current && { result: tried.current }) } }),
    takes: (made) => made.for === "function" && made.name === name,
    use: take,
  });
  const leave = () => { if (!edited || confirm("Leave without deploying your changes?")) onBack(); };

  return (
    <Layout title={name} full>
      <div className="flex h-full min-h-0 flex-col bg-canvas text-fg">
        <header className="flex min-h-14 flex-none flex-wrap items-center gap-x-3 gap-y-1 border-b border-line px-4 py-2">
          <Button size="sm" variant="ghost" onClick={leave}><Icon name="chevronLeft" size={13} />Functions</Button>
          <h1 className="text-body font-semibold">{name}</h1>
          <CopyText text={url} label="address" className="min-w-0 text-ui-sm text-muted max-phone:hidden" />
          <div className="ml-auto flex items-center gap-2">
            {edited && <span className="text-ui-sm text-muted">Not deployed</span>}
            {tab === "triggers" && <Button onClick={() => setAdding(true)}>New trigger</Button>}
            <Button variant="primary" busy={busy === "deploy"} disabled={!edited || Boolean(busy)} onClick={deploy} title="Deploy (⌘S)">Deploy</Button>
          </div>
        </header>
        <PageTabs tabs={TABS} value={tab} onChange={setTab} className="px-4" inset="none" />
        {loaded.error ? <div className="p-4"><ErrorNote error={loaded.error} /></div> : !deployed || laid === null ? <div className="p-4"><Skeleton /></div> : <>
          {/* the editor stays there under the other tabs, so what was typed and its undo history are kept */}
          <div className={cn("flex min-h-0 flex-1 max-tablet:flex-col", tab !== "code" && "hidden")}>
            <Files paths={paths} open={open} broken={(problems ?? []).map(inFile)} onOpen={setPath} onAdd={add} onRename={rename} onRemove={remove} />
            <div className="flex min-h-[260px] min-w-0 flex-1 flex-col">
              <div className="relative min-h-0 flex-1"><Editor tools={tools} path={open} paths={[MAIN, ...paths]} value={docs[open]} onChange={write} onSave={deploy} problems={problems} /></div>
              {problems?.length > 0 && (
                <ul className="m-0 max-h-32 flex-none list-none overflow-auto border-t border-line px-4 py-2 text-ui-sm text-danger">
                  {problems.map((p, i) => <li key={i}><Button variant="link" className="whitespace-normal text-left text-inherit!" onClick={() => setPath(inFile(p))}>{p.file ? `${p.file} ` : ""}{p.line ? `${p.file ? "line" : "Line"} ${p.line}: ` : p.file ? ": " : ""}{p.message}</Button></li>)}
                  <li className="mt-1.5"><AskPawa message="The deploy was refused. Fix what stopped it.">Fix it with Pawa</AskPawa></li>
                </ul>
              )}
            </div>
            <TryIt name={name} code={edited ? sent() : undefined} attempt={attempt} busy={busy} onAnswer={(answer) => { tried.current = answer; }} />
          </div>
          {tab === "runs" && <FunctionRuns name={name} />}
          {!["code", "runs"].includes(tab) && <div className="min-h-0 flex-1 overflow-auto p-4">
            {tab === "overview" && <Overview fn={deployed} url={url} onTab={setTab} />}
            {tab === "triggers" && <Triggers name={name} adding={adding} onAdd={() => setAdding(true)} onAdded={() => setAdding(false)} />}
            {tab === "versions" && <Versions fn={deployed} edited={edited} onRestored={restored} />}
            {tab === "settings" && <Settings fn={deployed} reload={loaded.reload} onDeleted={onBack} attempt={attempt} />}
          </div>}
        </>}
      </div>
    </Layout>
  );
}
