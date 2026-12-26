import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/agents/AgentsPage";

export const Route = createFileRoute("/_studio/agents")({
  staticData: { section: "agents" },
  component: () => <SectionPage Page={Page} />,
});
