import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/definitions/DefinitionsPage";

export const Route = createFileRoute("/_studio/webhooks")({
  staticData: { section: "webhooks", kind: "webhooks" },
  component: () => <SectionPage Page={Page} />,
});
