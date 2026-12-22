import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/usage/UsagePage";

export const Route = createFileRoute("/_studio/usage")({
  staticData: { section: "usage" },
  component: () => <SectionPage Page={Page} />,
});
