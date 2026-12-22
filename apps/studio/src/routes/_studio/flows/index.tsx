import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/flows/FlowsPage";

export const Route = createFileRoute("/_studio/flows/")({
  staticData: { section: "flows" },
  component: () => <SectionPage Page={Page} />,
});
