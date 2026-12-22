import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/analytics/AnalyticsPage";

export const Route = createFileRoute("/_studio/analytics")({
  staticData: { section: "analytics" },
  component: () => <SectionPage Page={Page} />,
});
