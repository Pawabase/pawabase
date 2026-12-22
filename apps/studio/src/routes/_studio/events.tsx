import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/events/EventsPage";

export const Route = createFileRoute("/_studio/events")({
  staticData: { section: "events" },
  component: () => <SectionPage Page={Page} />,
});
