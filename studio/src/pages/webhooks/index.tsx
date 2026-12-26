import { Plus } from "lucide-react";
import { useState } from "react";
import { useUrl } from "@/lib/url";
import { Button, Page, Tabs } from "@/ui";
import { Deliveries, Outgoing } from "./outgoing";
import { Incoming, ReceivedList } from "./incoming";

const TABS = [{ value: "outgoing", label: "Outgoing" }, { value: "deliveries", label: "Deliveries" }, { value: "incoming", label: "Incoming" }, { value: "received", label: "Received" }];
export default function Webhooks() {
  const url = useUrl();
  const tab = url.get("tab") || "outgoing";
  const [adding, setAdding] = useState(false);
  return (
    <Page
      title="Webhooks" tabs={<Tabs value={tab} tabs={TABS} onChange={(next) => url.set({ tab: next === "outgoing" ? null : next, q: null, state: null, endpoint: null, source: null, on: null, open: null })} />}
      actions={(tab === "outgoing" || tab === "incoming") && <Button variant="primary" icon={Plus} onClick={() => setAdding(true)}>{tab === "outgoing" ? "New webhook" : "New address"}</Button>}
    >
      {tab === "deliveries" ? <Deliveries /> : tab === "incoming" ? <Incoming adding={adding} onAdd={setAdding} /> : tab === "received" ? <ReceivedList /> : <Outgoing adding={adding} onAdd={setAdding} />}
    </Page>
  );
}
