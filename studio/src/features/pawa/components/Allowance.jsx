import { cn } from "@/shared/ui";
import { Link, orgSlug } from "@/app/core/nav";
import { envHref } from "@/app/shell/Layout";

const settings = (env) => `${envHref(env, "settings")}?section=ai`;

/** On a plan without Pawa: what it does, and where to get it. */
export function NotOnPlan() {
  const org = orgSlug();
  return (
    <div className="flex flex-col gap-2 pt-4">
      <p className="m-0 text-body font-semibold text-fg">Pawa isn't on the Free plan</p>
      <p className="m-0 text-ui-sm leading-[1.55] text-muted">It builds tables, access rules and functions for you, explains what is there, and finds what went wrong. Every paid plan has it.</p>
      {org && <a className="text-ui-sm text-brand-fg hover:underline" href={`/${org}/billing/plans`}>Choose a plan</a>}
    </div>
  );
}

/** The month's messages are gone: when they come back, and how to go on now. */
export function UsedUp({ plan, env }) {
  const extra = plan.extra?.on;
  return (
    <div className="rounded-card bg-control px-3 py-2.5 text-ui-sm text-muted">
      This project has used its {plan.allowed.toLocaleString()} messages for this month.{extra ? " Its extra messages are used up too, or the balance is empty." : " They start again on the 1st."}{" "}
      <Link className="text-brand-fg hover:underline" href={settings(env)}>{extra ? "See Pawa's settings" : "Turn on extra messages"}</Link>
    </div>
  );
}

/** How many messages are left, said only when few are. */
export function Left({ plan, env }) {
  if (!plan?.included || plan.allowed == null) return null;
  const extra = plan.left === 0 && plan.extra?.on;
  const left = extra ? plan.extra.left : plan.left;
  if (!extra && left > plan.allowed * 0.2) return null;
  return <Link href={settings(env)} className={cn("text-xs no-underline hover:underline", left < 5 ? "text-warn" : "text-faint")}>{left.toLocaleString()} {extra ? "extra " : ""}{left === 1 ? "message" : "messages"} left</Link>;
}
