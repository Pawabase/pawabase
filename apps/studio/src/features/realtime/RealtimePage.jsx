import RealtimeHealth from "@/features/observability/RealtimeHealth";
import { useState } from "react";
import Layout, { useSection } from "@/app/shell/Layout";
import { Connections, Overview, Playground, Protocols, Subscriptions } from "@/features/realtime/Realtime";
import { Channels } from "@/features/realtime/Channels";
import RealtimeSettings from "@/features/settings/RealtimeSettings";
import { REALTIME_SECTIONS } from "@/app/core/sidebarSections";
import { Icon } from "@/shared/components/icons";
import { useRealtimeSocket } from "@/features/realtime/lib/realtime";

export default function Realtime({ env }) {
  const [tab, setTab] = useSection(REALTIME_SECTIONS.map(([key]) => key), "playground");
  const [watching, setWatching] = useState(null);
  const socket = useRealtimeSocket(env);
  const watch = (channel) => { setWatching(channel); setTab("playground"); };
  return (
    <Layout title="Realtime" full>
      <div className="realtime-workspace flex h-full min-h-0 w-full flex-col [&_button:focus-visible]:outline-2 [&_button:focus-visible]:-outline-offset-2 [&_button:focus-visible]:outline-brand">
        <header className="flex shrink-0 animate-fade items-center justify-between gap-4 border-b border-line px-6 py-[18px] max-phone:flex-wrap max-phone:items-start max-phone:p-4 [&_h1]:mb-[5px] [&_h1]:text-display-sm [&_h1]:tracking-[-0.035em] [&_p]:text-xs [&_p]:leading-relaxed [&_p]:text-muted"><div><h1>Realtime</h1><p>Subscribe to channels, inspect events, and publish messages.</p></div><span className={`inline-flex items-center gap-[7px] text-2xs whitespace-nowrap text-muted [&_i]:size-1.5 [&_i]:rounded-full [&_i]:bg-faint [&.connected_i]:bg-ok [&.connected_i]:animate-breathe ${socket.status === "open" ? "connected" : ""}`}><i />{socket.status === "open" ? "Connected" : socket.status === "connecting" ? "Connecting…" : "Reconnecting…"}</span></header>
        <nav className="flex shrink-0 items-center gap-5 overflow-x-auto border-b border-line px-6 max-phone:gap-4 max-phone:px-4 [&_button]:flex [&_button]:items-center [&_button]:gap-[7px] [&_button]:border-b-2 [&_button]:border-transparent [&_button]:py-[13px] [&_button]:text-xs [&_button]:whitespace-nowrap [&_button]:text-muted [&_button]:transition-colors [&_button:hover]:text-fg [&_button.active]:border-brand [&_button.active]:text-fg" aria-label="Realtime views">{REALTIME_SECTIONS.map(([key, label, icon]) => <button key={key} type="button" className={tab === key ? "active" : ""} aria-current={tab === key ? "page" : undefined} onClick={() => setTab(key)}><Icon name={icon} size={15} />{label}</button>)}</nav>
        <div className="flex min-h-0 flex-1 flex-col [&[hidden]]:hidden [&>*]:min-h-0 [&>*]:flex-1" hidden={tab !== "playground"}><Playground env={env} socket={socket} initialChannel={watching} onConsumedInitial={() => setWatching(null)} /></div>
        {tab !== "playground" && <section className="min-h-0 flex-1 overflow-auto px-6 pb-8 [&>[data-bleed]]:min-h-0 [&>[data-bleed]]:border-b-0 [&>[data-bleed]]:px-0 [&>[data-bleed]]:py-5">
      {tab === "overview" && <div className="flex flex-col gap-6 py-6"><Overview env={env} /><RealtimeHealth env={env} /></div>}
      {tab === "channels" && <Channels env={env} onWatch={watch} />}
      {tab === "connections" && <Connections env={env} />}
      {tab === "subscriptions" && <Subscriptions env={env} onWatch={watch} />}
      {tab === "protocols" && <Protocols env={env} />}
      {tab === "settings" && <div className="pt-1 pb-6"><RealtimeSettings env={env} /></div>}
        </section>}
      </div>
    </Layout>
  );
}
