import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/dashboards/DashboardsPage";

export const Route = createFileRoute("/_studio/dashboards")({
  staticData: { section: "dashboards" },
  component: () => <SectionPage Page={Page} />,
});
