import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/inbound-calls/InboundCallsPage";

export const Route = createFileRoute("/_studio/inbound-calls")({
  staticData: { section: "inbound-calls" },
  component: () => <SectionPage Page={Page} />,
});
