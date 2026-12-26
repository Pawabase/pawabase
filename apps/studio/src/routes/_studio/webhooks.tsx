import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/webhooks/WebhooksPage";

export const Route = createFileRoute("/_studio/webhooks")({
  staticData: { section: "webhooks" },
  component: () => <SectionPage Page={Page} />,
});
