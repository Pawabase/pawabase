import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/backups/BackupsPage";

export const Route = createFileRoute("/_studio/backups")({
  staticData: { section: "backups" },
  component: () => <SectionPage Page={Page} />,
});
