import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/explorer/ExplorerPage";

export const Route = createFileRoute("/_studio/explorer")({
  staticData: { section: "explorer" },
  component: () => <SectionPage Page={Page} />,
});
