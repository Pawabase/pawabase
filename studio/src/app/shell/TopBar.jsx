import { Link, router } from "@/app/core/nav";
import { useQuery } from "@tanstack/react-query";
import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import { Icon } from "@/shared/components/icons";
import { Button, cn, MenuAction, MenuEntry, MenuHead, MenuList, MenuNote, NameTile, Popover } from "@/shared/components/ui";
import { envPath, useApi } from "@/app/core/api";
import { dashboardPage, rememberDashboardPage } from "@/app/core/codeView";
import { readTour, startTour } from "@/app/core/tour";
import { fn, listRecords, projectView } from "@/app/cloud/pawabase";
import { openSupport } from "@/app/cloud/support";
import { projectAddress } from "@/app/core/address.js";
import { onCloud, selfHosted } from "@/app/core/host";
import { setHeaderSlot } from "@/shared/ui/headerSlot";
import { BrandMark } from "@/shared/ui/brandMark";
import { Notifications } from "@/app/shell/Bar";
import { BuilderAvatar } from "@/features/pawa/components/BuilderAvatar";
import { togglePawa, usePawa } from "@/features/pawa/lib/state";

/** What Pawa's button says while it has something to say. */
const PAWA_SAYS = { working: "Pawa is working", asking: "Pawa needs you", happy: "Pawa is done" };

// The Connect panel is large and only opened on demand, so it loads when first asked for.
const Connect = lazy(() => import("@/features/connect/Connect"));

/** Ask Studio to open the Connect panel from anywhere (a page can offer "connect your app" as a link). */
export const openConnect = () => window.dispatchEvent(new Event("pawabase:connect"));

function envHref(env, section = "overview") {
  return section === "overview" ? "/" : `/${section}`;
}


/** The project Studio is showing, and the projects this person can open. */
function useProjects(runtime, envs, env, projectSlug) {
  // Cloud Studio shares the dashboard session. Ask Cloud for the projects this
  // person may access rather than relying on the current project's runtime.
  const cloudProjects = useQuery({
    queryKey: ["studio", "projects"],
    queryFn: () => listRecords("projects", { sort: "name", per_page: 200 }).then((page) => page.data.map(projectView)),
    staleTime: 30_000,
  });
  return useMemo(() => {
    const fromCloud = Array.isArray(cloudProjects.data);
    const list = cloudProjects.data || runtime?.projects || [];
    const current = (envs || []).find((e) => e.name === env);
    const project = list.find((p) => p.slug === projectSlug) || list.find((p) => p.id === current?.project_id) || null;
    const counts = Object.fromEntries(list.map((p) => [p.id, (envs || []).filter((e) => e.project_id === p.id).length]));
    return { projects: list, project, counts, current, fromCloud, loading: cloudProjects.isLoading };
  }, [runtime, envs, env, projectSlug, cloudProjects.data, cloudProjects.isLoading]);
}

/** The project's own name (Sell4me, not the runtime's) and the environment's short name (development, not its full key). */
export function useProjectLabel(runtime, envs, env) {
  const slug = typeof window === "undefined" ? undefined : projectAddress(window.location.pathname)?.slug;
  const { project, current } = useProjects(runtime, envs, env, slug);
  return { project: project?.name || runtime?.name || "Pawabase", env: current?.slug || env };
}

function SearchField({ value, onChange, placeholder }) {
  return (
    <div className="relative mx-2 mt-1.5 mb-2.5">
      <Icon name="search" size={16} className="pointer-events-none absolute top-1/2 left-3 z-1 -translate-y-1/2 text-faint" />
      <input className="h-9 pr-3 pl-9" value={value} onChange={(e) => onChange(e.target.value)} placeholder={placeholder} aria-label={placeholder} />
    </div>
  );
}

const paneHead = "flex h-9 items-center justify-between px-3 text-caption font-medium text-faint";

/**
 * Where you are: the project. The trigger is its name; the panel lists your projects so switching is one move.
 */
export function ContextSwitcher({ runtime, envs, env, section, confined, projectSlug, onCreate, variant }) {
  const { projects, project, counts, fromCloud, loading } = useProjects(runtime, envs, env, projectSlug);
  const notifications = useNotifications(env);
  const alerts = notifications?.findings.length || 0;
  const critical = notifications?.findings.some((f) => f.severity === "critical");
  const [query, setQuery] = useState("");
  const [focused, setFocused] = useState(null);
  const name = project?.name || runtime?.name || "Pawabase";
  const list = projects.length ? projects : [{ id: "_here", name, slug: projectSlug || "", state: "running", only: true }];
  const shown = list.filter((p) => `${p.name} ${p.slug}`.toLowerCase().includes(query.toLowerCase().trim()));
  const here = project?.id ?? "_here";
  const focus = list.find((p) => p.id === (focused ?? here)) || list[0];
  const isHere = focus?.id === here;
  const openProject = (p, close) => {
    close(false);
    if (fromCloud) {
      const org = projectAddress(window.location.pathname)?.org;
      if (org && p.slug !== projectSlug) window.location.assign(`/${org}/${p.slug}`);
      return;
    }
    const first = (envs || []).find((e) => e.project_id === p.id && e.is_default) || (envs || []).find((e) => e.project_id === p.id);
    if (first) router.visit(envHref(first.name, section || "overview"));
  };
  return (
    <Popover
      label="Projects"
      width={620}
      maxHeight={520}
      className={variant === "sidebar" ? "block w-full min-w-0" : "min-w-0 shrink"}
      panelClassName="overflow-y-hidden"
      trigger={(props) => variant === "sidebar" ? (
        <button
          type="button"
          data-tour="env-menu"
          data-label={name}
          title="Switch project"
          className="group flex h-11 w-full min-w-0 items-center gap-2.5 rounded-card border-0 bg-transparent px-1.5 text-left transition-colors duration-150 hover:bg-hover aria-expanded:bg-hover navigation:group-data-[sidebar=collapsed]/shell:justify-center navigation:group-data-[sidebar=collapsed]/shell:px-0"
          {...props}
          onClick={(event) => { setFocused(null); setQuery(""); props.onClick(event); }}
        >
          <span className="relative shrink-0">
            <NameTile name={name} seed={project?.slug || projectSlug || name} size={28} />
            {alerts > 0 && <span aria-label={`${alerts} notification${alerts === 1 ? "" : "s"}`} className={cn("absolute -top-0.5 -right-0.5 size-2 rounded-full ring-2 ring-chrome", critical ? "bg-danger" : "bg-warn")} />}
          </span>
          <span className="min-w-0 truncate text-heading font-semibold text-fg navigation:group-data-[sidebar=collapsed]/shell:hidden">{name}</span>
          <Icon name="chevronDown" size={14} className="shrink-0 text-faint transition-colors group-hover:text-muted navigation:group-data-[sidebar=collapsed]/shell:hidden" />
        </button>
      ) : (
        <button
          type="button"
          data-tour="env-menu"
          title="Switch project"
          className="group inline-flex h-control min-w-0 max-w-[420px] items-center gap-1.5 rounded-control border-0 bg-transparent px-1.5 text-ui transition-colors duration-150 hover:bg-hover aria-expanded:bg-hover"
          {...props}
          onClick={(event) => { setFocused(null); setQuery(""); props.onClick(event); }}
        >
          <span className="relative min-w-0 truncate font-medium-plus text-fg">
            {name}
            {alerts > 0 && <span aria-label={`${alerts} notification${alerts === 1 ? "" : "s"}`} className={cn("ml-1.5 inline-block size-1.5 -translate-y-0.5 rounded-full", critical ? "bg-danger" : "bg-warn")} />}
          </span>
          <Icon name="chevronDown" size={12} className="shrink-0 text-faint transition-[color,transform] duration-200 group-hover:text-muted group-aria-expanded:rotate-180" />
        </button>
      )}
    >
      {({ close }) => (
        <div className="flex max-h-[inherit] min-h-0 flex-col">
          <div className="grid min-h-0 flex-1 grid-cols-[240px_minmax(0,1fr)] max-phone:grid-cols-1">
            <section className="flex min-h-0 flex-col border-r border-line bg-sunken/40 max-phone:border-r-0 max-phone:border-b" aria-label="Projects">
              <div className={paneHead}><span>Projects</span><span>{loading ? "…" : list.length}</span></div>
              {list.length > 5 && <SearchField value={query} onChange={setQuery} placeholder="Find a project…" />}
              <MenuList role="listbox" aria-label="Projects" className="max-h-[360px] max-phone:max-h-[180px]">
                {shown.map((p) => {
                  const active = p.id === focus?.id;
                  return (
                    <button
                      key={p.id}
                      type="button"
                      role="option"
                      aria-selected={p.id === here}
                      onMouseEnter={() => setFocused(p.id)}
                      onFocus={() => setFocused(p.id)}
                      onClick={() => (p.id === here ? setFocused(p.id) : openProject(p, close))}
                      disabled={!p.only && (fromCloud ? p.state !== "running" : !counts[p.id])}
                      className={cn("flex h-11 w-full items-center gap-2.5 rounded-chip border-0 bg-transparent px-2 text-left transition-colors duration-150 hover:bg-hover focus-visible:bg-hover focus-visible:outline-none disabled:opacity-45", active && "bg-hover")}
                    >
                      <NameTile name={p.name} seed={p.slug || p.name} size={28} className={cn(p.id === here && "border-fg/40")} />
                      <span className="flex min-w-0 flex-1 flex-col">
                        <span className="truncate text-ui font-medium-plus text-fg">{p.name}</span>
                        <span className="truncate text-xs text-faint">{p.slug || "this project"}</span>
                      </span>
                      {p.id === here ? <Icon name="check" size={14} className="shrink-0 text-brand-fg" /> : <Icon name="chevronRight" size={13} className="shrink-0 text-faint" />}
                    </button>
                  );
                })}
                {shown.length === 0 && <MenuNote>No project matches “{query}”.</MenuNote>}
              </MenuList>
            </section>
            <section className="flex min-h-0 flex-col" aria-label="Project">
              <div className={paneHead}><span className="truncate">{focus?.name}</span></div>
              <div className="flex flex-1 flex-col items-center justify-center gap-3 px-6 py-8 text-center">
                <NameTile name={focus?.name} seed={focus?.slug || focus?.name} size={44} />
                <div>
                  <div className="text-ui font-medium-plus text-fg">{focus?.name}</div>
                  <div className="mt-0.5 text-xs text-faint">{isHere ? "You are in this project." : focus?.state === "running" ? "Open it to manage it." : `This project is ${focus?.state || "not ready"}.`}</div>
                </div>
                {!isHere && <Button variant="primary" size="sm" disabled={focus?.state !== "running"} onClick={() => openProject(focus, close)}>Open project<Icon name="chevronRight" size={13} /></Button>}
              </div>
              {notifications && (
                <div className="mt-auto border-t border-line pb-1" aria-label="Notifications">
                  <Notifications notifications={notifications} close={close} />
                </div>
              )}
            </section>
          </div>
          <div className="flex flex-wrap items-center gap-1 border-t border-line p-1.5 [&>*]:w-auto [&>*]:whitespace-nowrap">
            {env && (section === "code"
              ? <MenuAction as={Link} href={envHref(env, dashboardPage())} icon="overview" onClick={() => close(false)}>Dashboard</MenuAction>
              : <MenuAction as={Link} href={envHref(env, "code")} icon="code" onClick={() => close(false)}>Edit as code</MenuAction>)}
            {env && <MenuAction as={Link} href={`${envHref(env, "settings")}?section=project`} icon="projects" onClick={() => close(false)}>Project settings</MenuAction>}
          </div>
        </div>
      )}
    </Popover>
  );
}

/** A quiet square icon button in the top bar. */
function BarIcon({ className, ...props }) {
  return <Button variant="ghost" size="icon" className={cn("relative", className)} {...props} />;
}

/** What the platform says needs attention right now, for the profile menu: the same findings the Activity overview shows. */
export function useNotifications(env) {
  const system = useApi(env ? `${envPath(env)}/advisor` : null, { keep: 5 * 60_000 });
  // On Cloud, what there is to say about the project's updates.
  const project = onCloud ? projectAddress(window.location.pathname)?.slug : null;
  const updates = useQuery({ queryKey: ["updates.notices", project], queryFn: () => fn("updates.notices", { project }), enabled: !!project, staleTime: 5 * 60_000, retry: false });
  if (!env) return null;
  return {
    findings: [...(updates.data?.findings || []), ...(system.data?.findings || [])],
    loading: system.loading && !system.data,
    open: (finding) => router.visit(envHref(env, finding ? finding.page || "logs" : "traffic")),
  };
}

/** Help: the guide, the API reference and the keyboard shortcuts. Lives at the foot of the sidebar. */
export function HelpMenu({ env, confined, trigger, align = "end" }) {
  const seen = readTour();
  const resume = seen.status === "paused" && seen.step > 0;
  return (
    <Popover
      label="Help"
      width={300}
      align={align}
      trigger={trigger ? (props) => trigger({ ...props, resume }) : (props) => <BarIcon title="Help" aria-label="Help" {...props}><Icon name="help" size={16} /></BarIcon>}
    >
      {({ close }) => (
        <>
          <MenuList className="pt-1.5">
            {env && <MenuEntry icon="sparkle" title={resume ? "Resume the guide" : "Studio guide"} sub={resume ? `Pick up at step ${seen.step + 1}` : "A guided walk through Studio"} onClick={() => { close(false); startTour(resume ? { path: seen.path, step: seen.step } : {}); }} />}
            {env && <MenuEntry as="a" icon="book" title="API reference" sub="This project's live OpenAPI docs" trailing={<Icon name="external" size={13} className="text-faint" />} href={`/api-docs`} target="_blank" rel="noreferrer" onClick={() => close(false)} />}
            {!confined && <MenuEntry as={Link} icon="audit" title="Audit log" sub="Who changed what" href="/audit" onClick={() => close(false)} />}
            <MenuEntry icon="send" title="Contact support" sub="Ask a question or report a bug" onClick={() => { close(false); openSupport({ kind: "question" }); }} />
          </MenuList>
          <MenuHead title="Keyboard" />
          <dl className="m-0 grid grid-cols-[1fr_auto] gap-x-3 gap-y-1.5 px-3 pt-1 pb-3 text-ui-sm [&_dd]:m-0 [&_dd]:flex [&_dd]:gap-[3px] [&_dt]:text-muted">
            <dt>Search Studio</dt><dd><kbd>⌘</kbd><kbd>K</kbd></dd>
            <dt>Terminal</dt><dd><kbd>⌘</kbd><kbd>J</kbd></dd>
            <dt>Find in terminal</dt><dd><kbd>⌘</kbd><kbd>F</kbd></dd>
            <dt>Close a panel</dt><dd><kbd>Esc</kbd></dd>
          </dl>
        </>
      )}
    </Popover>
  );
}

/**
 * The page's own header, at the top of the content column (the sidebar runs the full height beside it): where you are on the left
 * (the section's icon and the breadcrumb); on the right the page's own actions, Help (a dropdown: the guide, the API reference,
 * support, shortcuts) and Ask Pawa, which opens Pawa over the page and says what it is doing while it is closed.
 * Everything else lives in the sidebar: notifications as a row, your account in the project menu, help at the foot. Connect still
 * opens from anywhere that asks for it (``openConnect``).
 */
export default function PageHeader({ env, envs, section, trail = { icon: null, steps: [] }, confined, onMenu, runtime, studioProject, onCreateEnv }) {
  const [connecting, setConnecting] = useState(false);
  const org = onCloud ? projectAddress(window.location.pathname)?.org : null;
  const home = org ? `/${org}/projects` : "/";
  const pawa = usePawa();
  const pawaSays = (!pawa.open && PAWA_SAYS[pawa.mood]) || "Ask Pawa";
  useEffect(() => rememberDashboardPage(section), [section]);
  useEffect(() => {
    const open = () => setConnecting(true);
    window.addEventListener("pawabase:connect", open);
    return () => window.removeEventListener("pawabase:connect", open);
  }, []);
  return (
    <header className="relative z-35 flex h-[56px] w-full min-w-0 shrink-0 items-center gap-2 border-b border-line bg-canvas pr-3 pl-3 max-navigation:pl-2">
      {/* the mark at the very left edge: on Cloud it leaves Studio for the organization's projects (a plain link: that page is the dashboard's) */}
      <a href={home} aria-label={org ? "All projects" : "Overview"} title={org ? "All projects" : "Overview"} className="grid size-8 shrink-0 place-items-center rounded-control transition-colors hover:bg-hover max-navigation:hidden">
        <BrandMark size={20} alt="" />
      </a>
      <span aria-hidden="true" className="h-4 w-px shrink-0 bg-line-strong max-navigation:hidden" />
      <div className="flex min-w-0 flex-1 items-center gap-1.5 max-navigation:pl-0">
        <BarIcon className="hidden max-navigation:grid" onClick={onMenu} aria-label="Open navigation"><Icon name="menu" size={16} /></BarIcon>
        <ContextSwitcher runtime={runtime} envs={envs} env={env} section={section} confined={confined} projectSlug={studioProject} onCreate={onCreateEnv} />
        <Icon name="chevronRight" size={11} className="shrink-0 text-faint opacity-60" />
        <nav className="flex min-w-0 items-center gap-1 overflow-x-clip text-ui" aria-label="Location">
          {trail.icon && <span className="mr-1 grid size-5 shrink-0 place-items-center text-muted [&_svg]:size-[17px]">{trail.icon}</span>}
          {trail.steps.map((step, i) => {
            const last = i === trail.steps.length - 1;
            return (
              <span key={i} className="inline-flex min-w-0 items-center gap-1 whitespace-nowrap">
                {i > 0 && <Icon name="chevronRight" size={11} className="shrink-0 text-faint opacity-60" />}
                {step.href && !last
                  ? <Link href={step.href} className="truncate rounded-chip px-1 py-0.5 text-muted no-underline hover:bg-hover hover:text-fg">{step.label}</Link>
                  : <span className={cn("truncate px-1", last ? "font-medium-plus text-fg" : "text-muted")} aria-current={last ? "page" : undefined}>{step.label}</span>}
              </span>
            );
          })}
        </nav>
      </div>
      <div className="flex min-w-0 shrink-0 items-center justify-end gap-2">
        {/* the open page's own actions (its PageHead puts them here), then Pawa */}
        <div ref={setHeaderSlot} className="flex items-center gap-2 empty:hidden [&_[data-tour=page-actions]]:gap-2" />
        {env && <Button size="sm" data-tour="connect" onClick={() => setConnecting(true)} title="Connect an app, a server or an AI assistant"><Icon name="link" size={15} /><span className="max-phone:hidden">Connect</span></Button>}
        <HelpMenu env={env} confined={confined} />
        {env && section !== "pawa" && !selfHosted() && (
          <Button size="sm" data-tour="ask-pawa" onClick={togglePawa} aria-expanded={pawa.open} aria-pressed={pawa.open} title="Ask Pawa (⌘I)" aria-label={pawaSays}>
            <BuilderAvatar size={16} mood={pawa.mood} ring />
            <span className="max-phone:hidden">{pawaSays}</span>
          </Button>
        )}
      </div>
      {connecting && env && (
        <Suspense fallback={null}>
          <Connect env={env} envs={envs} onClose={() => setConnecting(false)} />
        </Suspense>
      )}
    </header>
  );
}
