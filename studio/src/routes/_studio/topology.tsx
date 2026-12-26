import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/topology/TopologyPage";

export const Route = createFileRoute("/_studio/topology")({
  staticData: { section: "topology" },
  component: () => <SectionPage Page={Page} />,
});
