import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/logs/LogsPage";

export const Route = createFileRoute("/_studio/logs")({
  staticData: { section: "logs" },
  component: () => <SectionPage Page={Page} />,
});
