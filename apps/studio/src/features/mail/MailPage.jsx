// Mail, in four places: an overview of sending, templates (the brand kit opens from there), every sent message ("Write email" sends a
// one-off), and setup, where the provider and the address mail comes from are chosen.

import { useEffect, useState } from "react";
import Layout, { useSection } from "@/app/shell/Layout";
import { Button, PageHead, SectionTabs, Sheet } from "@/shared/components/ui";
import { Icon } from "@/shared/components/icons";
import { envPath, useApi } from "@/app/core/api";
import { MAIL_SECTIONS } from "@/app/core/sidebarSections";
import { Activity } from "@/features/mail/Activity";
import { Composer } from "@/features/mail/Composer";
import { Delivery, readMail } from "@/features/mail/Delivery";
import { Kit } from "@/features/mail/Kit";
import { Library } from "@/features/mail/Library";
import { Overview } from "@/features/mail/Overview";
import { TemplateWorkspace } from "@/features/mail/TemplateWorkspace";

const SECTIONS = MAIL_SECTIONS.map(([key]) => key);
/** Addresses from when Compose, Brand kit and Insights were tabs of their own. */
const LEGACY = { compose: ["activity", "compose"], kit: ["templates", "kit"], insights: ["overview", ""] };

/** The template being edited lives in the address, so a refresh or a shared link reopens it. */
function useTemplateParam() {
  const read = () => new URLSearchParams(window.location.search).get("template");
  const [name, setName] = useState(read);
  useEffect(() => {
    const back = () => setName(read());
    window.addEventListener("popstate", back);
    return () => window.removeEventListener("popstate", back);
  }, []);
  const set = (next) => {
    const url = new URL(window.location.href);
    if (next) { url.searchParams.set("template", next); url.searchParams.set("section", "templates"); } else url.searchParams.delete("template");
    window.history.pushState({}, "", url);
    setName(next);
  };
  return [name, set];
}

export default function Mail({ env }) {
  const base = envPath(env);
  const [section, setSection] = useSection(SECTIONS);
  const [template, setTemplate] = useTemplateParam();
  const [createSignal, setCreateSignal] = useState(0);
  const [composing, setComposing] = useState(false);
  const [filter, setFilter] = useState(null); // what Sent mail opens narrowed to, when a link in the overview asked
  const [branding, setBranding] = useState(false);
  const [message, setMessage] = useState(null);
  const setup = useApi(`${base}/mail/config`);
  const environment = useApi(base);
  const kitState = useApi(`${base}/mail/kit`);
  const kit = kitState.data ? { ...kitState.data, reload: kitState.reload } : null;
  const mail = readMail(environment.data?.infra?.mail);
  const sender = mail.senders.find((s) => s.default) || mail.senders[0];
  const defaultFrom = sender ? (sender.name ? `${sender.name} <${sender.email}>` : sender.email) : "";

  useEffect(() => {
    const old = LEGACY[new URLSearchParams(window.location.search).get("section")];
    if (!old) return;
    setSection(old[0]);
    if (old[1] === "compose") setComposing(true);
    if (old[1] === "kit") setBranding(true);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const go = (next, opts = {}) => {
    if (opts.create) setCreateSignal((n) => n + 1);
    setFilter(opts.status ? { status: opts.status } : null);
    // A filter or a message in the address belonged to the link that opened the page, not to the section chosen now.
    const url = new URL(window.location.href);
    for (const key of ["status", "source", "message", "minutes"]) url.searchParams.delete(key);
    window.history.replaceState(window.history.state, "", url);
    setSection(next);
  };
  const write = <Button onClick={() => setComposing(true)}><Icon name="send" />Write email</Button>;
  const create = <Button variant="primary" onClick={() => go("templates", { create: true })}><Icon name="plus" />New template</Button>;

  return (
    <Layout title="Mail">
      <SectionTabs groups={[{ title: "Mail", items: MAIL_SECTIONS }]} value={section} onChange={go} />
      {section === "overview" && <>
        <PageHead title="Mail" tab="Overview" description="Whether mail is going out, and what needs a look." actions={<>{write}{create}</>} />
        <div className="pt-1 pb-6"><Overview env={env} setup={setup.data} onGo={go} onOpenMessage={(id) => { setMessage(id); setSection("activity"); }} /></div>
      </>}
      {section === "templates" && <>
        <PageHead title="Templates" tab="Templates" description="Emails that flows and sign-in send by name. Edit visually, preview with sample values, publish when ready." actions={<><Button onClick={() => setBranding(true)}>Brand kit</Button>{create}</>} />
        <div className="pt-1 pb-6"><Library env={env} kit={kit} createSignal={createSignal} onOpen={setTemplate} /></div>
      </>}
      {section === "activity" && <>
        <PageHead title="Sent mail" tab="Sent mail" description="Every message, and what became of it." actions={write} />
        <div className="pt-1 pb-6"><Activity env={env} openId={message} onOpened={() => setMessage(null)} filter={filter} /></div>
      </>}
      {section === "delivery" && <>
        <PageHead title="Setup" tab="Setup" description="Who sends your mail, and from which address." />
        <div className="pt-1 pb-6"><Delivery env={env} environment={environment} setup={setup.data} onSaved={() => setup.reload()} /></div>
      </>}
      {branding && (
        <Sheet title="Brand kit" subtitle="Styles, colours, blocks and folders every template shares." icon="sparkle" onClose={() => setBranding(false)}>
          <Kit env={env} kit={kit} />
        </Sheet>
      )}
      {composing && (
        <Sheet title="Write email" subtitle="Send one message now or later, with or without a template." icon="send" onClose={() => setComposing(false)}>
          <Composer env={env} kit={kit} senders={mail.senders} defaultFrom={defaultFrom} onSent={(result) => { setComposing(false); setMessage(result.id); setSection("activity"); }} onSavedTemplate={(name) => { setComposing(false); setTemplate(name); }} />
        </Sheet>
      )}
      {template && <TemplateWorkspace env={env} name={template} kit={kit} onClose={() => setTemplate(null)} onRenamed={setTemplate} onDuplicated={setTemplate} />}
    </Layout>
  );
}
