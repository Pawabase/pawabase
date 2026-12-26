import { createFileRoute } from "@tanstack/react-router";
import { SectionPage } from "@/app/routing/section-page";
import Page from "@/features/secrets/SecretsPage";

export const Route = createFileRoute("/_studio/secrets")({
  staticData: { section: "secrets" },
  component: () => <SectionPage Page={Page} />,
});
