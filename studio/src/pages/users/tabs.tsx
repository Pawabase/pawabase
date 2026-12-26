import { Link, type LinkProps } from "@tanstack/react-router";

const TABS: [LinkProps["to"], string][] = [["/users", "Users"], ["/roles", "Roles"], ["/organisations", "Organisations"], ["/sign-in", "Sign-in"], ["/emails", "Emails"], ["/sign-ins", "History"]];
export const UserTabs = () => (
  <nav aria-label="Users" className="flex shrink-0 gap-1 overflow-x-auto border-b border-line px-4 [scrollbar-width:none] max-sm:px-2">
    {TABS.map(([to, label]) => <Link key={label} to={to} activeOptions={{ exact: true, includeSearch: false }} className="relative flex h-9 shrink-0 items-center px-2 text-ui font-medium text-faint hover:text-fg aria-[current]:text-fg aria-[current]:after:absolute aria-[current]:after:inset-x-2 aria-[current]:after:bottom-0 aria-[current]:after:h-0.5 aria-[current]:after:bg-fg">{label}</Link>)}
  </nav>
);
