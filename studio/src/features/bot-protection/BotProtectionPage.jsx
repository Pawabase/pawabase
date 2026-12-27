import Layout, { useSection } from "@/app/shell/Layout";
import { Loading, PageHead, SectionTabs, useAction } from "@/shared/components/ui";
import { useApi } from "@/app/core/api";
import { usePage } from "@/app/core/nav";
import { useState } from "react";
import { Activity, hasActivity, Install, Off, Overview, Settings, unblockAddress } from "@/features/users/auth/BotProtection";
import { AUTH, useAuthConfig } from "@/features/users/auth/shared";

const TABS = [["overview", "Overview", "pulse"], ["activity", "Activity", "audit"], ["settings", "Settings", "settings"], ["install", "Add to your site", "code"]];
const ABOUT = {
  overview: "How many checks were asked, passed, failed and blocked, and for which actions.",
  activity: "Who is blocked right now, and the latest requests that were refused.",
  settings: "When to check, how, which actions to protect, and how quickly to become suspicious.",
  install: "Protect your own forms: the widget for the page, and the check for your server.",
};

/** Users & auth → Bot protection. Looking (Overview, Activity) and changing (Settings) are separate tabs, so a table never sits among fields. */
export default function BotProtectionPage({ env }) {
  const base = ``;
  const [tab, setTab] = useSection(TABS.map(([key]) => key));
  const [hours, setHours] = useState(24);
  const config = useAuthConfig(env);
  const [run, busy] = useAction();
  const mode = (config.value.captcha || {}).mode || "off";
  const overview = useApi(`${base}/captcha`, { ...AUTH, params: { hours }, interval: 60000 });
  const unblock = async (address) => {
    if (await run(() => unblockAddress(base, address), "Unblocked")) overview.reload();
  };
  const off = config.state.data && mode === "off" && !hasActivity(overview.data);
  const { gateway_url: gatewayUrl } = usePage().props;
  return (
    <Layout title="Bot protection">
      <SectionTabs groups={[{ title: "Bot protection", items: TABS }]} value={tab} onChange={setTab} />
      <PageHead title={TABS.find(([key]) => key === tab)[1]} tab={TABS.find(([key]) => key === tab)[1]} description={ABOUT[tab]} />
      {tab === "settings" && <Settings config={config} base={base} health={overview.data?.health} />}
      {tab === "install" && <Install gatewayUrl={gatewayUrl} />}
      {(tab === "overview" || tab === "activity") && (off ? <Off onSetUp={() => setTab("settings")} /> : (
        <Loading state={overview}>
          {(data) => tab === "overview" ? <Overview data={data} hours={hours} onHours={setHours} /> : <Activity data={data} busy={busy} onUnblock={unblock} />}
        </Loading>
      ))}
    </Layout>
  );
}
