import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/definitions/DefinitionsPage";

export const Route = createFileRoute("/_studio/policies")({
  staticData: { section: "policies", kind: "policies" },
  component: () => <SectionPage Page={Page} />,
});
