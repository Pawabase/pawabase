// The top bar, one for every signed-in page: the dashboard (organization home, projects) and Studio (a project) share this frame, the
// brand, the breadcrumb pills, and the account cluster (the balance, and who is signed in).
import { Avatar, Button, cn, MenuAction, MenuEntry, MenuFoot, MenuHead, MenuList, MenuNote, Popover } from "@/shared/ui";
import { BrandMark } from "@/shared/ui/brandMark";
import { Icon } from "@/shared/dashboard/icons";
import { isManager } from "@/shared/lib/format";
import { MASK, useHiddenBalance, useOrgBilling } from "@/app/cloud/balance";
import { naira } from "@/shared/lib/money";
import { useEffect, useReducer } from "react";
import { onSession, signOut, who } from "@/app/cloud/pawabase";
import { setTheme, useTheme } from "@/app/core/theme";

/** The frame of the bar: the same height, rule and padding on every page. */
export function BarFrame({ className, children }) {
  return <header className={cn("relative z-35 flex h-bar w-full min-w-0 shrink-0 items-center gap-1.5 border-b border-line bg-chrome pr-3 pl-4 max-phone:pr-2", className)}>{children}</header>;
}

/** The mark alone, no wordmark. Put it inside the link that goes home. (`crowded` is kept so callers need not change.) */
// eslint-disable-next-line no-unused-vars
export function BarBrand({ crowded = false }) {
  return (
    <span className="inline-flex items-center" role="img" aria-label="Pawabase">
      <BrandMark size={24} />
    </span>
  );
}

/** Pills that read as a path (project, environment, organization): plain text with a wash on hover. */
export const crumbButton = "inline-flex h-control min-w-0 max-w-[280px] items-center gap-2 rounded-control border border-transparent bg-transparent pr-2 pl-1.5 text-ui font-medium-plus text-fg transition-colors duration-150 hover:bg-hover aria-expanded:bg-hover";
/** The little square with a name's first letter at the start of a pill. */
export const crumbTile = "grid size-[22px] shrink-0 place-items-center rounded-chip border border-line-strong bg-sunken text-2xs font-bold text-fg";
export const crumbSlash = <span aria-hidden="true" className="px-0.5 text-lead font-light text-line-strong">/</span>;

const firstName = (me) => String(me.name || "").trim().split(/\s+/)[0] || String(me.email || "").split("@")[0];

/** Light or dark, remembered in this browser and shared by the dashboard and Studio. */
function Appearance() {
  const mode = useTheme();
  const dark = mode === "dark";
  const choices = [["light", "sun", "Light"], ["dark", "moon", "Dark"]];
  return (
    <div className="flex items-center justify-between gap-3 px-3.5 pt-0.5 pb-3">
      <span className="text-ui-sm text-muted">Theme</span>
      <div role="radiogroup" aria-label="Theme" className="relative grid h-control w-[156px] grid-cols-2 rounded-control border border-line bg-sunken p-[3px]">
        <span aria-hidden="true"
          className="absolute top-[3px] bottom-[3px] left-[3px] w-[calc(50%-3px)] rounded-chip border border-line-strong bg-surface shadow-[0_1px_2px_rgb(0_0_0/0.12)] transition-transform duration-300 ease-[cubic-bezier(0.65,0,0.35,1)] motion-reduce:transition-none"
          style={{ transform: dark ? "translateX(100%)" : "translateX(0)" }} />
        {choices.map(([value, icon, label]) => {
          const on = mode === value;
          return (
            <button key={value} type="button" role="radio" aria-checked={on} onClick={(event) => setTheme(value, event.currentTarget)}
              className={cn("relative z-1 inline-flex items-center justify-center gap-1.5 rounded-chip text-ui-sm font-medium-plus transition-colors duration-200 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-brand",
                on ? "text-fg" : "text-faint hover:text-muted")}>
              <Icon key={`${value}-${on}`} name={icon} size={14} className={cn(on && "animate-turn")} />
              {label}
            </button>
          );
        })}
      </div>
    </div>
  );
}

/** What needs attention (Studio's advisor): the first few findings, each opening its page, and the way to all of them. */
export function Notifications({ notifications, close }) {
  const { findings, loading, open } = notifications;
  const shown = findings.slice(0, 3);
  return (
    <>
      <MenuHead title="Notifications" aside={findings.length || undefined} />
      {loading ? <MenuNote>Checking…</MenuNote> : findings.length === 0 ? (
        <div className="flex items-start gap-2.5 px-3.5 pt-1 pb-3 text-ok">
          <Icon name="check" size={16} className="mt-0.5 shrink-0" />
          <span><b className="block text-ui font-semibold text-fg">All clear</b><small className="block text-xs text-muted">Requests, jobs, flows and mail are healthy.</small></span>
        </div>
      ) : (
        <MenuList className="overflow-visible">
          {shown.map((f, i) => (
            <MenuEntry
              key={i}
              wrap
              className="items-start py-2"
              icon={<span className={cn("mt-1.5 size-2 shrink-0 rounded-full", f.severity === "critical" ? "bg-danger" : "bg-warn")} />}
              title={f.title}
              sub={f.message}
              onClick={() => { close(false); open(f); }}
            />
          ))}
          {findings.length > shown.length && <MenuNote>and {findings.length - shown.length} more</MenuNote>}
        </MenuList>
      )}
      <MenuList className="overflow-visible"><MenuAction icon="observability" className="h-[34px] text-fg" onClick={() => { close(false); open(null); }}>Open activity</MenuAction></MenuList>
    </>
  );
}

/** The name of an icon-only control, shown under it on hover or keyboard focus, and out of the way once its menu is open. */
export function BarTip({ label, children }) {
  return (
    <span className="group/tip relative inline-flex shrink-0">
      {children}
      <span role="tooltip" className="pointer-events-none absolute top-[calc(100%+6px)] left-1/2 z-50 -translate-x-1/2 rounded-chip border border-line-strong bg-float px-2 py-1 text-xs font-medium whitespace-nowrap text-fg opacity-0 shadow-md transition-opacity delay-75 duration-100 group-focus-within/tip:opacity-100 group-hover/tip:opacity-100 group-has-[[aria-expanded=true]]/tip:hidden">
        {label}
      </span>
    </span>
  );
}

/** A square icon button in the bar. */
export const barIconClass = "relative grid size-8 shrink-0 cursor-pointer place-items-center rounded-control border-0 bg-transparent text-muted transition-colors duration-150 hover:bg-hover hover:text-fg aria-expanded:bg-hover aria-expanded:text-fg";

/** The bell: what needs attention, in its own menu, with a mark on the bell while there is something. */
/** What needs attention, in a list. `trigger({ count, critical, label, ...props })` draws a different opener (Studio's sidebar row). */
export function NotificationBell({ notifications, trigger, align = "end" }) {
  if (!notifications) return null;
  const { findings } = notifications;
  const count = findings.length;
  const critical = findings.some((f) => f.severity === "critical");
  const label = count ? `${count} notification${count === 1 ? "" : "s"}` : "Notifications";
  const list = ({ close }) => <div className="min-h-0 overflow-y-auto pb-1"><Notifications notifications={notifications} close={close} /></div>;
  if (trigger) return <Popover label="Notifications" width={320} maxHeight={520} align={align} trigger={(props) => trigger({ count, critical, label, ...props })}>{list}</Popover>;
  return (
    <BarTip label={label}>
      <Popover
        label="Notifications"
        width={320}
        maxHeight={520}
        align={align}
        trigger={(props) => (
          <button type="button" className={barIconClass} aria-label={label} {...props}>
            <Icon name="bell" size={16} />
            {count > 0 && <span aria-hidden="true" className={cn("absolute top-1.5 right-1.5 size-2 animate-settle rounded-full ring-2 ring-chrome", critical ? "bg-danger" : "bg-warn")} />}
          </button>
        )}
      >
        {({ close }) => <div className="min-h-0 overflow-y-auto pb-1"><Notifications notifications={notifications} close={close} /></div>}
      </Popover>
    </BarTip>
  );
}

/** Who is signed in: their face and first name with a chevron, opening their account, organization, appearance and sign-out. */
/** Who is signed in and what they can reach: profile, security, sessions, the organization, appearance, sign out. */
function AccountBody({ me, org, go, close }) {
  const leave = async () => { await signOut(); go("/login"); };
  const account = (section = "") => (org ? `/${org}/account${section}` : "/account");
  const to = (path) => () => { close(false); go(path); };
  return (
    <>
      <div className="min-h-0 flex-1 overflow-y-auto">
      <div className="flex items-center gap-3 px-3.5 pt-3.5 pb-3">
        <Avatar name={me.name} email={me.email} src={me.picture} size={40} />
        <span className="flex min-w-0 flex-1 flex-col">
          <b className="truncate text-body font-semibold text-fg">{me.name || firstName(me)}</b>
          <span className="truncate text-xs text-muted">{me.email}</span>
        </span>
      </div>
      <MenuHead title="Account" />
      <MenuList className="overflow-visible">
        <MenuAction icon="account" className="h-[34px] text-fg" onClick={to(account())}>Profile</MenuAction>
        <MenuAction icon="secrets" className="h-[34px] text-fg" onClick={to(account("/security"))}>Security</MenuAction>
        <MenuAction icon="terminal" className="h-[34px] text-fg" onClick={to(account("/sessions"))}>Sessions</MenuAction>
      </MenuList>
      <MenuHead title="Organization" />
      <MenuList className="overflow-visible">
        {org && <MenuAction icon="org" className="h-[34px] text-fg" onClick={to(`/${org}`)}>Organization home</MenuAction>}
        {org && <MenuAction icon="settings" className="h-[34px] text-fg" onClick={to(`/${org}/settings`)}>Settings</MenuAction>}
        {org && <MenuAction icon="billing" className="h-[34px] text-fg" onClick={to(`/${org}/billing`)}>Billing</MenuAction>}
        <MenuAction icon="projects" className="h-[34px] text-fg" onClick={to("/orgs")}>All organizations</MenuAction>
      </MenuList>
      <div className="mt-1 border-t border-line pt-3"><Appearance /></div>
      </div>
      <MenuFoot><MenuAction icon="logout" className="h-[34px] text-fg" onClick={leave}>Sign out</MenuAction></MenuFoot>
    </>
  );
}

/** Who is signed in, as a row at the foot of Studio's sidebar: face, name and email, opening the account menu above it. */
export function SidebarAccount({ org, go }) {
  const me = useWho();
  if (!me) return null;
  return (
    <Popover
      label="Account"
      className="flex w-full min-w-0" panelClassName="shadow-none"
      width={248}
      maxHeight={780}
      align="start"
      trigger={(props) => (
        <button
          type="button"
          data-label={me.name || me.email}
          className="group/me flex h-12 w-full min-w-0 cursor-pointer items-center gap-2.5 rounded-card border border-line-strong bg-surface px-2 text-left transition-colors duration-150 hover:border-line-hover hover:bg-hover aria-expanded:border-line-hover aria-expanded:bg-hover navigation:group-data-[sidebar=collapsed]/shell:justify-center navigation:group-data-[sidebar=collapsed]/shell:border-transparent navigation:group-data-[sidebar=collapsed]/shell:bg-transparent navigation:group-data-[sidebar=collapsed]/shell:px-0"
          aria-label={`Account menu for ${me.name || me.email}`}
          {...props}
        >
          <Avatar name={me.name} email={me.email} src={me.picture} size={28} />
          <span className="flex min-w-0 flex-1 flex-col leading-tight navigation:group-data-[sidebar=collapsed]/shell:hidden">
            <span className="truncate text-ui font-semibold text-fg">{me.name || firstName(me)}</span>
            <span className="truncate text-2xs text-faint">{me.email}</span>
          </span>
          <Icon name="chevronDown" size={14} className="shrink-0 text-faint transition-[color,transform] duration-200 group-hover/me:text-fg group-aria-expanded/me:rotate-180 navigation:group-data-[sidebar=collapsed]/shell:hidden" />
        </button>
      )}
    >
      {({ close }) => <AccountBody me={me} org={org} go={go} close={close} />}
    </Popover>
  );
}

/** The account section on its own, for a menu that holds more than the account (Studio's project menu). */
export function AccountSection({ org, go, close }) {
  const me = useWho();
  if (!me) return null;
  return <AccountBody me={me} org={org} go={go} close={close} />;
}

function UserMenu({ me, org, go, compact = false, align = "end" }) {
  return (
    <Popover
      label="Account"
      panelClassName="shadow-none"
      width={300}
      maxHeight={780}
      align={align}
      trigger={(props) => compact ? (
        <button
          type="button"
          className="grid size-8 shrink-0 cursor-pointer place-items-center rounded-full border-0 bg-transparent p-0 transition-opacity duration-150 hover:opacity-85"
          aria-label={`Account menu for ${me.name || me.email}`}
          title={me.name ? `${me.name} · ${me.email}` : me.email}
          {...props}
        >
          <Avatar name={me.name} email={me.email} src={me.picture} size={28} />
        </button>
      ) : (
        <button
          type="button"
          className="group/me ml-1 inline-flex h-control max-w-[200px] shrink-0 cursor-pointer items-center gap-2 rounded-control border border-line bg-surface pr-2 pl-1 text-ui-sm font-medium-plus text-fg transition-colors duration-150 hover:border-line-strong hover:bg-hover aria-expanded:border-line-strong aria-expanded:bg-hover max-tablet:pr-1"
          aria-label={`Account menu for ${me.name || me.email}`}
          title={me.email}
          {...props}
        >
          <Avatar name={me.name} email={me.email} src={me.picture} size={24} />
          <span className="truncate tracking-[-0.005em] max-tablet:hidden">{firstName(me)}</span>
          <Icon name="chevronDown" size={12} className="shrink-0 text-faint transition-transform duration-200 group-hover/me:text-muted group-aria-expanded/me:rotate-180 max-tablet:hidden" />
        </button>
      )}
    >
      {({ close }) => <AccountBody me={me} org={org} go={go} close={close} />}
    </Popover>
  );
}

/**
 * The end of the bar: the organization's balance (a chip that opens Billing), then who is signed in.
 * `go(path, search?)` moves to another page: the dashboard navigates in place, Studio (a page of its own) loads it.
 */
/** Who is signed in, re-read whenever the session changes (a new token after a rename or a new picture, signing out). */
function useWho() {
  const [, changed] = useReducer((n) => n + 1, 0);
  useEffect(() => onSession(changed), []);
  return who();
}

/** States that need someone to act: the chip turns amber (red when projects are paused) and the panel says why. */
const ATTENTION = { overdue: "warn", capped: "warn", paused: "danger" };

/**
 * The balance at the end of the bar: a quiet pill with the amount and an eye that hides it (remembered on this device). The amount
 * opens a small panel: where the money comes from, this month so far, the limit, and the way to add more.
 */
function BalanceChip({ billing, org, go }) {
  const [hidden, toggleHidden] = useHiddenBalance();
  const tone = ATTENTION[billing.state];
  const free = billing.state === "free" && !billing.planCreditLeft && !billing.balance;
  // Money is shown as money: an organization paying nothing has a balance of ₦0, not a word.
  const amount = !billing.loaded ? "—" : free ? naira(0) : hidden ? MASK : naira(billing.credits);
  return (
    <div className={cn("inline-flex h-control shrink-0 items-stretch overflow-hidden rounded-control border text-ui-sm font-medium-plus tabular-nums max-phone:hidden",
      tone === "danger" ? "border-danger/40 bg-danger-soft" : tone === "warn" ? "border-warn/40 bg-warn-soft" : "border-line bg-surface")}>
      <Popover align="end" width={300} maxHeight={480} label="Balance" className="h-full self-stretch"
        trigger={(props) => (
          <button type="button" {...props} title="Balance"
            className="group/balance inline-flex h-full items-center gap-2 pr-2.5 pl-3 text-fg transition-colors hover:bg-hover aria-expanded:bg-hover">
            {tone && <span aria-hidden="true" className={cn("size-1.5 rounded-full", tone === "danger" ? "bg-danger" : "bg-warn")} />}
            <span className={cn("min-w-[52px] text-left", hidden && !free && "tracking-wider text-muted")}>{amount}</span>
          </button>
        )}>
        {({ close }) => <BalancePanel billing={billing} hidden={hidden} toggleHidden={toggleHidden}
          go={(path, search) => { close(false); go(path, search); }} org={org} />}
      </Popover>
      {!free && (
        <button type="button" onClick={toggleHidden} aria-label={hidden ? "Show balance" : "Hide balance"} title={hidden ? "Show balance" : "Hide balance"}
          className="grid w-8 place-items-center border-l border-line/70 text-faint transition-colors hover:bg-hover hover:text-fg">
          <Icon name={hidden ? "eye" : "eyeOff"} size={14} />
        </button>
      )}
    </div>
  );
}

/** The panel under the balance: the total, where it comes from, this month, and what to do next. */
function BalancePanel({ billing, hidden, toggleHidden, go, org }) {
  const show = (kobo) => (hidden ? MASK : naira(kobo));
  const tone = ATTENTION[billing.state];
  const manager = isManager(billing.role);
  const limitShare = billing.spendLimit ? Math.min(100, ((billing.month || 0) / billing.spendLimit) * 100) : null;
  const rows = [
    billing.planCreditLeft > 0 || !["", "Free"].includes(billing.planLabel) ? ["From your plan, left this month", show(billing.planCreditLeft)] : null,
    ["Credits bought", show(billing.balance), billing.balance < 0],
    ["Spent this month", show(billing.month)],
    billing.forecast != null && billing.forecast !== billing.month ? ["Expected by month end", show(billing.forecast)] : null,
  ].filter(Boolean);
  return (
    <div className="flex flex-col">
      <div className="flex items-start justify-between gap-3 px-4 pt-3.5">
        <span className="flex flex-col gap-0.5">
          <span className="text-2xs font-medium-plus tracking-wide text-faint uppercase">Available</span>
          <b className={cn("text-display-sm font-semibold tabular-nums", billing.credits < 0 && !hidden && "text-danger")}>{show(billing.credits)}</b>
        </span>
        <button type="button" onClick={toggleHidden} aria-label={hidden ? "Show amounts" : "Hide amounts"}
          className="mt-0.5 grid size-7 place-items-center rounded-control text-faint transition-colors hover:bg-hover hover:text-fg">
          <Icon name={hidden ? "eye" : "eyeOff"} size={15} />
        </button>
      </div>
      <div className="h-3" />
      {tone && billing.text && (
        <p className={cn("mx-3 mb-3 rounded-control border px-3 py-2 text-ui-sm leading-snug text-fg",
          tone === "danger" ? "border-danger/30 bg-danger-soft" : "border-warn/30 bg-warn-soft")}>{billing.text}</p>
      )}
      <dl className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-4 gap-y-2 border-t border-line px-4 py-3 text-ui-sm">
        {rows.map(([label, value, negative]) => (
          <div key={label} className="contents">
            <dt className="text-muted">{label}</dt>
            <dd className={cn("text-right tabular-nums text-fg", negative && !hidden && "text-danger")}>{value}</dd>
          </div>
        ))}
      </dl>
      {limitShare != null && (
        <div className="border-t border-line px-4 py-3">
          <div className="mb-1.5 flex items-baseline justify-between text-ui-sm">
            <span className="text-muted">Spending limit</span>
            <span className="tabular-nums text-fg">{hidden ? MASK : `${naira(billing.month || 0)} of ${naira(billing.spendLimit)}`}</span>
          </div>
          <div className="h-1.5 overflow-hidden rounded-full bg-sunken">
            <div className={cn("h-full rounded-full", limitShare >= 100 ? "bg-danger" : limitShare >= 80 ? "bg-warn" : "bg-brand")}
              style={{ width: `${hidden ? 0 : limitShare}%` }} />
          </div>
        </div>
      )}
      <div className="flex items-center justify-end gap-2 border-t border-line px-3 py-2.5">
        <Button size="sm" variant="ghost" onClick={() => go(`/${org}/billing`)}>Billing</Button>
        {manager && <Button size="sm" variant="primary" onClick={() => go(`/${org}/billing`, { buy: "open" })}><Icon name="plus" />Buy credits</Button>}
      </div>
    </div>
  );
}

/** The balance and the account menu. `show` picks one of them ("balance" or "user"); `compact` makes the account an avatar. */
export function AccountCluster({ org, go, show = "both", compact = false, align = "end" }) {
  const me = useWho();
  const plan = useOrgBilling(org);
  if (!me) return null;
  return (
    <>
      {show !== "user" && org && plan.loaded && <BalanceChip billing={plan} org={org} go={go} />}
      {show !== "balance" && <UserMenu me={me} org={org} go={go} compact={compact} align={align} />}
    </>
  );
}
