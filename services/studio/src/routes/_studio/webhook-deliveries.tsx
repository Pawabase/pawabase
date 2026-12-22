import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/webhook-deliveries/WebhookDeliveriesPage";

export const Route = createFileRoute("/_studio/webhook-deliveries")({
  staticData: { section: "webhook-deliveries" },
  component: () => <SectionPage Page={Page} />,
});
