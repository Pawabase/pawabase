import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/compute/ComputePage";

export const Route = createFileRoute("/_studio/compute")({
  staticData: { section: "compute" },
  component: () => <SectionPage Page={Page} />,
});
