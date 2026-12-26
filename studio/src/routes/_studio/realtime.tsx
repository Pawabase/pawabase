import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/realtime/RealtimePage";

export const Route = createFileRoute("/_studio/realtime")({
  staticData: { section: "realtime" },
  component: () => <SectionPage Page={Page} />,
});
