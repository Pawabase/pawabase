import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/tables/TablesPage";

export const Route = createFileRoute("/_studio/tables")({
  staticData: { section: "tables" },
  component: () => <SectionPage Page={Page} />,
});
