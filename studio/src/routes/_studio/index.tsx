import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/overview/OverviewPage";

export const Route = createFileRoute("/_studio/")({
  staticData: { section: "overview" },
  component: () => <SectionPage Page={Page} />,
});
