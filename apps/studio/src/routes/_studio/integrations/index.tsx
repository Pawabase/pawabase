import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/integrations/IntegrationsPage";

export const Route = createFileRoute("/_studio/integrations/")({
  staticData: { section: "integrations" },
  component: () => <SectionPage Page={Page} />,
});
