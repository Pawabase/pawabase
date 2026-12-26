import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/history/HistoryPage";

export const Route = createFileRoute("/_studio/history")({
  staticData: { section: "history" },
  component: () => <SectionPage Page={Page} />,
});
