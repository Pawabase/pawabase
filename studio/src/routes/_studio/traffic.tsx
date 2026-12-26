import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/traffic/TrafficPage";

export const Route = createFileRoute("/_studio/traffic")({
  staticData: { section: "traffic" },
  component: () => <SectionPage Page={Page} />,
});
