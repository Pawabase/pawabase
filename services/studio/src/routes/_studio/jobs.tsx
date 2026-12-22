import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/activity/ActivityPage";

export const Route = createFileRoute("/_studio/jobs")({
  staticData: { section: "jobs" },
  component: () => <SectionPage Page={Page} />,
});
