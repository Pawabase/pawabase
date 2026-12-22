// Studio's own page of the dashboard app (studio.html): the same pages self-hosted Studio shows, managing one project through its own
// server. It is a page of its own so that Studio's styles and the dashboard's never meet; it shares the dashboard's sign-in.
//
// The address is /<org>/projects/<slug>/studio/<Studio's own address>, e.g. /acme/shop/tables. Each visit loads
// what that page needs from the project's Studio API, exactly what self-hosted Studio's server loads for it (studio/pages.py).

import { createRoot } from "react-dom/client";
import { QueryClientProvider } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";
import "@xyflow/react/dist/style.css";
import "../index.css";
import "@fontsource-variable/geist";
import "@fontsource-variable/geist-mono";
import { applyTheme } from "./lib/theme";

applyTheme();
import PageLoader from "../components/PageLoader";
import ErrorBoundary from "./components/ErrorBoundary";
import { FrameSlot, StudioFrame } from "./components/Layout";
import { ArtContext } from "./components/illustrations";
import { ToastProvider } from "./components/ui";
import { enterOrg, getSession, onSession } from "../lib/pawabase";
import StatusPage, { isSignedOut, kindOf, signInAgain } from "../components/StatusPage";
import { queryClient } from "../lib/query";
import { connect, detectSelfHosted, forgetOperator, operatorPassword, selfHosted, signInOperator, studioSession } from "./lib/host";
import OperatorLogin from "./components/OperatorLogin";
import { ApiError, get } from "./lib/api";
import { host, setMoving, show, usePage } from "./lib/nav";
import { projectAddress, toBrowser, toStudio } from "../../studio-address.js";

const pages = import.meta.glob("./pages/**/*.jsx", { eager: true });

/** Definition sections share one generic editor, driven by the kind. */
const DEFINITION_KINDS = ["schemas", "policies", "routes", "subscriptions", "webhooks", "inbound-hooks", "schedules"];
/** Studio section → page. */
const SECTIONS = {
  ...Object.fromEntries(DEFINITION_KINDS.map((kind) => [kind, "Env/Definitions"])),
  database: "Env/Database", history: "Env/History", tables: "Env/Tables", topology: "Env/Topology", code: "Env/Code", flows: "Env/Flows", storage: "Env/Storage",
  users: "Env/Users", sso: "Env/EnterpriseSignIn", captcha: "Env/BotProtection", mail: "Env/Mail", status: "Env/Status", keys: "Env/Keys", secrets: "Env/Secrets",
  backups: "Env/Backups", import: "Env/Import", jobs: "Env/Activity", events: "Env/Events", "webhook-deliveries": "Env/WebhookDeliveries", pawa: "Env/Pawa", "inbound-calls": "Env/InboundCalls",
  realtime: "Env/Realtime", dashboards: "Env/Dashboards", traffic: "Env/Traffic", analytics: "Env/Analytics", observability: "Env/Analytics", logs: "Env/Logs", audit: "Env/Audit",
  // Activity was split into Traffic and Logs; its old addresses are sent on
  activity: "Env/Activity", alerts: "Env/Activity",
  usage: "Env/Usage", compute: "Env/Compute", integrations: "Env/Integrations", mcp: "Env/Mcp", explorer: "Env/Explorer", "api-docs": "Env/ApiDocs", settings: "Env/Settings",
};

function component(name) {
  const page = pages[`./pages/${name}.jsx`];
  if (!page) throw new Error(`Studio has no page ${name}`);
  return page.default;
}

class Missing extends Error {}

/** What one Studio address shows: ``{ component, props }``, or ``{ redirect }``. A project is one environment: pages are addressed by section alone. */
async function resolve(path, search, session) {
  const env = session.runtime.project.slug;
  const segments = path.split("/").filter(Boolean);
  if (segments.length === 0) {
    const overview = await get("/overview");
    return { component: "Env/Overview", props: { env, section: "overview", overview } };
  }
  if (segments[0] === "overview") return { redirect: "/" };
  if (segments[0] === "project-settings") return { redirect: `/settings?section=${encodeURIComponent(new URLSearchParams(search || "").get("section") || "project")}` };
  if (segments[0] === "flows" && segments.length === 2) {
    const name = segments[1];
    const [blocks, flow] = await Promise.all([get("/blocks"), name === "new" ? null : get(`/flows/${name}`)]);
    return { component: "Flows/Editor", props: { env, section: "flows", flow, blocks: blocks?.data ?? blocks } };
  }
  if (segments[0] === "integrations" && segments.length === 2) return { component: "Env/Integrations", props: { env, section: "integrations", integration: segments[1] } };
  const section = segments[0];
  if (section === "networking") return { redirect: "/settings?section=access" };
  if (section === "transformers") return { redirect: "/schemas" };
  if (segments.length !== 1 || !SECTIONS[section]) throw new Missing(`There is no Studio page at ${path}.`);
  return { component: SECTIONS[section], props: { env, section, kind: DEFINITION_KINDS.includes(section) ? section : null } };
}

/** The project as the one environment Studio's chrome still lists: ``[{ name, slug, project_id, is_default }]``. */
function environmentsOf(runtime) {
  const project = runtime?.project;
  return project ? [{ name: project.slug, slug: project.slug, project_id: project.id, is_default: true }] : [];
}

function here() {
  return { pathname: window.location.pathname, search: window.location.search };
}


function Rendered() {
  const page = usePage();
  if (!page.component) return null;
  const Page = page.component;
  // The frame (top bar, sidebar, terminal, guide) is mounted once and stays; each page's content goes into its slot.
  return (
    <ToastProvider>
      <ArtContext.Provider value={page.props.section}>
        <StudioFrame />
        <FrameSlot><ErrorBoundary resetKey={page.key}><Page key={page.key} {...page.props} /></ErrorBoundary></FrameSlot>
      </ArtContext.Provider>
    </ToastProvider>
  );
}

/** Signed out: Cloud's sign-in page, or, self-hosted, the operator's password screen (the tab is reloaded to show it). */
function leave() {
  if (selfHosted()) {
    forgetOperator();
    window.location.reload();
  } else signInAgain();
}

function Studio({ org, slug }) {
  const base = org ? `/${org}/${slug}` : "";
  const [location, setLocation] = useState(here);
  const [failure, setFailure] = useState(null);
  const [shown, setShown] = useState(false);
  const visits = useRef(0);
  const last = useRef(null);
  const path = toStudio(location.pathname.slice(base.length));

  const go = useCallback((to, { replace = false } = {}) => {
    const hash = window.location.hash;
    window.history[replace ? "replaceState" : "pushState"](null, "", to);
    setLocation(here());
    // pushState does not tell the open page. Activity's groups live in the hash, and a page's own sections live in ?section=.
    window.dispatchEvent(new Event("locationchange"));
    if (window.location.hash !== hash) window.dispatchEvent(new Event("hashchange"));
  }, []);

  const load = useCallback(async () => {
    const visit = ++visits.current;
    const url = `${path}${location.search}`;
    // once a page is up, moving to the next one runs the dotted strip under the top bar instead of the full loader
    if (shown) setMoving(true);
    let redirected = false;
    try {
      const connected = await connect(slug);
      // The project's runtime on every visit.
      const answer = await studioSession();
      const session = { ...answer, gateway_url: connected.apiUrl, runtime_name: connected.name };
      if (visit !== visits.current) return;
      if (!shown) await pause(Math.min(LOADER_MAX_EXTRA_MS, Math.max(0, LOADER_MIN_MS - performance.now())));
      if (visit !== visits.current) return;
      last.current = session;
      const result = await resolve(path, location.search, session);
      if (visit !== visits.current) return;
      if (result.redirect) {
        redirected = true;
        go(toBrowser(base, result.redirect), { replace: true });
        return;
      }
      show({ component: component(result.component), props: { ...session, studioProject: slug, envs: environmentsOf(session.runtime), ...result.props }, url, key: visit });
      setFailure(null);
      setShown(true);
    } catch (error) {
      if (visit !== visits.current) return;
      if (isSignedOut(error)) {
        leave();
        return;
      }
      const props = { ...(last.current || {}), envs: environmentsOf(last.current?.runtime) };
      if (error instanceof Missing || (error instanceof ApiError && error.status === 404)) {
        show({ component: component("Errors/NotFound"), props: { ...props, message: error.message }, url, key: visit });
        setShown(true);
      } else if (last.current) {
        show({ component: component("Errors/Unavailable"), props: { ...props, message: error.message, status: error.status, service: "studio" }, url, key: visit });
        setShown(true);
      } else {
        setFailure(error);
      }
    } finally {
      // a redirect is not the end of the move: the page it goes to is
      if (visit === visits.current && !redirected) setMoving(false);
    }
    // A page is loaded again when its address changes; ``?section=`` is the page's own state.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [slug, path, base, go]);

  useEffect(() => {
    host({ base, go: (to) => go(to), again: load });
  }, [base, go, load]);

  useEffect(() => {
    const back = () => setLocation(here());
    window.addEventListener("popstate", back);
    return () => window.removeEventListener("popstate", back);
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  if (failure) {
    const kind = kindOf(failure);
    return (
      <StatusPage
        kind={kind}
        error={failure}
        title={kind === "error" ? "Studio couldn't open this project" : undefined}
        lead={kind === "error" ? "Something went wrong while connecting to it. Your project and its data are safe." : undefined}
        onRetry={() => { setFailure(null); load(); }}
        home={org ? `/${org}/projects` : "/"}
        homeLabel={org ? "Back to projects" : "Try again"}
      />
    );
  }
  if (!shown) return <PageLoader label={openingLabel(slug)} />;
  return <Rendered />;
}

/** The loader stays up at least this long so it does not flash (it was 3 s, which made every project open feel slow), counted from when the page began loading: a slow network takes longer
 *  and is never cut short, a fast one waits no more than this. */
const LOADER_MIN_MS = 700;
const LOADER_MAX_EXTRA_MS = 700;
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** One line from the dashboard click to the first page: the name the dashboard stored, else the address's slug. */
function openingLabel(slug) {
  let name = "";
  try { name = sessionStorage.getItem("pb_opening") || ""; } catch { /* no storage: the slug will do */ }
  return `Opening ${name || slug || "your project"}`;
}

async function start() {
  await detectSelfHosted();
  const config = selfHosted();
  if (config) return startSelfHosted(config);
  // Signed out: straight to the sign-in page, before anything is drawn, so no loader flashes first.
  if (!getSession()) {
    signInAgain();
    return;
  }
  const match = projectAddress(window.location.pathname);
  if (!match) {
    window.location.replace("/");
    return;
  }
  // A session that ends while Studio is open (signed out in another tab, or it could not be renewed) goes to the sign-in page too.
  onSession((session) => {
    if (!session) signInAgain();
  });
  const root = createRoot(document.getElementById("app"));
  root.render(<PageLoader label={openingLabel(match.slug)} />);
  const { org, slug } = match;
  try {
    await enterOrg(org);
  } catch (error) {
    if (isSignedOut(error)) signInAgain();
    else window.location.replace("/orgs");
    return;
  }
  root.render(<QueryClientProvider client={queryClient}><Studio org={org} slug={slug} /></QueryClientProvider>);
}

/** The instance's own Studio: one project, so no organization and no project in the address (``/tables``). Asks for the operator password first. */
async function startSelfHosted(config) {
  const root = createRoot(document.getElementById("app"));
  const open = () => root.render(<QueryClientProvider client={queryClient}><Studio org="" slug={config.project} /></QueryClientProvider>);
  if (operatorPassword()) {
    try {
      await signInOperator(operatorPassword());
      return open();
    } catch {
      forgetOperator();
    }
  }
  root.render(<OperatorLogin project={config.project} onSignedIn={async (password) => { await signInOperator(password); open(); }} />);
}

start();
