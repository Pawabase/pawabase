import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/storage/StoragePage";

export const Route = createFileRoute("/_studio/storage")({
  staticData: { section: "storage" },
  component: () => <SectionPage Page={Page} />,
});
