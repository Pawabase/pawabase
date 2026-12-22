import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/pawa/PawaPage";

export const Route = createFileRoute("/_studio/pawa")({
  staticData: { section: "pawa" },
  component: () => <SectionPage Page={Page} />,
});
