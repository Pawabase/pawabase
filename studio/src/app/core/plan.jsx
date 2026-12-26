// What the project's plan lets it see. Cloud sets the plan on the project's server, which refuses what is not in it; Studio asks here first,
// so a page says it in one line instead of failing. An instance you run yourself has no plan and everything.
import { orgSlug } from "@/app/core/nav";
import { buttonClass, EmptyState } from "@/shared/components/ui";

let plan = null;

/** Called as a project opens, before any page draws. */
export const setPlan = (found) => { plan = found || null; };
export const planName = () => plan?.plan || null;
/** Whether the plan includes *part* (``audience``, ``queries``, ``sso``…). */
export const inPlan = (part) => !plan?.without?.includes(part);
/** The ranges the plan reaches back to. */
export const withinPlan = (ranges) => (plan?.analytics_days ? ranges.filter(([minutes]) => minutes <= plan.analytics_days * 1440) : ranges);

/** The ranges the plan keeps log lines for. */
export const withinLogs = (ranges) => (plan?.log_days ? ranges.filter(([minutes]) => minutes <= plan.log_days * 1440) : ranges);
/** *days*, or as far back as the plan reaches. */
export const reachDays = (days) => Math.min(days, plan?.analytics_days || days);

/** What a page shows in place of a part the plan leaves out. */
export function NotInPlan({ title, children }) {
  const org = orgSlug();
  return <EmptyState title={title} className="mt-4" action={org && <a className={buttonClass()} href={`/${org}/billing/plans`}>See plans</a>}>{children || `Not in the ${planName()} plan.`}</EmptyState>;
}
