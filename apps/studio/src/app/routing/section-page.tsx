import type { ComponentType } from "react";
import { usePage } from "@/app/core/nav";

/** What a route shows: its page, given the project's session and the page's own data as props. */
export function SectionPage({ Page }: { Page: ComponentType<any> }) {
  const { props } = usePage() as { props: Record<string, unknown> };
  return <Page {...props} />;
}
