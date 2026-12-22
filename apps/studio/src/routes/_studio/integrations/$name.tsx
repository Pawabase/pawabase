import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/integrations/IntegrationsPage";

export const Route = createFileRoute("/_studio/integrations/$name")({
  staticData: { section: "integrations" },
  loader: ({ params }) => ({ integration: params.name }),
  component: () => <SectionPage Page={Page} />,
});
