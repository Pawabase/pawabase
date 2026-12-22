import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/mcp/McpPage";

export const Route = createFileRoute("/_studio/mcp")({
  staticData: { section: "mcp" },
  component: () => <SectionPage Page={Page} />,
});
