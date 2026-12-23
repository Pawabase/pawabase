import { Link, router, usePage } from "@/app/core/nav";
import { useMemo, useRef, useState } from "react";
import Layout, { envHref, useSection } from "@/app/shell/Layout";
import { Icon } from "@/shared/components/icons";
import { Alert, Badge, Button, Card, Field, Loading, Modal, PageHead, SectionTabs, Select, useAction } from "@/shared/components/ui";
import { EnvSaveBar, RESERVED_KEYS, useEnvSettings } from "@/features/settings/envSettings";
import AccessSettings from "@/features/settings/AccessSettings";
import BuilderSettings from "@/features/settings/BuilderSettings";
import ProjectSettings from "@/features/settings/ProjectSettings";
import UsageLimits from "@/features/settings/UsageLimits";
import { KeysPanel } from "@/features/keys/KeysPage";
import ComputeSettings from "@/features/settings/ComputeSettings";
import UpdatesSettings from "@/features/settings/UpdatesSettings";
import { del, envPath, patch } from "@/app/core/api";
import { selfHosted } from "@/app/core/host";
import { CloudOnly, WHY } from "@/shared/components/CloudOnly";
import { SETTINGS_SECTIONS } from "@/app/core/sidebarSections";

// What this project is called, how it speaks to your users, and who may call its API.
// How it is run (databases, storage, limits, the gateway) is not set here: Pawabase operates that.

const SETTINGS_HEAD = {
  project: ["Project", "This project's name and details, who can work on it, and moving or deleting it."],
  usage: ["Usage and limits", "What this project uses against what its plan allows."],
  ai: ["AI builder", "How many messages the builder answers this month, and extra messages paid from your balance."],
  compute: ["Compute", "The server this project runs on: its CPU, memory, disk and network over time, and room to grow."],
  updates: ["Updates", "The versions this project runs and how it keeps up to date."],
  access: ["API access", "Who may call this project's API: allowed origins, addresses and rate limits."],
  keys: ["API keys", "The keys your apps and servers use to call this project."],
};

/** The sections that need Pawabase Cloud. */
const onCloud = ["project", "usage", "ai", "compute", "updates"];

export default function Settings({ env, envs }) {
  const [active, setActive] = useSection(SETTINGS_SECTIONS.map(([key]) => key), "project");
  const { gateway_url, studioProject } = usePage().props;
  return (
    <Layout title="Settings">
      <SectionTabs groups={[{ title: "Settings", items: SETTINGS_SECTIONS }]} value={active} onChange={setActive} />
      <PageHead title={SETTINGS_HEAD[active][0]} description={SETTINGS_HEAD[active][1]} tab={SETTINGS_SECTIONS.find(([key]) => key === active)?.[1]} />
      {onCloud.includes(active) && selfHosted() && <CloudOnly title={SETTINGS_HEAD[active][0]} why={WHY[active === "usage" ? "usage" : active]} />}
      {active === "project" && !selfHosted() && <ProjectSettings slug={studioProject} env={env} />}
      {active === "usage" && !selfHosted() && <UsageLimits slug={studioProject} env={env} />}
      {active === "ai" && !selfHosted() && <BuilderSettings slug={studioProject} env={env} />}
      {active === "compute" && !selfHosted() && <ComputeSettings env={env} project={studioProject} tab={new URLSearchParams(window.location.search).get("tab") || "overview"} />}
      {active === "updates" && !selfHosted() && <UpdatesSettings slug={studioProject} env={env} />}
      {active === "access" && <div className="flex flex-col gap-4 mx-auto w-full max-w-[760px] flex flex-col gap-5"><AccessSettings env={env} /></div>}
      {active === "keys" && <KeysPanel env={env} envs={envs} gateway_url={gateway_url} inTabs />}
    </Layout>
  );
}
