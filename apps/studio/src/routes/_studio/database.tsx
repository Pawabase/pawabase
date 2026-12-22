import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/database/DatabasePage";

export const Route = createFileRoute("/_studio/database")({
  staticData: { section: "database" },
  component: () => <SectionPage Page={Page} />,
});
