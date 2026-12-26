import { useEffect, useRef, useState } from "react";
import Layout from "@/app/shell/Layout";
import { Icon } from "@/shared/components/icons";
import { Button, cn, CopyText, ErrorNote, PageTabs, Skeleton, useToast } from "@/shared/components/ui";
import { patch, useApi } from "@/app/core/api";
import { connectionNow } from "@/app/core/host";
import Editor from "@/features/functions/Editor";
import { formatted } from "@/features/functions/format";
import FunctionRuns from "@/features/functions/FunctionRuns";
import Overview from "@/features/functions/Overview";
import Settings from "@/features/functions/Settings";
import Triggers from "@/features/functions/Triggers";
import TryIt from "@/features/functions/TryIt";
import Versions from "@/features/functions/Versions";

const TABS = [["overview", "Overview"], ["code", "Code"], ["triggers", "Triggers"], ["runs", "Runs"], ["versions", "Versions"], ["settings", "Settings"]].map(([value, label]) => ({ value, label }));

/** One function. `tab` is the part the address names. */
export default function FunctionView({ name, tab: asked, onTab: setTab, onBack }) {
  const loaded = useApi(`/functions/${name}`);
  const tab = TABS.some(({ value }) => value === asked) ? asked : "overview";
  const [source, setSource] = useState(null); // as edited; null until something is typed
  const [problems, setProblems] = useState(null);
  const [busy, setBusy] = useState("");
  const [adding, setAdding] = useState(false);
  const toast = useToast();
  const tools = useRef(null);
  const [laid, setLaid] = useState(null); // the deployed code, laid out to be read: that alone is not a change
  const deployed = loaded.data;
  const text = deployed?.source;
  useEffect(() => {
    if (text === undefined) return undefined;
    let here = true;
    formatted(text).then((made) => { if (here) setLaid(made?.code ?? text); }, () => { if (here) setLaid(text); });
    return () => { here = false; };
  }, [text]);
  const edited = source !== null && source !== text && source !== laid;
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
      if (error.status === 422 && Array.isArray(found)) { setProblems(found); setTab("code"); } else toast(error.message, "error");
      return null;
    } finally {
      setBusy("");
    }
  };
  const deploy = async () => {
    if (!edited) return;
    if (await attempt("deploy", async () => patch(`/functions/${name}`, { source: await tools.current.format() }))) { toast("Deployed"); loaded.reload(); }
  };
  /** The editor starts again from the code that is live now. */
  const restored = async (live) => {
    setSource(null);
    setProblems(null);
    setLaid(null);
    const made = await formatted(live.source).catch(() => null);
    setLaid(made?.code ?? live.source);
    loaded.reload();
  };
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
            <div className="flex min-h-[260px] min-w-0 flex-1 flex-col">
              <div className="relative min-h-0 flex-1"><Editor tools={tools} value={laid} onChange={setSource} onSave={deploy} problems={problems} /></div>
              {problems?.length > 0 && (
                <ul className="m-0 max-h-32 flex-none list-none overflow-auto border-t border-line px-4 py-2 text-ui-sm text-danger">
                  {problems.map((p, i) => <li key={i}>{p.line ? `Line ${p.line}: ` : ""}{p.message}</li>)}
                </ul>
              )}
            </div>
            <TryIt name={name} source={edited ? source : undefined} attempt={attempt} busy={busy} />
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
