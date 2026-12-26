import { useEffect, useState } from "react";
import Layout from "@/app/shell/Layout";
import { Button, EmptyState, PageHead, PageTabs } from "@/shared/components/ui";
import { useApi } from "@/app/core/api";
import { Incoming, OneIncoming } from "@/features/webhooks/Incoming";
import { OneOutgoing, Outgoing } from "@/features/webhooks/Outgoing";

const TABS = [{ value: "outgoing", label: "Outgoing" }, { value: "incoming", label: "Incoming" }];
const address = () => new URLSearchParams(window.location.search);

/** Both ways: other services told about events here, and the addresses they send to. The address names what is open: `?view=incoming&name=stripe`. */
export default function Webhooks() {
  const [at, setAt] = useState(address);
  const [adding, setAdding] = useState(false);
  useEffect(() => {
    const read = () => setAt(address());
    window.addEventListener("popstate", read);
    return () => window.removeEventListener("popstate", read);
  }, []);
  const go = (params) => {
    const url = new URL(window.location.href);
    url.search = new URLSearchParams(params).toString();
    window.history.pushState(window.history.state, "", url);
    setAt(address());
    setAdding(false);
  };
  const view = at.get("view") === "incoming" ? "incoming" : "outgoing";
  const name = at.get("name");
  const there = (more) => go({ ...(view === "incoming" && { view }), ...more });
  const list = useApi(view === "incoming" ? "/incoming-webhooks" : "/webhooks", { interval: 30_000 });
  if ([502, 503].includes(list.error?.status)) {
    return <Layout title="Webhooks"><PageHead title="Webhooks" /><EmptyState title="Webhooks isn't running in this project">It runs with Functions, and this project was set up without it.</EmptyState></Layout>;
  }
  if (name) {
    const One = view === "incoming" ? OneIncoming : OneOutgoing;
    return <Layout title={name}><One key={`${view} ${name}`} name={name} list={list} onBack={() => there({})} /></Layout>;
  }
  const List = view === "incoming" ? Incoming : Outgoing;
  return (
    <Layout title="Webhooks">
      <PageHead title="Webhooks" actions={<Button variant="primary" onClick={() => setAdding(true)}>New webhook</Button>} />
      <PageTabs className="mb-4" value={view} onChange={(next) => go(next === "incoming" ? { view: next } : {})} tabs={TABS} />
      <List list={list} adding={adding} onAdd={() => setAdding(true)} onClose={() => setAdding(false)} onOpen={(one) => there({ name: one })} />
    </Layout>
  );
}
