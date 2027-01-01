import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/deployments/DeploymentsPage";

export const Route = createFileRoute("/_studio/deployments")({
  staticData: { section: "deployments" },
  component: () => <SectionPage Page={Page} />,
});
