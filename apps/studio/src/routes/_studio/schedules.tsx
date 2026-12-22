import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/definitions/DefinitionsPage";

export const Route = createFileRoute("/_studio/schedules")({
  staticData: { section: "schedules", kind: "schedules" },
  component: () => <SectionPage Page={Page} />,
});
