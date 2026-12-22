import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/keys/KeysPage";

export const Route = createFileRoute("/_studio/keys")({
  staticData: { section: "keys" },
  component: () => <SectionPage Page={Page} />,
});
