// The dashboard's components come from the design system (src/ui). This module keeps the older import path working, with the two
// places the dashboard differs: its page head sits in the page column, and its times read as dates after a day.
import { cn, PageHead as BasePageHead, stagger } from "@/shared/ui";

export * from "@/shared/ui";

export function PageHead(props) {
  return <BasePageHead variant="plain" {...props} />;
}

export function when(iso) {
  if (!iso) return "—";
  const date = new Date(iso);
  const seconds = Math.round((Date.now() - date.getTime()) / 1000);
  if (Math.abs(seconds) < 60) return "just now";
  if (Math.abs(seconds) < 3600) return `${Math.round(seconds / 60)}m ago`;
  if (Math.abs(seconds) < 86400) return `${Math.round(seconds / 3600)}h ago`;
  return date.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

/** A dashboard page: its head and regions down one column, --section apart, each fading up after the one before. */
export function Page({ children, className }) {
  return <div className={cn("flex flex-col gap-section", stagger, className)}>{children}</div>;
}
