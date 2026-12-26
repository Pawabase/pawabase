import { Link, Outlet, useRouterState, type LinkProps } from "@tanstack/react-router";
import { BookOpen, ChevronsUpDown, Clock, Code, Database, FileText, Folder, House, LogOut, Menu as MenuIcon, Monitor, Moon, Radio, Settings, ShieldCheck, Sun, Table2, Users, Webhook, type LucideIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { setSession, useSession } from "@/api/session";
import { client } from "@/lib/query";
import { setTheme, useTheme, type Theme } from "@/lib/theme";
import { Button } from "@/ui/button";
import { Empty, ErrorNote } from "@/ui/layout";
import { LogoMark, Logo } from "@/ui/logo";
import { Overlays } from "@/ui/overlay";
import { MenuItem, Popover } from "@/ui/popover";
import SignIn from "./SignIn";

type Item = { to: LinkProps["to"]; label: string; icon: LucideIcon; also?: string[] };
const GROUPS: Item[][] = [
  [{ to: "/", label: "Overview", icon: House }],
  [
    { to: "/tables", label: "Tables", icon: Table2 },
    { to: "/sql", label: "SQL editor", icon: Database },
    { to: "/policies", label: "Policies", icon: ShieldCheck },
    { to: "/users", label: "Users", icon: Users, also: ["/sign-ins", "/roles", "/organisations", "/sign-in", "/emails"] },
    { to: "/files", label: "Files", icon: Folder },
  ],
  [
    { to: "/functions", label: "Functions", icon: Code },
    { to: "/jobs", label: "Jobs", icon: Clock },
    { to: "/webhooks", label: "Webhooks", icon: Webhook },
    { to: "/realtime", label: "Realtime", icon: Radio },
  ],
  [{ to: "/logs", label: "Logs", icon: FileText }, { to: "/api", label: "API docs", icon: BookOpen }, { to: "/settings", label: "Settings", icon: Settings }],
];

export function Shell() {
  const session = useSession();
  const [open, setOpen] = useState(false);
  const path = useRouterState({ select: (state) => state.location.pathname.replace(/^\/studio(?=\/|$)/, "") || "/" });
  const who = session?.admin.email;
  const last = useRef(who);
  // what one person read is not left for the next
  useEffect(() => { if (last.current && last.current !== who) client.clear(); last.current = who; }, [who]);
  useEffect(() => setOpen(false), [path]);
  useEffect(() => {
    const item = GROUPS.flat().find((one) => here(one, path));
    document.title = session && item ? `${item.label} · Pawabase` : "Pawabase";
  }, [path, session]);
  if (!session) return <><SignIn /><Overlays /></>;
  return (
    <div className="flex h-full max-md:flex-col">
      <div className="flex h-13 shrink-0 items-center gap-3 border-b border-line bg-chrome px-4 md:hidden">
        <button type="button" aria-label="Menu" aria-expanded={open} onClick={() => setOpen(!open)}><MenuIcon size={18} /></button><LogoMark size={24} />
      </div>
      {open && <div className="fixed inset-0 z-20 bg-overlay md:hidden" onClick={() => setOpen(false)} />}
      <nav aria-label="Pages" className={`flex w-54 shrink-0 flex-col border-r border-line bg-chrome max-md:fixed max-md:inset-y-0 max-md:left-0 max-md:z-30 max-md:w-64 ${open ? "" : "max-md:hidden"}`}>
        <Link to="/" className="flex h-13 shrink-0 items-center px-4"><Logo height={21} /></Link>
        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-2 pt-2 pb-4">
          {GROUPS.map((group, i) => (
            <div key={i} className="flex flex-col gap-px">
              {group.map((item) => {
                const { to, label, icon: Icon } = item;
                return <Link key={label} to={to} aria-current={here(item, path) ? "page" : undefined} className="flex h-control-sm items-center gap-2.5 rounded-control px-2 text-ui font-medium text-muted hover:bg-hover hover:text-fg aria-[current]:bg-press aria-[current]:text-fg max-md:h-9"><Icon size={16} strokeWidth={1.75} />{label}</Link>;
              })}
            </div>
          ))}
        </div>
        <Account email={session.admin.email} />
      </nav>
      <div className="min-h-0 min-w-0 flex-1"><Outlet /></div>
      <Overlays />
    </div>
  );
}
const here = ({ to, also = [] }: Item, path: string) => (to === "/" ? path === "/" : [to as string, ...also].some((at) => path === at || path.startsWith(`${at}/`)));

const THEMES: [Theme, string, LucideIcon][] = [["light", "Light", Sun], ["dark", "Dark", Moon], ["system", "Same as this device", Monitor]];
function Account({ email }: { email: string }) {
  const now = useTheme();
  return (
    <div className="border-t border-line p-2">
      <Popover
        label="Account" width={212}
        trigger={(props) => <button type="button" {...props} className="flex h-9 w-full items-center gap-2 rounded-control px-2 text-left text-ui hover:bg-hover"><span className="min-w-0 flex-1 truncate">{email}</span><ChevronsUpDown size={14} className="text-faint" /></button>}
      >
        {(close) => (
          <div className="flex flex-col p-1">
            {THEMES.map(([value, label, icon]) => <MenuItem key={value} icon={icon} aria-current={now === value} className="aria-[current=true]:bg-press" onClick={() => setTheme(value)}>{label}</MenuItem>)}
            <div className="my-1 border-t border-line" />
            <MenuItem icon={LogOut} onClick={() => { close(); setSession(null); }}>Sign out</MenuItem>
          </div>
        )}
      </Popover>
    </div>
  );
}
export const NotFound = () => <Empty title="This page does not exist"><Link to="/" className="text-ui font-medium underline underline-offset-4">Go to the overview</Link></Empty>;
export const Failed = ({ error, reset }: { error: unknown; reset: () => void }) => <div className="flex flex-col items-start gap-3 p-6"><ErrorNote error={error} /><Button onClick={reset}>Try again</Button></div>;
