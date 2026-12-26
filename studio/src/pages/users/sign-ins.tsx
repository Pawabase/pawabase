import { useNavigate } from "@tanstack/react-router";
import { LogIn } from "lucide-react";
import { history } from "@/api/auth";
import { methodName } from "@/lib/providers";
import { useList } from "@/lib/query";
import { useUrl } from "@/lib/url";
import { Empty, Filter, List, Page, State, Time, Toolbar } from "@/ui";
import { UserTabs } from "./tabs";
import { browser } from "./user";

const KINDS: Record<string, string> = { sign_in: "Sign-in", sign_up: "Sign-up", sign_out: "Sign-out", recover: "Password reset", verify: "Email confirmed", mfa: "Second step" };
export default function SignIns() {
  const url = useUrl();
  const go = useNavigate();
  const [kind, success] = [url.get("kind"), url.get("success")];
  const query = useList(history({ kind, success, page: url.page }));
  return (
    <Page title="Users" tabs={<UserTabs />}>
      <Toolbar>
        <Filter any="Any kind" value={kind} onChange={(next) => url.set({ kind: next })} options={Object.entries(KINDS).map(([value, label]) => ({ value, label }))} />
        <Filter any="Any result" value={success} onChange={(next) => url.set({ success: next })} options={[{ value: "true", label: "Succeeded" }, { value: "false", label: "Failed" }]} />
      </Toolbar>
      <List query={query} filters={["kind", "success"]} id={(entry) => entry.id ?? `${entry.at}${entry.email}`} onOpen={(entry) => { if (entry.user_id) void go({ to: "/users/$id", params: { id: entry.user_id } }); }} empty={<Empty icon={LogIn} title="Nobody has signed in yet" />} columns={[
        { head: "When", cell: (entry) => <Time at={entry.at} /> },
        { head: "User", cell: (entry) => <span className="font-medium">{entry.email ?? "–"}</span> },
        { head: "What", cell: (entry) => KINDS[entry.kind] ?? entry.kind },
        { head: "With", cell: (entry) => <span className="text-muted">{methodName(entry.method)}</span> },
        { head: "Result", cell: (entry) => (entry.success ? <State tone="ok">Succeeded</State> : <State tone="danger">{entry.reason || "Failed"}</State>) },
        { head: "From", cell: (entry) => <span className="text-muted">{browser(entry.user_agent)}{entry.ip && `, ${entry.ip}`}</span> },
      ]} />
    </Page>
  );
}
