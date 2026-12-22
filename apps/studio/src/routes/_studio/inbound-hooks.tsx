import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/definitions/DefinitionsPage";

export const Route = createFileRoute("/_studio/inbound-hooks")({
  staticData: { section: "inbound-hooks", kind: "inbound-hooks" },
  component: () => <SectionPage Page={Page} />,
});
