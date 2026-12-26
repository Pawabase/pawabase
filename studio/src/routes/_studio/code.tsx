import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/code/CodePage";

export const Route = createFileRoute("/_studio/code")({
  staticData: { section: "code" },
  component: () => <SectionPage Page={Page} />,
});
