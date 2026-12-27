import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/status/StatusPage";

export const Route = createFileRoute("/_studio/status")({
  staticData: { section: "status" },
  component: () => <SectionPage Page={Page} />,
});
