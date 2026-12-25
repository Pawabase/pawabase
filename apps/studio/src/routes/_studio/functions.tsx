import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/functions/FunctionsPage";

export const Route = createFileRoute("/_studio/functions")({
  staticData: { section: "functions" },
  component: () => <SectionPage Page={Page} />,
});
