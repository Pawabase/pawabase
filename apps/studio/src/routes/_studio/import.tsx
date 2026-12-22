import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/import/ImportPage";

export const Route = createFileRoute("/_studio/import")({
  staticData: { section: "import" },
  component: () => <SectionPage Page={Page} />,
});
