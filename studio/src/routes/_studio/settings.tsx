import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/settings/SettingsPage";

export const Route = createFileRoute("/_studio/settings")({
  staticData: { section: "settings" },
  component: () => <SectionPage Page={Page} />,
});
