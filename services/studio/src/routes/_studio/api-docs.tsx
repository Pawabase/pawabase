import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/api-docs/ApiDocsPage";

export const Route = createFileRoute("/_studio/api-docs")({
  staticData: { section: "api-docs" },
  component: () => <SectionPage Page={Page} />,
});
